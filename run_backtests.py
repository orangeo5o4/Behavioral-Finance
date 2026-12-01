# -*- coding: utf-8 -*-
"""运行真实回测并输出结果。"""
import sys, json
sys.path.insert(0, r"d:\研一作业\行为金融学\竞赛")

from forced_flow_system.app.config import ServiceConfig
from forced_flow_system.app.backtest_service import run_backtest
from forced_flow_system.app.forecast_service import lockup_study, forecast_lockup, forecast_avoid
from forced_flow_system.app.schemas import (
    BacktestRequest, LockupStudyRequest, ForecastLockupRequest, ForecastAvoidRequest
)

scfg = ServiceConfig()
print("=" * 60)
print(f"ServiceConfig: data_root={scfg.data_root}")
print(f"  default_start={scfg.default_start}, cost_oneway={scfg.cost_oneway}")
print(f"  index_pre_days={scfg.index_pre_days}, lock_pre_days={scfg.lock_pre_days}")
print(f"  lock_post_days={scfg.lock_post_days}, lock_threshold={scfg.lock_threshold}")
print("=" * 60)

# --- 1. HS300 调样回测 ---
print("\n【1. HS300 调样回测】")
try:
    rb = run_backtest(BacktestRequest(index="hs300", start="2020-01-02", show_comparison=True), scfg)
    print(f"  index: {rb.index_label}")
    print(f"  period: {rb.start} ~ {rb.end}")
    print(f"  metrics: {json.dumps(rb.metrics, ensure_ascii=False, indent=2)}")
    if rb.benchmark_metrics:
        print(f"  benchmark_metrics: {json.dumps(rb.benchmark_metrics, ensure_ascii=False, indent=2)}")
    print(f"  yearly_returns: {rb.yearly}")
    print(f"  n_events: {len(rb.events)}")
    for ev in rb.events:
        print(f"    eff={ev.effective}, entry={ev.entry_date}, ret={ev.event_return}, adds={ev.n_adds}, tradable={ev.n_tradable}, src={ev.source}")
except Exception as e:
    print(f"  ERROR: {e}")
    import traceback; traceback.print_exc()

# --- 2. ZZ500 调样回测 ---
print("\n【2. ZZ500 调样回测】")
try:
    rb2 = run_backtest(BacktestRequest(index="zz500", start="2020-01-02", show_comparison=True), scfg)
    print(f"  index: {rb2.index_label}")
    print(f"  period: {rb2.start} ~ {rb2.end}")
    print(f"  metrics: {json.dumps(rb2.metrics, ensure_ascii=False, indent=2)}")
    if rb2.benchmark_metrics:
        print(f"  benchmark_metrics: {json.dumps(rb2.benchmark_metrics, ensure_ascii=False, indent=2)}")
    print(f"  n_events: {len(rb2.events)}")
except Exception as e:
    print(f"  ERROR: {e}")

# --- 3. ZZ1000 调样回测 ---
print("\n【3. ZZ1000 调样回测】")
try:
    rb3 = run_backtest(BacktestRequest(index="zz1000", start="2020-01-02", show_comparison=True), scfg)
    print(f"  index: {rb3.index_label}")
    print(f"  period: {rb3.start} ~ {rb3.end}")
    print(f"  metrics: {json.dumps(rb3.metrics, ensure_ascii=False, indent=2)}")
except Exception as e:
    print(f"  ERROR: {e}")

# --- 4. 解禁事件研究 - pressure ---
print("\n【4. 解禁事件研究 - pressure 分组】")
try:
    ls = lockup_study(LockupStudyRequest(dim="pressure", start="2020-01-02"), scfg)
    print(f"  n_all_events: {ls.n_all}, n_calculable: {ls.n_events}")
    print(f"  period: {ls.start} ~ {ls.end}")
    for g in ls.groups:
        print(f"  {g.group}: n={g.n}, pre20={g.pre20}, post20={g.post20}, pre_t={g.pre_t}, post_t={g.post_t}")
except Exception as e:
    print(f"  ERROR: {e}")
    import traceback; traceback.print_exc()

# --- 5. 解禁事件研究 - ratio ---
print("\n【5. 解禁事件研究 - ratio 分组】")
try:
    ls2 = lockup_study(LockupStudyRequest(dim="ratio", start="2020-01-02"), scfg)
    print(f"  n_all_events: {ls2.n_all}, n_calculable: {ls2.n_events}")
    for g in ls2.groups:
        print(f"  {g.group}: n={g.n}, pre20={g.pre20}, post20={g.post20}, pre_t={g.pre_t}, post_t={g.post_t}")
except Exception as e:
    print(f"  ERROR: {e}")

# --- 6. 解禁事件研究 - type ---
print("\n【6. 解禁事件研究 - type 分组】")
try:
    ls3 = lockup_study(LockupStudyRequest(dim="type", start="2020-01-02"), scfg)
    print(f"  n_all_events: {ls3.n_all}, n_calculable: {ls3.n_events}")
    for g in ls3.groups:
        print(f"  {g.group}: n={g.n}, pre20={g.pre20}, post20={g.post20}, pre_t={g.pre_t}, post_t={g.post_t}")
except Exception as e:
    print(f"  ERROR: {e}")

# --- 7. 解禁前瞻 ---
print("\n【7. 解禁前瞻 Top 10】")
try:
    fl = forecast_lockup(ForecastLockupRequest(index="hs300", horizon_days=30, top_n=10), scfg)
    print(f"  as_of: {fl.as_of}")
    for s in fl.stocks:
        print(f"  {s.code} {s.name}: lock={s.lock_date}, days_to={s.days_to}, ratio={s.ratio}, type={s.type}, pressure={s.pressure}")
except Exception as e:
    print(f"  ERROR: {e}")

# --- 8. 持仓规避建议 ---
print("\n【8. 示例持仓规避建议 (hs300)】")
try:
    # 取几个典型的沪深300成分股
    sample_holdings = ["600519", "601318", "000001", "600036", "000858", "601398"]
    fa = forecast_avoid(ForecastAvoidRequest(index="hs300", holdings=sample_holdings, horizon_days=20, scope="all"), scfg)
    print(f"  as_of: {fa.as_of}")
    for a in fa.advice:
        print(f"  TRIGGER {a.code} {a.name}: {a.reason}, avoid {a.avoid_from}~{a.avoid_until}")
    for w in fa.watch:
        print(f"  WATCH   {w.code} {w.name}: {w.reason}")
    print(f"  checked: {fa.checked}")
    print(f"  skipped(no_price): {fa.skipped}")
except Exception as e:
    print(f"  ERROR: {e}")
    import traceback; traceback.print_exc()

print("\n" + "=" * 60)
print("完成！")
