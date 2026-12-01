# -*- coding: utf-8 -*-
"""各页共用：带标题的只读表格容器（可选底部说明文字 / 列宽策略 / 自动换行）。"""
from PySide6.QtWidgets import QGroupBox, QVBoxLayout, QTableWidget, QHeaderView, QLabel


def make_group(title: str, headers: list[str], with_hint: bool = False,
               col_modes: list | None = None, wrap: bool = False) -> dict:
    """col_modes: 逐列指定 QHeaderView.ResizeMode，未指定列默认 Stretch。
    wrap: 开启自动换行并按内容撑高行，长文本（如「动作」说明）可完整显示。
    """
    box = QGroupBox(title)
    v = QVBoxLayout(box)
    v.setContentsMargins(6, 6, 6, 6)
    tbl = QTableWidget(0, len(headers))
    tbl.setHorizontalHeaderLabels(headers)
    tbl.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
    if col_modes:
        for i, mode in enumerate(col_modes[:len(headers)]):
            if mode is not None:
                tbl.horizontalHeader().setSectionResizeMode(i, mode)
    if wrap:
        tbl.setWordWrap(True)
        tbl.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
    v.addWidget(tbl)
    hint = QLabel("")
    if with_hint:
        hint.setStyleSheet("color:#666; padding:2px;")
        hint.setWordWrap(True)
        v.addWidget(hint)
    return {"box": box, "table": tbl, "hint": hint}
