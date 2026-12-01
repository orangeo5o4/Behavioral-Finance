# -*- coding: utf-8 -*-
"""请求/响应模型。所有预测类字段必须带 source 与 confidence。"""
from __future__ import annotations
from typing import Any, Optional
from pydantic import BaseModel, Field


# ── 通用 ──────────────────────────────────────────────────
class FailureMode(BaseModel):
    condition: str
    mitigation: str


# ── 回测 ──────────────────────────────────────────────────
class BacktestRequest(BaseModel):
    index: str = Field(..., description="指数名/代码，如 沪深300 / 000300 / csi500")
    date: Optional[str] = Field(None, description="回测截止日（YYYY-MM-DD），默认数据末日")
    start: Optional[str] = Field(None, description="回测起始日，默认 2020-01-02")
    cost_oneway: Optional[float] = Field(None, description="单边交易成本，默认 0.00075")
    ignore_limit_up: Optional[bool] = Field(None, description="是否忽略涨跌停/流动性过滤，默认 True（理论上限口径）")
    show_comparison: bool = Field(False, description="是否附带基准对比，默认 False")


class NavPoint(BaseModel):
    date: str
    value: float


class YearlyReturn(BaseModel):
    year: int
    return_: float


class EventRow(BaseModel):
    effective: str
    entry_date: str
    exit_date: str
    announcement: Optional[str] = None
    announcement_approx: bool
    source: str
    n_adds: int
    n_tradable: int
    event_return: float
    adds: list[str] = Field(default_factory=list, description="本次调入股，格式「代码 名称」")


class BacktestResponse(BaseModel):
    index_key: str
    index_label: str
    start: str
    end: str
    data_root: str
    using_fallback: bool
    assumptions: str
    metrics: dict[str, Any]
    benchmark_metrics: Optional[dict[str, Any]] = None
    nav: list[NavPoint]
    benchmark_nav: Optional[list[NavPoint]] = None
    yearly: list[YearlyReturn]
    events: list[EventRow]
    failure_modes: list[FailureMode]


# ── 前瞻-调样 ─────────────────────────────────────────────
class ForecastRebalanceRequest(BaseModel):
    index: str
    date: Optional[str] = Field(None, description="查询基准日，默认数据末日")


class RebalanceStock(BaseModel):
    code: str
    name: Optional[str] = None


class RebalanceEvent(BaseModel):
    index: str
    announcement: str
    effective: str
    entry_date: str = Field(..., description="买入日（公告日收盘）")
    exit_date: str = Field(..., description="卖出日（生效日前一交易日收盘）")
    announcement_approx: bool
    source: str
    confidence: float
    adds: list[RebalanceStock]
    rems: list[RebalanceStock]
    action: str


class ForecastRebalanceResponse(BaseModel):
    as_of: str
    events: list[RebalanceEvent]
    none_message: Optional[str] = None
    failure_modes: list[FailureMode]


# ── 前瞻-解禁压力 ─────────────────────────────────────────
class ForecastLockupRequest(BaseModel):
    index: str
    date: Optional[str] = Field(None, description="查询基准日，默认数据末日")
    horizon_days: int = Field(30, ge=1, le=365, description="前瞻天数，默认 30")
    top_n: int = Field(20, ge=1, le=200, description="返回压力最大的前 N 只，默认 20")


class LockupStock(BaseModel):
    code: str
    name: Optional[str] = None
    lock_date: str
    days_to: int
    ratio: float
    type: str
    pressure: float
    source: str
    confidence: float


class ForecastLockupResponse(BaseModel):
    as_of: str
    horizon_days: int
    stocks: list[LockupStock]
    failure_modes: list[FailureMode]


# ── 前瞻-事件日历 ─────────────────────────────────────────
class ForecastCalendarRequest(BaseModel):
    index: str
    date: Optional[str] = Field(None, description="查询基准日，默认数据末日")
    window_days: int = Field(10, ge=1, le=120, description="前后窗口天数，默认 10")
    include_lockup: bool = Field(True, description="是否包含解禁事件")


class CalendarEvent(BaseModel):
    date: str
    type: str
    code: str
    name: Optional[str] = None
    detail: str
    source: str
    confidence: float


class ForecastCalendarResponse(BaseModel):
    as_of: str
    window_days: int
    events: list[CalendarEvent]
    failure_modes: list[FailureMode]


# ── 前瞻-持仓规避建议 ─────────────────────────────────────
class ForecastAvoidRequest(BaseModel):
    index: str
    date: Optional[str] = Field(None, description="查询基准日，默认数据末日")
    holdings: list[str] = Field(default_factory=list, description="持仓代码列表（6 位）")
    horizon_days: int = Field(20, ge=1, le=120, description="前瞻天数，默认 20")
    scope: str = Field("all", description="all | lockup | rebalance，限定事件类型")


class AvoidAdvice(BaseModel):
    code: str
    name: Optional[str] = None
    reason: str
    avoid_from: str
    avoid_until: str
    source: str
    confidence: float


class ForecastAvoidResponse(BaseModel):
    as_of: str
    horizon_days: int
    advice: list[AvoidAdvice]
    watch: list[AvoidAdvice] = []      # 存在解禁但压力低于阈值，仅提示观察
    checked: list[str] = []
    skipped: list[str] = []
    failure_modes: list[FailureMode]


class LockupStudyRequest(BaseModel):
    dim: str = "pressure"              # pressure | ratio | type
    start: str = "2020-01-02"
    end: str = ""                      # 空 = 行情最后一个交易日


class LockupStudyGroup(BaseModel):
    group: str
    n: int
    pre20: Optional[float] = None      # 解禁前 20 日超额收益
    post20: Optional[float] = None     # 解禁后 20 日超额收益
    pre_t: Optional[float] = None
    post_t: Optional[float] = None


class LockupStudyResponse(BaseModel):
    dim: str
    start: str
    end: str
    n_all: int                         # 区间内全部解禁事件
    n_events: int                      # 有行情、可计算超额的事件
    groups: list[LockupStudyGroup]
