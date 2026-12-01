# -*- coding: utf-8 -*-
"""桌面配置持久化：desktop_config.json（不入库）。"""
from __future__ import annotations
import json
from pathlib import Path

# 项目根：forced_flow_system 的父目录
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
CONFIG_PATH = _PROJECT_ROOT / "desktop_config.json"

DEFAULT_CONFIG: dict = {
    "scheduler_enabled": False,
    "scheduler_time": "09:00",
    "scheduler_jobs": ["collect_rebalance"],   # 定时到点自动跑的 job id
    "data_root": "",                           # 空 = 用 app.config.pick_data_root()
}


def load_config() -> dict:
    if not CONFIG_PATH.exists():
        return dict(DEFAULT_CONFIG)
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except Exception:
        return dict(DEFAULT_CONFIG)
    out = dict(DEFAULT_CONFIG)
    out.update(data)
    return out


def save_config(cfg: dict) -> None:
    CONFIG_PATH.write_text(
        json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
