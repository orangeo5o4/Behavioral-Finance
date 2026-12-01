# -*- coding: utf-8 -*-
"""调样前瞻页：只看所选指数——未生效调样、调样日历、我的持仓是否被调入/调出。"""
from __future__ import annotations
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QComboBox,
                               QLineEdit, QPushButton, QTableWidgetItem, QHeaderView)

from ..worker import FuncWorker
from .table_group import make_group

_FIT = QHeaderView.ResizeMode.ResizeToContents
_STRETCH = QHeaderView.ResizeMode.Stretch


def _stock_cell(stocks, limit: int = 8) -> QTableWidgetItem:
    """把调入/调出名单渲染成「代码 名称、代码 名称」单元格；超长截断，完整名单进 tooltip。"""
    if not stocks:
        return QTableWidgetItem("—")
    parts = [f"{s.code} {s.name}" if s.name else s.code for s in stocks]
    head = "、".join(parts[:limit])
    txt = head if len(parts) <= limit else f"{head} …等 {len(parts)} 只"
    it = QTableWidgetItem(txt)
    it.setToolTip("\n".join(parts))
    return it


class RebalanceForecastTab(QWidget):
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
        ctrl.addWidget(QLabel("指数"))
        self.cb_index = QComboBox()
        self.cb_index.addItem("沪深300", "hs300")
        self.cb_index.addItem("中证500", "zz500")
        self.cb_index.addItem("中证1000", "zz1000")
        ctrl.addWidget(self.cb_index)
        ctrl.addSpacing(12)
        ctrl.addWidget(QLabel("我的持仓（可空，用于核对是否被调入/调出）"))
        self.ed_holdings = QLineEdit()
        self.ed_holdings.setPlaceholderText("如 600519,000858")
        ctrl.addWidget(self.ed_holdings, stretch=1)
        self.btn = QPushButton("刷新")
        self.btn.clicked.connect(self.refresh)
        ctrl.addWidget(self.btn)
        lay.addLayout(ctrl)

        self.lbl_scope = QLabel("本页所有内容都限定在所选指数范围内：公告名单、调样日期、持仓核对。")
        self.lbl_scope.setStyleSheet("color:#666;")
        lay.addWidget(self.lbl_scope)

        self.grp_reb = make_group("已公告未生效调样（买入→卖出）",
                                  ["公告日", "生效日", "买入日", "卖出日", "调入", "调出", "来源", "动作"],
                                  col_modes=[_FIT, _FIT, _FIT, _FIT, _STRETCH, _STRETCH, _FIT, _FIT])
        lay.addWidget(self.grp_reb["box"], stretch=3)

        self.grp_cal = make_group("调样日历（前后 10 天）", ["日期", "类型", "明细", "来源"])
        lay.addWidget(self.grp_cal["box"], stretch=2)

        self.grp_hold = make_group("我的持仓与本次调样", ["代码", "名称", "原因", "规避起", "规避止"],
                                   with_hint=True)
        lay.addWidget(self.grp_hold["box"], stretch=2)

    def refresh(self) -> None:
        if self._busy:
            return
        if not self.win.require_data_root():
            return
        idx = self.cb_index.currentData()
        holdings = [c.strip() for c in self.ed_holdings.text().split(",") if c.strip()]

        from forced_flow_system.app.schemas import (ForecastRebalanceRequest,
                                                    ForecastCalendarRequest,
                                                    ForecastAvoidRequest)
        from forced_flow_system.app.forecast_service import (forecast_rebalance,
                                                             forecast_calendar,
                                                             forecast_avoid)

        tasks = [
            (forecast_rebalance, ForecastRebalanceRequest(index=idx), self._fill_rebalance),
            (forecast_calendar, ForecastCalendarRequest(index=idx, include_lockup=False),
             self._fill_calendar),
            (forecast_avoid, ForecastAvoidRequest(index=idx, holdings=holdings, scope="rebalance"),
             self._fill_holdings),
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
            w.error.connect(lambda msg: self.win.append_log(f">>> 调样前瞻失败：{msg}"))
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
        self.win.append_log(">>> 调样前瞻刷新完成")

    # ── 填充 ──────────────────────────────────────────────
    def _fill_rebalance(self, resp) -> None:
        tbl = self.grp_reb["table"]
        rows = resp.events or []
        tbl.setRowCount(len(rows))
        for i, e in enumerate(rows):
            tbl.setItem(i, 0, QTableWidgetItem(e.announcement))
            tbl.setItem(i, 1, QTableWidgetItem(e.effective))
            tbl.setItem(i, 2, QTableWidgetItem(e.entry_date))
            tbl.setItem(i, 3, QTableWidgetItem(e.exit_date))
            tbl.setItem(i, 4, _stock_cell(e.adds))
            tbl.setItem(i, 5, _stock_cell(e.rems))
            tbl.setItem(i, 6, QTableWidgetItem(e.source))
            act = QTableWidgetItem(e.action)
            act.setToolTip(e.action)
            tbl.setItem(i, 7, act)

    def _fill_calendar(self, resp) -> None:
        tbl = self.grp_cal["table"]
        evs = resp.events or []
        tbl.setRowCount(len(evs))
        for i, e in enumerate(evs):
            tbl.setItem(i, 0, QTableWidgetItem(e.date))
            tbl.setItem(i, 1, QTableWidgetItem(e.type))
            tbl.setItem(i, 2, QTableWidgetItem(e.detail))
            tbl.setItem(i, 3, QTableWidgetItem(e.source))

    def _fill_holdings(self, resp) -> None:
        tbl = self.grp_hold["table"]
        rows = list(resp.advice or [])
        tbl.setRowCount(len(rows))
        for i, a in enumerate(rows):
            tbl.setItem(i, 0, QTableWidgetItem(a.code))
            tbl.setItem(i, 1, QTableWidgetItem(a.name or ""))
            tbl.setItem(i, 2, QTableWidgetItem(a.reason))
            tbl.setItem(i, 3, QTableWidgetItem(a.avoid_from))
            tbl.setItem(i, 4, QTableWidgetItem(a.avoid_until))

        if not resp.checked:
            msg = "未输入持仓：填入后可核对这些股票是否出现在本次调样名单里。"
        elif rows:
            msg = f"共核对 {len(resp.checked)} 只持仓，{len(rows)} 只涉及本次调样。"
        else:
            msg = f"共核对 {len(resp.checked)} 只持仓，均不在本次调样的调入/调出名单中。"
        self.grp_hold["hint"].setText(msg)
