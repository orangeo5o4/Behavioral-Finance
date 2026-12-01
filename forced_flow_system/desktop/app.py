# -*- coding: utf-8 -*-
"""主窗口：六个标签页（抓取 / 调样回测 / 解禁回测 / 调样前瞻 / 解禁前瞻 / 设置）+ 共享日志。"""
from __future__ import annotations
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
                               QTabWidget, QPlainTextEdit, QPushButton, QLabel,
                               QStatusBar)

from .config_store import load_config, save_config
from .jobs import make_jobs, FetchJob
from .tabs.fetch_tab import FetchTab
from .tabs.backtest_tab import BacktestTab
from .tabs.lockup_study_tab import LockupStudyTab
from .tabs.rebalance_forecast_tab import RebalanceForecastTab
from .tabs.lockup_forecast_tab import LockupForecastTab
from .tabs.settings_tab import SettingsTab
from .scheduler import Scheduler


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("被动资金流工作站")
        self.resize(1280, 860)

        self.jobs = make_jobs()
        self.config = load_config()
        self._apply_data_root_env()

        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        self.tabs = QTabWidget()
        self.log_view = self._build_log_view()

        # 上：标签页；下：共享日志
        root.addWidget(self.tabs, stretch=5)
        root.addWidget(self._build_log_box(), stretch=2)

        # 各标签页
        self.fetch_tab = FetchTab(self)
        self.backtest_tab = BacktestTab(self)
        self.lockup_study_tab = LockupStudyTab(self)
        self.reb_forecast_tab = RebalanceForecastTab(self)
        self.lockup_forecast_tab = LockupForecastTab(self)
        self.settings_tab = SettingsTab(self)
        self.tabs.addTab(self.fetch_tab, "数据抓取")
        self.tabs.addTab(self.backtest_tab, "调样回测")
        self.tabs.addTab(self.lockup_study_tab, "解禁回测")
        self.tabs.addTab(self.reb_forecast_tab, "调样前瞻")
        self.tabs.addTab(self.lockup_forecast_tab, "解禁前瞻")
        self.tabs.addTab(self.settings_tab, "设置")

        # 状态栏 + 定时调度器（默认关）
        self.status = QStatusBar()
        self.setStatusBar(self.status)
        self.scheduler = Scheduler(self)
        self.settings_tab.apply_config_to_ui()
        self.scheduler.apply_config()
        self._refresh_scheduler_status()

        self.append_log("工作站已启动。数据根：" + self.data_root())
        self._check_data_root()

    # ── 数据根 ────────────────────────────────────────────
    def _apply_data_root_env(self) -> None:
        """把「设置」页选定的数据根同步到环境变量，抓取工具据此决定读写位置。"""
        import os
        import sys
        dr = self.config.get("data_root")
        if dr:
            os.environ["FORCED_FLOW_DATA_ROOT"] = dr
        else:
            os.environ.pop("FORCED_FLOW_DATA_ROOT", None)
        # 工具模块的目录常量在 import 时确定，改动后丢掉缓存以便下次抓取重新导入
        for name in [n for n in sys.modules if n.startswith("forced_flow_system.tools.")]:
            del sys.modules[name]

    def data_root(self) -> str:
        if self.config.get("data_root"):
            return self.config["data_root"]
        from forced_flow_system.app.config import pick_data_root
        return pick_data_root()

    def service_config(self):
        from forced_flow_system.app.config import ServiceConfig
        return ServiceConfig(data_root=self.data_root())

    # ── 日志 ──────────────────────────────────────────────
    def _build_log_view(self) -> QPlainTextEdit:
        v = QPlainTextEdit()
        v.setReadOnly(True)
        v.setMaximumBlockCount(5000)
        f = QFont("Consolas")
        f.setStyleHint(QFont.StyleHint.Monospace)
        v.setFont(f)
        v.setStyleSheet("background:#1e1e1e;color:#d4d4d4;")
        return v

    def _build_log_box(self) -> QWidget:
        box = QWidget()
        lay = QVBoxLayout(box)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        head = QHBoxLayout()
        head.addWidget(QLabel("运行日志"))
        head.addStretch(1)
        btn_copy = QPushButton("复制")
        btn_copy.clicked.connect(lambda: self.log_view.selectAll() or self.log_view.copy())
        btn_clear = QPushButton("清空")
        btn_clear.clicked.connect(self.log_view.clear)
        head.addWidget(btn_copy)
        head.addWidget(btn_clear)
        lay.addLayout(head)
        lay.addWidget(self.log_view)
        return box

    def append_log(self, text: str) -> None:
        self.log_view.appendPlainText(text)

    # ── 配置 / 调度 ──────────────────────────────────────
    def save_settings(self) -> None:
        save_config(self.config)
        self._apply_data_root_env()
        self.scheduler.apply_config()
        self._refresh_scheduler_status()
        self.append_log(">>> 配置已保存到 desktop_config.json")

    def _refresh_scheduler_status(self) -> None:
        if self.config.get("scheduler_enabled"):
            t = self.config.get("scheduler_time", "09:00")
            jobs = self.config.get("scheduler_jobs", [])
            self.status.showMessage(f"⏰ 定时已开启：每日 {t} 自动运行 {len(jobs)} 项")
        else:
            self.status.showMessage("定时任务已关闭（在「设置」页开启）")

    def _check_data_root(self) -> None:
        dr = Path(self.data_root())
        if not dr.is_dir():
            self.append_log(f"⚠️ 数据目录不存在：{dr}")
            self.append_log("   · 把项目里的 forced_flow_system\\data 整个复制到上面这个位置；")
            self.append_log("   · 或在「设置」页点「浏览…」直接选中已有的 data 目录后保存。")
        elif not (dr / "prices").is_dir():
            self.append_log(f"⚠️ 数据目录缺少 prices/ 子目录：{dr}（回测与前瞻需要行情数据）")
        else:
            n = len(list((dr / "prices").glob("*.csv")))
            self.append_log(f"✅ 数据根就绪：{dr}（行情文件 {n} 个）")

    def require_data_root(self) -> bool:
        """回测/前瞻前调用：数据不可用就只打一条提示，不再往下抛原始异常。"""
        dr = Path(self.data_root())
        if dr.is_dir() and (dr / "prices").is_dir():
            return True
        self.append_log(f"⚠️ 数据不可用：{dr}（缺少 prices/ 行情目录）。"
                        f"请到「设置」页指定 data 目录后再试。")
        return False
