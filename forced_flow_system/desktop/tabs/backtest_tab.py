# -*- coding: utf-8 -*-
"""回测页：选指数 + 日期 → 后台调用 service → 展示 metrics / 净值曲线 / 事件表。"""
from __future__ import annotations
import matplotlib
matplotlib.use("QtAgg")
from matplotlib.figure import Figure
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg

import pandas as pd
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel,
                               QComboBox, QDateEdit, QPushButton, QTableWidget,
                               QTableWidgetItem, QHeaderView, QGridLayout,
                               QFrame, QSizePolicy)

from ..worker import FuncWorker

# matplotlib 中文
matplotlib.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "Arial"]
matplotlib.rcParams["axes.unicode_minus"] = False

_METRIC_LABELS = {
    "total_return": "累计收益",
    "ann_return": "年化收益",
    "ann_vol": "年化波动",
    "sharpe": "夏普",
    "sortino": "Sortino",
    "max_drawdown": "最大回撤",
    "calmar": "Calmar",
    "worst_day": "最差日",
    "worst_month": "最差月",
    "win_rate_daily": "日胜率",
    "ann_turnover_oneway": "年化换手",
}


class BacktestTab(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self._worker: FuncWorker | None = None
        self._build_ui()

    def _build_ui(self) -> None:
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(8)

        # 控制栏
        ctrl = QHBoxLayout()
        ctrl.addWidget(QLabel("指数"))
        self.cb_index = QComboBox()
        self.cb_index.addItem("沪深300", "hs300")
        self.cb_index.addItem("中证500", "zz500")
        self.cb_index.addItem("中证1000", "zz1000")
        ctrl.addWidget(self.cb_index)
        ctrl.addSpacing(12)
        ctrl.addWidget(QLabel("起始"))
        self.de_start = QDateEdit()
        self.de_start.setCalendarPopup(True)
        self.de_start.setDate(pd.Timestamp("2020-01-01").to_pydatetime().date())
        self.de_start.setDisplayFormat("yyyy-MM-dd")
        ctrl.addWidget(self.de_start)
        ctrl.addWidget(QLabel("截止"))
        self.de_end = QDateEdit()
        self.de_end.setCalendarPopup(True)
        self.de_end.setDate(pd.Timestamp.today().date())
        self.de_end.setDisplayFormat("yyyy-MM-dd")
        ctrl.addWidget(self.de_end)
        ctrl.addSpacing(12)
        self.btn = QPushButton("查询")
        self.btn.clicked.connect(self.run_backtest)
        ctrl.addWidget(self.btn)
        ctrl.addStretch(1)
        lay.addLayout(ctrl)

        # metrics 卡片网格
        self.metrics_frame = QFrame()
        self.metrics_frame.setStyleSheet("QFrame{background:#f5f7fa;border:1px solid #e0e0e0;border-radius:6px;}")
        self.metrics_grid = QGridLayout(self.metrics_frame)
        self.metrics_grid.setContentsMargins(10, 8, 10, 8)
        self.metrics_grid.setSpacing(8)
        lay.addWidget(self.metrics_frame)

        # 净值曲线
        self.fig = Figure(figsize=(8, 3), tight_layout=True)
        self.canvas = FigureCanvasQTAgg(self.fig)
        self.canvas.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        lay.addWidget(self.canvas, stretch=3)

        # 事件表
        lay.addWidget(QLabel("事件明细"))
        self.table = QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels(
            ["生效日", "买入日", "卖出日", "来源", "调入只数", "调入股", "可交易", "事件收益"])
        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        lay.addWidget(self.table, stretch=2)

        self._placeholder()

    def _placeholder(self) -> None:
        ax = self.fig.add_subplot(111)
        ax.text(0.5, 0.5, "选择指数与日期后点「查询」", ha="center", va="center",
                transform=ax.transAxes, color="#999", fontsize=12)
        ax.set_xticks([]); ax.set_yticks([])
        self.canvas.draw()

    def run_backtest(self) -> None:
        if not self.win.require_data_root():
            return
        idx = self.cb_index.currentData()
        start = self.de_start.date().toString("yyyy-MM-dd")
        end = self.de_end.date().toString("yyyy-MM-dd")
        self.btn.setEnabled(False)
        self.btn.setText("查询中…")
        self.win.append_log(f">>> 回测：{idx} {start} ~ {end}")

        from forced_flow_system.app.schemas import BacktestRequest
        from forced_flow_system.app.backtest_service import run_backtest
        req = BacktestRequest(index=idx, start=start, date=end)
        scfg = self.win.service_config()

        self._worker = FuncWorker(run_backtest, req, scfg)
        self._worker.result.connect(self._on_result)
        self._worker.error.connect(self._on_error)
        self._worker.start()

    def _on_result(self, resp) -> None:
        self.btn.setEnabled(True)
        self.btn.setText("查询")
        m = resp.metrics or {}
        # 清空 metrics
        while self.metrics_grid.count():
            it = self.metrics_grid.takeAt(0)
            w = it.widget()
            if w: w.deleteLater()
        keys = [k for k in _METRIC_LABELS if k in m]
        for i, k in enumerate(keys):
            r, c = divmod(i, 6)
            val = m[k]
            txt = self._fmt_metric(k, val)
            card = QLabel(f"{_METRIC_LABELS[k]}\n{txt}")
            card.setAlignment(Qt.AlignmentFlag.AlignCenter)
            card.setStyleSheet("background:white;border:1px solid #ddd;border-radius:4px;padding:6px;font-weight:bold;")
            self.metrics_grid.addWidget(card, r, c)

        # 曲线
        self.fig.clear()
        ax = self.fig.add_subplot(111)
        dates = [pd.Timestamp(p.date) for p in resp.nav]
        vals = [p.value for p in resp.nav]
        ax.plot(dates, vals, label=resp.index_label, color="#1976d2")
        if resp.benchmark_nav:
            bd = [pd.Timestamp(p.date) for p in resp.benchmark_nav]
            bv = [p.value for p in resp.benchmark_nav]
            ax.plot(bd, bv, label="基准", color="#9e9e9e", alpha=0.7)
        ax.set_title(f"{resp.index_label} 净值曲线  {resp.start} ~ {resp.end}")
        ax.legend()
        ax.grid(alpha=0.3)
        self.canvas.draw()

        # 事件表
        evs = resp.events or []
        self.table.setRowCount(len(evs))
        for i, e in enumerate(evs):
            self.table.setItem(i, 0, QTableWidgetItem(e.effective))
            self.table.setItem(i, 1, QTableWidgetItem(e.entry_date))
            self.table.setItem(i, 2, QTableWidgetItem(e.exit_date))
            self.table.setItem(i, 3, QTableWidgetItem(e.source))
            self.table.setItem(i, 4, QTableWidgetItem(str(e.n_adds)))
            adds = getattr(e, "adds", None) or []
            if adds:
                head = "、".join(adds[:8])
                txt = head if len(adds) <= 8 else f"{head} …等 {len(adds)} 只"
            else:
                txt = "—"
            adds_item = QTableWidgetItem(txt)
            if adds:
                adds_item.setToolTip("\n".join(adds))
            self.table.setItem(i, 5, adds_item)
            self.table.setItem(i, 6, QTableWidgetItem(str(e.n_tradable)))
            ret = e.event_return
            txt = f"{ret*100:+.2f}%" if ret is not None else "—"
            item = QTableWidgetItem(txt)
            if ret is not None and ret > 0:
                item.setForeground(Qt.GlobalColor.red)
            elif ret is not None and ret < 0:
                item.setForeground(Qt.GlobalColor.darkGreen)
            self.table.setItem(i, 7, item)
        self.win.append_log(f">>> 回测完成：累计 {m.get('total_return',0)*100:.2f}%，事件 {len(evs)} 条")

    def _on_error(self, msg: str) -> None:
        self.btn.setEnabled(True)
        self.btn.setText("查询")
        self.win.append_log(f">>> 回测失败：{msg}")

    @staticmethod
    def _fmt_metric(k: str, v) -> str:
        if v is None:
            return "—"
        if k in ("total_return", "ann_return", "ann_vol", "max_drawdown",
                 "worst_day", "worst_month", "win_rate_daily"):
            return f"{v*100:+.2f}%"
        if k in ("sharpe", "sortino", "calmar"):
            return f"{v:.2f}"
        if k == "ann_turnover_oneway":
            return f"{v:.1f}"
        return f"{v}"
