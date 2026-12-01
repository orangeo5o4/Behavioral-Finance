# -*- coding: utf-8 -*-
r"""指数历史指标：输入指数代码，输出近 N 年的收益、波动、回撤、成交额。

数据来自 iFinD HTTP API，自动按时间分段请求（单次区间受限），不需要终端。

用法：
    python -m forced_flow_system.engine.index_metrics --index 000905.SH --years 5
    python -m forced_flow_system.engine.index_metrics --index 000300.SH --years 5 --out d:\tmp\hs300.csv
"""
from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from .data_sources.ifind_http import IFindHTTP


def _to_datetime(df: pd.DataFrame) -> pd.DataFrame:
    col = None
    for c in ("time", "date", "reportDate"):
        if c in df.columns:
            col = c
            break
    if col is None:
        return df
    out = df.copy()
    out[col] = pd.to_datetime(out[col], errors="coerce")
    out = out.dropna(subset=[col]).sort_values(col).drop_duplicates(col, keep="last")
    return out.rename(columns={col: "date"}).reset_index(drop=True)


def fetch_history(client: IFindHTTP, code: str, start: str, end: str,
                  indicators: str = "close,amount", chunk_days: int = 700) -> pd.DataFrame:
    """按不超过约 2 年的区间分段取数，避免单次区间超限。"""
    s, e = pd.Timestamp(start), pd.Timestamp(end)
    frames = []
    while s <= e:
        ce = min(e, s + pd.Timedelta(days=chunk_days - 1))
        df = client.history_quotes(code, indicators,
                                   s.strftime("%Y-%m-%d"), ce.strftime("%Y-%m-%d"))
        if not df.empty:
            frames.append(df)
        s = ce + pd.Timedelta(days=1)
    if not frames:
        return pd.DataFrame()
    return _to_datetime(pd.concat(frames, ignore_index=True))


def compute_metrics(df: pd.DataFrame) -> dict:
    if df.empty or "close" not in df.columns:
        raise ValueError("没有可用行情")
    d = df.dropna(subset=["close"]).copy()
    d["close"] = pd.to_numeric(d["close"], errors="coerce")
    d = d.dropna(subset=["close"])
    px = d.set_index("date")["close"]
    ret = px.pct_change().dropna()
    years = max((px.index[-1] - px.index[0]).days / 365.25, 1e-9)
    total = px.iloc[-1] / px.iloc[0] - 1
    cagr = (1 + total) ** (1 / years) - 1
    vol = float(ret.std() * np.sqrt(252))
    dd = px / px.cummax() - 1
    amt = pd.to_numeric(d.get("amount", pd.Series(dtype=float)), errors="coerce").dropna()
    return {
        "start": px.index[0].date().isoformat(),
        "end": px.index[-1].date().isoformat(),
        "days": int(len(px)),
        "latest_close": float(px.iloc[-1]),
        "total_return": float(total),
        "cagr": float(cagr),
        "ann_vol": vol,
        "max_drawdown": float(dd.min()),
        "current_drawdown": float(dd.iloc[-1]),
        "avg_amount_yi": float(amt.mean() / 1e8) if len(amt) else float("nan"),
        "sharpe": float(cagr / vol) if vol > 0 else float("nan"),
    }


def yearly_returns(df: pd.DataFrame) -> pd.Series:
    d = df.dropna(subset=["close"]).copy()
    d["close"] = pd.to_numeric(d["close"], errors="coerce")
    d = d.dropna(subset=["close"]).set_index("date")["close"]
    if d.empty:
        return pd.Series(dtype=float)
    g = d.groupby(d.index.year)
    return (g.last() / g.first() - 1).rename("year_return")


def print_report(code: str, m: dict, yr: pd.Series):
    print(f"\n=== {code} 历史指标 ===")
    print(f"区间：{m['start']} ~ {m['end']}（{m['days']} 个交易日）")
    print(f"最新收盘：{m['latest_close']:.2f}")
    print(f"累计收益：{m['total_return']:.2%}")
    print(f"年化收益：{m['cagr']:.2%}")
    print(f"年化波动：{m['ann_vol']:.2%}")
    print(f"最大回撤：{m['max_drawdown']:.2%}")
    print(f"当前回撤：{m['current_drawdown']:.2%}")
    print(f"年化 Sharpe（rf=0）：{m['sharpe']:.2f}")
    print(f"日均成交额：{m['avg_amount_yi']:.0f} 亿元")
    if len(yr):
        print("\n分年度收益：")
        for y, r in yr.items():
            print(f"  {y}: {r:+.2%}")


def run(index: str, years: int, out: str | None = None) -> dict:
    end = pd.Timestamp.today().normalize()
    start = end - pd.DateOffset(years=years)
    client = IFindHTTP()
    df = fetch_history(client, index, start.strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d"))
    m = compute_metrics(df)
    yr = yearly_returns(df)
    print_report(index, m, yr)
    if out:
        p = Path(out)
        p.parent.mkdir(parents=True, exist_ok=True)
        df.to_csv(p, index=False, encoding="utf-8-sig")
        print(f"\n已保存逐日数据：{p}")
    return m


def main():
    ap = argparse.ArgumentParser(description="指数历史指标")
    ap.add_argument("--index", required=True, help="如 000300.SH / 000905.SH / 000852.SH")
    ap.add_argument("--years", type=int, default=5)
    ap.add_argument("--out", default=None, help="可选：逐日数据 CSV 路径")
    args = ap.parse_args()
    run(args.index, args.years, args.out)


if __name__ == "__main__":
    main()
