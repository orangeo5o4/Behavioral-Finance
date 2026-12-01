# -*- coding: utf-8 -*-
"""指数调样资金流级联模型。

回答老师提出的问题："从沪深300调出的股票可能进入中证500，照样有被动资金买入"。

模型：对每只被调样股票，把各指数被动跟踪资金在其"进入/离开"该指数时的
买卖行为加总，得到净被动资金流（元），再除以股票自身 20 日均成交额，
得到冲击比（净流量 / 日均成交额）。冲击比决定分类与策略动作。

关键推断（只用当时可得的信息，避免前视）：
- 调入沪深300 的股票：是否原属中证500（用生效日前的最近一期 CSI500 快照，
  且彼时不属于 CSI300）→ 原属则同时有 CSI500 被动资金卖出，净流入打折；
- 调出沪深300 的股票：之后是否进入中证500（用生效日后的最近一期 CSI500
  快照，且彼时不属于 CSI300）。6 月调样可精确推断；12 月调样只能看
  次年 5 月快照，属"事后推断"，另设 unknown_cascade 情景开关
  （none = 保守假设无承接，csi500 = 乐观假设有承接）。

净流量公式（等权代理 + 级联权重放大）：
- 直接腿：AUM_i / N_i（该股在指数 i 中的平均权重代理）
- 级联腿：AUM_j / N_j × cascade_weight_mult（迁入/迁出的股票在目标指数里
  通常是较大权重，用放大系数近似）
"""
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd


# ── 参数 ──────────────────────────────────────────────────
@dataclass
class FlowParams:
    # 被动跟踪规模（元）。默认为 2024-2025 年量级，工具里可调。
    aum_csi300: float = 1.6e12
    aum_csi500: float = 4.5e11
    aum_csi1000: float = 2.2e11
    n_csi300: int = 300
    n_csi500: int = 500
    n_csi1000: int = 1000
    cascade_weight_mult: float = 2.5   # 级联腿在目标指数中的权重放大系数
    # 冲击比 = 净流量 / 20日日均成交额 的分档阈值
    strong_ratio: float = 1.0
    medium_ratio: float = 0.3
    # 12 月调出的承接假设：none=无承接（保守），csi500=有承接（乐观）
    unknown_cascade: str = "none"

    @property
    def w_direct300(self) -> float:
        return self.aum_csi300 / self.n_csi300

    @property
    def w_direct500(self) -> float:
        return self.aum_csi500 / self.n_csi500

    @property
    def w_cascade500(self) -> float:
        return self.aum_csi500 / self.n_csi500 * self.cascade_weight_mult

    @property
    def w_cascade1000(self) -> float:
        return self.aum_csi1000 / self.n_csi1000 * self.cascade_weight_mult


BUCKET_LABELS = {
    "strong_in": "强流入",
    "inflow": "流入",
    "weak_in": "弱流入",
    "neutral": "中性",
    "weak_out": "弱流出",
    "outflow": "流出",
    "strong_out": "强流出",
}

OUT_BUCKETS = {"outflow", "strong_out"}      # 核心组合规避集合
IN_BUCKETS = {"strong_in", "inflow"}         # 卫星买入集合


# ── 成分股历史（只依赖本地数据） ──────────────────────────
def load_csi500_snapshots(data_root: str) -> list[tuple[pd.Timestamp, set]]:
    """中证500 每年 5 月的时点快照。"""
    p = Path(data_root) / "data500" / "pit_zz500.csv"
    df = pd.read_csv(p, dtype={"代码": str})
    df["代码"] = df["代码"].str.zfill(6)
    df["调仓日"] = pd.to_datetime(df["调仓日"])
    out = []
    for d, g in df.groupby("调仓日"):
        out.append((pd.Timestamp(d), set(g["代码"])))
    return sorted(out)


def load_csi300_snapshots(data_root: str) -> list[tuple[pd.Timestamp, set]]:
    """沪深300 时点快照：cons_cache（高频）+ pit_hs300（每年5月）兜底。"""
    import glob
    import os
    root = Path(data_root)
    snaps: dict[pd.Timestamp, set] = {}

    cache = root / "data" / "cons_cache"
    if cache.is_dir():
        for f in glob.glob(str(cache / "*.csv")):
            d = pd.Timestamp(os.path.basename(f)[:-4])
            s = pd.read_csv(f, dtype={"代码": str})["代码"]
            snaps[d] = set(s.str.zfill(6))

    p = root / "data" / "pit_hs300.csv"
    if p.exists():
        df = pd.read_csv(p, dtype={"代码": str})
        df["代码"] = df["代码"].str.zfill(6)
        df["调仓日"] = pd.to_datetime(df["调仓日"])
        for d, g in df.groupby("调仓日"):
            snaps.setdefault(pd.Timestamp(d), set(g["代码"]))

    return sorted(snaps.items())


def load_stock_names(data_root: str) -> dict[str, str]:
    """代码 → 名称（取最新快照）。"""
    names: dict[str, str] = {}
    for p in [Path(data_root) / "data" / "pit_hs300.csv",
              Path(data_root) / "data500" / "pit_zz500.csv"]:
        if not p.exists():
            continue
        df = pd.read_csv(p, dtype={"代码": str, "名称": str})
        df["代码"] = df["代码"].str.zfill(6)
        for code, name in zip(df["代码"], df["名称"]):
            names[code] = str(name)
    return names


def member_at(snaps: list[tuple[pd.Timestamp, set]], ts: pd.Timestamp) -> set:
    """ts 时刻（含）之前最近一次快照的成分。"""
    best = None
    for d, s in snaps:
        if d <= ts:
            best = s
        else:
            break
    return best if best is not None else set()


def member_after(snaps: list[tuple[pd.Timestamp, set]], ts: pd.Timestamp) -> set:
    """ts 之后最近一次快照的成分（含 ts 当日）。"""
    for d, s in snaps:
        if d >= ts:
            return s
    return set()


def next_snap_date(snaps: list[tuple[pd.Timestamp, set]], ts: pd.Timestamp):
    """ts 之后最近一次快照的日期（含 ts 当日），无则 None。"""
    for d, _ in snaps:
        if d >= ts:
            return d
    return None


# ── 单只股票的级联分类 ────────────────────────────────────
def classify_legs(code: str, action: str, effective: pd.Timestamp,
                  csi300_snaps, csi500_snaps, params: FlowParams) -> dict:
    """推断一只调样股票的级联路径与净被动资金流（元）。

    返回：cascade（路径标签）、legs（各腿明细）、net（净流量，正=买入）。
    注意都用事件前的最近快照判断"原属"，避免把生效日当天的成分误当旧成分。
    """
    before = effective - pd.Timedelta(days=1)
    if action == "add":
        in500_before = (code in member_at(csi500_snaps, before)
                        and code not in member_at(csi300_snaps, before))
        legs = [{"leg": "csi300_in", "flow": params.w_direct300}]
        if in500_before:
            legs.append({"leg": "csi500_out", "flow": -params.w_cascade500})
        return {
            "cascade": "from_csi500" if in500_before else "from_outside",
            "cascade_desc": "原中证500 成分（有被动卖出对冲）" if in500_before
                            else "500 之外新进（承接纯净流入）",
            "legs": legs,
            "net": sum(l["flow"] for l in legs),
            "cascade_known": True,
        }
    # removal：看生效日之后最近一期 CSI500 快照是否承接
    after_date = next_snap_date(csi500_snaps, effective)
    in300_then = code in member_at(csi300_snaps, after_date) if after_date else False
    in500_after = (after_date is not None
                   and code in member_after(csi500_snaps, effective)
                   and not in300_then)
    legs = [{"leg": "csi300_out", "flow": -params.w_direct300}]
    if in500_after:
        # 6 月调样：承接明确；12 月调样：只能由次年 5 月快照推断；
        # 生效日之后没有任何 CSI500 快照时同样无法验证
        known = (effective.month == 6) and (after_date is not None)
        legs.append({"leg": "csi500_in", "flow": params.w_cascade500})
        return {
            "cascade": "to_csi500",
            "cascade_desc": "迁入中证500（有被动买入承接）"
                            + ("" if known else "，12 月调样为事后推断"),
            "legs": legs,
            "net": sum(l["flow"] for l in legs),
            "cascade_known": known,
        }
    return {
        "cascade": "no_catch",
        "cascade_desc": "未见中证500 承接（净卖出主导）",
        "legs": legs,
        "net": -params.w_direct300,
        "cascade_known": True,
    }


def bucket_of(net: float, adv: float, params: FlowParams) -> str:
    if adv is None or adv <= 0 or net == 0:
        return "neutral"
    ratio = net / adv
    a = abs(ratio)
    if a < params.medium_ratio:
        return "neutral"
    level = "strong" if a >= params.strong_ratio else "mid"
    if ratio > 0:
        return {"strong": "strong_in", "mid": "inflow"}[level]
    return {"strong": "strong_out", "mid": "outflow"}[level]


# ── 历史事件的逐股资金流表 ────────────────────────────────
def build_flow_rows(panel, index_events: pd.DataFrame, params: FlowParams,
                    csi300_snaps, csi500_snaps,
                    adv_window: int = 20) -> pd.DataFrame:
    """对每个历史调样事件的每只股票计算级联资金流与冲击比。

    返回列：effective, code, action, cascade, cascade_desc, net, adv20,
            ratio, bucket, known
    """
    amount = panel.amount
    dates = panel.dates
    rows = []
    for ev in index_events.itertuples(index=False):
        t = int(dates.searchsorted(np.datetime64(ev.effective)))
        for action, codes in [("add", list(ev.adds)), ("rem", list(ev.rems))]:
            for code in codes:
                info = classify_legs(code, action, ev.effective,
                                     csi300_snaps, csi500_snaps, params)
                # 12 月调出、unknown_cascade=csi500：乐观假设有承接
                if (action == "rem" and info["cascade"] == "no_catch"
                        and params.unknown_cascade == "csi500"):
                    info = dict(info)
                    info["legs"] = info["legs"] + [{"leg": "csi500_in_assumed",
                                                    "flow": params.w_cascade500}]
                    info["cascade"] = "to_csi500_assumed"
                    info["cascade_desc"] = "迁入中证500（情景假设）"
                    info["net"] = sum(l["flow"] for l in info["legs"])
                    info["cascade_known"] = False
                # ADV：生效日前 adv_window 日均成交额
                adv = np.nan
                if t > adv_window:
                    seg = amount.iloc[t - adv_window:t][code] if code in amount.columns else pd.Series(dtype=float)
                    adv = float(seg.dropna().mean()) if len(seg.dropna()) else np.nan
                rows.append({
                    "effective": ev.effective, "code": code, "action": action,
                    "cascade": info["cascade"], "cascade_desc": info["cascade_desc"],
                    "net": info["net"], "adv20": adv,
                    "ratio": (info["net"] / adv) if (adv and adv > 0) else np.nan,
                    "bucket": bucket_of(info["net"], adv, params),
                    "known": info["cascade_known"],
                })
    return pd.DataFrame(rows)


def build_flow_risk(close: pd.DataFrame, flow_rows: pd.DataFrame,
                    pre_days: int = 10, post_days: int = 20,
                    mode: str = "all", params: FlowParams | None = None) -> pd.DataFrame:
    """级联感知的规避矩阵。

    mode="all"      ：与 v1 相同，规避全部调样股票（公告前到生效后窗口）；
    mode="net_out"  ：只规避净流出（outflow/strong_out）；净流入股票可持有；
    mode="no_catch" ：只规避"无中证500承接"的调出股（承接型调出保留）。
    """
    dates = close.index
    n = len(dates)
    risk = np.zeros((n, len(close.columns)), dtype=np.float32)
    pos = {c: i for i, c in enumerate(close.columns)}
    dvals = dates.values
    if params is None:
        params = FlowParams()

    for row in flow_rows.itertuples(index=False):
        if mode == "net_out" and row.bucket not in OUT_BUCKETS:
            continue
        if mode == "no_catch" and not (row.action == "rem" and row.cascade == "no_catch"):
            continue
        i = int(np.searchsorted(dvals, np.datetime64(row.effective)))
        if i >= n:
            continue
        a = max(0, i - int(pre_days))
        b = min(n - 1, i + int(post_days))
        j = pos.get(row.code)
        if j is None:
            continue
        risk[a:b + 1, j] = 1.0
    return pd.DataFrame(risk, index=dates, columns=close.columns)


# ── 新一轮预测（工具核心，网页与 CLI 共用同一逻辑） ────────
def compute_round(adds: list[str], rems: list[str], effective: pd.Timestamp,
                  csi300_snaps, csi500_snaps, adv_map: dict[str, float],
                  params: FlowParams, names: dict[str, str] | None = None,
                  cascade_map: dict[str, str] | None = None,
                  assume_csi500: bool = False,
                  csi300_current: set | None = None) -> list[dict]:
    """对一次（假设的）调样给出逐股分类、净流量、冲击比与建议动作。

    这是 rebalance_tool.html 和 tool.py 共用的核心函数。
    cascade_map：对调出股手工指定承接路径（code → "csi500"/"csi1000"/"none"）。
    assume_csi500：对未能推断承接的调出股一律假设进入中证500（乐观情景）。
    """
    out = []
    cascade_map = cascade_map or {}
    for action, codes in [("add", adds), ("rem", rems)]:
        for code in codes:
            info = classify_legs(code, action, effective, csi300_snaps, csi500_snaps, params)
            if action == "rem":
                ov = cascade_map.get(code)
                if ov == "csi500" and info["cascade"] != "to_csi500":
                    info = dict(info)
                    info["legs"] = info["legs"] + [{"leg": "csi500_in", "flow": params.w_cascade500}]
                    info["cascade"] = "to_csi500"
                    info["cascade_desc"] = "迁入中证500（用户指定承接）"
                    info["net"] = sum(l["flow"] for l in info["legs"])
                    info["cascade_known"] = True
                elif ov == "csi1000" and info["cascade"] != "to_csi500":
                    info = dict(info)
                    info["legs"] = info["legs"] + [{"leg": "csi1000_in", "flow": params.w_cascade1000}]
                    info["cascade"] = "to_csi1000"
                    info["cascade_desc"] = "迁入中证1000（用户指定承接，规模较小）"
                    info["net"] = sum(l["flow"] for l in info["legs"])
                    info["cascade_known"] = True
                elif ov == "none":
                    info = dict(info)
                    info["cascade"] = "no_catch"
                    info["cascade_desc"] = "无承接（用户指定）"
                    info["net"] = -params.w_direct300
                    info["cascade_known"] = True
                elif (info["cascade"] == "no_catch" and assume_csi500):
                    info = dict(info)
                    info["legs"] = info["legs"] + [{"leg": "csi500_in_assumed", "flow": params.w_cascade500}]
                    info["cascade"] = "to_csi500_assumed"
                    info["cascade_desc"] = "迁入中证500（乐观情景假设）"
                    info["net"] = sum(l["flow"] for l in info["legs"])
                    info["cascade_known"] = False
            adv = adv_map.get(code)
            ratio = (info["net"] / adv) if (adv and adv > 0) else np.nan
            bucket = bucket_of(info["net"], adv, params)
            if action == "add":
                advise = ("卫星买入" if bucket in IN_BUCKETS
                          else "谨慎买入" if bucket == "weak_in" else "仅跟踪")
            else:
                advise = ("核心规避" if bucket in OUT_BUCKETS
                          else "观望（有承接）" if bucket in ("neutral", "weak_out")
                          else "观望")
            warn = ""
            if action == "add" and csi300_current and code in csi300_current:
                warn = "快照中已是沪深300成分，请核对名单"
            if action == "rem" and csi300_current and code not in csi300_current:
                warn = "快照中不是沪深300成分，请核对名单"
            out.append({
                "code": code,
                "name": (names or {}).get(code, ""),
                "action": "调入" if action == "add" else "调出",
                "cascade": info["cascade_desc"],
                "net_flow_yi": round(info["net"] / 1e8, 2),
                "adv20_yi": round(adv / 1e8, 2) if adv else None,
                "ratio": round(ratio, 2) if pd.notna(ratio) else None,
                "bucket": BUCKET_LABELS.get(bucket, bucket),
                "advise": advise,
                "warn": warn,
            })
    return out


def satellite_weights(rows: list[dict], cap_mult: float = 3.0) -> dict[str, float]:
    """卫星买入权重 ∝ 冲击比（上限 cap 倍均值），等权兜底。"""
    cands = [r for r in rows if r["advise"] == "卫星买入" and r["ratio"]]
    if not cands:
        cands = [r for r in rows if r["advise"] == "卫星买入"]
    if not cands:
        return {}
    scores = [max(float(r["ratio"]) if r["ratio"] else 0.0, 0.01) for r in cands]
    mean = float(np.mean(scores))
    scores = [min(s, cap_mult * mean) for s in scores]
    total = sum(scores)
    return {r["code"]: s / total for r, s in zip(cands, scores)}
