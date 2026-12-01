# -*- coding: utf-8 -*-
"""数据加载：后复权行情面板、时点成分股、基准指数。

数据全部复用 roe_factor/data 下已有缓存，不联网：
- data/prices/*.csv、data500/prices/*.csv：后复权收盘价、成交额、换手率
- data/pit_hs300.csv、data500/pit_zz500.csv：每年 5 月的时点成分股
- data/benchmark_000300_total.csv、benchmark_000905_total.csv：全收益指数
"""
from dataclasses import dataclass
from pathlib import Path
import glob
import os

import numpy as np
import pandas as pd


def _find(root: Path, *relpaths):
    """返回第一个存在的候选相对路径，都不存在返回 None。"""
    for rp in relpaths:
        p = root / rp
        if p.exists():
            return p
    return None


@dataclass
class PricePanel:
    close: pd.DataFrame
    amount: pd.DataFrame
    turn: pd.DataFrame

    @property
    def dates(self) -> pd.DatetimeIndex:
        return self.close.index

    @property
    def codes(self):
        return self.close.columns


def _read_price_dir(pdir: Path, frames: dict) -> None:
    if not pdir.is_dir():
        return
    for f in glob.glob(str(pdir / "*.csv")):
        code = os.path.basename(f)[:-4]
        if not (code.isdigit() and len(code) == 6):
            continue
        if code in frames:
            continue
        try:
            df = pd.read_csv(f, parse_dates=["日期"])
        except Exception:
            continue
        if df.empty or "日期" not in df.columns or "收盘" not in df.columns:
            continue
        df = df.set_index("日期").sort_index()
        df = df[~df.index.duplicated(keep="last")]
        frames[code] = df
    return None


def load_price_panel(data_root: str) -> PricePanel:
    """加载后复权日线面板。

    优先新布局 data_root/prices；缺失时回退旧布局 data_root/data500/prices + data_root/data/prices。
    """
    root = Path(data_root)
    frames: dict[str, pd.DataFrame] = {}
    if (root / "prices").is_dir():
        _read_price_dir(root / "prices", frames)
    else:
        _read_price_dir(root / "data500" / "prices", frames)
        _read_price_dir(root / "data" / "prices", frames)
    if not frames:
        raise FileNotFoundError(f"没有找到行情文件：{root}")

    close = pd.DataFrame({c: d["收盘"] for c, d in frames.items()}).sort_index()
    amount = pd.DataFrame({c: d["成交额"] if "成交额" in d.columns else np.nan
                           for c, d in frames.items()}).sort_index()
    turn = pd.DataFrame({c: d["换手率"] if "换手率" in d.columns else np.nan
                         for c, d in frames.items()}).sort_index()

    close = close.apply(pd.to_numeric, errors="coerce").astype(float)
    amount = amount.apply(pd.to_numeric, errors="coerce").astype(float)
    turn = turn.apply(pd.to_numeric, errors="coerce").astype(float)

    # 去掉全空列，价格必须为正
    close = close.loc[:, close.notna().any()]
    close = close.where(close > 0)
    amount = amount.reindex(columns=close.columns)
    turn = turn.reindex(columns=close.columns)
    return PricePanel(close=close, amount=amount, turn=turn)


def load_universe(data_root: str, close: pd.DataFrame,
                  universe: str = "csi800") -> tuple[pd.DataFrame, pd.Series]:
    """构建逐日时点成分股矩阵。

    只使用每年 5 月的公开快照，向后延用到下一个快照，避免"用今天的成分股回测历史"。
    返回 (membership, names)：
    - membership: 日期 × 代码 的 bool 矩阵
    - names: 代码 → 最新名称
    """
    root = Path(data_root)
    parts = []
    if universe in ("csi800", "csi300"):
        p_hs = _find(root, "constituents/pit_hs300.csv", "data/pit_hs300.csv")
        if p_hs is None:
            raise FileNotFoundError("缺少 pit_hs300.csv（成分股时点快照）")
        hs = pd.read_csv(p_hs, dtype={"代码": str})
        hs["代码"] = hs["代码"].str.zfill(6)
        parts.append(hs)
    if universe in ("csi800", "csi500"):
        p_zz = _find(root, "constituents/pit_zz500.csv", "data500/pit_zz500.csv")
        if p_zz is None:
            raise FileNotFoundError("缺少 pit_zz500.csv（成分股时点快照）")
        zz = pd.read_csv(p_zz, dtype={"代码": str})
        zz["代码"] = zz["代码"].str.zfill(6)
        parts.append(zz)
    if universe == "csi1000":
        p_zz1 = _find(root, "constituents/pit_zz1000.csv", "data1000/pit_zz1000.csv")
        if p_zz1 is None:
            raise FileNotFoundError("缺少 pit_zz1000.csv（成分股时点快照）")
        zz1 = pd.read_csv(p_zz1, dtype={"代码": str})
        zz1["代码"] = zz1["代码"].str.zfill(6)
        parts.append(zz1)
    if not parts:
        raise ValueError(f"未知股票池：{universe}")

    snap = pd.concat(parts, ignore_index=True)
    snap["调仓日"] = pd.to_datetime(snap["调仓日"])
    snap = snap[snap["代码"].isin(close.columns)].copy()

    membership = pd.DataFrame(False, index=close.index, columns=close.columns)
    for d, g in snap.groupby("调仓日"):
        codes = g["代码"].unique()
        future = membership.index >= d
        # 每个快照覆盖其后的所有日期：先清空，再写入当期的成分股，
        # 这样被调出的股票不会一直留在池子里。
        membership.loc[future, :] = False
        membership.loc[future, codes] = True

    names = (snap.sort_values("调仓日")
             .drop_duplicates("代码", keep="last")
             .set_index("代码")["名称"])
    return membership, names


def load_benchmarks(data_root: str, dates: pd.DatetimeIndex) -> pd.DataFrame:
    """加载沪深300 / 中证500 全收益，并对齐到交易日。"""
    root = Path(data_root)
    out = {}
    for key, fn in [("hs300", "benchmark_000300_total.csv"),
                    ("zz500", "benchmark_000905_total.csv"),
                    ("zz1000", "benchmark_000852_total.csv")]:
        p = _find(root, f"benchmarks/{fn}", f"data/{fn}")
        if p is None:
            continue
        s = (pd.read_csv(p, parse_dates=["日期"])
             .set_index("日期")["收盘"].astype(float).sort_index())
        out[key] = s
    if not out:
        return pd.DataFrame(index=dates)
    df = pd.DataFrame(out).reindex(dates).ffill().bfill()
    return df


def load_price_matrix(data_root: str) -> PricePanel:
    """兼容旧命名。"""
    return load_price_panel(data_root)
