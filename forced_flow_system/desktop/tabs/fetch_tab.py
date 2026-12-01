# -*- coding: utf-8 -*-
"""数据抓取页：列出 6 项抓取任务，点击运行，实时日志 + 状态灯。"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel,
                               QPushButton, QFrame, QScrollArea, QSizePolicy)

from ..jobs import FetchJob, JobStatus, now_str
from ..worker import FuncWorker

_STATUS_COLORS = {
    JobStatus.IDLE: "#9e9e9e",
    JobStatus.RUNNING: "#2196f3",
    JobStatus.SUCCESS: "#4caf50",
    JobStatus.FAIL: "#f44336",
}
_STATUS_TEXT = {
    JobStatus.IDLE: "就绪",
    JobStatus.RUNNING: "运行中",
    JobStatus.SUCCESS: "成功",
    JobStatus.FAIL: "失败",
}


class FetchTab(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self._rows: dict[str, dict] = {}
        self._build_ui()

    def _build_ui(self) -> None:
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(8)

        title = QLabel("数据抓取")
        title.setStyleSheet("font-size:18px;font-weight:bold;")
        lay.addWidget(title)
        tip = QLabel("点击「运行」触发对应抓取任务，在后台子进程执行，日志实时输出到下方面板。可同时切换到其他标签。")
        tip.setWordWrap(True)
        tip.setStyleSheet("color:#666;")
        lay.addWidget(tip)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        inner = QWidget()
        v = QVBoxLayout(inner)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(6)
        for job in self.win.jobs:
            row = self._build_row(job)
            v.addWidget(row)
        v.addStretch(1)
        scroll.setWidget(inner)
        lay.addWidget(scroll, stretch=1)

    def _build_row(self, job: FetchJob) -> QWidget:
        row = QFrame()
        row.setFrameShape(QFrame.Shape.StyledPanel)
        row.setStyleSheet("QFrame{background:#fafafa;border:1px solid #e0e0e0;border-radius:6px;}")
        h = QHBoxLayout(row)
        h.setContentsMargins(10, 8, 10, 8)
        h.setSpacing(10)

        led = QLabel("●")
        led.setStyleSheet(f"color:{_STATUS_COLORS[job.status]};font-size:18px;")
        h.addWidget(led)

        mid = QVBoxLayout()
        mid.setSpacing(2)
        lab = QLabel(job.label)
        lab.setStyleSheet("font-weight:bold;font-size:14px;")
        mid.addWidget(lab)
        desc = QLabel(job.description)
        desc.setStyleSheet("color:#555;font-size:12px;")
        desc.setWordWrap(True)
        mid.addWidget(desc)
        h.addLayout(mid, stretch=1)

        last = QLabel("最近：—")
        last.setStyleSheet("color:#888;font-size:11px;")
        h.addWidget(last)

        stat = QLabel(_STATUS_TEXT[job.status])
        stat.setStyleSheet(f"color:{_STATUS_COLORS[job.status]};font-weight:bold;")
        h.addWidget(stat)

        btn = QPushButton("运行")
        btn.setMinimumWidth(72)
        btn.clicked.connect(lambda: self.run_job(job))
        h.addWidget(btn)

        self._rows[job.id] = {"led": led, "stat": stat, "last": last, "btn": btn}
        return row

    def _update_row(self, job: FetchJob) -> None:
        r = self._rows.get(job.id)
        if not r:
            return
        c = _STATUS_COLORS[job.status]
        r["led"].setStyleSheet(f"color:{c};font-size:18px;")
        r["stat"].setStyleSheet(f"color:{c};font-weight:bold;")
        r["stat"].setText(_STATUS_TEXT[job.status])
        if job.last_run:
            r["last"].setText("最近：" + job.last_run)
        r["btn"].setEnabled(job.status != JobStatus.RUNNING)
        r["btn"].setText("运行中…" if job.status == JobStatus.RUNNING else "运行")

    def run_job(self, job: FetchJob) -> None:
        if job.status == JobStatus.RUNNING:
            return
        job.status = JobStatus.RUNNING
        self._update_row(job)
        self.win.append_log(f"\n===== [{job.label}] 开始 =====")

        worker = FuncWorker(job.callable)
        job.worker = worker
        worker.log.connect(lambda text: self.win.append_log(text))
        worker.result.connect(lambda _r: self._on_job_done(job, True))
        worker.error.connect(lambda msg: (self.win.append_log(f">>> 错误：{msg}"),
                                           self._on_job_done(job, False)))
        worker.start()

    def _on_job_done(self, job: FetchJob, ok: bool) -> None:
        job.status = JobStatus.SUCCESS if ok else JobStatus.FAIL
        job.last_run = now_str()
        self._update_row(job)
        self.win.append_log(f"===== [{job.label}] {_STATUS_TEXT[job.status]} =====\n")
