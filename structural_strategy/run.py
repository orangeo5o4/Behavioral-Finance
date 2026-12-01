# -*- coding: utf-8 -*-
"""结构性约束策略主入口（指数调样主线，级联资金流感知）。

用法：
    python -m structural_strategy.run
    python structural_strategy/run.py --universe csi300 --satellite-mode impact
    python structural_strategy/run.py --signal-only --asof 2025-11-14
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from structural_strategy.config import StrategyConfig
    from structural_strategy.data import load_price_panel, load_universe, load_benchmarks
    from structural_strategy.events import (load_lockup_events, build_lock_risk,
                                            load_index_events, build_index_risk)
    from structural_strategy.engine import run_backtest, build_signal
    from structural_strategy.metrics import (performance, yearly_returns,
                                            fmt_metrics_table, drawdown_series, cluster_t)
    from structural_strategy.cascade import (FlowParams, load_csi300_snapshots,
                                             load_csi500_snapshots, load_stock_names,
                                             build_flow_rows, build_flow_risk,
                                             OUT_BUCKETS, BUCKET_LABELS)
    from structural_strategy.satellite import run_index_addition_satellite, combine_nav_overlay
else:
    from .config import StrategyConfig
    from .data import load_price_panel, load_universe, load_benchmarks
    from .events import (load_lockup_events, build_lock_risk,
                         load_index_events, build_index_risk)
    from .engine import run_backtest, build_signal
    from .metrics import performance, yearly_returns, fmt_metrics_table, drawdown_series, cluster_t
    from .cascade import (FlowParams, load_csi300_snapshots, load_csi500_snapshots,
                          load_stock_names, build_flow_rows, build_flow_risk,
                          OUT_BUCKETS, BUCKET_LABELS)
    from .satellite import run_index_addition_satellite, combine_nav_overlay


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="指数调样策略（级联资金流感知）")
    p.add_argument("--data-root", default=None)
    p.add_argument("--output-dir", default=None)
    p.add_argument("--start", default="2020-01-02")
    p.add_argument("--end", default="2025-10-31")
    p.add_argument("--universe", default="csi800", choices=["csi800", "csi300", "csi500"])
    p.add_argument("--rebalance", default="M", choices=["M", "Q"])
    p.add_argument("--index-pre-days", type=int, default=10)
    p.add_argument("--index-post-days", type=int, default=20)
    p.add_argument("--lookahead-days", type=int, default=20)
    p.add_argument("--min-history", type=int, default=120)
    p.add_argument("--min-adv", type=float, default=0.0)
    p.add_argument("--cost", type=float, default=0.00075)
    p.add_argument("--no-index", action="store_true", help="关闭核心调样过滤")
    # 级联模型参数
    p.add_argument("--aum300", type=float, default=1.6e12)
    p.add_argument("--aum500", type=float, default=4.5e11)
    p.add_argument("--aum1000", type=float, default=2.2e11)
    p.add_argument("--cascade-mult", type=float, default=2.5)
    p.add_argument("--unknown-cascade", default="none", choices=["none", "csi500"])
    p.add_argument("--satellite-allocation", type=float, default=0.20)
    p.add_argument("--satellite-mode", default="all",
                   choices=["all", "fresh", "impact"],
                   help="卫星选股：all=全部调入 fresh=只买500外新进 impact=只买净流入")
    p.add_argument("--satellite-weight", default="equal", choices=["equal", "impact"])
    p.add_argument("--signal-only", action="store_true")
    p.add_argument("--asof", default=None)
    p.add_argument("--skip-diagnostics", action="store_true")
    p.add_argument("--skip-sensitivity", action="store_true")
    return p.parse_args()


def make_config(args) -> StrategyConfig:
    cfg = StrategyConfig(
        start=args.start, end=args.end,
        universe=args.universe, rebalance=args.rebalance,
        lock_enabled=False,
        index_enabled=not args.no_index,
        index_pre_days=args.index_pre_days,
        index_post_days=args.index_post_days,
        include_index_additions=True,
        index_filter_mode="all",
        aum_csi300=args.aum300, aum_csi500=args.aum500, aum_csi1000=args.aum1000,
        cascade_weight_mult=args.cascade_mult,
        unknown_cascade=args.unknown_cascade,
        satellite_enabled=args.satellite_allocation > 0,
        satellite_allocation=args.satellite_allocation,
        satellite_mode=args.satellite_mode,
        satellite_weight=args.satellite_weight,
        lookahead_days=args.lookahead_days,
        min_history=args.min_history, min_adv=args.min_adv,
        cost_oneway=args.cost,
    )
    if args.data_root:
        cfg.data_root = args.data_root
    if args.output_dir:
        cfg.output_dir = args.output_dir
    return cfg


def flow_params_of(cfg: StrategyConfig) -> FlowParams:
    return FlowParams(
        aum_csi300=cfg.aum_csi300, aum_csi500=cfg.aum_csi500, aum_csi1000=cfg.aum_csi1000,
        cascade_weight_mult=cfg.cascade_weight_mult,
        strong_ratio=cfg.strong_ratio, medium_ratio=cfg.medium_ratio,
        unknown_cascade=cfg.unknown_cascade,
    )


def setup_matplotlib():
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        plt.rcParams["axes.unicode_minus"] = False
        plt.rcParams["figure.dpi"] = 120
        return plt
    except Exception:
        return None


def save_csv(df: pd.DataFrame, path: Path, index: bool = False):
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(path, index=index, encoding="utf-8-sig")


# ── 级联分组事件研究 ──────────────────────────────────────
def _seg_ret(series: pd.Series, a: int, b: int) -> float:
    if a < 0 or b >= len(series) or a >= b:
        return np.nan
    va, vb = series.iloc[a], series.iloc[b]
    if pd.isna(va) or pd.isna(vb) or va <= 0:
        return np.nan
    return float(vb / va - 1)


def flow_bucket_study(panel, flow_rows: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """按级联资金流分组统计调样窗口超额收益（基准 = 全价格池等权）。

    - add：公告日收盘（T-10）→ 生效日前一交易日（T-1）收盘，卫星捕捉窗口；
    - rem：生效日前一交易日（T-1）→ 生效后 20 交易日，规避价值窗口。
    """
    close = panel.close
    dates = panel.dates
    n = len(dates)
    bench = close.pct_change(fill_method=None).mean(axis=1)
    bench = (1 + bench.fillna(0)).cumprod()

    rows = []
    for r in flow_rows.itertuples(index=False):
        t = int(dates.searchsorted(np.datetime64(r.effective)))
        if r.code not in close.columns:
            continue
        s = close[r.code]
        if r.action == "add":
            a0, a1 = t - 10, t - 1
        else:
            a0, a1 = t - 1, min(n - 1, t + 20)
        stock = _seg_ret(s, a0, a1)
        b = _seg_ret(bench, a0, a1)
        if pd.isna(stock) or pd.isna(b):
            continue
        rows.append({"effective": r.effective, "code": r.code, "action": r.action,
                     "cascade": r.cascade, "bucket": r.bucket,
                     "ex": stock - b, "ratio": r.ratio})
    raw = pd.DataFrame(rows)
    if raw.empty:
        return raw, pd.DataFrame()

    out = []
    for (action, bucket), g in raw.groupby(["action", "bucket"]):
        m, t, nd = cluster_t(g["ex"], g["effective"])
        out.append({"action": action, "bucket": BUCKET_LABELS.get(bucket, bucket),
                    "n_stock": len(g), "n_event_days": nd,
                    "ex_mean": m, "ex_t": t,
                    "win_rate": float((g["ex"] > 0).mean()),
                    "ex_median": float(g["ex"].median()),
                    "avg_ratio": float(pd.to_numeric(g["ratio"], errors="coerce").mean())})
    return raw, pd.DataFrame(out)


# ── 变体运行 ──────────────────────────────────────────────
def run_variants(panel, membership, flow_risk_all, flow_risk_netout,
                 index_risk, cfg, flow_rows, flow_risk_nocatch=None):
    variants = {}
    if flow_risk_nocatch is None:
        flow_risk_nocatch = build_flow_risk(panel.close, flow_rows,
                                            cfg.index_pre_days, cfg.index_post_days,
                                            "no_catch", flow_params_of(cfg))
    variants["base"] = run_backtest(panel, membership, _zeros(panel), _zeros(panel),
                                    dataclasses.replace(cfg, index_enabled=False),
                                    label="base")
    variants["filter_v1"] = run_backtest(panel, membership, _zeros(panel), index_risk,
                                         dataclasses.replace(cfg, index_enabled=True,
                                                             index_filter_mode="all"),
                                         label="filter_v1")
    variants["filter_v2"] = run_backtest(panel, membership, _zeros(panel), flow_risk_netout,
                                         dataclasses.replace(cfg, index_enabled=True,
                                                             index_filter_mode="net_out"),
                                         label="filter_v2")
    variants["filter_v3"] = run_backtest(panel, membership, _zeros(panel), flow_risk_nocatch,
                                         dataclasses.replace(cfg, index_enabled=True,
                                                             index_filter_mode="no_catch"),
                                         label="filter_v3")
    variants["sat_all"] = run_index_addition_satellite(panel, _events_of(flow_rows), cfg,
                                                       flow_rows=None)
    # v2 卫星：只买净流入的调入股票，并按冲击比加权
    variants["sat_v2"] = run_index_addition_satellite(
        panel, _events_of(flow_rows),
        dataclasses.replace(cfg, satellite_mode="impact", satellite_weight="impact"),
        flow_rows=flow_rows)
    variants["combined_v1"] = None  # 在 main 中用 overlay 合成
    variants["combined_v2"] = None
    return variants


def _zeros(panel):
    import numpy as _np
    return pd.DataFrame(_np.zeros((len(panel.dates), len(panel.close.columns)), dtype=np.float32),
                        index=panel.dates, columns=panel.close.columns)


def _events_of(flow_rows: pd.DataFrame) -> pd.DataFrame:
    """从 flow_rows 还原事件表（含全部 adds，卫星内部自行过滤）。"""
    if flow_rows is None or flow_rows.empty:
        return pd.DataFrame(columns=["effective", "adds", "rems"])
    rows = []
    for eff, g in flow_rows.groupby("effective"):
        rows.append({"effective": pd.Timestamp(eff),
                     "adds": sorted(g.loc[g.action == "add", "code"]),
                     "rems": sorted(g.loc[g.action == "rem", "code"])})
    return pd.DataFrame(rows).sort_values("effective").reset_index(drop=True)


def build_metrics_table(nav_df: pd.DataFrame, variants: dict, extra_turnover=None):
    rows = []
    base_nav = nav_df["base"]
    hs = nav_df["hs300"] if "hs300" in nav_df.columns else None
    extra_turnover = extra_turnover or {}

    def one(name):
        nav = nav_df[name]
        if name == "hs300":
            m = performance(nav)
            m.update({"label": name, "benchmark": "-"})
            return m
        b = hs if name == "base" else base_nav
        kw = {}
        res = variants.get(name)
        if res is not None and hasattr(res, "daily"):
            kw = {"turnover": res.daily["turnover"],
                  "n_hold": res.daily["n_hold"],
                  "n_excluded": res.daily["n_excluded"]}
        elif name in extra_turnover:
            kw = {"turnover": extra_turnover[name]}
        m = performance(nav, benchmark=b, **kw)
        m["label"] = name
        m["benchmark"] = "hs300" if name == "base" else "base"
        if hs is not None:
            m2 = performance(nav, benchmark=hs)
            m["excess_vs_hs300"] = m2.get("excess_ann")
            m["ir_vs_hs300"] = m2.get("information_ratio")
        return m

    for name in nav_df.columns:
        rows.append(one(name))
    return pd.DataFrame(rows).set_index("label")


def sensitivity(panel, membership, flow_rows, index_events, cfg, base_nav,
                csi300_snaps, csi500_snaps):
    rows = []

    def add_nav(label, param, nav, base=None):
        m = performance(nav, benchmark=base if base is not None else base_nav)
        rows.append({"variant": label, "param": str(param),
                     "ann_return": m.get("ann_return"), "ann_vol": m.get("ann_vol"),
                     "sharpe": m.get("sharpe"), "max_drawdown": m.get("max_drawdown"),
                     "calmar": m.get("calmar"), "excess_ann": m.get("excess_ann"),
                     "information_ratio": m.get("information_ratio"),
                     "ann_turnover_oneway": m.get("ann_turnover_oneway")})

    events = _events_of(flow_rows)

    # 1) 12 月承接假设
    for scen in ["none", "csi500"]:
        fp = flow_params_of(dataclasses.replace(cfg, unknown_cascade=scen))
        fr = build_flow_rows(panel, index_events, fp, csi300_snaps, csi500_snaps)
        frisk = build_flow_risk(panel.close, fr, cfg.index_pre_days, cfg.index_post_days,
                                "net_out", fp)
        r = run_backtest(panel, membership, _zeros(panel), frisk,
                         dataclasses.replace(cfg, index_enabled=True,
                                             index_filter_mode="net_out"))
        add_nav("unknown_cascade", scen, r.nav)
        fr2 = fr.copy()
        # 卫星也受情景影响
        sat = run_index_addition_satellite(panel, _events_of(fr2),
                                           dataclasses.replace(cfg, satellite_mode="impact"),
                                           fr2)
        core = r.nav
        add_nav("unknown_cascade_sat_impact", scen,
                combine_nav_overlay(core, sat, cfg.satellite_allocation, cfg.cost_oneway))

    # 2) AUM 规模敏感性（净流出过滤）
    for scale in [0.5, 1.0, 2.0]:
        fp = flow_params_of(dataclasses.replace(
            cfg, aum_csi300=cfg.aum_csi300 * scale, aum_csi500=cfg.aum_csi500 * scale))
        fr = build_flow_rows(panel, index_events, fp, csi300_snaps, csi500_snaps)
        frisk = build_flow_risk(panel.close, fr, cfg.index_pre_days, cfg.index_post_days,
                                "net_out", fp)
        r = run_backtest(panel, membership, _zeros(panel), frisk,
                         dataclasses.replace(cfg, index_enabled=True,
                                             index_filter_mode="net_out"))
        add_nav("aum_scale", scale, r.nav)

    # 3) 卫星模式 × 权重
    for mode in ["all", "fresh", "impact"]:
        for weight in ["equal", "impact"]:
            sat = run_index_addition_satellite(
                panel, events,
                dataclasses.replace(cfg, satellite_mode=mode, satellite_weight=weight),
                flow_rows)
            core = run_backtest(panel, membership, _zeros(panel),
                                build_flow_risk(panel.close, flow_rows,
                                                cfg.index_pre_days, cfg.index_post_days,
                                                "net_out", flow_params_of(cfg)),
                                dataclasses.replace(cfg, index_enabled=True,
                                                    index_filter_mode="net_out"))
            add_nav(f"sat_{mode}_{weight}", mode,
                    combine_nav_overlay(core.nav, sat, cfg.satellite_allocation, cfg.cost_oneway))

    # 4) 卫星资金占比
    core = run_backtest(panel, membership, _zeros(panel),
                        build_flow_risk(panel.close, flow_rows,
                                        cfg.index_pre_days, cfg.index_post_days,
                                        "net_out", flow_params_of(cfg)),
                        dataclasses.replace(cfg, index_enabled=True,
                                            index_filter_mode="net_out"))
    sat = run_index_addition_satellite(panel, events, cfg, flow_rows)
    for alloc in [0.0, 0.10, 0.20, 0.30, 0.50]:
        add_nav("satellite_allocation", alloc,
                combine_nav_overlay(core.nav, sat, alloc, cfg.cost_oneway))

    # 5) 子区间
    for label, start, end in [("2020-2022", "2020-01-02", "2022-12-31"),
                              ("2023-2025", "2023-01-01", "2025-10-31")]:
        c = dataclasses.replace(cfg, start=start, end=end)
        b0 = run_backtest(panel, membership, _zeros(panel), _zeros(panel),
                          dataclasses.replace(c, index_enabled=False))
        r1 = run_backtest(panel, membership, _zeros(panel),
                          build_flow_risk(panel.close, flow_rows, cfg.index_pre_days,
                                          cfg.index_post_days, "net_out", flow_params_of(cfg)),
                          dataclasses.replace(c, index_enabled=True,
                                              index_filter_mode="net_out"))
        add_nav(f"subperiod_{label}", "filter_v2", r1.nav, base=b0.nav)

    return pd.DataFrame(rows)


def plot_nav(nav_df: pd.DataFrame, out_dir: Path):
    plt = setup_matplotlib()
    if plt is None:
        return
    order = ["base", "filter_v1", "filter_v2", "filter_v3", "sat_all", "sat_v2",
             "combined_v1", "combined_v2", "combined_v3", "hs300"]
    labels = {"base": "等权基准", "filter_v1": "核心·全量规避(v1)",
              "filter_v2": "核心·净流出规避(v2)", "filter_v3": "核心·无承接规避(v3)",
              "sat_all": "卫星·全部调入",
              "sat_v2": "卫星·净流入调入(v2)", "combined_v1": "组合 v1",
              "combined_v2": "组合 v2（级联感知）", "combined_v3": "组合 v3（只避无承接）",
              "hs300": "沪深300全收益"}
    show = [c for c in order if c in nav_df.columns]
    fig, ax = plt.subplots(figsize=(11, 5.5))
    for c in show:
        s = nav_df[c].dropna()
        if s.empty:
            continue
        ax.plot(s.index, s / s.iloc[0], label=labels.get(c, c),
                linewidth=1.8 if c in ("combined_v2", "combined_v1") else 1.2)
    ax.set_title("指数调样策略（级联资金流感知）：累计净值")
    ax.set_ylabel("NAV")
    ax.grid(alpha=0.25)
    ax.legend(loc="upper left", fontsize=9)
    fig.tight_layout()
    fig.savefig(out_dir / "fig_nav.png")
    plt.close(fig)

    fig, ax = plt.subplots(figsize=(11, 4.5))
    for c in show:
        s = nav_df[c].dropna()
        if s.empty:
            continue
        ax.plot(s.index, drawdown_series(s), label=labels.get(c, c),
                linewidth=1.5 if c in ("combined_v2",) else 1.0)
    ax.set_title("Drawdown")
    ax.grid(alpha=0.25)
    ax.legend(loc="lower left", fontsize=9)
    fig.tight_layout()
    fig.savefig(out_dir / "fig_drawdown.png")
    plt.close(fig)


def plot_yearly(yearly: pd.DataFrame, out_dir: Path):
    plt = setup_matplotlib()
    if plt is None:
        return
    cols = [c for c in ["base", "filter_v1", "filter_v2", "filter_v3",
                        "combined_v1", "combined_v2", "combined_v3"]
            if c in yearly.columns]
    if not cols:
        return
    y = yearly.copy()
    y.index = y.index.year
    ax = y[cols].plot(kind="bar", figsize=(10, 4.5), width=0.8)
    ax.set_title("年度收益")
    ax.set_xlabel("Year")
    ax.grid(axis="y", alpha=0.25)
    names = {"base": "等权基准", "filter_v1": "核心v1", "filter_v2": "核心v2",
             "combined_v1": "组合v1", "combined_v2": "组合v2"}
    ax.legend([names.get(c, c) for c in cols], fontsize=9)
    plt.xticks(rotation=0)
    plt.tight_layout()
    plt.savefig(out_dir / "fig_yearly.png")
    plt.close()


def main():
    args = parse_args()
    cfg = make_config(args)
    out_dir = Path(cfg.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    print("加载行情面板 ...")
    panel = load_price_panel(cfg.data_root)
    print(f"  {panel.close.shape[0]} 交易日 × {panel.close.shape[1]} 股票，"
          f"{panel.dates.min().date()} ~ {panel.dates.max().date()}")

    membership, names = load_universe(cfg.data_root, panel.close, cfg.universe)
    bench = load_benchmarks(cfg.data_root, panel.dates)
    n_univ = int(membership.loc[membership.index >= pd.Timestamp(cfg.start)].iloc[0].sum())
    print(f"  股票池：{n_univ} 只（{cfg.universe}，时点快照）")

    print("还原指数调样事件与级联资金流 ...")
    index_events = load_index_events(cfg.data_root, panel.close)
    csi300_snaps = load_csi300_snapshots(cfg.data_root)
    csi500_snaps = load_csi500_snapshots(cfg.data_root)
    fp = flow_params_of(cfg)
    flow_rows = build_flow_rows(panel, index_events, fp, csi300_snaps, csi500_snaps)
    n_add = int((flow_rows.action == "add").sum())
    n_rem = int((flow_rows.action == "rem").sum())
    print(f"  调样事件 {len(index_events)} 次：调入 {n_add} 股，调出 {n_rem} 股")

    index_risk = build_index_risk(panel.close, index_events,
                                  cfg.index_pre_days, cfg.index_post_days,
                                  cfg.include_index_additions)
    flow_risk_netout = build_flow_risk(panel.close, flow_rows,
                                       cfg.index_pre_days, cfg.index_post_days,
                                       "net_out", fp)
    flow_risk_all = build_flow_risk(panel.close, flow_rows,
                                    cfg.index_pre_days, cfg.index_post_days,
                                    "all", fp)
    flow_risk_nocatch = build_flow_risk(panel.close, flow_rows,
                                        cfg.index_pre_days, cfg.index_post_days,
                                        "no_catch", fp)
    save_csv(flow_rows, out_dir / "flow_rows.csv")

    if args.signal_only:
        lock_risk = _zeros(panel)
        sig = build_signal(panel, membership, names, lock_risk, flow_risk_netout,
                           cfg, args.asof)
        save_csv(sig, out_dir / "latest_signal.csv")
        print(f"已保存可买清单：{out_dir / 'latest_signal.csv'}")
        print(sig.head(20).to_string(index=False))
        return

    print("运行策略变体 ...")
    variants = run_variants(panel, membership, flow_risk_all, flow_risk_netout,
                            index_risk, cfg, flow_rows, flow_risk_nocatch)

    dates = variants["base"].nav.index
    bench = bench.reindex(dates).ffill().bfill()
    for c in bench.columns:
        bench[c] = bench[c] / bench[c].iloc[0]

    nav_df = pd.DataFrame({k: v.nav for k, v in variants.items()
                           if v is not None
                           and k in ("base", "filter_v1", "filter_v2", "filter_v3")})
    sat_res = {"sat_all": variants["sat_all"], "sat_v2": variants["sat_v2"]}
    core1 = variants["filter_v1"].nav
    core2 = variants["filter_v2"].nav
    core3 = variants["filter_v3"].nav
    if cfg.satellite_enabled:
        nav_df["sat_all"] = sat_res["sat_all"].nav
        nav_df["sat_v2"] = sat_res["sat_v2"].nav
        nav_df["combined_v1"] = combine_nav_overlay(core1, sat_res["sat_all"],
                                                    cfg.satellite_allocation, cfg.cost_oneway)
        # v2 组合：级联感知核心 + 全调入等权卫星（冲击比加权经回测不佳）
        nav_df["combined_v2"] = combine_nav_overlay(core2, sat_res["sat_all"],
                                                    cfg.satellite_allocation, cfg.cost_oneway)
        nav_df["combined_v3"] = combine_nav_overlay(core3, sat_res["sat_all"],
                                                    cfg.satellite_allocation, cfg.cost_oneway)
    if "hs300" in bench.columns:
        nav_df["hs300"] = bench["hs300"]
    save_csv(nav_df, out_dir / "daily_nav.csv", index=True)

    extra_turnover = {}
    st2 = sat_res["sat_v2"].turnover.reindex(dates).fillna(0.0)
    st1 = sat_res["sat_all"].turnover.reindex(dates).fillna(0.0)
    extra_turnover["combined_v1"] = ((1 - cfg.satellite_allocation)
                                     * variants["filter_v1"].daily["turnover"].reindex(dates).fillna(0)
                                     + cfg.satellite_allocation * st1)
    extra_turnover["combined_v2"] = ((1 - cfg.satellite_allocation)
                                     * variants["filter_v2"].daily["turnover"].reindex(dates).fillna(0)
                                     + cfg.satellite_allocation * st2)

    metrics_df = build_metrics_table(nav_df, variants, extra_turnover)
    save_csv(metrics_df, out_dir / "metrics.csv", index=True)

    yearly = pd.DataFrame({c: yearly_returns(nav_df[c]) for c in nav_df.columns})
    save_csv(yearly, out_dir / "yearly_returns.csv", index=True)

    for name in ("base", "filter_v1", "filter_v2", "filter_v3"):
        res = variants[name]
        save_csv(res.daily, out_dir / f"daily_{name}.csv", index=True)
        if not res.rebalance_log.empty:
            save_csv(res.rebalance_log, out_dir / f"rebalance_{name}.csv")
        if not res.exit_log.empty:
            save_csv(res.exit_log, out_dir / f"exits_{name}.csv")
    for name, res in sat_res.items():
        if not res.event_log.empty:
            save_csv(res.event_log, out_dir / f"{name}_events.csv")
        if not res.holdings.empty:
            save_csv(res.holdings, out_dir / f"{name}_holdings.csv")

    if not args.skip_diagnostics:
        print("运行级联分组事件研究 ...")
        raw, summary = flow_bucket_study(panel, flow_rows)
        save_csv(raw, out_dir / "flow_event_raw.csv")
        save_csv(summary, out_dir / "flow_bucket_summary.csv")
        print(summary.to_string(index=False, float_format=lambda x: f"{x:+.4f}"))

    if not args.skip_sensitivity:
        print("运行敏感性分析 ...")
        sens = sensitivity(panel, membership, flow_rows, index_events, cfg,
                           variants["base"].nav, csi300_snaps, csi500_snaps)
        save_csv(sens, out_dir / "sensitivity.csv")
        print(sens.to_string(index=False, float_format=lambda x: f"{x:+.4f}"))

    plot_nav(nav_df, out_dir)
    plot_yearly(yearly, out_dir)

    with open(out_dir / "run_config.json", "w", encoding="utf-8") as f:
        json.dump(cfg.to_dict(), f, ensure_ascii=False, indent=2)

    print("\n=== 绩效汇总 ===")
    print(fmt_metrics_table(metrics_df.reset_index()).to_string(index=False))
    print("\n=== 年度收益 ===")
    print((yearly * 100).round(2).to_string())
    print(f"\n结果已保存到：{out_dir}")


if __name__ == "__main__":
    main()
