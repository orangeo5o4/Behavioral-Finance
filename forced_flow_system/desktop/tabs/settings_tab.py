# -*- coding: utf-8 -*-
"""设置页：定时任务开关 + 时间 + 抓取项勾选 + 数据根目录；保存持久化。"""
from __future__ import annotations
from pathlib import Path

from PySide6.QtCore import QTime
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel,
                               QCheckBox, QTimeEdit, QPushButton, QGroupBox,
                               QLineEdit, QFileDialog)


class SettingsTab(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self._job_checks: dict[str, QCheckBox] = {}
        self._build_ui()

    def _build_ui(self) -> None:
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(10)

        title = QLabel("设置")
        title.setStyleSheet("font-size:18px;font-weight:bold;")
        lay.addWidget(title)

        # 定时任务
        grp = QGroupBox("定时自动抓取")
        v = QVBoxLayout(grp)
        self.chk_enable = QCheckBox("启用每日定时抓取（默认关闭）")
        self.chk_enable.toggled.connect(self._on_toggle)
        v.addWidget(self.chk_enable)

        row = QHBoxLayout()
        row.addWidget(QLabel("每日运行时间"))
        self.te_time = QTimeEdit()
        self.te_time.setDisplayFormat("HH:mm")
        self.te_time.setTime(QTime(9, 0))
        row.addWidget(self.te_time)
        row.addStretch(1)
        v.addLayout(row)

        v.addWidget(QLabel("到点自动运行以下抓取项："))
        self.jobs_box = QVBoxLayout()
        for job in self.win.jobs:
            cb = QCheckBox(f"{job.label}（{job.id}）")
            self._job_checks[job.id] = cb
            self.jobs_box.addWidget(cb)
        v.addLayout(self.jobs_box)
        lay.addWidget(grp)

        # 数据根
        grp2 = QGroupBox("数据根目录")
        v2 = QVBoxLayout(grp2)
        row2 = QHBoxLayout()
        self.ed_root = QLineEdit()
        self.ed_root.setPlaceholderText("留空 = 自动检测（forced_flow_system/data）")
        row2.addWidget(self.ed_root, stretch=1)
        btn_browse = QPushButton("浏览…")
        btn_browse.clicked.connect(self._browse)
        row2.addWidget(btn_browse)
        v2.addLayout(row2)
        lay.addWidget(grp2)

        lay.addStretch(1)

        # 保存
        btn_save = QPushButton("保存设置")
        btn_save.setMinimumWidth(120)
        btn_save.setStyleSheet("background:#1976d2;color:white;padding:8px;font-weight:bold;")
        btn_save.clicked.connect(self.save)
        row_save = QHBoxLayout()
        row_save.addStretch(1)
        row_save.addWidget(btn_save)
        lay.addLayout(row_save)

    def _on_toggle(self, on: bool) -> None:
        for cb in self._job_checks.values():
            cb.setEnabled(on)
        self.te_time.setEnabled(on)

    def _browse(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "选择数据根目录", self.ed_root.text() or str(Path.cwd()))
        if d:
            self.ed_root.setText(d)

    def apply_config_to_ui(self) -> None:
        cfg = self.win.config
        self.chk_enable.setChecked(bool(cfg.get("scheduler_enabled", False)))
        t = cfg.get("scheduler_time", "09:00")
        try:
            h, m = t.split(":")
            self.te_time.setTime(QTime(int(h), int(m)))
        except Exception:
            self.te_time.setTime(QTime(9, 0))
        sel = set(cfg.get("scheduler_jobs", []))
        for jid, cb in self._job_checks.items():
            cb.setChecked(jid in sel)
        self.ed_root.setText(cfg.get("data_root", ""))
        self._on_toggle(self.chk_enable.isChecked())

    def save(self) -> None:
        cfg = self.win.config
        cfg["scheduler_enabled"] = self.chk_enable.isChecked()
        cfg["scheduler_time"] = self.te_time.time().toString("HH:mm")
        cfg["scheduler_jobs"] = [jid for jid, cb in self._job_checks.items() if cb.isChecked()]
        cfg["data_root"] = self.ed_root.text().strip()
        self.win.save_settings()
