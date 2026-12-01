# -*- coding: utf-8 -*-
"""新一轮指数调样预测工具（命令行）。

对一次（假设或已公告的）调样，输入调入/调出名单，输出：
- 每只股票的级联路径（是否被中证500/1000 承接、是否原属中证500）
- 净被动资金流（亿元）与冲击比（净流量 / 20日日均成交额）
- 分类（强流入/流入/流出/强流出）与建议动作（卫星买入/核心规避/观望）
- 卫星买入清单及权重（按冲击比加权）
- 关键日期（公告日/买入日、生效日、卖出日）

用法示例：
    python structural_strategy/tool.py --demo
    python structural_strategy/tool.py --adds 688981,601138 --rems 600000,600016 \
        --effective 2026-12-11
    python structural_strategy/tool.py --adds adds.txt --rems rems.txt \
        --effective 2026-12-11 --assume-csi500 --csv plan.csv --json plan.json

输入格式：逗号/空白分隔的 6 位代码，或每行一个代码的文本文件。
承接说明（可选）：--cascade 600000=csi500,600016=none
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from structural_strategy.cascade import (FlowParams, load_csi300_snapshots,
                                             load_csi500_snapshots, load_stock_names,
                                             compute_round, satellite_weights)
    from structural_strategy.events import load_index_events
    from structural_strategy.data import load_price_panel
    from structural_strategy.config import DEFAULT_OUTPUT_DIR, PACKAGE_DIR
else:
    from .cascade import (FlowParams, load_csi300_snapshots, load_csi500_snapshots,
                          load_stock_names, compute_round, satellite_weights)
    from .events import load_index_events
    from .data import load_price_panel
    from .config import DEFAULT_OUTPUT_DIR, PACKAGE_DIR

ADV_CACHE = PACKAGE_DIR / "data" / "adv_cache.csv"


def parse_codes(s: str) -> list[str]:
    """支持逗号/空白分隔，或 @文件路径。"""
    out: list[str] = []
    for token in (s or "").replace(",", " ").replace("，", " ").split():
        if token.startswith("@"):
            p = Path(token[1:])
            out += [ln.strip() for ln in p.read_text(encoding="utf-8").split()
                    if ln.strip()]
        else:
            out.append(token)
    codes = []
    for c in out:
        c = c.strip().zfill(6)
        if c.isdigit() and len(c) == 6 and c not in codes:
            codes.append(c)
    return codes


def parse_cascade(s: str) -> dict[str, str]:
    """600000=csi500,600016=none → dict。"""
    out = {}
    for part in (s or "").replace("，", ",").split(","):
        part = part.strip()
        if not part or "=" not in part:
            continue
        code, path = part.split("=", 1)
        path = path.strip().lower()
        if path in ("csi500", "500"):
            out[code.strip().zfill(6)] = "csi500"
        elif path in ("csi1000", "1000"):
            out[code.strip().zfill(6)] = "csi1000"
        elif path in ("none", "无"):
            out[code.strip().zfill(6)] = "none"
    return out


def load_adv_map(data_root: str, refresh: bool = False) -> tuple[dict[str, float], str]:
    """代码 → 20日日均成交额（元）。优先读缓存；无缓存或 refresh 时重算。"""
    if ADV_CACHE.exists() and not refresh:
        df = pd.read_csv(ADV_CACHE, dtype={"code": str})
        df["code"] = df["code"].str.zfill(6)
        return dict(zip(df["code"], df["adv"])), str(df["asof"].iloc[0])
    panel = load_price_panel(data_root)
    adv = panel.amount.tail(20).mean()
    asof = str(panel.dates[-1].date())
    out = pd.DataFrame({"code": adv.index, "adv": adv.values, "asof": asof})
    out = out.dropna()
    ADV_CACHE.parent.mkdir(parents=True, exist_ok=True)
    out.to_csv(ADV_CACHE, index=False, encoding="utf-8-sig")
    return dict(zip(out["code"].str.zfill(6), out["adv"])), asof


def business_days_offset(d: pd.Timestamp, n: int) -> pd.Timestamp:
    """近似交易日推算：跳过周末（节假日忽略，作为工具近似）。"""
    step = -1 if n < 0 else 1
    for _ in range(abs(n)):
        d = d + pd.Timedelta(days=step)
        while d.weekday() >= 5:
            d = d + pd.Timedelta(days=step)
    return d


def build_plan(adds, rems, effective, cfg_params: FlowParams, adv_map, names,
               csi300_snaps, csi500_snaps, cascade_map=None, assume_csi500=False,
               allocation: float = 0.20, csi300_current=None,
               satellite_weight: str = "equal") -> dict:
    rows = compute_round(adds, rems, effective, csi300_snaps, csi500_snaps,
                         adv_map, cfg_params, names=names, cascade_map=cascade_map,
                         assume_csi500=assume_csi500, csi300_current=csi300_current)
    if satellite_weight == "impact":
        weights = satellite_weights(rows)
    else:
        cands = [r["code"] for r in rows if r["advise"] == "卫星买入"]
        weights = {c: 1.0 / len(cands) for c in cands} if cands else {}
    for r in rows:
        r["sat_weight"] = round(weights[r["code"]], 4) if r["code"] in weights else None

    ann = business_days_offset(effective, -10)
    exit_d = business_days_offset(effective, -1)
    sat_rows = [r for r in rows if r["advise"] == "卫星买入"]
    avoid_rows = [r for r in rows if r["advise"] == "核心规避"]
    return {
        "effective": str(effective.date()),
        "announcement_approx": str(ann.date()),
        "exit_approx": str(exit_d.date()),
        "n_add": len(adds), "n_rem": len(rems),
        "n_satellite": len(sat_rows), "n_avoid": len(avoid_rows),
        "rows": rows,
        "satellite": [{"code": r["code"], "name": r["name"],
                       "weight": r["sat_weight"], "ratio": r["ratio"],
                       "cascade": r["cascade"]} for r in sat_rows],
        "avoid": [{"code": r["code"], "name": r["name"]} for r in avoid_rows],
        "params": {
            "aum_csi300_yi": round(cfg_params.aum_csi300 / 1e8),
            "aum_csi500_yi": round(cfg_params.aum_csi500 / 1e8),
            "aum_csi1000_yi": round(cfg_params.aum_csi1000 / 1e8),
            "cascade_weight_mult": cfg_params.cascade_weight_mult,
            "assume_csi500": assume_csi500,
            "satellite_weight": satellite_weight,
        },
    }


def print_plan(plan: dict):
    print(f"\n生效日 {plan['effective']}（公告≈{plan['announcement_approx']}，"
          f"卫星卖出≈{plan['exit_approx']}）")
    print(f"调入 {plan['n_add']} 只 / 调出 {plan['n_rem']} 只；"
          f"卫星买入 {plan['n_satellite']} 只，核心规避 {plan['n_avoid']} 只\n")
    df = pd.DataFrame(plan["rows"])
    cols = ["code", "name", "action", "cascade", "net_flow_yi", "adv20_yi",
            "ratio", "bucket", "advise", "sat_weight", "warn"]
    print(df[cols].to_string(index=False))
    if plan["satellite"]:
        print("\n卫星买入权重：")
        for r in plan["satellite"]:
            print(f"  {r['code']} {r['name']}: {r['weight']:.2%}")
    if plan["avoid"]:
        print("\n核心规避名单：")
        print("  " + ", ".join(f"{r['code']} {r['name']}" for r in plan["avoid"]))
    print("\n注意：公告/卖出日为按周末跳过的近似；AUM 与权重为假设参数，"
          "结果仅供研究参考。")


def demo(data_root: str):
    """用 2025 年 6 月实际调样名单演示（已知结果，便于核对模型）。"""
    import pandas as pd
    # 构造一个只有成分码列的空面板，仅为复用 load_index_events 的还原逻辑
    cache = Path(data_root) / "data" / "cons_cache"
    codes = set()
    for f in cache.glob("*.csv"):
        codes |= set(pd.read_csv(f, dtype={"代码": str})["代码"].str.zfill(6))
    dummy = pd.DataFrame(index=pd.DatetimeIndex([pd.Timestamp("2025-01-01")]),
                         columns=sorted(codes), dtype=float)
    events = load_index_events(data_root, dummy)
    ev = events.iloc[-1]
    adds, rems = list(ev["adds"]), list(ev["rems"])
    eff = pd.Timestamp(ev["effective"])
    adv_map, asof = load_adv_map(data_root)
    names = load_stock_names(data_root)
    params = FlowParams()
    plan = build_plan(adds, rems, eff, params, adv_map, names,
                      load_csi300_snapshots(data_root), load_csi500_snapshots(data_root))
    print(f"== 示例：{plan['effective']} 调样（ADV 数据截至 {asof}）==")
    print_plan(plan)


def main():
    ap = argparse.ArgumentParser(description="新一轮指数调样预测工具")
    ap.add_argument("--data-root", default=None)
    ap.add_argument("--adds", default="", help="调入名单：代码串或 @文件")
    ap.add_argument("--rems", default="", help="调出名单：代码串或 @文件")
    ap.add_argument("--effective", default=None, help="生效日 YYYY-MM-DD")
    ap.add_argument("--cascade", default="", help="承接说明 code=csi500/csi1000/none")
    ap.add_argument("--assume-csi500", action="store_true",
                    help="未推断出承接的调出股一律假设进入中证500")
    ap.add_argument("--aum300", type=float, default=1.6e12)
    ap.add_argument("--aum500", type=float, default=4.5e11)
    ap.add_argument("--aum1000", type=float, default=2.2e11)
    ap.add_argument("--cascade-mult", type=float, default=2.5)
    ap.add_argument("--satellite-weight", default="equal", choices=["equal", "impact"])
    ap.add_argument("--csv", default=None, help="输出逐股结果 CSV 路径")
    ap.add_argument("--json", default=None, help="输出完整计划 JSON 路径")
    ap.add_argument("--refresh-adv", action="store_true", help="重算 ADV 缓存")
    ap.add_argument("--demo", action="store_true", help="用 2025-06 实际调样演示")
    args = ap.parse_args()
    data_root = args.data_root or str(Path(__file__).resolve().parent.parent / "roe_factor")

    if args.demo:
        demo(data_root)
        return
    if not (args.adds or args.rems):
        ap.error("需要 --adds / --rems，或使用 --demo")

    adds = parse_codes(args.adds)
    rems = parse_codes(args.rems)
    eff = pd.Timestamp(args.effective) if args.effective else pd.Timestamp.today()
    adv_map, asof = load_adv_map(data_root, refresh=args.refresh_adv)
    names = load_stock_names(data_root)
    csi300_snaps = load_csi300_snapshots(data_root)
    csi500_snaps = load_csi500_snapshots(data_root)
    params = FlowParams(aum_csi300=args.aum300, aum_csi500=args.aum500,
                        aum_csi1000=args.aum1000, cascade_weight_mult=args.cascade_mult)
    missing = [c for c in adds + rems if c not in adv_map]
    if missing:
        print(f"警告：以下代码缺少 ADV 数据（{asof} 截止），冲击比按空处理："
              + ",".join(missing))

    plan = build_plan(adds, rems, eff, params, adv_map, names,
                      csi300_snaps, csi500_snaps,
                      cascade_map=parse_cascade(args.cascade),
                      assume_csi500=args.assume_csi500,
                      # 只对未来轮次做成分核对（快照未覆盖生效日时才有意义）
                      csi300_current=(csi300_snaps[-1][1]
                                      if csi300_snaps and eff > csi300_snaps[-1][0] else None),
                      satellite_weight=args.satellite_weight)
    plan["adv_asof"] = asof
    print_plan(plan)

    if args.csv:
        pd.DataFrame(plan["rows"]).to_csv(args.csv, index=False, encoding="utf-8-sig")
        print(f"\n逐股结果已保存：{args.csv}")
    if args.json:
        Path(args.json).write_text(json.dumps(plan, ensure_ascii=False, indent=2),
                                   encoding="utf-8")
        print(f"完整计划已保存：{args.json}")


if __name__ == "__main__":
    main()
