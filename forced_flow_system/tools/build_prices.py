# -*- coding: utf-8 -*-
"""行情面板构建。

价格来源：akshare 后复权日线（复权正确；iFinD HTTP 账号不支持复权，已实测）。
输出：data/prices/{code}.csv，列 日期, 收盘, 成交额, 换手率（与引擎读取格式一致）。

标的范围（默认）：
  1) announced.csv 中所有调样事件的调入股（主策略用）
  2) 旧缓存 cons_cache 还原出的沪深300 事件调入股（补 2020-2025 回测样本）
  3) 三条基准指数

用法：
    python -m forced_flow_system.tools.build_prices                # 全量
    python -m forced_flow_system.tools.build_prices --only-missing  # 断点续跑
"""
from __future__ import annotations

import argparse
import time
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent          # forced_flow_system
from forced_flow_system.app.config import pick_data_root

DATA = Path(pick_data_root())
OUT_PRICES = DATA / "prices"
OLD_ROOT = ROOT.parent / "roe_factor"                  # 旧缓存（只读）

START = "20190101"
END = "20261231"

# 基准指数：中证全收益（H 系列）优先，缺失回退价格指数
BENCHMARKS = {
    "hs300": ("H00300", "000300"),
    "zz500": ("H00905", "000905"),
    "zz1000": ("H00852", "000852"),
}


def _six(c: str) -> str:
    c = str(c).strip()
    return c.zfill(6) if c.isdigit() else c


def collect_event_codes() -> set[str]:
    """所有调样事件文件里的调入股/调出股 ∪ 旧 cons_cache 还原事件的调入股。"""
    codes: set[str] = set()

    # 官网公告 + baostock 还原（两个文件列结构相同）
    for fn in ("announced.csv", "reconstructed_baostock.csv"):
        p = DATA / "rebalance" / fn
        if not p.exists():
            continue
        df = pd.read_csv(p, dtype=str)
        for col in ("adds", "rems"):
            for v in df.get(col, pd.Series(dtype=str)).fillna(""):
                for c in str(v).split(","):
                    if c.strip():
                        codes.add(_six(c))

    # 旧 cons_cache 还原（沪深300）
    cache_dir = OLD_ROOT / "data" / "cons_cache"
    if cache_dir.is_dir():
        snaps = {}
        for p in sorted(cache_dir.glob("*.csv")):
            try:
                snaps[p.stem] = set(pd.read_csv(p, dtype=str)["代码"].map(_six))
            except Exception:
                continue
        keys = sorted(snaps)
        for a, b in zip(keys, keys[1:]):
            added = snaps[b] - snaps[a]
            codes |= added
    return {c for c in codes if len(c) == 6 and c.isdigit()}


def fetch_one_ak(code: str, retries: int = 3) -> pd.DataFrame | None:
    """akshare 后复权日线。返回 日期/收盘/成交额/换手率。"""
    import akshare as ak

    for attempt in range(retries):
        try:
            df = ak.stock_zh_a_hist(symbol=code, period="daily",
                                    start_date=START, end_date=END, adjust="hfq")
            if df is None or df.empty:
                return None
            df = df.rename(columns={"日期": "日期", "收盘": "收盘",
                                    "成交额": "成交额", "换手率": "换手率"})
            keep = [c for c in ["日期", "收盘", "成交额", "换手率"] if c in df.columns]
            out = df[keep].copy()
            out["日期"] = pd.to_datetime(out["日期"])
            for c in out.columns:
                if c != "日期":
                    out[c] = pd.to_numeric(out[c], errors="coerce")
            return out.sort_values("日期")
        except Exception:
            if attempt == retries - 1:
                return None
            time.sleep(1.5 * (attempt + 1))
    return None


def build_prices(only_missing: bool = True, sleep: float = 0.25,
                 limit: int | None = None) -> dict:
    OUT_PRICES.mkdir(parents=True, exist_ok=True)
    codes = sorted(collect_event_codes())
    if limit:
        codes = codes[:limit]
    print(f"待构建股票 {len(codes)} 只；目录 {OUT_PRICES}")

    ok = skip = fail = 0
    failed: list[str] = []
    t0 = time.time()
    for i, code in enumerate(codes, 1):
        p = OUT_PRICES / f"{code}.csv"
        if only_missing and p.exists() and p.stat().st_size > 100:
            skip += 1
            continue
        df = fetch_one_ak(code)
        if df is None or df.empty:
            fail += 1
            failed.append(code)
        else:
            df.to_csv(p, index=False, encoding="utf-8-sig")
            ok += 1
        if i % 50 == 0 or i == len(codes):
            el = time.time() - t0
            print(f"  {i}/{len(codes)}  ok={ok} skip={skip} fail={fail}  {el:.0f}s")
        time.sleep(sleep)

    # 基准
    bench_report = []
    for key, (hf, pf) in BENCHMARKS.items():
        bdf = None
        for sym in (hf, pf):
            try:
                import akshare as ak
                b = ak.stock_zh_index_hist_csindex(symbol=sym, start_date=START,
                                                   end_date=END)
                if b is not None and not b.empty:
                    bdf = b
                    break
            except Exception:
                continue
        if bdf is not None:
            bdir = DATA / "benchmarks"
            bdir.mkdir(parents=True, exist_ok=True)
            cols = {c: c for c in bdf.columns}
            date_col = next((c for c in bdf.columns if "日期" in c), None)
            close_col = next((c for c in bdf.columns if "收盘" in c), None)
            if date_col and close_col:
                o = bdf[[date_col, close_col]].copy()
                o.columns = ["日期", "收盘"]
                o["日期"] = pd.to_datetime(o["日期"])
                o = o.sort_values("日期")
                o.to_csv(bdir / f"benchmark_{key}.csv", index=False, encoding="utf-8-sig")
                bench_report.append((key, len(o)))
    return {"ok": ok, "skip": skip, "fail": fail, "failed": failed,
            "benchmarks": bench_report, "total": len(codes)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only-missing", action="store_true", default=True)
    ap.add_argument("--sleep", type=float, default=0.25)
    ap.add_argument("--limit", type=int, default=None)
    args = ap.parse_args()
    r = build_prices(only_missing=args.only_missing, sleep=args.sleep, limit=args.limit)
    print("\n=== 结果 ===")
    print(f"股票：ok={r['ok']} skip={r['skip']} fail={r['fail']} / 共 {r['total']}")
    if r["failed"]:
        print("失败代码（前 30）：", r["failed"][:30])
    print("基准：", r["benchmarks"])


if __name__ == "__main__":
    main()
