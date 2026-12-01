# -*- coding: utf-8 -*-
"""后台 Worker：避免卡 UI 主线程。

- FuncWorker：在 QThread 里跑任意函数，实时重定向 stdout/stderr 到 log 信号。
  抓取任务走这条（in-process，开发模式与打包 exe 通用）。
- SubprocessWorker：跑子进程转发输出（备用，打包 exe 后不可用 `python -m`）。

设计要点（经验 803362）：抓取必须由显式按钮/开关触发，Worker 不在 startup 自动创建。
"""
from __future__ import annotations
import subprocess
import sys

from PySide6.QtCore import QThread, Signal

# 进程启动时的真实 stdout/stderr。多个 Worker 并行时会各自覆盖 sys.stdout，
# 复原时必须回到这里，否则先结束的 Worker 会把后结束的 Worker 的流当成"原流"。
_REAL_STDOUT, _REAL_STDERR = sys.stdout, sys.stderr


class _SignalStream:
    """把 write() 按行转发到 Qt 信号（用于捕获 print/logging）。"""

    def __init__(self, emit):
        self._emit = emit
        self._buf = ""

    def _send(self, text):
        # 窗口已关闭 / worker 已被回收时目标 QObject 可能已销毁，丢弃即可，不能让抓取任务因此失败
        try:
            self._emit(text)
        except RuntimeError:
            pass

    def write(self, s):
        if not s:
            return
        self._buf += s
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            if line:
                self._send(line)

    def flush(self):
        if self._buf:
            self._send(self._buf)
            self._buf = ""

    def isatty(self):
        return False


class FuncWorker(QThread):
    """后台线程跑任意函数；stdout/stderr 实时转发到 log 信号。"""
    log = Signal(str)          # 一行输出（print / logging）
    result = Signal(object)    # 成功：返回值
    error = Signal(str)        # 失败：异常消息

    def __init__(self, func, *args, **kwargs):
        super().__init__()
        self._func = func
        self._args = args
        self._kwargs = kwargs

    def _emit_safe(self, signal, value) -> None:
        try:
            signal.emit(value)
        except RuntimeError:
            pass

    def run(self) -> None:
        stream = _SignalStream(self.log.emit)
        sys.stdout = sys.stderr = stream
        try:
            r = self._func(*self._args, **self._kwargs)
            stream.flush()
            self._emit_safe(self.result, r)
        except Exception as e:
            stream.flush()
            self._emit_safe(self.error, f"{type(e).__name__}: {e}")
        finally:
            # 只复原自己装上的流；并行 Worker 各自的流互不覆盖，最终必然回到真实流
            if sys.stdout is stream:
                sys.stdout = _REAL_STDOUT
            if sys.stderr is stream:
                sys.stderr = _REAL_STDERR


class SubprocessWorker(QThread):
    """跑一个命令行，把 stdout/stderr 逐行发信号（备用）。"""
    log = Signal(str)
    finished_ok = Signal(bool)

    def __init__(self, argv: list[str], cwd: str | None = None, parent=None):
        super().__init__(parent)
        self.argv = argv
        self.cwd = cwd
        self._proc: subprocess.Popen | None = None

    def run(self) -> None:
        try:
            self.log.emit(f">>> 启动：{' '.join(self.argv)}")
            self._proc = subprocess.Popen(
                self.argv, cwd=self.cwd,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace", bufsize=1,
            )
            assert self._proc.stdout is not None
            for line in self._proc.stdout:
                line = line.rstrip("\r\n")
                if line:
                    self.log.emit(line)
            rc = self._proc.wait()
            self.log.emit(f">>> 结束（exit={rc}）")
            self.finished_ok.emit(rc == 0)
        except Exception as e:
            self.log.emit(f">>> 异常：{type(e).__name__}: {e}")
            self.finished_ok.emit(False)

    def stop(self) -> None:
        if self._proc and self._proc.poll() is None:
            self._proc.terminate()
