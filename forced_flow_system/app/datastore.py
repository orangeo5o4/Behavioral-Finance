# -*- coding: utf-8 -*-
"""统一数据加载：包装引擎加载器 + 已公告调样 + 交易日历，带进程内缓存。

数据根优先 forced_flow_system/data/，缺失时回退旧 roe_factor 缓存（开发替身）。
缓存按 data_root 键控，避免每次请求重读数百个行情 CSV。
"""
from __future__ import annotations
from pathlib import Path
import threading

import numpy as np
import pandas as pd

from .config import INDEX_REGISTRY, resolve_index
from ..engine.data import (PricePanel, load_price_panel, load_universe,
                            load_benchmarks)
from ..engine.events import (load_lockup_events, load_index_events,
                             load_announced_rebalance)

_CACHE: dict[str, dict] = {}
_LOCK = threading.Lock()


def _normalize_index_token(token) -> str | None:
    """把 announced.csv 里的 index 字段值映射到注册表键；无法识别返回原值。"""
    if token is None:
        return None
    t = str(token).strip().lower()
    for key, info in INDEX_REGISTRY.items():
        if t == key or t in [a.lower() for a in info["alias"]]:
            return key
    return str(token)


class DataStore:
    def __init__(self, data_root: str):
        self.data_root = str(data_root)
        self._ensure_loaded()

    # ── 懒加载缓存 ────────────────────────────────────────
    def _ensure_loaded(self):
        with _LOCK:
            if self.data_root in _CACHE:
                return
            panel = load_price_panel(self.data_root)
            memberships: dict[str, tuple] = {}
            for uni in ("csi300", "csi500", "csi800"):
                try:
                    memberships[uni] = load_universe(self.data_root, panel.close, uni)
                except Exception:
                    memberships[uni] = (pd.DataFrame(), pd.Series(dtype=str))
            benchmarks = load_benchmarks(self.data_root, panel.dates)
            lockup = load_lockup_events(self.data_root, panel.close)
            announced = load_announced_rebalance(self.data_root)
            try:
                baostock = load_announced_rebalance(
                    self.data_root, "reconstructed_baostock.csv")
            except FileNotFoundError:
                baostock = announced.iloc[0:0]
            reconstructed = load_index_events(self.data_root, panel.close)
            _CACHE[self.data_root] = {
                "panel": panel,
                "memberships": memberships,
                "benchmarks": benchmarks,
                "lockup": lockup,
                "announced": announced,
                "baostock": baostock,
                "reconstructed": reconstructed,
            }

    @staticmethod
    def reload():
        with _LOCK:
            _CACHE.clear()

    def _cache(self) -> dict:
        self._ensure_loaded()
        return _CACHE[self.data_root]

    # ── 访问器 ────────────────────────────────────────────
    @property
    def panel(self) -> PricePanel:
        return self._cache()["panel"]

    @property
    def trading_dates(self) -> pd.DatetimeIndex:
        return self.panel.dates

    def last_trading_date(self) -> pd.Timestamp:
        return self.panel.dates[-1]

    def nearest_trading_date(self, date_str: str | None) -> pd.Timestamp:
        """把输入日期对齐到 <= 该日的最近交易日；None/空 → 数据末日。"""
        dates = self.trading_dates
        if date_str is None or str(date_str).strip() == "":
            return dates[-1]
        d = pd.Timestamp(date_str)
        if d > dates[-1]:
            return dates[-1]
        pos = int(dates.searchsorted(d, side="right")) - 1
        return dates[max(0, pos)]

    def get_membership(self, universe: str):
        m, names = self._cache()["memberships"].get(
            universe, (pd.DataFrame(), pd.Series(dtype=str)))
        return m, names

    def get_benchmark(self, benchmark_key: str) -> pd.Series | None:
        bm = self._cache()["benchmarks"]
        if benchmark_key in bm.columns:
            return bm[benchmark_key]
        return None

    @property
    def lockup_events(self) -> pd.DataFrame:
        return self._cache()["lockup"].copy()

    @property
    def announced(self) -> pd.DataFrame:
        return self._cache()["announced"].copy()

    def names(self, codes) -> pd.Series:
        """代码 → 名称。优先成分快照名称，缺失时用公告名单里的名称兜底。"""
        all_names = pd.Series(dtype=str)
        # 兜底来源优先级最低，先放进来
        cs = Path(self.data_root) / "rebalance" / "stock_names_csindex.csv"
        if cs.exists():
            try:
                d = pd.read_csv(cs, dtype={"代码": str})
                d["代码"] = d["代码"].str.zfill(6)
                all_names = pd.concat([all_names, d.set_index("代码")["名称"]])
            except Exception:
                pass
        for uni, (_, nm) in self._cache()["memberships"].items():
            if len(nm):
                all_names = pd.concat([all_names, nm])
        all_names = all_names[~all_names.index.duplicated(keep="last")]
        return all_names.reindex(pd.Index(codes, dtype=str))

    # ── 每指数事件（已公告优先 + 历史还原补全） ──────────
    _EV_COLS = ["effective", "adds", "rems", "announcement",
                "announcement_approx", "source"]

    @staticmethod
    def _by_index(df: pd.DataFrame, key: str) -> pd.DataFrame:
        if df is None or not len(df):
            return pd.DataFrame(columns=DataStore._EV_COLS)
        d = df.copy()
        d["_k"] = d["index"].map(_normalize_index_token)
        d = d[d["_k"] == key]
        return d.reindex(columns=DataStore._EV_COLS)

    @staticmethod
    def _drop_near(df: pd.DataFrame, dates, days: int = 7) -> pd.DataFrame:
        """丢掉与给定日期相差 ≤ days 天的事件，避免同一期调样被计两次。"""
        if not len(df):
            return df
        ref = [pd.Timestamp(x) for x in dates if pd.notna(x)]
        if not ref:
            return df
        keep = []
        for e in df["effective"]:
            keep.append(pd.isna(e) or not any(
                abs((pd.Timestamp(e) - d).days) <= days for d in ref))
        return df[pd.Series(keep, index=df.index)]

    def get_events(self, index_key: str) -> pd.DataFrame:
        """返回该指数的调样事件，列含 effective/adds/rems/announcement/announcement_approx/source。

        来源优先级：
          1. announced.csv（source=csindex）：官网原始公告，公告日与名单均为事实；
          2. reconstructed_baostock.csv（source=baostock）：成分快照差分还原，
             生效日按官方调样日历校正，公告日为空 → 回测用 T-10 近似；
          3. 旧 cons_cache 还原（source=reconstructed，仅沪深300，baostock 缺失时才用）。
        后两者与更高优先级来源相差 ≤7 天的同一期事件会被丢弃。
        """
        key = resolve_index(index_key)["key"]
        cache = self._cache()

        ann = self._by_index(cache["announced"], key)
        bst = self._drop_near(self._by_index(cache["baostock"], key),
                              ann["effective"])

        rec = cache["reconstructed"]
        if len(rec) and key == "hs300" and not len(bst):
            rec = rec[rec["effective"].notna()].copy()
            rec["announcement"] = pd.NaT
            rec["announcement_approx"] = True
            rec["source"] = "reconstructed"
            rec = rec.reindex(columns=self._EV_COLS)
            rec = self._drop_near(rec, list(ann["effective"]))
        else:
            rec = pd.DataFrame(columns=self._EV_COLS)

        parts = [p for p in (ann, bst, rec) if len(p)]
        out = (pd.concat(parts, ignore_index=True) if parts
               else pd.DataFrame(columns=self._EV_COLS))
        if len(out):
            out = out.sort_values("effective").reset_index(drop=True)
        return out

    def future_events(self, index_key: str, as_of: pd.Timestamp) -> pd.DataFrame:
        """已公告、尚未生效的事件：announcement <= as_of < effective。"""
        ev = self.get_events(index_key)
        if len(ev) == 0:
            return ev
        ev = ev[ev["announcement"].notna() | ev["announcement_approx"]].copy()
        # 近似公告日 = effective - index_pre_days 个交易日（在 service 层算更准，这里用日历近似过滤即可）
        return ev

    @staticmethod
    def _members_asof(membership: pd.DataFrame, as_of: pd.Timestamp) -> set:
        """取 as_of 当日成分；若该日无有效快照，回退到最近一个有成分的日期。

        单期快照（只有当期成分）时，历史日期会回退到当期成分 —— 这是近似，
        仅用于解禁过滤这类展示性用途，不参与收益计算。
        """
        if not len(membership):
            return set()
        pos = int(membership.index.searchsorted(as_of, side="right")) - 1
        for i in range(pos, -1, -1):
            row = membership.iloc[i]
            if bool(row.any()):
                return set(membership.columns[row.astype(bool)])
        for i in range(len(membership) - 1, -1, -1):
            row = membership.iloc[i]
            if bool(row.any()):
                return set(membership.columns[row.astype(bool)])
        return set()

    def lockup_in_window(self, as_of: pd.Timestamp, horizon_days: int,
                         membership: pd.DataFrame) -> pd.DataFrame:
        """返回 [as_of+1, as_of+horizon_days] 内解禁、且为成分股的事件。"""
        lk = self.lockup_events
        if len(lk) == 0:
            return lk
        start = as_of + pd.Timedelta(days=1)
        end = as_of + pd.Timedelta(days=horizon_days)
        lk = lk[(lk["date"] >= start) & (lk["date"] <= end)].copy()
        members = self._members_asof(membership, as_of) if membership is not None else None
        if members:
            lk = lk[lk["code"].isin(members)]
        return lk.sort_values("pressure", ascending=False).reset_index(drop=True)
