# -*- coding: utf-8 -*-
"""桌面工作站入口：python -m forced_flow_system.desktop"""
from __future__ import annotations
import sys

from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication

from forced_flow_system.desktop.app import MainWindow


def selfcheck() -> int:
    """打包后自检：不启动界面，只验证冻结环境里抓取/回测依赖齐全。"""
    import importlib
    for name in ('pandas', 'numpy', 'requests', 'openpyxl', 'lxml', 'bs4',
                 'matplotlib', 'matplotlib.pyplot',
                 'matplotlib.backends.backend_qtagg', 'akshare', 'baostock'):
        importlib.import_module(name)
        print(f"[ok] {name}")
    from forced_flow_system.desktop.jobs import make_jobs
    for job in make_jobs():
        print(f"[ok] job {job.id}")
    if "--shot" in sys.argv:
        path = sys.argv[sys.argv.index("--shot") + 1]
        app = QApplication(sys.argv[:1])
        app.setFont(QFont("Microsoft YaHei", 9))
        win = MainWindow()
        win.resize(1280, 820)
        win.show()
        app.processEvents()
        win.grab().save(path)
        print(f"[ok] shot {path}")
    print("SELFCHECK_PASS")
    return 0


def main() -> int:
    if "--selfcheck" in sys.argv:
        return selfcheck()
    app = QApplication(sys.argv)
    app.setApplicationName("被动资金流工作站")
    # 全局中文字体（Windows 自带），保证跨环境中文正常显示
    app.setFont(QFont("Microsoft YaHei", 9))
    win = MainWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
