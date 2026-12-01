# -*- coding: utf-8 -*-
"""限售解禁数据构建（akshare 东方财富「解禁详情一览」）。

一次调用即可拉取整段区间全部个股解禁记录，无需按股票循环。

输出 data/lockup/restricted_release.csv
    列：股票代码, 股票简称, 解禁时间, 占解禁前流通市值比例, 限售股类型
        （附加：解禁数量, 实际解禁数量, 实际解禁市值, 解禁前一交易日收盘价,
               解禁前20日涨跌幅, 解禁后20日涨跌幅）
"""
from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
from forced_flow_system.app.config import pick_data_root

OUT_DIR = Path(pick_data_root()) / "lockup"

KEEP = ["股票代码", "股票简称", "解禁时间", "占解禁前流通市值比例", "限售股类型"]
EXTRA = ["解禁数量", "实际解禁数量", "实际解禁市值",
         "解禁前一交易日收盘价", "解禁前20日涨跌幅", "解禁后20日涨跌幅"]


def build(start: str = "20200101", end: str = "20271231") -> pd.DataFrame:
    import akshare as ak

    df = ak.stock_restricted_release_detail_em(start_date=start, end_date=end)
    df = df.copy()
    df["股票代码"] = df["股票代码"].astype(str).str.zfill(6)
    df["解禁时间"] = pd.to_datetime(df["解禁时间"], errors="coerce")
    df = df[df["解禁时间"].notna()]
    df["占解禁前流通市值比例"] = pd.to_numeric(df["占解禁前流通市值比例"], errors="coerce")
    cols = [c for c in KEEP + EXTRA if c in df.columns]
    out = df[cols].sort_values(["解禁时间", "股票代码"]).reset_index(drop=True)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="20200101")
    ap.add_argument("--end", default="20271231")
    args = ap.parse_args()

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    df = build(args.start, args.end)
    p = OUT_DIR / "restricted_release.csv"
    df.to_csv(p, index=False, encoding="utf-8-sig")

    print(f"解禁记录 {len(df)} 条，股票 {df['股票代码'].nunique()} 只")
    print(f"时间范围 {df['解禁时间'].min().date()} ~ {df['解禁时间'].max().date()}")
    print(f"已写入 {p}")
    fut = df[df["解禁时间"] > pd.Timestamp("2026-11-27")]
    print(f"未来（2026-11-27 之后）解禁 {len(fut)} 条，涉及 {fut['股票代码'].nunique()} 只")
    print("\n解禁比例最高 5 只（未来 90 天内）：")
    z = fut[fut["解禁时间"] <= pd.Timestamp("2027-02-28")].nlargest(5, "占解禁前流通市值比例")
    if len(z):
        print(z[["股票代码", "股票简称", "解禁时间", "占解禁前流通市值比例", "限售股类型"]]
              .to_string(index=False))


if __name__ == "__main__":
    main()
