# -*- coding: utf-8 -*-
"""每类输出的失效条件 + 可执行缓解。所有响应都附带，保证可解释与边界透明。"""
from __future__ import annotations
from .schemas import FailureMode


BACKTEST_FAILURE_MODES = [
    FailureMode(
        condition="回测假设收盘价可成交，未计涨跌停/流动性/停牌约束，收益为理论上限",
        mitigation="前端与 README 明确标注；可开启 ignore_limit_up=False 做保守口径对比。",
    ),
    FailureMode(
        condition="公告日缺失时按生效日前 10 个交易日近似，真实公告日可能更早或更晚",
        mitigation="announcement_approx=True 的事件已标记；iFinD 公告数据就绪后替换为真实公告日。",
    ),
    FailureMode(
        condition="历史调样事件从成分快照还原，只覆盖有快照的区间；缺快照的调样会被跳过",
        mitigation="iFinD 拉取完整已公告调样记录（announced.csv）补全；缺失事件不计入收益但会在日志中可见。",
    ),
    FailureMode(
        condition="后复权价格用于回测；真实分红再投资与复权方式差异会影响绝对收益",
        mitigation="与全收益基准对比时两者口径需一致；基准使用全收益指数。",
    ),
]

FORECAST_REBALANCE_FAILURE_MODES = [
    FailureMode(
        condition="两次公告之间无已公告的未来调样，前瞻名单为空",
        mitigation="这是正常状态（不预测 = 不编造名单）；可选开启规则法预测（强标低置信度），默认关闭。",
    ),
    FailureMode(
        condition="已公告名单的调入股在公告日可能一字涨停，真实场景买不进",
        mitigation="主策略按收盘价可成交假设，属理论上限；实盘需评估开盘集合竞价成交概率。",
    ),
    FailureMode(
        condition="公告日为近似（announcement_approx=True）时，入场时点可能偏移",
        mitigation="前端标注近似；iFinD 真实公告日就绪后自动替换。",
    ),
]

FORECAST_LOCKUP_FAILURE_MODES = [
    FailureMode(
        condition="解禁日期来自公司公告，属已排定事实，但股东实际减持时间/数量不确定",
        mitigation="pressure 仅表征潜在供给压力，不代表必然下跌；结合个股基本面与大盘环境判断。",
    ),
    FailureMode(
        condition="压力分数 = 解禁比例 × 持有人类型分，类型分是经验映射，可能高估或低估",
        mitigation="holder_score 规则透明可查；可按 ratio 原始比例排序作为无模型对照。",
    ),
    FailureMode(
        condition="仅覆盖有行情的指数成分股；非成分或新股可能缺数据",
        mitigation="iFinD 重建时拉全成分行情；缺数据股票标记观望不参与排序。",
    ),
]

FORECAST_CALENDAR_FAILURE_MODES = [
    FailureMode(
        condition="事件日历只含已公告调样与已排定解禁，不含未公告的未来调样",
        mitigation="这是事实口径的固有边界；需要预测时单独开启规则法预测模块。",
    ),
    FailureMode(
        condition="窗口内事件密度受数据覆盖范围限制",
        mitigation="扩大数据覆盖（iFinD 全量拉取）后自动补全。",
    ),
]

FORECAST_AVOID_FAILURE_MODES = [
    FailureMode(
        condition="规避建议基于规则阈值（解禁压力/调样窗口），可能误杀短期强势股",
        mitigation="阈值可配置；建议仅作风险提示，结合其他信号决策。",
    ),
    FailureMode(
        condition="未公告的调样无法提前规避调入/调出冲击",
        mitigation="只对已公告事件给出规避；未公告区间无建议属正常。",
    ),
    FailureMode(
        condition="持仓代码需在行情面板中有数据，否则无法计算",
        mitigation="确保持仓代码为 6 位且在数据覆盖范围内；缺数据返回无建议并提示。",
    ),
]
