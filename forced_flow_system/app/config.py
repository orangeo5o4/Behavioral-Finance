# -*- coding: utf-8 -*-
"""服务层配置：数据根、默认参数、指数注册表。"""
from __future__ import annotations
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent          # forced_flow_system/app
SYSTEM_DIR = PACKAGE_DIR.parent                         # forced_flow_system
DATA_DIR = SYSTEM_DIR / "data"
# 开发期替身：旧 roe_factor 缓存（与系统同级，只读）
FALLBACK_DATA_ROOT = SYSTEM_DIR.parent / "roe_factor"

# 指数注册表：用户输入别名 → 内部键。benchmark 用于超额收益对比。
INDEX_REGISTRY: dict[str, dict] = {
    "hs300":  {"alias": ["沪深300", "hs300", "csi300", "000300"],
               "benchmark": "hs300", "universe": "csi300", "label": "沪深300"},
    "zz500":  {"alias": ["中证500", "zz500", "csi500", "000905"],
               "benchmark": "zz500", "universe": "csi500", "label": "中证500"},
    "zz1000": {"alias": ["中证1000", "zz1000", "csi1000", "000852"],
               "benchmark": "zz1000", "universe": "csi1000", "label": "中证1000"},
}


def resolve_index(token: str) -> dict:
    """把用户输入的指数名/代码解析成注册表条目；不匹配抛 ValueError。"""
    if token is None or str(token).strip() == "":
        raise ValueError("未指定指数")
    t = str(token).strip().lower()
    for key, info in INDEX_REGISTRY.items():
        if t == key or t in [a.lower() for a in info["alias"]]:
            return {"key": key, **info}
    raise ValueError(f"不支持的指数：{token}（支持：沪深300 / 中证500 / 中证800 / 中证1000）")


def pick_data_root() -> str:
    """定位数据根目录：环境变量 > exe 同级 data（打包模式）> 包内 data > 旧缓存。"""
    env = os.environ.get("FORCED_FLOW_DATA_ROOT")
    if env:
        # 显式指定优先，即使暂不存在也返回，便于报错信息落到用户自己填的路径
        return env
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        # 1) exe 同级 data（用户自己放或更新过的最新数据）
        for cand in (exe_dir / "data", exe_dir.parent / "data"):
            if cand.is_dir() and any(cand.iterdir()):
                return str(cand)
        # 2) 打包进 _internal 的只读数据
        if DATA_DIR.is_dir() and any(DATA_DIR.iterdir()):
            return str(DATA_DIR)
        # 3) 都没有：返回 exe 同级 data 作为建议位置（用户看一眼就知道该往哪放）
        return str(exe_dir / "data")
    if DATA_DIR.is_dir() and any(DATA_DIR.iterdir()):
        return str(DATA_DIR)
    if FALLBACK_DATA_ROOT.is_dir():
        return str(FALLBACK_DATA_ROOT)
    return str(DATA_DIR)


@dataclass
class ServiceConfig:
    data_root: str = field(default_factory=pick_data_root)
    default_start: str = "2020-01-02"
    cost_oneway: float = 0.00075
    index_pre_days: int = 10          # 公告日缺失时的近似偏移（生效日前 N 个交易日）
    satellite_mode: str = "all"
    satellite_weight: str = "equal"
    ignore_limit_up: bool = True      # 主策略口径：不滤涨跌停/流动性（按收盘价可成交）
    lock_pre_days: int = 20
    lock_post_days: int = 1
    lock_threshold: float = 0.08
