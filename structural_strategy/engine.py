# -*- coding: utf-8 -*-
"""组合引擎：等权多头 + 结构性事件黑名单 + 逐日事件退出。

策略形态（A 股不能方便做空，所以只做"规避"）：
1. 基础组合：时点沪深300+中证500 成分股等权，月末/季末调仓；
2. 限售解禁过滤：调仓时剔除未来 20 个交易日内有高压力解禁的股票；
   持仓期间若某只股票进入解禁前 20 日窗口，则在窗口开始前一日收盘卖出；
3. 指数调样过滤：调仓时剔除公告日到生效后 20 日内将被调出/调入的股票；
   持仓期间进入该窗口同样退出；
4. 卖出后持有现金，直到下一次调仓再配置，避免高频重新买入。
"""
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .config import StrategyConfig


@dataclass
class BacktestResult:
    label: str
    nav: pd.Series
    daily: pd.DataFrame
    rebalance_log: pd.DataFrame
    exit_log: pd.DataFrame
    config: dict = field(default_factory=dict)


def _stale_age(close: pd.DataFrame) -> pd.DataFrame:
    """每只股票连续缺失行情的天数（用于停牌/退市处理）。"""
    valid = close.notna().values
    n = len(valid)
    age = np.zeros_like(valid, dtype=np.int16)
    for i in range(1, n):
        age[i] = np.where(valid[i], 0, age[i - 1] + 1)
    return pd.DataFrame(age, index=close.index, columns=close.columns)


def rebalance_dates(index: pd.DatetimeIndex, freq: str = "M") -> pd.DatetimeIndex:
    """月末或季末的最后一个交易日；若起点不在月末，则把起点也作为首次建仓日。"""
    if len(index) == 0:
        return index
    if freq.upper() == "Q":
        mask = index.month.isin([3, 6, 9, 12])
        sub = index[mask]
    else:
        sub = index
    if len(sub) == 0:
        return pd.DatetimeIndex([index[0]])
    g = sub.to_series().groupby([sub.year, sub.month]).max()
    out = pd.DatetimeIndex(g.values)
    if out[0] != index[0]:
        out = pd.DatetimeIndex([index[0]]).append(out)
    return out


def _eligible_mask(t: int, close: pd.DataFrame, amount: pd.DataFrame,
                   membership: pd.DataFrame, hist: pd.DataFrame,
                   lock_risk: pd.DataFrame, index_risk: pd.DataFrame,
                   cfg: StrategyConfig) -> tuple[pd.Series, pd.Series, pd.Series]:
    """调仓日的可买池，以及两个事件过滤标记。"""
    base = (membership.iloc[t]
            & close.iloc[t].notna()
            & (amount.iloc[t].fillna(0) > 0)
            & (hist.iloc[t] >= cfg.min_history))
    if cfg.min_adv and cfg.min_adv > 0:
        adv = amount.iloc[max(0, t - 20):t + 1].mean()
        base &= adv >= cfg.min_adv

    n = len(close)
    end = min(n, t + int(cfg.lookahead_days) + 1)
    lock_bad = pd.Series(False, index=close.columns)
    index_bad = pd.Series(False, index=close.columns)
    if cfg.lock_enabled:
        lock_bad = lock_risk.iloc[t:end].max() >= cfg.lock_threshold
    if cfg.index_enabled:
        index_bad = index_risk.iloc[t:end].max() > 0
    elig = base & ~lock_bad & ~index_bad
    return elig, lock_bad, index_bad


def run_backtest(panel, membership: pd.DataFrame,
                 lock_risk: pd.DataFrame, index_risk: pd.DataFrame,
                 cfg: StrategyConfig, label: str = "strategy") -> BacktestResult:
    all_dates = panel.dates
    dates = all_dates[(all_dates >= pd.Timestamp(cfg.start)) & (all_dates <= pd.Timestamp(cfg.end))]
    if len(dates) < 2:
        raise ValueError("回测区间内交易日不足")

    close = panel.close.loc[dates]
    amount = panel.amount.loc[dates]
    memb = membership.loc[dates]
    lock = lock_risk.loc[dates]
    idx_risk = index_risk.loc[dates]

    # 用全历史计算上市天数与连续停牌天数，再切到回测区间
    hist = panel.close.notna().cumsum().loc[dates]
    stale = _stale_age(panel.close).loc[dates]

    close_ff = close.ffill()
    cols = close.columns
    n = len(dates)
    rebs = set(rebalance_dates(dates, cfg.rebalance))

    w = pd.Series(0.0, index=cols)
    cash = 1.0
    nav = np.ones(n, dtype=float)
    daily_rows = []
    exit_rows = []
    reb_rows = []

    for t in range(n):
        d = dates[t]

        # 1) 持仓从上一收盘到今日收盘的收益
        if t > 0:
            prev, cur = close_ff.iloc[t - 1], close_ff.iloc[t]
            r = cur / prev - 1
            r = r.replace([np.inf, -np.inf], np.nan).fillna(0.0)
            pr = float((w * r).sum())
            nav[t] = nav[t - 1] * (1 + pr)
            denom = 1 + pr
            w = w * (1 + r) / denom
            cash = cash / denom

        w_target = w.copy()
        n_base = np.nan
        n_elig = np.nan
        n_excl = np.nan

        # 2) 逐日事件退出：明日进入黑名单，则今日收盘卖出
        if t + 1 < n:
            exit_mask = pd.Series(False, index=cols)
            reason = pd.Series("", index=cols)
            if cfg.lock_enabled:
                hit = lock.iloc[t + 1] >= cfg.lock_threshold
                exit_mask |= hit
                reason[hit & (reason == "")] = "lockup"
            if cfg.index_enabled:
                hit = idx_risk.iloc[t + 1] > 0
                exit_mask |= hit
                reason[hit & (reason == "")] = "index_rebalance"
            if cfg.max_stale_days and cfg.max_stale_days > 0:
                hit = stale.iloc[t] > cfg.max_stale_days
                exit_mask |= hit
                reason[hit & (reason == "")] = "stale_price"
            codes = w.index[(w > 1e-12) & exit_mask]
            for code in codes:
                exit_rows.append({"date": d, "code": code,
                                  "weight": float(w[code]),
                                  "reason": reason[code]})
            if len(codes):
                w_target[codes] = 0.0

        # 3) 调仓日：重新等权配置
        if d in rebs:
            elig, lock_bad, index_bad = _eligible_mask(
                t, close, amount, memb, hist, lock, idx_risk, cfg)
            mask_px = memb.iloc[t] & close.iloc[t].notna()
            n_base = int(mask_px.sum())
            codes = elig[elig].index
            n_elig = int(len(codes))
            n_excl = int(n_base - n_elig)
            w_target = pd.Series(0.0, index=cols)
            if len(codes):
                w_target[codes] = 1.0 / len(codes)
            reb_rows.append({
                "date": d, "n_base": n_base, "n_eligible": n_elig,
                "n_excluded": n_excl,
                "n_lock_excluded": int((mask_px & lock_bad).sum()) if cfg.lock_enabled else 0,
                "n_index_excluded": int((mask_px & index_bad).sum()) if cfg.index_enabled else 0,
            })

        # 4) 交易与成本
        delta = w_target - w
        cash_target = float(1.0 - w_target.sum())
        trade = float(delta.abs().sum() + abs(cash_target - cash))
        cost = 0.0
        if trade > 1e-12:
            cost = trade * float(cfg.cost_oneway)
            nav[t] *= (1 - cost)
        w, cash = w_target, cash_target

        daily_rows.append({
            "date": d,
            "nav": nav[t],
            "n_hold": int((w > 1e-12).sum()),
            "n_base": n_base,
            "n_eligible": n_elig,
            "n_excluded": n_excl,
            "turnover": trade,
            "cost": cost,
            "n_buy": int((delta > 1e-9).sum()),
            "n_sell": int((delta < -1e-9).sum()),
        })

    daily = pd.DataFrame(daily_rows).set_index("date")
    reb_log = pd.DataFrame(reb_rows)
    exit_log = pd.DataFrame(exit_rows)
    return BacktestResult(
        label=label,
        nav=pd.Series(nav, index=dates, name=label),
        daily=daily,
        rebalance_log=reb_log,
        exit_log=exit_log,
        config=cfg.to_dict(),
    )


def build_signal(panel, membership: pd.DataFrame, names: pd.Series,
                 lock_risk: pd.DataFrame, index_risk: pd.DataFrame,
                 cfg: StrategyConfig, asof: str | None = None) -> pd.DataFrame:
    """生成指定日期的可买清单（后续做成工具的核心接口）。"""
    dates = panel.dates
    if asof is None:
        d = dates[-1]
    else:
        d = pd.Timestamp(asof)
        d = dates[dates <= d][-1]
    t = int(dates.get_loc(d))

    close = panel.close
    amount = panel.amount
    hist = close.notna().cumsum()
    elig, lock_bad, index_bad = _eligible_mask(
        t, close, amount, membership, hist, lock_risk, index_risk, cfg)

    base = (membership.iloc[t]
            & close.iloc[t].notna()
            & (amount.iloc[t].fillna(0) > 0)
            & (hist.iloc[t] >= cfg.min_history))
    in_univ = membership.iloc[t]

    reason = pd.Series("ok", index=close.columns)
    reason[~in_univ] = "not_in_universe"
    reason[in_univ & close.iloc[t].isna()] = "no_price"
    reason[in_univ & close.iloc[t].notna() & (hist.iloc[t] < cfg.min_history)] = "insufficient_history"
    reason[base & lock_bad] = "lockup_blackout"
    reason[base & index_bad] = "index_rebalance_blackout"
    if cfg.lock_enabled and cfg.index_enabled:
        reason[base & lock_bad & index_bad] = "lockup_and_index_blackout"

    n_elig = int(elig.sum())
    weight = 1.0 / n_elig if n_elig else 0.0
    out = pd.DataFrame({
        "code": close.columns,
        "name": [names.get(c, "") for c in close.columns],
        "in_universe": in_univ.values,
        "eligible": elig.values,
        "target_weight": np.where(elig.values, weight, 0.0),
        "lock_pressure_20d": lock_risk.iloc[t:min(len(dates), t + cfg.lookahead_days + 1)].max().values,
        "index_blackout_20d": index_risk.iloc[t:min(len(dates), t + cfg.lookahead_days + 1)].max().values,
        "reason": reason.values,
    })
    out = out[out["in_universe"] | out["eligible"]].copy()
    out = out.sort_values(["eligible", "lock_pressure_20d"], ascending=[False, False])
    out.insert(0, "asof", d)
    out.insert(1, "n_eligible", n_elig)
    return out.reset_index(drop=True)
