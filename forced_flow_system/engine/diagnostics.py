# -*- coding: utf-8 -*-
"""事件研究诊断：验证过滤规则背后的收益差异是否还在。

输出两张表：
1. 限售解禁：按压力分数/解禁比例分组，解禁前 20 日与后 20 日的超额收益 + 聚类 t；
2. 指数调样：调入/调出在公告前、生效日、生效后 20 日的超额收益。
"""
import numpy as np
import pandas as pd

from .metrics import cluster_t, summarize_by_group
from .config import StrategyConfig


def equal_weight_nav(panel, membership: pd.DataFrame) -> pd.Series:
    """时点股票池等权净值，作为事件研究的基准。"""
    r = panel.close.pct_change(fill_method=None)
    ew = r.where(membership.reindex_like(panel.close)).mean(axis=1)
    return (1 + ew.fillna(0)).cumprod()


def _seg_ret(series: pd.Series, a: int, b: int) -> float:
    if a < 0 or b >= len(series) or a >= b:
        return np.nan
    va, vb = series.iloc[a], series.iloc[b]
    if pd.isna(va) or pd.isna(vb) or va <= 0:
        return np.nan
    return float(vb / va - 1)


def lockup_event_study(panel, membership: pd.DataFrame, events: pd.DataFrame,
                       cfg: StrategyConfig) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """逐条计算解禁前/后超额，并按比例、压力、类型分组。"""
    close = panel.close
    dates = panel.dates
    n = len(dates)
    ew = equal_weight_nav(panel, membership)

    rows = []
    for ev in events.itertuples(index=False):
        t = int(dates.searchsorted(np.datetime64(ev.date)))
        if t < cfg.lock_pre_days or t >= n:
            continue
        if ev.code not in close.columns:
            continue
        # 只研究回测区间内、且解禁日仍在股票池中的事件
        if dates[t] < pd.Timestamp(cfg.start) or dates[t] > pd.Timestamp(cfg.end):
            continue
        if not bool(membership.iloc[t].get(ev.code, False)):
            continue

        s = close[ev.code]
        a0, a1 = t - cfg.lock_pre_days, t - 1
        b0, b1 = t + 1, min(n - 1, t + 20)
        stock_pre = _seg_ret(s, a0, a1)
        stock_post = _seg_ret(s, b0, b1)
        bench_pre = _seg_ret(ew, a0, a1)
        bench_post = _seg_ret(ew, b0, b1)
        rows.append({
            "date": dates[t], "code": ev.code, "name": ev.name,
            "ratio": ev.ratio, "pressure": ev.pressure, "type": ev.type,
            "ex_pre20": stock_pre - bench_pre if pd.notna(stock_pre) and pd.notna(bench_pre) else np.nan,
            "ex_post20": stock_post - bench_post if pd.notna(stock_post) and pd.notna(bench_post) else np.nan,
        })
    raw = pd.DataFrame(rows)
    if raw.empty:
        return raw, pd.DataFrame(), pd.DataFrame(), pd.DataFrame()

    raw["ratio_group"] = pd.qcut(raw["ratio"], 5, labels=["Q1 最低", "Q2", "Q3", "Q4", "Q5 最高"],
                                 duplicates="drop")
    nz = raw[raw["pressure"] > 0].copy()
    raw["pressure_group"] = pd.Series(index=raw.index, dtype=object)
    if len(nz):
        raw.loc[nz.index, "pressure_group"] = pd.qcut(
            nz["pressure"], 5, labels=["P1 最低", "P2", "P3", "P4", "P5 最高"],
            duplicates="drop").astype(str)
    raw["pressure_group"] = raw["pressure_group"].fillna("P0 无压力")

    by_ratio = summarize_by_group(raw, "ratio_group", ["ex_pre20", "ex_post20"], "date")
    by_pressure = summarize_by_group(raw, "pressure_group", ["ex_pre20", "ex_post20"], "date")

    # 类型分组（样本 >= 100）
    type_rows = []
    for key, g in raw.groupby("type"):
        if len(g) < 100:
            continue
        m1, t1, d1 = cluster_t(g["ex_pre20"], g["date"])
        m2, t2, d2 = cluster_t(g["ex_post20"], g["date"])
        type_rows.append({"type": key, "n": len(g), "ex_pre20_mean": m1, "ex_pre20_t": t1,
                          "ex_post20_mean": m2, "ex_post20_t": t2, "days": d1})
    by_type = pd.DataFrame(type_rows).sort_values("ex_pre20_mean")
    return raw, by_ratio, by_pressure, by_type


def index_event_study(panel, index_events: pd.DataFrame,
                      cfg: StrategyConfig) -> tuple[pd.DataFrame, pd.DataFrame]:
    """指数调样事件收益：调入/调出 × 四个窗口，基准为等权股票池。"""
    close = panel.close
    dates = panel.dates
    n = len(dates)
    ew = equal_weight_nav(panel, all_membership_like(panel))
    # 事件研究不要求当时在池内（调入股本来就不在旧池），用全价格池等权
    windows = {
        "pre20_10": (-20, -10),
        "pre10_1": (-10, -1),
        "day": (-1, 0),
        "post1_20": (1, 20),
    }
    rows = []
    for ev in index_events.itertuples(index=False):
        t = int(dates.searchsorted(np.datetime64(ev.effective)))
        if t < 20 or t + 20 >= n:
            continue
        for grp, codes in [("调入", list(ev.adds)), ("调出", list(ev.rems))]:
            vals = {k: [] for k in windows}
            for code in codes:
                if code not in close.columns:
                    continue
                s = close[code]
                for k, (a, b) in windows.items():
                    stock = _seg_ret(s, t + a, t + b)
                    bench = _seg_ret(ew, t + a, t + b)
                    if pd.notna(stock) and pd.notna(bench):
                        vals[k].append(stock - bench)
            row = {"effective": dates[t], "type": grp, "n": len(codes)}
            for k in windows:
                row[k] = float(np.mean(vals[k])) if vals[k] else np.nan
            rows.append(row)
    raw = pd.DataFrame(rows)
    if raw.empty:
        return raw, pd.DataFrame()
    summary = raw.groupby("type")[list(windows)].agg(["mean", "std", "count"])
    return raw, summary


def all_membership_like(panel) -> pd.DataFrame:
    """全价格池的等权基准（用于指数调样事件，调入股不在旧池）。"""
    return pd.DataFrame(True, index=panel.close.index, columns=panel.close.columns)
