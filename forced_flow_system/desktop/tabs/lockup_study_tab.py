# -*- coding: utf-8 -*-
"""解禁研究页：按压力/占比/类型分组，验证解禁前 20 日与后 20 日是否真有超额。"""
from __future__ import annotations
import matplotlib
matplotlib.use("QtAgg")
from matplotlib.figure import Figure
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg

import numpy as np
from PySide6.QtCore import Qt, QDate
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QComboBox,
                               QDateEdit, QPushButton, QTableWidget, QTableWidgetItem,
                               QHeaderView, QSizePolicy)

from ..worker import FuncWorker

matplotlib.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "Arial"]
matplotlib.rcParams["axes.unicode_minus"] = False


def _pct(v) -> str:
    return "-" if v is None else f"{v * 100:+.2f}%"


def _num(v) -> str:
    return "-" if v is None else f"{v:+.2f}"


class LockupStudyTab(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self._worker = None
        self._build_ui()

    def _build_ui(self) -> None:
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)

        ctrl = QHBoxLayout()
        ctrl.addWidget(QLabel("分组维度"))
        self.cb_dim = QComboBox()
        self.cb_dim.addItem("解禁压力", "pressure")
        self.cb_dim.addItem("解禁占比", "ratio")
        self.cb_dim.addItem("限售股类型", "type")
        ctrl.addWidget(self.cb_dim)
        ctrl.addSpacing(12)
        ctrl.addWidget(QLabel("起"))
        self.dt_start = QDateEdit(QDate(2020, 1, 2))
        self.dt_start.setCalendarPopup(True)
        self.dt_start.setDisplayFormat("yyyy-MM-dd")
        ctrl.addWidget(self.dt_start)
        ctrl.addWidget(QLabel("止"))
        self.dt_end = QDateEdit(QDate.currentDate())
        self.dt_end.setCalendarPopup(True)
        self.dt_end.setDisplayFormat("yyyy-MM-dd")
        ctrl.addWidget(self.dt_end)
        ctrl.addStretch(1)
        self.btn = QPushButton("运行事件研究")
        self.btn.clicked.connect(self.run_study)
        ctrl.addWidget(self.btn)
        lay.addLayout(ctrl)

        self.lbl_hint = QLabel("解禁前 20 日 / 后 20 日相对「等权基准」的超额收益；t 为按日期聚类的 t 值。")
        self.lbl_hint.setStyleSheet("color:#666;")
        self.lbl_hint.setWordWrap(True)
        lay.addWidget(self.lbl_hint)

        self.fig = Figure(figsize=(8, 3), tight_layout=True)
        self.canvas = FigureCanvasQTAgg(self.fig)
        self.canvas.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        lay.addWidget(self.canvas, stretch=3)
        self._placeholder()

        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["分组", "样本数", "解禁前20日", "解禁后20日", "前20日 t", "后20日 t"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        lay.addWidget(self.table, stretch=3)

    def _placeholder(self) -> None:
        self.fig.clear()
        ax = self.fig.add_subplot(111)
        ax.text(0.5, 0.5, "点「运行事件研究」查看解禁前后的超额收益",
                ha="center", va="center", color="#888", transform=ax.transAxes)
        ax.set_xticks([])
        ax.set_yticks([])
        self.canvas.draw_idle()

    def run_study(self) -> None:
        if not self.win.require_data_root():
            return
        if self._worker is not None and self._worker.isRunning():
            return

        from forced_flow_system.app.schemas import LockupStudyRequest
        from forced_flow_system.app.forecast_service import lockup_study

        req = LockupStudyRequest(dim=self.cb_dim.currentData(),
                                 start=self.dt_start.date().toString("yyyy-MM-dd"),
                                 end=self.dt_end.date().toString("yyyy-MM-dd"))
        self.win.append_log(f">>> 解禁事件研究：{self.cb_dim.currentText()}，{req.start} ~ {req.end}")
        self.btn.setEnabled(False)
        self.btn.setText("计算中…")
        w = FuncWorker(lockup_study, req, self.win.service_config())
        w.result.connect(self._fill)
        w.error.connect(lambda msg: self.win.append_log(f">>> 事件研究失败：{msg}"))
        w.finished.connect(self._on_done)
        w.start()
        self._worker = w

    def _on_done(self) -> None:
        self.btn.setEnabled(True)
        self.btn.setText("运行事件研究")

    def _fill(self, resp) -> None:
        self.lbl_hint.setText(
            f"区间 {resp.start} ~ {resp.end}：解禁事件 {resp.n_all} 条，"
            f"其中 {resp.n_events} 条可计算超额收益（行情仅覆盖调样事件股，其余跳过）。")
        groups = resp.groups or []
        self.table.setRowCount(len(groups))
        for i, g in enumerate(groups):
            self.table.setItem(i, 0, QTableWidgetItem(g.group))
            self.table.setItem(i, 1, QTableWidgetItem(str(g.n)))
            for col, v in ((2, g.pre20), (3, g.post20)):
                item = QTableWidgetItem(_pct(v))
                if v is not None and v > 0:
                    item.setForeground(Qt.GlobalColor.red)
                elif v is not None and v < 0:
                    item.setForeground(Qt.GlobalColor.darkGreen)
                self.table.setItem(i, col, item)
            self.table.setItem(i, 4, QTableWidgetItem(_num(g.pre_t)))
            self.table.setItem(i, 5, QTableWidgetItem(_num(g.post_t)))
        self._draw(groups)
        self.win.append_log(f">>> 解禁事件研究完成：{len(groups)} 组，{resp.n_events} 条事件")

    def _draw(self, groups) -> None:
        self.fig.clear()
        ax = self.fig.add_subplot(111)
        if not groups:
            ax.text(0.5, 0.5, "区间内没有可计算的事件", ha="center", va="center",
                    color="#888", transform=ax.transAxes)
            ax.set_xticks([])
            ax.set_yticks([])
            self.canvas.draw_idle()
            return

        labels = [g.group for g in groups]
        pre = [(g.pre20 or 0.0) * 100 for g in groups]
        post = [(g.post20 or 0.0) * 100 for g in groups]
        x = np.arange(len(labels))
        # 涨红跌绿：按数值正负着色；左柱=解禁前20日，右柱=解禁后20日
        pre_colors = ["#c0392b" if v >= 0 else "#27ae60" for v in pre]
        post_colors = ["#c0392b" if v >= 0 else "#27ae60" for v in post]
        ax.bar(x - 0.2, pre, 0.4, color=pre_colors)
        ax.bar(x + 0.2, post, 0.4, color=post_colors)
        ax.axhline(0, color="#666", lw=0.8)
        ax.set_xticks(x)
        ax.set_xticklabels(labels, rotation=20, ha="right", fontsize=8)
        ax.set_ylabel("超额收益 (%)")
        ax.set_title("解禁事件超额收益（左柱=解禁前20日，右柱=解禁后20日；红涨绿跌）")
        from matplotlib.patches import Patch
        ax.legend(handles=[Patch(color="#c0392b", label="超额为正"),
                           Patch(color="#27ae60", label="超额为负")], fontsize=8)
        ax.grid(axis="y", alpha=0.3)
        self.canvas.draw_idle()
