# -*- coding: utf-8 -*-
"""用 baostock 的历史时点成分还原沪深300/中证500 的历次定期调样名单。

为什么不用中证官网：官网按 IP 限流（WAF 403），补齐 2020-2024 名单会长时间阻塞。
baostock 免费提供「按日期查询历史成分」（每周更新），相邻快照差分即得调入/调出名单，
不消耗 iFinD 额度。

日期口径（关键）：
- 中证公告写「于 YYYY-MM-DD 收市后生效」= 旧成分在 D 日收盘仍有效，D 之后换新。
  其中 D 固定为「6 月 / 12 月的第二个星期五」（2024-12-13、2025-06-13、2025-12-12、
  2026-06-12 均已与本项目抓到的官网公告逐条核对一致）。
- baostock 早期快照的 updateDate 有滞后（2021-06 的实际调整要到 2021-07 才反映出来，
  2022-12 的到 2023-03 才反映）。故不能直接用快照差分日期当生效日：
  先用快照差分得到「真实名单」，再把名单按单调顺序对齐到官方调样日历上。

输出：
1. data/rebalance/reconstructed_baostock.csv
   index, announcement_date(空), effective_date, adds, rems, announcement_approx,
   source, n_adds, n_rems, note
2. data/constituents/pit_hs300.csv / pit_zz500.csv
   按「官方生效日」写入时点成分快照（同名日期以已有文件为准），形成 PIT 成分矩阵。
3. data/rebalance/baostock_snapshots/{key}.csv.gz
   原始周快照缓存，便于反复重跑而不必重新联网。

用法：
    python -m forced_flow_system.tools.build_pit_baostock
    python -m forced_flow_system.tools.build_pit_baostock --refresh --min-adds 3
"""
from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd

from forced_flow_system.app.config import pick_data_root

DATA = Path(pick_data_root())
REB_DIR = DATA / "rebalance"
CONS_DIR = DATA / "constituents"
SNAP_DIR = REB_DIR / "baostock_snapshots"

INDEX_FUNCS = {"hs300": "query_hs300_stocks", "zz500": "query_zz500_stocks"}
SKIP_PENALTY = 200.0  # 对齐时「跳过一期」的代价（约等于错配 200 天），仅在该期缺失时触发


def _prev_trading_day(cal: pd.DatetimeIndex, d: pd.Timestamp) -> pd.Timestamp:
    pos = int(cal.searchsorted(pd.Timestamp(d), side="left")) - 1
    return cal[max(0, pos)]


def _query(bs, func, d: str) -> tuple[pd.Timestamp | None, dict[str, str]]:
    rs = func(d)
    if rs.error_code != "0":
        raise RuntimeError(f"{d} 查询失败：{rs.error_code} {rs.error_msg}")
    rows = []
    while rs.next():
        rows.append(rs.get_row_data())
    if not rows:
        return None, {}
    asof = pd.Timestamp(rows[0][0])
    snap = {}
    for r in rows:
        snap[str(r[1]).split(".")[-1].zfill(6)] = str(r[2])
    return asof, snap


# ── 官方调样日历 ──────────────────────────────────────────
def schedule_dates(cal: pd.DatetimeIndex, y0: int, y1: int) -> list[pd.Timestamp]:
    """定期调样生效日。

    以官网公告原文为准（2020-06 期与 2021-06 期已核对）：
    - 2020 年及以前：6 月/12 月第二个星期五的**下一交易日**（2020-06-15 为周一）；
    - 2021 年起：6 月/12 月第二个星期五**当天收市后生效**（2021-06-11、2024-12-13 等）。
    """
    out = []
    for y in range(y0, y1 + 1):
        for m in (6, 12):
            fridays = [d for d in pd.date_range(f"{y}-{m:02d}-01", periods=21)
                       if d.weekday() == 4]
            d = fridays[1]
            if y <= 2020:
                nxt = int(cal.searchsorted(d, side="right"))
                d = cal[min(nxt, len(cal) - 1)]
            elif d not in cal:                   # 极少见：第二个周五恰逢休市
                d = _prev_trading_day(cal, d + pd.Timedelta(days=1))
            out.append(d)
    return sorted(out)


# ── 快照差分 → 变化点 ────────────────────────────────────
def _transitions(snaps: dict) -> list[dict]:
    ordered = sorted(snaps)
    out = []
    for i in range(1, len(ordered)):
        prev, cur = snaps[ordered[i - 1]], snaps[ordered[i]]
        adds = sorted(set(cur) - set(prev))
        rems = sorted(set(prev) - set(cur))
        if not adds and not rems:
            continue
        out.append({"detected": ordered[i], "adds": adds, "rems": rems})
    return out


def _align(det: list[pd.Timestamp], sched: list[pd.Timestamp]) -> dict[int, pd.Timestamp]:
    """把变化点单调对齐到官方调样日历（DP，允许任一方跳过）。返回 {det_idx: sched_date}。"""
    n, m = len(det), len(sched)
    inf = float("inf")
    cost = [[inf] * (m + 1) for _ in range(n + 1)]
    back = [[None] * (m + 1) for _ in range(n + 1)]
    cost[0][0] = 0.0
    for i in range(n + 1):
        for j in range(m + 1):
            c = cost[i][j]
            if c == inf:
                continue
            if i < n and j < m:
                d = abs((det[i] - sched[j]).days) + c
                if d < cost[i + 1][j + 1]:
                    cost[i + 1][j + 1], back[i + 1][j + 1] = d, "m"
            if i < n and c + SKIP_PENALTY < cost[i + 1][j]:
                cost[i + 1][j], back[i + 1][j] = c + SKIP_PENALTY, "d"
            if j < m and c + SKIP_PENALTY < cost[i][j + 1]:
                cost[i][j + 1], back[i][j + 1] = c + SKIP_PENALTY, "s"
    out = {}
    i, j = n, m
    while i > 0 or j > 0:
        step = back[i][j]
        if step == "m":
            out[i - 1] = sched[j - 1]
            i, j = i - 1, j - 1
        elif step == "d":
            i -= 1
        else:
            j -= 1
    return out


# ── 缓存 ─────────────────────────────────────────────────
def _cache_path(key: str) -> Path:
    return SNAP_DIR / f"{key}.csv.gz"


def _load_cache(key: str) -> dict:
    p = _cache_path(key)
    if not p.exists():
        return {}
    df = pd.read_csv(p, dtype={"code": str})
    df["code"] = df["code"].str.zfill(6)
    return {pd.Timestamp(a): dict(zip(g["code"], g["name"]))
            for a, g in df.groupby("asof")}


def _save_cache(key: str, snaps: dict) -> None:
    rows = []
    for asof, snap in snaps.items():
        for c, n in snap.items():
            rows.append({"asof": pd.Timestamp(asof).strftime("%Y-%m-%d"),
                         "code": c, "name": n})
    SNAP_DIR.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows).to_csv(_cache_path(key), index=False,
                              encoding="utf-8-sig", compression="gzip")


# ── 输出 ─────────────────────────────────────────────────
def _merge_pit(key: str, dated_snaps: dict) -> int:
    """把「官方生效日 → 成分快照」并入时点成分文件。"""
    rows = []
    for d, snap in sorted(dated_snaps.items()):
        for code, name in snap.items():
            rows.append({"代码": code, "名称": name,
                         "调仓日": pd.Timestamp(d).strftime("%Y-%m-%d")})
    new = pd.DataFrame(rows)
    path = CONS_DIR / f"pit_{key}.csv"
    if path.exists():
        old = pd.read_csv(path, dtype={"代码": str})
        old["代码"] = old["代码"].str.zfill(6)
        keep = set(new["调仓日"]) - set(old["调仓日"].astype(str))
        new = new[new["调仓日"].isin(keep)]
        out = pd.concat([old, new], ignore_index=True)
    else:
        out = new
    out = (out.drop_duplicates(subset=["调仓日", "代码"])
              .sort_values(["调仓日", "代码"]))
    out.to_csv(path, index=False, encoding="utf-8-sig")
    return len(out)


def _validate(events: list[dict]) -> None:
    """与官网已抓到的公告（announced.csv）逐条比对代码级重合度。"""
    p = REB_DIR / "announced.csv"
    if not p.exists():
        return
    ann = pd.read_csv(p)
    ann["effective_date"] = ann["effective_date"].astype(str)
    print("\n=== 与官网公告核对（csindex）===")
    ok = 0
    for e in events:
        sub = ann[(ann["index"] == e["index"]) &
                  (ann["effective_date"] == e["effective_date"])]
        if not len(sub):
            continue
        row = sub.iloc[0]

        def _s(x):
            return [c for c in str(x).split(",") if c.strip()]
        a_cs, r_cs = set(_s(row["adds"])), set(_s(row["rems"]))
        a_bs, r_bs = set(e["adds"]), set(e["rems"])
        same = (a_cs == a_bs) and (r_cs == r_bs)
        ok += int(same)
        print(f"  {e['index']} {e['effective_date']}: "
              f"官网 {len(a_cs)}/{len(r_cs)} vs baostock {len(a_bs)}/{len(r_bs)} "
              f"→ 交集 调入{len(a_cs & a_bs)} 调出{len(r_cs & r_bs)} "
              f"{'完全一致' if same else '有差异'}")
    if ok:
        print(f"  完全一致 {ok} 期")


def build(start: str = "2019-12-01", end: str | None = None, min_adds: int = 3,
          write_pit: bool = True, refresh: bool = False, verbose: bool = True):
    import baostock as bs

    lg = bs.login()
    if lg.error_code != "0":
        raise RuntimeError(f"baostock 登录失败：{lg.error_msg}")
    try:
        today = pd.Timestamp.today().normalize()
        end_ts = pd.Timestamp(end) if end else today
        rs = bs.query_trade_dates(start_date=start, end_date=end_ts.strftime("%Y-%m-%d"))
        cal_rows = []
        while rs.error_code == "0" and rs.next():
            cal_rows.append(rs.get_row_data())
        cal = pd.DatetimeIndex([r[0] for r in cal_rows if r[1] == "1"])
        if verbose:
            print(f"交易日历 {cal.min().date()} ~ {cal.max().date()}，{len(cal)} 天")

        mondays = pd.date_range(start, end_ts, freq="W-MON")
        sched = schedule_dates(cal, pd.Timestamp(start).year, end_ts.year)
        all_events: list[dict] = []

        for key, fname in INDEX_FUNCS.items():
            snaps = {} if refresh else _load_cache(key)
            if not snaps:
                func = getattr(bs, fname)
                for i, d in enumerate(mondays, 1):
                    asof, snap = _query(bs, func, d.strftime("%Y-%m-%d"))
                    if asof is not None and asof not in snaps:
                        snaps[asof] = snap
                    if i % 25 == 0:
                        _save_cache(key, snaps)
                        if verbose:
                            print(f"  [{key}] {i}/{len(mondays)} 个周一已查，"
                                  f"快照 {len(snaps)} 个…", flush=True)
                _save_cache(key, snaps)
                if verbose:
                    print(f"[{key}] 分别查询 {len(mondays)} 个周一，命中快照 {len(snaps)} 个（已缓存）")
            elif verbose:
                print(f"[{key}] 使用缓存快照 {len(snaps)} 个")

            trans = [t for t in _transitions(snaps) if len(t["adds"]) >= min_adds]
            dropped = [t for t in _transitions(snaps) if len(t["adds"]) < min_adds]
            mapping = _align([t["detected"] for t in trans], sched)
            if verbose:
                print(f"[{key}] 变化点 {len(trans) + len(dropped)} 个，"
                      f"保留定期调样 {len(trans)} 个，剔除临时调整 {len(dropped)} 个")
            for i, t in enumerate(trans):
                eff = mapping.get(i)
                if eff is None:
                    if verbose:
                        print(f"  !! {t['detected'].date()} 无法对齐到调样日历，已丢弃")
                    continue
                lag = (t["detected"] - eff).days
                all_events.append({
                    "index": key,
                    "announcement_date": "",
                    "effective_date": eff.strftime("%Y-%m-%d"),
                    "adds": t["adds"], "rems": t["rems"],
                    "announcement_approx": True,
                    "source": "baostock",
                    "n_adds": len(t["adds"]), "n_rems": len(t["rems"]),
                    "note": f"成分快照差分，快照变化日 {t['detected'].date()}（滞后 {lag} 天）",
                })
                if verbose:
                    print(f"  {eff.date()}  调入 {len(t['adds']):3d} / 调出 {len(t['rems']):3d}"
                          f"   (快照 {t['detected'].date()}，滞后 {lag:3d} 天)")
            for t in dropped:
                if verbose:
                    print(f"  -- {t['detected'].date()} 进/出 {len(t['adds'])}/{len(t['rems'])}"
                          f" 只，视为临时调整，不纳入定期调样")

            if write_pit and mapping:
                dated = {mapping[i]: snaps[trans[i]["detected"]] for i in mapping}
                n = _merge_pit(key, dated)
                if verbose:
                    print(f"  时点成分 {CONS_DIR.name}/pit_{key}.csv：{n} 行 / "
                          f"{len(dated) + 1} 个快照")

        all_events.sort(key=lambda e: (e["index"], e["effective_date"]))
        df = pd.DataFrame(all_events)[
            ["index", "announcement_date", "effective_date", "adds", "rems",
             "announcement_approx", "source", "n_adds", "n_rems", "note"]]
        df["adds"] = df["adds"].map(",".join)
        df["rems"] = df["rems"].map(",".join)
        path = REB_DIR / "reconstructed_baostock.csv"
        REB_DIR.mkdir(parents=True, exist_ok=True)
        df.to_csv(path, index=False, encoding="utf-8-sig")
        if verbose:
            print(f"\n写入 {path.name}：{len(df)} 条事件")
        _validate(all_events)
        return all_events
    finally:
        bs.logout()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2019-12-01")
    ap.add_argument("--end", default=None)
    ap.add_argument("--min-adds", type=int, default=3,
                    help="调入只数 < 该值视为临时调整，不纳入定期调样（默认 3）")
    ap.add_argument("--no-pit", action="store_true", help="不写时点成分文件")
    ap.add_argument("--refresh", action="store_true", help="忽略快照缓存，重新联网拉取")
    args = ap.parse_args()
    build(args.start, args.end, args.min_adds, not args.no_pit, args.refresh)


if __name__ == "__main__":
    main()
