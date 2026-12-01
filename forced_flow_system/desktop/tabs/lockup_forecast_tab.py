# -*- coding: utf-8 -*-
"""解禁前瞻页：只看限售解禁——全市场压力排名 + 我的持仓解禁规避（触发/观察）。"""
from __future__ import annotations
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QSpinBox, QTableWidgetItem)

from ..worker import FuncWorker
from .table_group import make_group


class LockupForecastTab(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self._workers = []
        self._busy = False
        self._pending = 0
        self._build_ui()

    def _build_ui(self) -> None:
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)

        ctrl = QHBoxLayout()
        ctrl.addWidget(QLabel("未来"))
        self.sp_days = QSpinBox()
        self.sp_days.setRange(1, 365)
        self.sp_days.setValue(30)
        self.sp_days.setSuffix(" 天")
        ctrl.addWidget(self.sp_days)
        ctrl.addSpacing(12)
        ctrl.addWidget(QLabel("我的持仓（可空）"))
        self.ed_holdings = QLineEdit()
        self.ed_holdings.setPlaceholderText("如 688012,600803")
        ctrl.addWidget(self.ed_holdings, stretch=1)
        self.btn = QPushButton("刷新")
        self.btn.clicked.connect(self.refresh)
        ctrl.addWidget(self.btn)
        lay.addLayout(ctrl)

        self.lbl_scope = QLabel(
            "解禁与指数无关，本页覆盖全市场。"
            "占比 = 本次解禁股数 / 解禁前流通股本；"
            "压力 = 占比 × 股东减持动机系数（首发原股东/战略配售 1.0、定增/机构配售 0.6、股权激励 0）。"
            "阈值默认 0.08：只有压力达标的才计为「触发」。")
        self.lbl_scope.setStyleSheet("color:#666;")
        self.lbl_scope.setWordWrap(True)
        lay.addWidget(self.lbl_scope)

        self.grp_rank = make_group("解禁压力排名（全市场，按压力降序，取前 20）",
                                   ["代码", "名称", "解禁日", "剩余天数", "占比", "压力", "类型"])
        lay.addWidget(self.grp_rank["box"], stretch=2)

        self.grp_avoid = make_group("我的持仓解禁规避", 
                                    ["代码", "名称", "原因", "规避起", "规避止", "状态"],
                                    with_hint=True)
        lay.addWidget(self.grp_avoid["box"], stretch=2)

    def refresh(self) -> None:
        if self._busy:
            return
        if not self.win.require_data_root():
            return
        days = self.sp_days.value()
        holdings = [c.strip() for c in self.ed_holdings.text().split(",") if c.strip()]

        from forced_flow_system.app.schemas import (ForecastLockupRequest,
                                                    ForecastAvoidRequest)
        from forced_flow_system.app.forecast_service import (forecast_lockup,
                                                             forecast_avoid)

        tasks = [
            (forecast_lockup, ForecastLockupRequest(index="", horizon_days=days, top_n=20),
             self._fill_rank),
            (forecast_avoid, ForecastAvoidRequest(index="", holdings=holdings,
                                                  scope="lockup", horizon_days=days),
             self._fill_avoid),
        ]
        self._start(tasks)

    def _start(self, tasks) -> None:
        scfg = self.win.service_config()
        self._busy = True
        self.btn.setEnabled(False)
        self.btn.setText("刷新中…")
        self._workers = []
        self._pending = len(tasks)
        for func, req, fill in tasks:
            w = FuncWorker(func, req, scfg)
            w.result.connect(fill)
            w.error.connect(lambda msg: self.win.append_log(f">>> 解禁前瞻失败：{msg}"))
            w.finished.connect(self._on_done)
            w.start()
            self._workers.append(w)

    def _on_done(self) -> None:
        self._pending -= 1
        if self._pending > 0:
            return
        self._busy = False
        self.btn.setEnabled(True)
        self.btn.setText("刷新")
        self.win.append_log(">>> 解禁前瞻刷新完成")

    # ── 填充 ──────────────────────────────────────────────
    def _fill_rank(self, resp) -> None:
        tbl = self.grp_rank["table"]
        rows = resp.stocks or []
        tbl.setRowCount(len(rows))
        for i, s in enumerate(rows):
            tbl.setItem(i, 0, QTableWidgetItem(s.code))
            tbl.setItem(i, 1, QTableWidgetItem(s.name or ""))
            tbl.setItem(i, 2, QTableWidgetItem(s.lock_date))
            tbl.setItem(i, 3, QTableWidgetItem(str(s.days_to)))
            tbl.setItem(i, 4, QTableWidgetItem(f"{s.ratio * 100:.2f}%"))
            tbl.setItem(i, 5, QTableWidgetItem(f"{s.pressure:.4f}"))
            tbl.setItem(i, 6, QTableWidgetItem(s.type))

    def _fill_avoid(self, resp) -> None:
        tbl = self.grp_avoid["table"]
        adv = list(resp.advice or [])
        watch = list(getattr(resp, "watch", []) or [])
        rows = [(a, "触发") for a in adv] + [(a, "观察") for a in watch]
        tbl.setRowCount(len(rows))
        for i, (a, state) in enumerate(rows):
            tbl.setItem(i, 0, QTableWidgetItem(a.code))
            tbl.setItem(i, 1, QTableWidgetItem(a.name or ""))
            tbl.setItem(i, 2, QTableWidgetItem(a.reason))
            tbl.setItem(i, 3, QTableWidgetItem(a.avoid_from))
            tbl.setItem(i, 4, QTableWidgetItem(a.avoid_until))
            tbl.setItem(i, 5, QTableWidgetItem(state))
            if state == "触发":
                tbl.item(i, 5).setForeground(Qt.GlobalColor.red)

        if not resp.checked:
            msg = "未输入持仓：填入后可查看这些股票的解禁触发与观察项。"
        else:
            msg = (f"共检查 {len(resp.checked)} 只持仓（{'、'.join(resp.checked)}），"
                   f"触发 {len(adv)} 条、观察 {len(watch)} 条"
                   f"（观察=有解禁但压力低于阈值 {self.win.service_config().lock_threshold}）。")
        self.grp_avoid["hint"].setText(msg)
