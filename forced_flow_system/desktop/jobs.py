# -*- coding: utf-8 -*-
"""抓取项注册表：每项 = 一个 in-process 可调用函数（开发模式与打包 exe 通用）。

用 in-process 而非 subprocess 的原因：打包成 exe 后 sys.executable 是 exe 本身，
无法 `python -m module`；in-process 直接调工具函数，FuncWorker 捕获 print 实时转发。
"""
from __future__ import annotations
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Callable


class JobStatus(str, Enum):
    IDLE = "idle"
    RUNNING = "running"
    SUCCESS = "success"
    FAIL = "fail"


@dataclass
class FetchJob:
    id: str
    label: str
    description: str
    callable: Callable[[], None]      # in-process 执行
    status: JobStatus = JobStatus.IDLE
    last_run: str | None = None
    worker: object | None = field(default=None, repr=False)


# ── 各抓取项的执行函数（延迟 import，避免 GUI 启动时加载全部抓取依赖） ──

def _collect_rebalance() -> None:
    from ..tools.csindex_rebalance import run_collect
    run_collect(since="2020-01-01", max_pages=30, sleep=3.0)


def _retry_failed() -> None:
    from ..tools.csindex_rebalance import run_retry_failed
    run_retry_failed(sleep=5.0)


def _build_prices() -> None:
    from ..tools.build_prices import build_prices
    r = build_prices(only_missing=True, sleep=0.3)
    print(f"\n=== 结果 ===\n股票 ok={r['ok']} skip={r['skip']} fail={r['fail']} / 共 {r['total']}")
    if r["failed"]:
        print("失败代码（前 30）：", r["failed"][:30])


def _build_lockup() -> None:
    from ..tools.build_lockup import build
    build(start="20200101", end="20271231")


def _build_universe() -> None:
    from ..tools.build_universe import run
    run()


def _build_pit_baostock() -> None:
    from ..tools.build_pit_baostock import build
    build(start="2019-12-01")


def make_jobs() -> list[FetchJob]:
    return [
        FetchJob(
            id="collect_rebalance",
            label="抓最新调样公告",
            description="从中证指数官网抓取最新调样公告（增量合并，不覆盖历史）",
            callable=_collect_rebalance,
        ),
        FetchJob(
            id="retry_failed",
            label="补抓失败公告",
            description="只补抓 fetch_log.json 里上次被 WAF 挡掉的公告详情",
            callable=_retry_failed,
        ),
        FetchJob(
            id="build_prices",
            label="补抓缺失行情",
            description="为事件股补抓缺失的后复权日线（只补缺的，不重抓已有）",
            callable=_build_prices,
        ),
        FetchJob(
            id="build_lockup",
            label="刷新限售解禁",
            description="刷新 2020-2027 限售解禁数据",
            callable=_build_lockup,
        ),
        FetchJob(
            id="build_universe",
            label="刷新当期成分",
            description="用 iFinD 智能选股取沪深300/中证500/中证1000 当期成分快照",
            callable=_build_universe,
        ),
        FetchJob(
            id="build_pit_baostock",
            label="还原 baostock 历史成分",
            description="用 baostock 每周快照差分还原 2020 起的定期调样名单",
            callable=_build_pit_baostock,
        ),
    ]


def now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")
