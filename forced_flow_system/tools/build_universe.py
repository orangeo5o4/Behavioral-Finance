# -*- coding: utf-8 -*-
"""指数成分股与名称快照构建（iFinD 智能选股）。

说明：iFinD HTTP 账号未开通「数据池」，无法直接取历史时点成分；
但「智能选股」可取当期成分，故按期快照、逐期累积即可形成时点序列。
主策略为事件驱动（只用公告名单），成分股主要用于解禁过滤与展示。

输出 data/constituents/pit_{hs300,zz500,zz1000}.csv
    列：代码, 名称, 调仓日
"""
from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT.parent))

from forced_flow_system.app.config import pick_data_root

OUT_DIR = Path(pick_data_root()) / "constituents"
URL_SMART = "https://quantapi.51ifind.com/api/v1/smart_stock_picking"

TARGETS = [
    ("hs300", "沪深300"),
    ("zz500", "中证500"),
    ("zz1000", "中证1000"),
]


def _client():
    from structural_strategy.data_sources.ifind_http import IFindHTTP
    return IFindHTTP()


def fetch_constituents(client, name: str) -> pd.DataFrame:
    r = client.post(URL_SMART, {"searchstring": name,
                                "outputpara": "thscode:Y,security_name:Y"})
    if str(r.get("errorcode")) != "0":
        raise RuntimeError(f"智能选股失败：{r.get('errorcode')} {r.get('errmsg')}")
    tb = r.get("tables") or []
    tab = (tb[0].get("table") if tb else {}) or {}
    codes = tab.get("股票代码") or tab.get("thscode") or []
    names = tab.get("股票简称") or tab.get("security_name") or []
    df = pd.DataFrame({"代码": codes, "名称": names})
    df["代码"] = df["代码"].astype(str).str[:6]
    return df


def run(snapshot_date: str | None = None) -> None:
    """in-process 入口（桌面 GUI）：取三指数当期成分快照。"""
    snapshot_date = snapshot_date or date.today().isoformat()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    c = _client()
    report = []
    for key, name in TARGETS:
        df = fetch_constituents(c, name)
        df["调仓日"] = snapshot_date
        p = OUT_DIR / f"pit_{key}.csv"
        df.to_csv(p, index=False, encoding="utf-8-sig")
        report.append((key, name, len(df), str(p)))
    print("=== 成分快照 ===")
    for key, name, n, p in report:
        print(f"  {name:<8} {n:>4} 只  -> {p}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default=date.today().isoformat(),
                    help="快照日期（写入调仓日）")
    args = ap.parse_args()

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    c = _client()
    report = []
    for key, name in TARGETS:
        df = fetch_constituents(c, name)
        df["调仓日"] = args.date
        p = OUT_DIR / f"pit_{key}.csv"
        df.to_csv(p, index=False, encoding="utf-8-sig")
        report.append((key, name, len(df), str(p)))

    print("=== 成分快照 ===")
    for key, name, n, p in report:
        print(f"  {name:<8} {n:>4} 只  -> {p}")


if __name__ == "__main__":
    main()
