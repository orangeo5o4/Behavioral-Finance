# -*- coding: utf-8 -*-
"""事件日历：把"限售解禁"和"指数调样"转成逐日风险矩阵。

核心思想：不预测价格，只预测"谁必须在什么时候交易"。
- 限售解禁：低成本持有人获得卖出权 → 解禁前 20 日供给压力上升；
- 指数调样：被动基金必须在生效日调仓 → 公告后到生效后 20 日有卖出/买入冲击。

风险矩阵 risk[日期, 代码] = 当日该股票的结构性压力分数（0 表示无风险）。
"""
from pathlib import Path
import glob
import os

import numpy as np
import pandas as pd


def _find(root: Path, *relpaths):
    for rp in relpaths:
        p = root / rp
        if p.exists():
            return p
    return None


def _find_dir(root: Path, *relpaths):
    for rp in relpaths:
        p = root / rp
        if p.is_dir():
            return p
    return None


# ── 限售股类型 → 持有人卖出动机分数 ──────────────────────
def holder_score(lock_type: str) -> float:
    """谁持有决定减持动机。分数越高，解禁后越可能卖。"""
    t = str(lock_type)
    if "股权激励" in t or "追加承诺" in t:
        return 0.0
    if "公开发行战略配售" in t:
        return 0.0
    if "首发原股东" in t:
        return 1.0
    if "首发战略配售" in t or "战略配售" in t:
        return 1.0
    if "定向增发" in t:
        return 0.6
    if "机构配售" in t:
        return 0.6
    return 0.3


def load_lockup_events(data_root: str, close: pd.DataFrame) -> pd.DataFrame:
    """读取原始解禁明细，返回逐条事件。

    字段：code, name, date, ratio, type, type_score, pressure
    注意：ratio 是小数（0.05 = 5%），不是百分数。
    """
    p = _find(Path(data_root), "lockup/restricted_release.csv", "data/restricted_release.csv")
    if p is None:
        raise FileNotFoundError(f"缺少解禁原始明细：{data_root}")
    df = pd.read_csv(p, dtype={"股票代码": str})
    df["股票代码"] = df["股票代码"].str.zfill(6)
    df["解禁时间"] = pd.to_datetime(df["解禁时间"], errors="coerce")
    df["比例"] = pd.to_numeric(df["占解禁前流通市值比例"], errors="coerce")
    df = df.dropna(subset=["解禁时间", "比例"])
    df = df[(df["比例"] > 0) & (df["比例"] <= 1)]
    df = df[df["股票代码"].isin(close.columns)].copy()

    df["type_score"] = df["限售股类型"].map(holder_score).astype(float)
    df["pressure"] = df["比例"] * df["type_score"]
    out = pd.DataFrame({
        "code": df["股票代码"],
        "name": df["股票简称"],
        "date": df["解禁时间"],
        "ratio": df["比例"].astype(float),
        "type": df["限售股类型"].astype(str),
        "type_score": df["type_score"],
        "pressure": df["pressure"],
    })
    return out.sort_values(["date", "code"]).reset_index(drop=True)


def build_lock_risk(close: pd.DataFrame, events: pd.DataFrame,
                    pre_days: int = 20, post_days: int = 1) -> pd.DataFrame:
    """把解禁事件展开成逐日风险矩阵（同一股票同一天取最大压力）。"""
    dates = close.index
    n = len(dates)
    cols = close.columns
    pos = {c: i for i, c in enumerate(cols)}
    risk = np.zeros((n, len(cols)), dtype=np.float32)

    dvals = dates.values
    for row in events.itertuples(index=False):
        i = int(np.searchsorted(dvals, np.datetime64(row.date)))
        if i >= n:
            continue
        a = max(0, i - int(pre_days))
        b = min(n - 1, i + int(post_days))
        j = pos.get(row.code)
        if j is None:
            continue
        seg = risk[a:b + 1, j]
        np.maximum(seg, float(row.pressure), out=seg)

    return pd.DataFrame(risk, index=dates, columns=cols)


# ── 指数调样 ──────────────────────────────────────────────
def _cons(cache_dir: Path, date_str: str) -> set[str]:
    p = cache_dir / f"{date_str}.csv"
    s = pd.read_csv(p, dtype={"代码": str})["代码"]
    return set(s.str.zfill(6))


def load_index_events(data_root: str, close: pd.DataFrame) -> pd.DataFrame:
    """从 cons_cache 快照中还原沪深300 的历史调样事件。

    返回字段：effective, month, adds(list), rems(list)
    注意：快照只覆盖 2020-06 至 2025-06 的 8 次可识别调样，
    2021 年两次因快照缺失无法还原，后面的过滤会自然跳过。
    """
    cache = _find_dir(Path(data_root), "rebalance/cons_cache", "data/cons_cache")
    if cache is None:
        return pd.DataFrame(columns=["effective", "month", "adds", "rems"])

    files = sorted(os.path.basename(f)[:-4] for f in glob.glob(str(cache / "*.csv")))
    by_month: dict[str, list[str]] = {}
    for d in files:
        by_month.setdefault(d[:7], []).append(d)

    rows = []
    for month, ds in sorted(by_month.items()):
        before = _cons(cache, ds[0])
        after, eff = None, None
        for d in ds[1:]:
            cur = _cons(cache, d)
            if cur != before:
                after, eff = cur, d
                break
        if after is None:
            continue
        adds = sorted(after - before)
        rems = sorted(before - after)
        if not adds and not rems:
            continue
        rows.append({
            "month": month,
            "effective": pd.Timestamp(eff),
            "adds": [c for c in adds if c in close.columns],
            "rems": [c for c in rems if c in close.columns],
        })
    return pd.DataFrame(rows).sort_values("effective").reset_index(drop=True)


def build_index_risk(close: pd.DataFrame, index_events: pd.DataFrame,
                     pre_days: int = 10, post_days: int = 20,
                     include_additions: bool = True) -> pd.DataFrame:
    """指数调样风险矩阵：公告日（生效日前 pre_days）到生效后 post_days。"""
    dates = close.index
    n = len(dates)
    risk = np.zeros((n, len(close.columns)), dtype=np.float32)
    pos = {c: i for i, c in enumerate(close.columns)}
    dvals = dates.values

    for row in index_events.itertuples(index=False):
        i = int(np.searchsorted(dvals, np.datetime64(row.effective)))
        if i >= n:
            continue
        a = max(0, i - int(pre_days))
        b = min(n - 1, i + int(post_days))
        codes = list(row.rems)
        if include_additions:
            codes += list(row.adds)
        for code in set(codes):
            j = pos.get(code)
            if j is None:
                continue
            risk[a:b + 1, j] = 1.0

    return pd.DataFrame(risk, index=dates, columns=close.columns)


def load_announced_rebalance(data_root: str, filename: str = "announced.csv") -> pd.DataFrame:
    """读取已公告/已还原的调样记录。

    CSV 列：index, announcement_date, effective_date, adds, rems, announcement_approx, source
    其中 adds/rems 为逗号分隔的 6 位代码字符串。无文件时返回空表。
    返回列：index, announcement, effective, adds, rems, announcement_approx, source

    filename 用于区分两个来源：
      - announced.csv            官网原始公告（source=csindex，公告日为事实）
      - reconstructed_baostock.csv  成分快照还原（source=baostock，公告日为空 → 近似）
    """
    p = Path(data_root) / "rebalance" / filename
    if not p.exists():
        return pd.DataFrame(columns=["index", "announcement", "effective",
                                     "adds", "rems", "announcement_approx", "source"])
    df = pd.read_csv(p)
    df["announcement"] = pd.to_datetime(df["announcement_date"], errors="coerce")
    df["effective"] = pd.to_datetime(df["effective_date"], errors="coerce")
    if "announcement_approx" not in df.columns:
        df["announcement_approx"] = True
    df["announcement_approx"] = df["announcement_approx"].astype(str).str.lower().isin(
        ["1", "true", "yes", "y"])
    if "source" not in df.columns:
        df["source"] = "verified"

    def _split(s):
        if pd.isna(s) or str(s).strip() == "":
            return []
        return [c.strip().zfill(6) for c in str(s).split(",") if c.strip()]

    df["adds"] = df["adds"].map(_split)
    df["rems"] = df["rems"].map(_split)
    return (df[["index", "announcement", "effective", "adds", "rems",
               "announcement_approx", "source"]]
            .sort_values("effective").reset_index(drop=True))
