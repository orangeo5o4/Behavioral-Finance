# -*- coding: utf-8 -*-
"""指数调入事件卫星策略。

逻辑：
- 指数公司通常提前约 2 周公告调样名单；公告日 ≈ 生效日前 10 个交易日。
- 公告日收盘买入"调入"股票，生效日前一交易日收盘卖出。
- 只做多，不碰调出（调出用于核心组合的规避过滤）。
- 入场剔除当日涨停/无成交的股票，避免"买不进"的虚假收益。

这是对交接文档里"A 方向多头侧不可执行"的再检验：
用 T-10 入场 + 涨停过滤后，调入股票在公告后到生效前仍有正超额。
"""
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .config import StrategyConfig


@dataclass
class SatelliteResult:
    nav: pd.Series
    active: pd.Series
    turnover: pd.Series
    event_log: pd.DataFrame
    holdings: pd.DataFrame
    config: dict = field(default_factory=dict)


def _limit_up_rate(code: str) -> float:
    return 0.195 if code.startswith(("300", "301", "688")) else 0.095


def run_index_addition_satellite(panel, index_events: pd.DataFrame,
                                 cfg: StrategyConfig,
                                 flow_rows: pd.DataFrame | None = None,
                                 ignore_limit_up: bool = True) -> SatelliteResult:
    all_dates = panel.dates
    dates = all_dates[(all_dates >= pd.Timestamp(cfg.start)) & (all_dates <= pd.Timestamp(cfg.end))]
    if len(dates) < 2:
        raise ValueError("卫星策略区间内交易日不足")
    close = panel.close.loc[dates]
    amount = panel.amount.loc[dates]
    close_ff = close.ffill()
    cols = close.columns
    n = len(dates)

    # 级联过滤：只买"净流入"的调入股票（fresh / impact 模式）
    flow_map: dict[tuple, dict] = {}
    if flow_rows is not None and len(flow_rows):
        for r in flow_rows.itertuples(index=False):
            flow_map[(pd.Timestamp(r.effective), r.code)] = {
                "cascade": r.cascade, "bucket": r.bucket, "ratio": r.ratio}

    def add_passes(effective, code):
        if cfg.satellite_mode == "all" or flow_rows is None:
            return True
        info = flow_map.get((pd.Timestamp(effective), code))
        if info is None:
            return False
        if cfg.satellite_mode == "fresh":
            return info["cascade"] == "from_outside"
        if cfg.satellite_mode == "impact":
            return info["bucket"] in ("strong_in", "inflow")
        return True

    # 事件 → 入场/出场交易日
    # 优先用真实公告日 announcement 入场；缺失时回退 生效日 - index_pre_days（近似，会标注）
    events = []
    for e in index_events.itertuples(index=False):
        t = int(dates.searchsorted(np.datetime64(e.effective)))
        # t >= n 表示生效日在区间之外（尚未生效的事件不参与回测，避免把半截行情算成收益）
        if t >= n or t <= 0:
            continue
        approx = True
        ann = getattr(e, "announcement", None)
        if ann is not None and pd.notna(ann):
            entry = int(dates.searchsorted(np.datetime64(ann)))
            entry = max(0, min(entry, t - 1))
            approx = False
        else:
            entry = t - cfg.index_pre_days
        exit_ = t - 1
        if entry < 0 or entry >= exit_:
            continue
        adds = [c for c in e.adds if c in close.columns and add_passes(e.effective, c)]
        if not adds and cfg.satellite_mode != "all":
            continue  # 全被过滤则该期空仓（保留日志便于对比）
        events.append({"effective": e.effective, "entry_i": entry, "exit_i": exit_,
                       "announcement": ann if (ann is not None and pd.notna(ann)) else pd.NaT,
                       "announcement_approx": approx,
                       "adds": [c for c in e.adds if c in close.columns],
                       "tradable_list": adds})
    entry_map = {ev["entry_i"]: ev for ev in events}
    exit_set = {ev["exit_i"] for ev in events}
    # 公告的原始调入只数（不做行情可用性过滤），用于暴露「缺价」而不是静默缩水
    e_adds_map = {e.effective: list(e.adds) for e in index_events.itertuples(index=False)}

    w = pd.Series(0.0, index=cols)
    cash = 1.0
    nav = np.ones(n)
    active = np.zeros(n, dtype=np.int8)
    turnover = np.zeros(n)
    event_rows = []
    holding_rows = []
    current = None

    for t in range(n):
        d = dates[t]
        # 入场日收盘才建仓，因此入场日不计入 active；次日起到出场日计为持有
        if current is not None:
            active[t] = 1
        # 1) 持仓收益
        if t > 0:
            r = close_ff.iloc[t] / close_ff.iloc[t - 1] - 1
            r = r.replace([np.inf, -np.inf], np.nan).fillna(0.0)
            pr = float((w * r).sum())
            nav[t] = nav[t - 1] * (1 + pr)
            denom = 1 + pr
            w = w * (1 + r) / denom
            cash = cash / denom

        # 2) 出场：生效日前一交易日收盘卖出
        if t in exit_set and current is not None:
            if w.sum() > 1e-12:
                sold = float(w.sum())
                cost = sold * cfg.cost_oneway
                nav[t] *= (1 - cost)
                turnover[t] = sold
                for code in w.index[w > 1e-12]:
                    holding_rows.append({"event": current["effective"],
                                         "code": code, "entry": "", "exit": d,
                                         "weight": float(w[code])})
                event_rows.append({**current, "exit_date": d,
                                   "event_return": nav[t] / current["nav_at_entry"] - 1,
                                   "exit_cost": cost})
            else:
                event_rows.append({**current, "exit_date": d,
                                   "event_return": 0.0, "exit_cost": 0.0})
            w = pd.Series(0.0, index=cols)
            cash = 1.0
            current = None

        # 3) 入场：公告日收盘买入（按模式过滤后的调入名单）
        if t in entry_map:
            ev = entry_map[t]
            codes, limit_up = [], 0
            for code in ev["tradable_list"]:
                px = close.iloc[t].get(code, np.nan)
                if pd.isna(px):
                    continue  # 无行情数据，无法成交
                amt = amount.iloc[t].get(code, np.nan)
                r_entry = np.nan
                if t > 0:
                    prev = close.iloc[t - 1].get(code, np.nan)
                    if pd.notna(prev) and prev > 0:
                        r_entry = px / prev - 1
                if pd.notna(r_entry) and r_entry >= _limit_up_rate(code):
                    limit_up += 1
                    if not ignore_limit_up:
                        continue
                if not ignore_limit_up and (pd.isna(amt) or amt <= 0):
                    continue  # 无成交，真实场景买不进
                codes.append(code)
            # 权重：等权或按冲击比加权（上限 3 倍均值）
            w_target = pd.Series(0.0, index=cols)
            if codes:
                if cfg.satellite_weight == "impact" and flow_rows is not None:
                    ratios = []
                    for code in codes:
                        info = flow_map.get((pd.Timestamp(ev["effective"]), code))
                        ratios.append(max(float(info["ratio"]) if info and pd.notna(info["ratio"]) else 0.0, 0.01))
                    ratios = np.asarray(ratios, dtype=float)
                    cap = 3.0 * ratios.mean()
                    ratios = np.minimum(ratios, cap)
                    wvals = ratios / ratios.sum()
                else:
                    wvals = np.full(len(codes), 1.0 / len(codes))
                for code, wv in zip(codes, wvals):
                    w_target[code] = float(wv)
            cash_target = 1.0 - w_target.sum()
            trade = float((w_target - w).abs().sum() + abs(cash_target - cash))
            cost = trade * cfg.cost_oneway
            nav[t] *= (1 - cost)
            turnover[t] = trade
            w, cash = w_target, cash_target
            if codes:
                current = {"effective": ev["effective"], "entry_date": d,
                           "announcement": ev["announcement"],
                           "announcement_approx": ev["announcement_approx"],
                           "n_adds": len(e_adds_map.get(ev["effective"], [])),
                           "n_tradable": len(codes),
                           "n_limit_up": limit_up, "entry_cost": cost,
                           "nav_at_entry": nav[t]}
                for code in codes:
                    holding_rows.append({"event": ev["effective"], "code": code,
                                         "entry": d, "exit": "",
                                         "weight": float(w_target[code])})
            else:
                current = None
                event_rows.append({"effective": ev["effective"], "entry_date": d,
                                   "announcement": ev["announcement"],
                                   "announcement_approx": ev["announcement_approx"],
                                   "n_adds": len(e_adds_map.get(ev["effective"], [])),
                                   "n_tradable": 0,
                                   "n_limit_up": limit_up, "entry_cost": cost,
                                   "nav_at_entry": nav[t], "exit_date": "",
                                   "event_return": 0.0, "exit_cost": 0.0})

    nav_s = pd.Series(nav, index=dates, name="satellite")
    return SatelliteResult(
        nav=nav_s,
        active=pd.Series(active, index=dates, name="active"),
        turnover=pd.Series(turnover, index=dates, name="turnover"),
        event_log=pd.DataFrame(event_rows),
        holdings=pd.DataFrame(holding_rows),
        config=cfg.to_dict(),
    )


def combine_nav(core_nav: pd.Series, sat_nav: pd.Series, allocation: float) -> pd.Series:
    """固定权重组合：allocation 配给卫星，其余给核心；买入后不再平衡。"""
    sat = sat_nav.reindex(core_nav.index).ffill().fillna(1.0)
    return (1 - allocation) * core_nav + allocation * sat


def combine_nav_overlay(core_nav: pd.Series, sat_res: SatelliteResult,
                        allocation: float, switch_cost: float = 0.00075) -> pd.Series:
    """事件卫星叠加：无事件时 100% 核心；事件期间把 allocation 比例切到卫星。

    这样卫星资金平时不闲置，组合不会因为 20% 长期空仓而被拖累。
    """
    if allocation <= 0:
        return core_nav.copy()
    idx = core_nav.index
    core_ret = core_nav.pct_change().fillna(0.0)
    sat_ret = sat_res.nav.reindex(idx).ffill().pct_change().fillna(0.0)
    active = sat_res.active.reindex(idx).fillna(0).astype(float)
    # 入场日 active=0，但需要付一次切换成本；出场日 active=1，再付一次
    up = (active.diff() > 0).astype(float).fillna(0.0)
    down = (active.diff() < 0).astype(float).fillna(0.0)
    ret = core_ret + allocation * active * (sat_ret - core_ret)
    # 入场：卖核心 + 买卫星 = 2 次单边；出场：卫星成本已含在 sat_ret 中，只需买回核心
    ret = ret - allocation * (2 * up + down) * switch_cost
    return (1 + ret).cumprod()
