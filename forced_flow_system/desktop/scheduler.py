# -*- coding: utf-8 -*-
"""定时调度器：默认关闭，仅在配置开关为开时启动 QTimer。

经验 803362：绝不在 startup 自动启动后台循环；开关关闭即 stop，不残留。
"""
from __future__ import annotations
import datetime

from PySide6.QtCore import QTimer


class Scheduler:
    def __init__(self, win):
        self.win = win
        self.timer = QTimer()
        self.timer.setInterval(60_000)  # 每分钟检查一次
        self.timer.timeout.connect(self._tick)
        self._last_fired: str | None = None

    def apply_config(self) -> None:
        if self.win.config.get("scheduler_enabled"):
            if not self.timer.isActive():
                self.timer.start()
        else:
            self.timer.stop()
            self._last_fired = None

    def is_active(self) -> bool:
        return self.timer.isActive()

    def _tick(self) -> None:
        now = datetime.datetime.now()
        tgt = self.win.config.get("scheduler_time", "09:00")
        if now.strftime("%H:%M") == tgt:
            key = now.strftime("%Y-%m-%d %H:%M")
            if key != self._last_fired:
                self._last_fired = key
                self._run_scheduled_jobs()

    def _run_scheduled_jobs(self) -> None:
        ids = self.win.config.get("scheduler_jobs", [])
        self.win.append_log(f">>> [定时触发] 到点，自动运行 {len(ids)} 项抓取")
        for jid in ids:
            job = next((j for j in self.win.jobs if j.id == jid), None)
            if job is not None:
                self.win.fetch_tab.run_job(job)
