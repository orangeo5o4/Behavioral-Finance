# -*- coding: utf-8 -*-
"""前瞻编排：四块全部基于已公告/已排定的事实，不预测调样名单。"""
from __future__ import annotations
import numpy as np
import pandas as pd

from .config import ServiceConfig, resolve_index
from .datastore import DataStore
from .schemas import (
    ForecastRebalanceRequest, ForecastRebalanceResponse, RebalanceEvent, RebalanceStock,
    ForecastLockupRequest, ForecastLockupResponse, LockupStock,
    ForecastCalendarRequest, ForecastCalendarResponse, CalendarEvent,
    ForecastAvoidRequest, ForecastAvoidResponse, AvoidAdvice,
)
from .failure_modes import (FORECAST_REBALANCE_FAILURE_MODES,
                            FORECAST_LOCKUP_FAILURE_MODES,
                            FORECAST_CALENDAR_FAILURE_MODES,
                            FORECAST_AVOID_FAILURE_MODES)


def _approx_announcement(effective: pd.Timestamp, pre_days: int,
                         dates: pd.DatetimeIndex) -> pd.Timestamp:
    pos = int(dates.searchsorted(effective))
    return dates[max(0, pos - int(pre_days))]


def _prev_trading_day(dates: pd.DatetimeIndex, d: pd.Timestamp) -> pd.Timestamp:
    """生效日的前一交易日。超出行情日历（未来）时按工作日倒推（未扣法定节假日）。"""
    d = pd.Timestamp(d)
    last = dates[-1]
    if d > last:
        back = np.busday_offset(np.datetime64(d.date(), "D"), -1, roll="backward")
        return pd.Timestamp(back.astype("datetime64[ns]"))
    pos = int(dates.searchsorted(d, side="left")) - 1
    return dates[max(0, pos)]


def _trading_days_between(dates: pd.DatetimeIndex, d0: pd.Timestamp,
                          d1: pd.Timestamp) -> int:
    """d0→d1 之间的交易日数。d1 超出数据末日时用工作日近似。"""
    last = dates[-1]
    if d1 > last:
        inside = max(0, int(dates.searchsorted(min(d1, last), side="right"))
                     - int(dates.searchsorted(d0, side="right")))
        # 超出的部分按工作日（不含周末，未扣法定节假日）估算
        d_start = np.datetime64((last + pd.Timedelta(days=1)).date(), "D")
        # 含 d1 当日：busday_count 左闭右开，故右端 +1 天
        d_end = np.datetime64((d1 + pd.Timedelta(days=1)).date(), "D")
        extra = int(np.busday_count(d_start, d_end)) if d_end > d_start else 0
        return inside + extra
    p0 = int(dates.searchsorted(d0, side="right")) - 1
    p1 = int(dates.searchsorted(d1, side="right")) - 1
    return max(0, p1 - p0)


def _names(ds: DataStore, codes) -> dict:
    seen = []
    for c in codes:
        c = str(c)
        if c not in seen:
            seen.append(c)
    s = ds.names(seen)
    d = s.to_dict()
    out = {}
    for c, v in d.items():
        out[c] = None if (v is None or pd.isna(v)) else str(v)
    return out


# ── ① 已公告未来调样 ─────────────────────────────────────
def forecast_rebalance(req: ForecastRebalanceRequest,
                       scfg: ServiceConfig) -> ForecastRebalanceResponse:
    info = resolve_index(req.index)
    key, label = info["key"], info["label"]
    ds = DataStore(scfg.data_root)
    as_of = ds.nearest_trading_date(req.date)
    dates = ds.trading_dates

    ev = ds.get_events(key)
    out = []
    for _, r in ev.iterrows():
        effective = pd.Timestamp(r["effective"])
        ann = r.get("announcement")
        approx = bool(r.get("announcement_approx", True))
        if pd.isna(ann) or approx:
            ann = _approx_announcement(effective, scfg.index_pre_days, dates)
            approx = True
        if not (ann <= as_of < effective):
            continue
        src = str(r.get("source", "verified"))
        # 公告日为官网原始公告 -> 完全可信；近似公告日 -> 降低置信度
        confidence = 0.6 if approx else 1.0
        nm = _names(ds, list(r["adds"]) + list(r["rems"]))
        entry_d = as_of if as_of >= ann else ann
        exit_d = _prev_trading_day(dates, effective)
        if as_of <= ann:
            action = (f"{entry_d.strftime('%Y-%m-%d')} 收盘等权买入调入名单，"
                      f"{exit_d.strftime('%Y-%m-%d')} 收盘全部卖出")
        else:
            action = ("已过公告日，若已建仓继续持有至 "
                      f"{exit_d.strftime('%Y-%m-%d')} 收盘卖出")
        out.append(RebalanceEvent(
            index=label,
            announcement=ann.strftime("%Y-%m-%d"),
            effective=effective.strftime("%Y-%m-%d"),
            entry_date=entry_d.strftime("%Y-%m-%d"),
            exit_date=exit_d.strftime("%Y-%m-%d"),
            announcement_approx=approx,
            source=src,
            confidence=confidence,
            adds=[RebalanceStock(code=c, name=nm.get(c)) for c in r["adds"]],
            rems=[RebalanceStock(code=c, name=nm.get(c)) for c in r["rems"]],
            action=action,
        ))

    none_msg = None
    if not out:
        none_msg = ("暂无已公告且尚未生效的调样。两次公告之间本就没有可交易的未来名单，"
                    "这是「不预测、只用事实」口径的正常状态。如需预测名单可开启规则法预测模块（默认关闭，强标低置信度）。")
    return ForecastRebalanceResponse(
        as_of=as_of.strftime("%Y-%m-%d"), events=out,
        none_message=none_msg, failure_modes=FORECAST_REBALANCE_FAILURE_MODES)


# ── ② 解禁压力前瞻排名 ────────────────────────────────────
def forecast_lockup(req: ForecastLockupRequest,
                    scfg: ServiceConfig) -> ForecastLockupResponse:
    ds = DataStore(scfg.data_root)
    as_of = ds.nearest_trading_date(req.date)
    dates = ds.trading_dates
    if req.index:
        info = resolve_index(req.index)
        membership, _ = ds.get_membership(info["universe"])
    else:
        membership = None          # 全市场：解禁与指数无关

    lk = ds.lockup_in_window(as_of, req.horizon_days, membership)
    rows = []
    if len(lk):
        nm = _names(ds, lk["code"].tolist())
        for _, r in lk.iterrows():
            ld = pd.Timestamp(r["date"])
            rows.append(LockupStock(
                code=str(r["code"]),
                name=nm.get(str(r["code"])),
                lock_date=ld.strftime("%Y-%m-%d"),
                days_to=_trading_days_between(dates, as_of, ld),
                ratio=float(r["ratio"]),
                type=str(r["type"]),
                pressure=float(r["pressure"]),
                source="verified",
                confidence=1.0,
            ))
    rows = rows[: req.top_n]
    return ForecastLockupResponse(
        as_of=as_of.strftime("%Y-%m-%d"), horizon_days=req.horizon_days,
        stocks=rows, failure_modes=FORECAST_LOCKUP_FAILURE_MODES)


# ── ③ 指定日期事件日历 ────────────────────────────────────
def forecast_calendar(req: ForecastCalendarRequest,
                      scfg: ServiceConfig) -> ForecastCalendarResponse:
    info = resolve_index(req.index)
    key, label = info["key"], info["label"]
    ds = DataStore(scfg.data_root)
    as_of = ds.nearest_trading_date(req.date)
    dates = ds.trading_dates
    lo = as_of - pd.Timedelta(days=req.window_days)
    hi = as_of + pd.Timedelta(days=req.window_days)

    events = []
    # 解禁（限成分股，保持与指数相关）
    lk = ds.lockup_events
    if req.include_lockup and len(lk):
        membership, _ = ds.get_membership(info["universe"])
        lk = lk[(lk["date"] >= lo) & (lk["date"] <= hi)].copy()
        members = DataStore._members_asof(membership, as_of)
        if members:
            lk = lk[lk["code"].isin(members)]
        nm = _names(ds, lk["code"].tolist()) if len(lk) else {}
        for _, r in lk.iterrows():
            ld = pd.Timestamp(r["date"])
            events.append(CalendarEvent(
                date=ld.strftime("%Y-%m-%d"), type="lockup",
                code=str(r["code"]), name=nm.get(str(r["code"])),
                detail=f"解禁 {float(r['ratio']) * 100:.1f}%（{r['type']}），压力 {float(r['pressure']):.3f}",
                source="verified", confidence=1.0))

    # 调样：公告日 + 生效日
    ev = ds.get_events(key)
    for _, r in ev.iterrows():
        effective = pd.Timestamp(r["effective"])
        ann = r.get("announcement")
        approx = bool(r.get("announcement_approx", True))
        if pd.isna(ann) or approx:
            ann = _approx_announcement(effective, scfg.index_pre_days, dates)
        src = str(r.get("source", "verified"))
        conf = 0.6 if approx else 1.0
        tag = "（近似）" if approx else ""
        if lo <= ann <= hi:
            events.append(CalendarEvent(
                date=ann.strftime("%Y-%m-%d"), type="rebalance_announcement",
                code="-", name=None,
                detail=f"{label} 调样公告日{tag}：调入 {len(r['adds'])} 只 / 调出 {len(r['rems'])} 只",
                source=src, confidence=conf))
        if lo <= effective <= hi:
            events.append(CalendarEvent(
                date=effective.strftime("%Y-%m-%d"), type="rebalance_effective",
                code="-", name=None,
                detail=f"{label} 调样生效日：调入 {len(r['adds'])} 只 / 调出 {len(r['rems'])} 只",
                source=src, confidence=conf))

    events.sort(key=lambda e: e.date)
    return ForecastCalendarResponse(
        as_of=as_of.strftime("%Y-%m-%d"), window_days=req.window_days,
        events=events, failure_modes=FORECAST_CALENDAR_FAILURE_MODES)


# ── ④ 持仓规避建议 ────────────────────────────────────────
def forecast_avoid(req: ForecastAvoidRequest,
                   scfg: ServiceConfig) -> ForecastAvoidResponse:
    if req.index:
        info = resolve_index(req.index)
        key, label = info["key"], info["label"]
    else:
        key, label = None, ""      # 解禁视角不需要指数
    ds = DataStore(scfg.data_root)
    as_of = ds.nearest_trading_date(req.date)
    dates = ds.trading_dates
    horizon = pd.Timedelta(days=req.horizon_days)

    raw = [str(c).strip().zfill(6) for c in req.holdings if str(c).strip()]
    # 解禁/调样判断只依赖事件数据，不需要行情，因此全部代码都检查；
    # no_price 仅用于提示（稳定成分股没有调样事件，行情面板里本来就没有它们）
    codes = list(dict.fromkeys(raw))
    no_price = [c for c in codes if c not in ds.panel.close.columns]
    nm = _names(ds, codes) if codes else {}

    advice = []
    watch = []
    if codes:
        # 解禁规避
        lk = ds.lockup_events
        if len(lk) and req.scope in ("all", "lockup"):
            for c in codes:
                sub = lk[(lk["code"] == c) & (lk["date"] > as_of) &
                         (lk["date"] <= as_of + horizon)]
                for _, r in sub.iterrows():
                    ld = pd.Timestamp(r["date"])
                    # 事件研究显示杀跌集中在解禁前 20 个交易日（高压力组 -4.3%，t=-10.4），
                    # 解禁后反而回正，因此规避窗口取「解禁前 20 个交易日 ~ 解禁后 N 日」
                    i = int(dates.searchsorted(ld))
                    af = max(as_of, pd.Timestamp(dates[max(0, i - 20)]))
                    avoid_until = ld + pd.Timedelta(days=scfg.lock_post_days)
                    p = float(r["pressure"])
                    base = f"解禁 {float(r['ratio']) * 100:.2f}%（{r['type']}），压力 {p:.4f}"
                    hit = p >= scfg.lock_threshold
                    (advice if hit else watch).append(AvoidAdvice(
                        code=c, name=nm.get(c),
                        reason=(f"{base} ≥ 阈值 {scfg.lock_threshold}" if hit
                                else f"{base} < 阈值 {scfg.lock_threshold}，仅观察"),
                        avoid_from=af.strftime("%Y-%m-%d"),
                        avoid_until=avoid_until.strftime("%Y-%m-%d"),
                        source="verified", confidence=1.0 if hit else 0.5))
        # 调样规避：调入/调出在窗口内
        ev = ds.get_events(key) if key else None
        if ev is not None and len(ev) and req.scope in ("all", "rebalance"):
            for _, r in ev.iterrows():
                effective = pd.Timestamp(r["effective"])
                ann = r.get("announcement")
                approx = bool(r.get("announcement_approx", True))
                if pd.isna(ann) or approx:
                    ann = _approx_announcement(effective, scfg.index_pre_days, dates)
                if not (ann <= as_of + horizon and effective > as_of):
                    continue
                for c in codes:
                    if c in r["adds"]:
                        advice.append(AvoidAdvice(
                            code=c, name=nm.get(c),
                            reason=f"{label} 本次调样「调入」，公告后到生效后存在被动买入冲击",
                            avoid_from=ann.strftime("%Y-%m-%d"),
                            avoid_until=(effective + pd.Timedelta(days=20)).strftime("%Y-%m-%d"),
                            source=str(r.get("source", "verified")),
                            confidence=1.0 if str(r.get("source")) == "verified" else 0.6))
                    elif c in r["rems"]:
                        advice.append(AvoidAdvice(
                            code=c, name=nm.get(c),
                            reason=f"{label} 本次调样「调出」，被动基金需卖出",
                            avoid_from=ann.strftime("%Y-%m-%d"),
                            avoid_until=(effective + pd.Timedelta(days=20)).strftime("%Y-%m-%d"),
                            source=str(r.get("source", "verified")),
                            confidence=1.0 if str(r.get("source")) == "verified" else 0.6))

    return ForecastAvoidResponse(
        as_of=as_of.strftime("%Y-%m-%d"), horizon_days=req.horizon_days,
        advice=advice, watch=watch, checked=codes, skipped=no_price,
        failure_modes=FORECAST_AVOID_FAILURE_MODES)


def lockup_study(req: "LockupStudyRequest",
                 scfg: ServiceConfig) -> "LockupStudyResponse":
    """解禁事件研究：按压力/占比/类型分组，统计解禁前 20 日与后 20 日超额收益。"""
    from forced_flow_system.app.schemas import LockupStudyGroup, LockupStudyResponse
    from forced_flow_system.engine.config import StrategyConfig
    from forced_flow_system.engine.diagnostics import (all_membership_like,
                                                       lockup_event_study)

    ds = DataStore(scfg.data_root)
    panel = ds.panel
    end = req.end or panel.dates[-1].strftime("%Y-%m-%d")
    cfg = StrategyConfig(data_root=scfg.data_root, start=req.start, end=end)

    lk = ds.lockup_events
    lk = lk[(lk["date"] >= pd.Timestamp(req.start)) & (lk["date"] <= pd.Timestamp(end))]
    raw, by_ratio, by_pressure, by_type = lockup_event_study(
        panel, all_membership_like(panel), lk, cfg)

    def _f(v):
        return None if v is None or pd.isna(v) else float(v)

    groups: list = []
    if req.dim == "type":
        for _, r in by_type.iterrows():
            groups.append(LockupStudyGroup(
                group=str(r["type"]), n=int(r["n"]),
                pre20=_f(r["ex_pre20_mean"]), post20=_f(r["ex_post20_mean"]),
                pre_t=_f(r["ex_pre20_t"]), post_t=_f(r["ex_post20_t"])))
    else:
        tbl = by_ratio if req.dim == "ratio" else by_pressure
        for _, r in tbl.iterrows():
            groups.append(LockupStudyGroup(
                group=str(r["group"]), n=int(r["n"]),
                pre20=_f(r["ex_pre20_mean"]), post20=_f(r["ex_post20_mean"]),
                pre_t=_f(r["ex_pre20_t"]), post_t=_f(r["ex_post20_t"])))

    return LockupStudyResponse(dim=req.dim, start=req.start, end=end,
                               n_all=int(len(lk)), n_events=int(len(raw)),
                               groups=groups)
