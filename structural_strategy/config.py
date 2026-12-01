# -*- coding: utf-8 -*-
"""策略参数配置。

所有可调参数集中在这里，方便后面封装成工具时直接暴露成表单/命令行参数。
"""
from dataclasses import dataclass, asdict
from pathlib import Path


PACKAGE_DIR = Path(__file__).resolve().parent
PROJECT_DIR = PACKAGE_DIR.parent
DEFAULT_DATA_ROOT = PROJECT_DIR / "roe_factor"
DEFAULT_OUTPUT_DIR = PACKAGE_DIR / "outputs"


@dataclass
class StrategyConfig:
    # ── 路径 ──────────────────────────────────────────────
    data_root: str = str(DEFAULT_DATA_ROOT)
    output_dir: str = str(DEFAULT_OUTPUT_DIR)

    # ── 回测区间 ──────────────────────────────────────────
    start: str = "2020-01-02"
    end: str = "2025-10-31"

    # ── 股票池 ────────────────────────────────────────────
    # csi800 = 沪深300 + 中证500 并集；csi300 / csi500 为单池
    universe: str = "csi800"

    # ── 调仓频率 ──────────────────────────────────────────
    # M = 月末，Q = 季末
    rebalance: str = "M"

    # ── 限售解禁过滤 ──────────────────────────────────────
    lock_enabled: bool = True
    # 压力分数 = 解禁比例 × 持有人类型分；超过该阈值则进入黑名单
    # 0.08 对应：首发原股东 8%+，定增/机构配售 13.3%+
    lock_threshold: float = 0.08
    lock_pre_days: int = 20       # 解禁前多少个交易日开始规避
    lock_post_days: int = 1       # 解禁后继续规避多少天

    # ── 指数调样过滤 ──────────────────────────────────────
    index_enabled: bool = True
    index_pre_days: int = 10      # 公告日假设 = 生效日前 10 个交易日
    index_post_days: int = 20     # 生效日后继续规避多少天
    include_index_additions: bool = True
    # 过滤模式：all = 规避全部调样股票（v1）；net_out = 只规避净流出（级联感知 v2）
    index_filter_mode: str = "all"

    # ── 级联资金流模型（FlowParams 的镜像，工具层可调） ────
    aum_csi300: float = 1.6e12    # 沪深300 被动跟踪规模（元）
    aum_csi500: float = 4.5e11    # 中证500 被动跟踪规模
    aum_csi1000: float = 2.2e11   # 中证1000 被动跟踪规模
    cascade_weight_mult: float = 2.5    # 级联腿在目标指数中的权重放大系数
    strong_ratio: float = 1.0     # 冲击比 ≥ 1 视为强流入/强流出
    medium_ratio: float = 0.3     # 冲击比 ≥ 0.3 视为流入/流出
    unknown_cascade: str = "none"  # 12 月调出承接假设：none / csi500

    # ── 指数调入卫星策略 ──────────────────────────────────
    satellite_enabled: bool = True
    satellite_allocation: float = 0.20   # 卫星占组合的比例；其余为核心
    # 卫星选股模式：all = 全部调入；fresh = 只买 500 之外新进；
    # impact = 只买冲击比 ≥ medium_ratio 的强/中流入
    satellite_mode: str = "all"
    # 卫星权重：equal = 等权；impact = 按冲击比加权
    satellite_weight: str = "equal"

    # ── 组合构建 ──────────────────────────────────────────
    lookahead_days: int = 20      # 调仓时向前看多少个交易日的事件
    min_history: int = 120        # 上市/有效行情至少多少个交易日
    min_adv: float = 0.0          # 20 日平均成交额下限（元），0 表示不启用
    max_stale_days: int = 20      # 持仓停牌/退市超过多少天按最后价格退出
    cost_oneway: float = 0.00075  # 单边交易成本 0.075%

    def to_dict(self) -> dict:
        return asdict(self)
