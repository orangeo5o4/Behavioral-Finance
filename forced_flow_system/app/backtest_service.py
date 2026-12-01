# -*- coding: utf-8 -*-
"""回测编排：公告驱动的指数调入事件多头（主策略）+ 可选基准对比。"""
from __future__ import annotations
import math
from pathlib import Path

import numpy as np
import pandas as pd

from .config import ServiceConfig, resolve_index, DATA_DIR, FALLBACK_DATA_ROOT
from .datastore import DataStore
from .schemas import (BacktestRequest, BacktestResponse, NavPoint, YearlyReturn,
                      EventRow, FailureMode)
from .failure_modes import BACKTEST_FAILURE_MODES
from ..engine.config import StrategyConfig
from ..engine.satellite import run_index_addition_satellite
from ..engine.metrics import performance, yearly_returns


def _clean(v):
    """把 NaN/inf 转成 None，便于 JSON 序列化。"""
    if isinstance(v, dict):
        return {k: _clean(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_clean(x) for x in v]
    if isinstance(v, float):
        if math.isnan(v) or math.isinf(v):
            return None
        return v
    if isinstance(v, (np.floating,)):
        f = float(v)
        return None if (math.isnan(f) or math.isinf(f)) else f
    if isinstance(v, (np.integer,)):
        return int(v)
    if v is pd.NA:
        return None
    return v


def _fmt(nav: pd.Series) -> list[dict]:
    nav = nav.dropna()
    return [{"date": d.strftime("%Y-%m-%d"), "value": float(v)} for d, v in nav.items()]


def run_backtest(req: BacktestRequest, scfg: ServiceConfig) -> BacktestResponse:
    info = resolve_index(req.index)
    key, label, universe, bm_key = info["key"], info["label"], info["universe"], info["benchmark"]
    ds = DataStore(scfg.data_root)

    end = ds.nearest_trading_date(req.date)
    start = pd.Timestamp(req.start) if req.start else pd.Timestamp(scfg.default_start)
    start = max(start, ds.trading_dates[0])
    if start > end:
        raise ValueError(f"起始日 {start.date()} 晚于截止日 {end.date()}")

    cfg = StrategyConfig(
        data_root=scfg.data_root,
        start=start.strftime("%Y-%m-%d"),
        end=end.strftime("%Y-%m-%d"),
        universe=universe,
        satellite_mode=scfg.satellite_mode,
        satellite_weight=scfg.satellite_weight,
        cost_oneway=req.cost_oneway if req.cost_oneway is not None else scfg.cost_oneway,
        index_pre_days=scfg.index_pre_days,
    )
    ignore = req.ignore_limit_up if req.ignore_limit_up is not None else scfg.ignore_limit_up

    events = ds.get_events(key)
    if len(events) == 0:
        raise ValueError(f"{label} 在当前数据中没有调样事件（announced.csv 与成分快照均缺失）。"
                         "请先构建 iFinD 数据，或换用沪深300（旧缓存已覆盖其历史调样）。")

    res = run_index_addition_satellite(ds.panel, events, cfg,
                                       flow_rows=None, ignore_limit_up=ignore)

    # 指标
    bench = ds.get_benchmark(bm_key) if req.show_comparison else None
    bench_nav = bench.reindex(res.nav.index).ffill() if bench is not None else None
    metrics = performance(res.nav, benchmark=bench_nav, turnover=res.turnover)

    bench_metrics = None
    if bench_nav is not None and len(bench_nav.dropna()) > 2:
        bench_metrics = performance(bench_nav)

    # 年度收益
    yr = yearly_returns(res.nav)
    yearly = [{"year": int(ts.year), "return_": float(v)} for ts, v in yr.items()]

    # 每事件日志 + 合并 source
    src_map = dict(zip(events["effective"], events.get("source", ["verified"] * len(events))))
    # 事件 → 调入代码列表；再查代码对应的股票名称
    adds_map = {pd.Timestamp(eff): [str(c) for c in codes]
                for eff, codes in zip(pd.to_datetime(events["effective"]), events["adds"])}
    _all_codes = [c for lst in adds_map.values() for c in lst]
    _nm = ds.names(_all_codes) if _all_codes else pd.Series(dtype=str)
    name_map = {str(k): str(v) for k, v in _nm.to_dict().items()
                if v is not None and not pd.isna(v)}
    ev_rows = []
    for _, r in res.event_log.iterrows():
        ann = r.get("announcement")
        approx = bool(r.get("announcement_approx", True))
        entry_ts = pd.Timestamp(r["entry_date"])
        eff_ts = pd.Timestamp(r["effective"])
        # 重建事件没有真实公告日，入场日即「近似公告日」，避免显示为空
        if pd.isna(ann):
            ann = entry_ts
        adds_names = [f"{c} {name_map[c]}" if c in name_map else c
                      for c in adds_map.get(eff_ts, [])]
        ev_rows.append(EventRow(
            effective=eff_ts.strftime("%Y-%m-%d"),
            entry_date=entry_ts.strftime("%Y-%m-%d"),
            exit_date=pd.Timestamp(r["exit_date"]).strftime("%Y-%m-%d") if pd.notna(r["exit_date"]) else None,
            announcement=pd.Timestamp(ann).strftime("%Y-%m-%d"),
            announcement_approx=approx,
            source=src_map.get(eff_ts, "verified"),
            n_adds=int(r.get("n_adds", 0)),
            n_tradable=int(r.get("n_tradable", 0)),
            event_return=float(r["event_return"]) if pd.notna(r["event_return"]) else None,
            adds=adds_names,
        ))

    assumptions = (
        "主策略：公告日收盘等权买入本次调入股，生效日前一交易日收盘卖出；"
        f"单边成本 {cfg.cost_oneway * 100:.3f}%；"
        + ("已忽略涨跌停/流动性过滤（按收盘价可成交，理论上限口径）。" if ignore
           else "已启用涨停/无成交过滤（保守口径）。")
    )
    using_fallback = Path(scfg.data_root).resolve() == FALLBACK_DATA_ROOT.resolve()

    return BacktestResponse(
        index_key=key,
        index_label=label,
        start=start.strftime("%Y-%m-%d"),
        end=end.strftime("%Y-%m-%d"),
        data_root=scfg.data_root,
        using_fallback=using_fallback,
        assumptions=assumptions,
        metrics=_clean(metrics),
        benchmark_metrics=_clean(bench_metrics),
        nav=[NavPoint(**p) for p in _fmt(res.nav)],
        benchmark_nav=[NavPoint(**p) for p in _fmt(bench_nav)] if bench_nav is not None else None,
        yearly=yearly,
        events=ev_rows,
        failure_modes=BACKTEST_FAILURE_MODES,
    )
