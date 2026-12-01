# -*- coding: utf-8 -*-
"""绩效指标与统计检验。"""
import numpy as np
import pandas as pd


TRADING_DAYS = 252


def max_drawdown(nav: pd.Series) -> float:
    nav = nav.dropna()
    if nav.empty:
        return np.nan
    return float((nav / nav.cummax() - 1).min())


def drawdown_series(nav: pd.Series) -> pd.Series:
    return nav / nav.cummax() - 1


def performance(nav: pd.Series, benchmark: pd.Series | None = None,
                turnover: pd.Series | None = None,
                n_hold: pd.Series | None = None,
                n_excluded: pd.Series | None = None) -> dict:
    """单条净值曲线的收益/风险指标。"""
    nav = nav.dropna()
    ret = nav.pct_change().dropna()
    if len(ret) < 2:
        return {}
    years = len(ret) / TRADING_DAYS
    total = nav.iloc[-1] / nav.iloc[0] - 1
    ann = (1 + total) ** (1 / years) - 1 if years > 0 else np.nan
    vol = ret.std(ddof=1) * np.sqrt(TRADING_DAYS)
    sharpe = ret.mean() / ret.std(ddof=1) * np.sqrt(TRADING_DAYS) if ret.std(ddof=1) > 0 else np.nan

    downside = ret[ret < 0].std(ddof=1) * np.sqrt(TRADING_DAYS)
    sortino = ret.mean() * TRADING_DAYS / downside if downside and downside > 0 else np.nan

    mdd = max_drawdown(nav)
    calmar = ann / abs(mdd) if mdd and mdd < 0 else np.nan

    var95 = float(ret.quantile(0.05))
    cvar95 = float(ret[ret <= var95].mean()) if (ret <= var95).any() else np.nan
    worst_month = float(nav.resample("ME").last().pct_change().min())

    out = {
        "total_return": total,
        "ann_return": ann,
        "ann_vol": vol,
        "sharpe": sharpe,
        "sortino": sortino,
        "max_drawdown": mdd,
        "calmar": calmar,
        "worst_day": float(ret.min()),
        "var95_daily": var95,
        "cvar95_daily": cvar95,
        "worst_month": worst_month,
        "skew": float(ret.skew()),
        "kurtosis": float(ret.kurtosis()),
        "win_rate_daily": float((ret > 0).mean()),
    }

    if turnover is not None and len(turnover):
        out["ann_turnover_oneway"] = float(turnover.sum() / 2 / years)
    if n_hold is not None:
        out["avg_holdings"] = float(pd.Series(n_hold).mean())
    if n_excluded is not None:
        out["avg_excluded"] = float(pd.Series(n_excluded).dropna().mean())

    if benchmark is not None:
        b = benchmark.reindex(ret.index).ffill()
        br = b.pct_change().fillna(0)
        ex = ret - br
        out["excess_ann"] = float((1 + ex).prod() ** (TRADING_DAYS / len(ex)) - 1)
        out["tracking_error"] = float(ex.std(ddof=1) * np.sqrt(TRADING_DAYS))
        out["information_ratio"] = float(ex.mean() / ex.std(ddof=1) * np.sqrt(TRADING_DAYS)) \
            if ex.std(ddof=1) > 0 else np.nan
        var_b = br.var(ddof=1)
        beta = float(np.cov(ret, br, ddof=1)[0, 1] / var_b) if var_b > 0 else np.nan
        out["beta"] = beta
        out["alpha_ann"] = float((ret.mean() - beta * br.mean()) * TRADING_DAYS) if pd.notna(beta) else np.nan
    return out


def yearly_returns(nav: pd.Series) -> pd.Series:
    """按自然年计算收益（第一年从策略起点开始）。"""
    nav = nav.dropna()
    if nav.empty:
        return pd.Series(dtype=float)
    start = nav.resample("YE").first()
    end = nav.resample("YE").last()
    return (end / start - 1).rename("return")


def cluster_t(x: pd.Series, dates: pd.Series) -> tuple[float, float, int]:
    """按事件日聚类的 t 值：先取每日均值，再对日序列做 t 检验。"""
    x = x.dropna()
    if len(x) < 5:
        return np.nan, np.nan, 0
    d = dates.loc[x.index]
    daily = x.groupby(d).mean()
    if len(daily) < 5 or daily.std(ddof=1) == 0:
        return float(daily.mean()) if len(daily) else np.nan, np.nan, int(len(daily))
    t = daily.mean() / (daily.std(ddof=1) / np.sqrt(len(daily)))
    return float(daily.mean()), float(t), int(len(daily))


def summarize_by_group(df: pd.DataFrame, group_col: str,
                       value_cols: list[str], date_col: str) -> pd.DataFrame:
    """分组求均值 + 聚类 t。"""
    rows = []
    for key, g in df.groupby(group_col, observed=True):
        row = {"group": key, "n": len(g)}
        for c in value_cols:
            m, t, ndays = cluster_t(g[c], g[date_col])
            row[f"{c}_mean"] = m
            row[f"{c}_t"] = t
            row[f"{c}_days"] = ndays
        rows.append(row)
    return pd.DataFrame(rows)


def fmt_pct(x: float) -> str:
    return "-" if pd.isna(x) else f"{x * 100:+.2f}%"


def fmt_metrics_table(df: pd.DataFrame, index_col: str = "label") -> pd.DataFrame:
    """把指标表格式化成便于打印的百分数表格。"""
    out = df.copy()
    pct_cols = ["total_return", "ann_return", "ann_vol", "max_drawdown", "worst_day",
                "var95_daily", "cvar95_daily", "worst_month", "excess_ann",
                "tracking_error", "alpha_ann", "excess_vs_hs300"]
    for c in pct_cols:
        if c in out.columns:
            out[c] = out[c].map(lambda v: "-" if pd.isna(v) else f"{v * 100:+.2f}%")
    for c in ["sharpe", "sortino", "calmar", "information_ratio", "ir_vs_hs300", "beta",
              "ann_turnover_oneway", "avg_holdings", "avg_excluded"]:
        if c in out.columns:
            out[c] = out[c].map(lambda v: "-" if pd.isna(v) else f"{v:.2f}")
    return out
