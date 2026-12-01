# -*- coding: utf-8 -*-
"""中证指数公司「指数调样」公告抓取与名单解析。

数据链路（全部为公开事实，无需 iFinD 额度）：
    公告列表 API  -> 公告ID + 真实公告日
    公告详情 API  -> 正文（含真实生效日）+ 附件 PDF 链接
    附件 PDF      -> 调出/调入名单（代码+名称）

输出：data/rebalance/announced.csv
    列：index, announcement_date, effective_date, adds, rems, announcement_approx, source,
        title, announcement_id, n_adds, n_rems
    adds/rems 为逗号分隔的 6 位代码；source 固定 "csindex"（官网原始公告）。

用法：
    python -m forced_flow_system.tools.csindex_rebalance --pages 20
    python -m forced_flow_system.tools.csindex_rebalance --since 2020-01-01 --dump-raw
"""
from __future__ import annotations

import argparse
import io
import json
import re
import time
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import pandas as pd
import requests

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")
BASE = "https://www.csindex.com.cn/csindex-home"
URL_LIST = f"{BASE}/announcement/queryAnnouncementByVo"
URL_DETAIL = f"{BASE}/announcement/queryAnnouncementById"
HEADERS = {"User-Agent": UA,
           "Referer": "https://www.csindex.com.cn/zh-CN/about/newsCenter"}

# 指数名称（PDF/公告里的写法）→ 内部键
INDEX_ALIASES = {
    "hs300": ["沪深300", "沪深 300", "H300"],
    "zz500": ["中证500", "中证 500"],
    "zz1000": ["中证1000", "中证 1000"],
}

from forced_flow_system.app.config import pick_data_root

OUT_DIR = Path(pick_data_root()) / "rebalance"


def is_target_announcement(title: str) -> bool:
    """只保留沪深300/中证500/中证1000 的定期调样公告，避免无谓请求（也避免触发 WAF）。"""
    t = str(title or "").replace(" ", "")
    if not any(k in t for k in ("沪深300", "中证500", "中证1000")):
        return False
    if "精明" in t or "临时" in t:      # 沪深300精明是另一条指数；临时调整不在定期调样范围
        return False
    return ("定期调整" in t) or ("样本" in t)


# ── HTTP ──────────────────────────────────────────────────
def _session() -> requests.Session:
    s = requests.Session()
    s.headers.update(HEADERS)
    return s


def list_rebalance_announcements(sess, page: int = 1, rows: int = 100) -> list[dict]:
    """拉一页「指数调样」公告（POST 分页接口，按 theme 过滤）。"""
    payload = {
        "lang": "cn",
        "classlist": [],
        "indexlist": [],
        "page": {"desc": "", "key": "", "page": page, "rows": rows},
        "related_topics": ["index_rebalance"],
        "typelist": ["announcement"],
    }
    r = sess.post(URL_LIST, json=payload, timeout=40)
    r.raise_for_status()
    d = r.json()
    if str(d.get("code")) != "200":
        return []
    data = d.get("data")
    items = data if isinstance(data, list) else (data or {}).get("list") or []
    return [it for it in items if str(it.get("theme")) == "指数调样"]


def get_detail(sess, ann_id: int, retries: int = 4, backoff: float = 90.0) -> dict:
    """取公告详情。命中 WAF 403 时长时间退避后重试（该站限流按 IP，冷却后恢复）。"""
    last_err = None
    for attempt in range(retries):
        try:
            r = sess.get(URL_DETAIL, params={"id": ann_id, "lang": "cn"}, timeout=40)
            if r.status_code == 403:
                last_err = "HTTP 403（WAF 限流）"
                if attempt < retries - 1:
                    print(f"    403 限流，等待 {int(backoff)}s 后重试…")
                    time.sleep(backoff)
                    backoff *= 1.5
                    continue
                raise RuntimeError(last_err)
            r.raise_for_status()
            d = r.json()
            return (d.get("data") or {}) if str(d.get("code")) == "200" else {}
        except RuntimeError:
            raise
        except Exception as e:
            last_err = f"{type(e).__name__}: {e}"
            if attempt < retries - 1:
                time.sleep(min(backoff, 60))
            else:
                raise
    raise RuntimeError(str(last_err))


# ── 文本解析 ──────────────────────────────────────────────
_CN_NUM = "〇一二三四五六七八九"


def parse_effective_date(text: str) -> date | None:
    """从正文解析生效日。

    官网不同年份措辞不一，逐个兼容：
      「于YYYY年M月D日收市后生效」（2025+）
      「于YYYY年M月D日收盘后生效」（2021-2024）
      「定于YYYY年M月D日调整」（2020）
      「自YYYY年M月D日（起）生效」
    """
    pats = [
        r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日\s*收市后(?:正式)?生效",
        r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日\s*收盘后(?:正式)?生效",
        r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日\s*(?:调整|起生效|实施)",
        r"自\s*(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日",
    ]
    for pat in pats:
        m = re.search(pat, text)
        if m:
            y, mo, dd = map(int, m.groups())
            try:
                return date(y, mo, dd)
            except ValueError:
                continue
    return None


_UNKNOWN_SECTION = "__unknown__"


def _norm_index_name(line: str) -> str | None:
    """识别章节标题属于哪个指数。

    返回：
      - 指数键（hs300/zz500/zz1000）：关注章节
      - "__unknown__"：是章节标题但不在关注范围（如中证A500、备选名单），需停止归集
      - None：不是章节标题
    """
    compact = re.sub(r"\s+", "", line)
    if "名单" not in compact:
        return None
    if "调整名单" not in compact and "备选" not in compact:
        return None
    if "备选" in compact:
        return _UNKNOWN_SECTION  # 备选名单不在主策略范围
    for key, names in INDEX_ALIASES.items():
        for nm in names:
            if re.sub(r"\s+", "", nm) in compact:
                return key
    return _UNKNOWN_SECTION  # 其它指数（A50/A100/A500 等）


_CODE_RE = re.compile(r"(?<!\d)(\d{6})(?!\d)")


def _split_code_name_pairs(line: str) -> list[tuple[str, str]]:
    """把一行拆成若干 (code, name)。名称可能含空格（如「万科 A」）。"""
    codes = list(_CODE_RE.finditer(line))
    if not codes:
        return []
    out = []
    for i, m in enumerate(codes):
        end = codes[i + 1].start() if i + 1 < len(codes) else len(line)
        name = line[m.end():end].strip()
        name = re.sub(r"\s+", " ", name)
        out.append((m.group(1), name))
    return out


def parse_rebalance_pdf(pdf_bytes: bytes) -> dict[str, dict]:
    """解析「部分指数样本调整名单」PDF。

    版式为两列：调出名单 | 调入名单，每行 [out_code out_name in_code in_name]。
    返回 {index_key: {"adds": [(code,name)...], "rems": [(code,name)...]}}。
    """
    from pypdf import PdfReader

    rd = PdfReader(io.BytesIO(pdf_bytes))
    lines: list[str] = []
    for pg in rd.pages:
        lines.extend((pg.extract_text() or "").splitlines())
    return _parse_lines(lines)


def parse_rebalance_html(html: str) -> dict[str, dict]:
    """解析公告正文 HTML 表格中的调整名单（2020-2024 版式，无附件 PDF）。

    把每个 <tr> 转成一行、每个单元格用空格分隔，之后复用与 PDF 相同的两列解析。
    """
    import html as _html

    t = str(html or "")
    # 单元格之间用空格，行之间用换行；不要在 </p> 处断行（否则每格会被拆成独立行）
    t = re.sub(r"(?i)</t[dh]>\s*<t[dh][^>]*>", " ", t)
    t = re.sub(r"(?i)</tr\s*>", "\n", t)
    t = re.sub(r"(?i)<br\s*/?>", "\n", t)
    t = re.sub(r"<[^>]+>", " ", t)
    t = _html.unescape(t).replace("\xa0", " ")
    # 让「…名单：」这类章节标题独立成行
    t = re.sub(r"(名单\s*[：:]?)", r"\1\n", t)
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in t.splitlines()]
    return _parse_lines([ln for ln in lines if ln])


def _parse_lines(lines) -> dict[str, dict]:
    """按「调出名单 | 调入名单」两列版式解析若干文本行。"""
    result: dict[str, dict] = {}
    cur: str | None = None

    for raw_line in lines:
        line = str(raw_line).strip()
        if not line:
            continue
        # 章节切换
        new_idx = _norm_index_name(line)
        if new_idx is not None:
            if new_idx == _UNKNOWN_SECTION:
                cur = None
            else:
                cur = new_idx
                result.setdefault(cur, {"adds": [], "rems": []})
            continue
        if cur is None:
            continue
        if "证券代码" in line or "证券名称" in line or "股票代码" in line \
                or "股票名称" in line or "调出名单" in line or "调入名单" in line:
            continue
        pairs = _split_code_name_pairs(line)
        if not pairs:
            continue
        if len(pairs) >= 2:
            # 左=调出，右=调入
            result[cur]["rems"].append(pairs[0])
            result[cur]["adds"].append(pairs[1])
        elif len(pairs) == 1:
            # 单列（极少数版式）：无法判定左右，记到 adds 并留痕
            result[cur]["adds"].append(pairs[0])

    for k in result:
        result[k]["adds"] = _dedup(result[k]["adds"])
        result[k]["rems"] = _dedup(result[k]["rems"])
    return result


def _dedup(pairs: list[tuple[str, str]]) -> list[tuple[str, str]]:
    seen, out = set(), []
    for c, n in pairs:
        if c in seen:
            continue
        seen.add(c)
        out.append((c, n))
    return out


def count_from_body(text: str) -> dict[str, int]:
    """正文里的「沪深300指数更换30只样本」→ {key: 30}，用于校验 PDF 解析正确性。"""
    out = {}
    for key, names in INDEX_ALIASES.items():
        for nm in names:
            nm_c = re.sub(r"\s+", "", nm)
            m = re.search(re.escape(nm_c) + r"\s*指数更换\s*(\d+)\s*只样本",
                          re.sub(r"\s+", "", text))
            if m:
                out[key] = int(m.group(1))
                break
    return out


# ── 主流程 ────────────────────────────────────────────────
@dataclass
class Event:
    index: str
    announcement_date: str
    effective_date: str
    adds: list[str] = field(default_factory=list)
    rems: list[str] = field(default_factory=list)
    adds_names: list[str] = field(default_factory=list)
    rems_names: list[str] = field(default_factory=list)
    title: str = ""
    announcement_id: int = 0
    body_counts: dict = field(default_factory=dict)


def collect(since: str = "2020-01-01", max_pages: int = 30,
            sleep: float = 0.4, verbose: bool = True) -> tuple[list[Event], list[dict]]:
    sess = _session()
    events: list[Event] = []
    log: list[dict] = []
    seen_ids: set[int] = set()
    stop = False

    for page in range(1, max_pages + 1):
        try:
            items = list_rebalance_announcements(sess, page=page, rows=100)
        except Exception as e:
            log.append({"page": page, "error": f"{type(e).__name__}: {e}"})
            break
        if not items:
            break
        new_on_page = 0
        for it in items:
            aid = it.get("id")
            pub = str(it.get("publishDate") or "")
            if aid in seen_ids:
                continue
            seen_ids.add(aid)
            new_on_page += 1
            if pub and pub < since:
                stop = True
                break
            # 先按标题过滤，只对目标公告取详情（大幅减少请求、避免 WAF 限流）
            if not is_target_announcement(it.get("title")):
                continue
            if verbose:
                print(f"  [{page}] {pub} id={aid} {str(it.get('title'))[:48]}")
            rec = {"id": aid, "publishDate": pub, "title": it.get("title")}
            try:
                det = get_detail(sess, aid)
            except Exception as e:
                rec["error"] = f"detail {type(e).__name__}: {e}"
                log.append(rec)
                continue
            try:
                evs, rec = _events_from_detail(sess, det, pub, aid,
                                               str(it.get("title") or ""))
            except Exception as e:
                rec["error"] = f"parse {type(e).__name__}: {e}"
                log.append(rec)
                continue
            log.append(rec)
            events.extend(evs)
            time.sleep(sleep)
        if stop or new_on_page == 0:
            break
    events.sort(key=lambda e: (e.effective_date, e.index))
    return events, log


def write_csv(events: list[Event], out_dir: Path = OUT_DIR) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    p = out_dir / "announced.csv"
    import csv
    with p.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["index", "announcement_date", "effective_date", "adds", "rems",
                    "announcement_approx", "source", "title", "announcement_id",
                    "n_adds", "n_rems"])
        for e in events:
            w.writerow([e.index, e.announcement_date, e.effective_date,
                        ",".join(e.adds), ",".join(e.rems),
                        "False", "csindex", e.title, e.announcement_id,
                        len(e.adds), len(e.rems)])
    return p


def write_names(events: list[Event], out_dir: Path = OUT_DIR) -> Path:
    """代码→名称映射（来自公告 PDF，附带最新名称）。

    与已有文件合并：只补新增代码，不丢掉此前抓到的名称。
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    p = out_dir / "stock_names_csindex.csv"
    names: dict[str, str] = {}
    if p.exists():
        try:
            old = pd.read_csv(p, dtype=str).fillna("")
            for _, r in old.iterrows():
                c = str(r["代码"]).zfill(6)
                if str(r["名称"]).strip():
                    names[c] = str(r["名称"]).strip()
        except Exception:
            pass
    for e in events:
        for c, n in zip(e.adds, e.adds_names):
            if n:
                names[c] = n
        for c, n in zip(e.rems, e.rems_names):
            if n:
                names.setdefault(c, n)
    import csv
    with p.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["代码", "名称"])
        for c in sorted(names):
            w.writerow([c, names[c]])
    return p


def merge_existing(events: list[Event], path: Path) -> list[Event]:
    """把本次抓到的结果与已有 announced.csv 合并（按 index+effective 去重）。

    合并优先级：本次抓到的 csindex 记录 > 已有 csindex 记录 > reconstructed 记录。
    这样即便某次运行被 WAF 打断，也不会丢掉此前已经拿到的期次。
    """
    if not path.exists():
        return events
    try:
        old = pd.read_csv(path, dtype=str).fillna("")
    except FileNotFoundError:
        return events
    except Exception as e:
        print(f"  合并已有序次失败（不影响本次结果）：{type(e).__name__}: {e}")
        return events

    got = {(e.index, e.effective_date): e for e in events}
    for _, r in old.iterrows():
        key = (str(r["index"]), str(r["effective_date"]))
        if key in got:
            continue
        adds = [c for c in str(r["adds"]).split(",") if c.strip()]
        rems = [c for c in str(r["rems"]).split(",") if c.strip()]
        if not adds and not rems:
            continue
        got[key] = Event(
            index=str(r["index"]),
            announcement_date=str(r["announcement_date"]),
            effective_date=str(r["effective_date"]),
            adds=adds, rems=rems,
            adds_names=[""] * len(adds), rems_names=[""] * len(rems),
            title=str(r.get("title", "")),
            announcement_id=int(float(r["announcement_id"])) if str(r.get("announcement_id", "")).strip() else 0,
        )
    out = sorted(got.values(), key=lambda e: (e.effective_date, e.index))
    return out


def retry_failed(sleep: float = 4.0, only_periodic: bool = True) -> None:
    """补抓 fetch_log.json 中因 WAF 失败的那几条公告详情。

    只重新请求失败项（通常个位数），不重新遍历列表，避免再次触发整站限流。
    抓到的记录按 index+effective 合并进 announced.csv，并回写 fetch_log.json。
    """
    logp = OUT_DIR / "fetch_log.json"
    if not logp.exists():
        print("没有 fetch_log.json，无法定位失败项；请先跑一次全量抓取")
        return
    data = json.loads(logp.read_text(encoding="utf-8"))
    failed = [r for r in data if r.get("error")]
    print(f"待补公告 {len(failed)} 条")
    if not failed:
        return

    sess = _session()
    events: list[Event] = []
    updated: dict[int, dict] = {}
    for r in failed:
        aid = int(r["id"])
        pub = str(r.get("publishDate") or "")
        title = str(r.get("title") or "")
        print(f"  重试 id={aid} {pub} {title[:40]}", flush=True)
        try:
            det = get_detail(sess, aid)
        except Exception as e:
            print(f"    仍失败：{type(e).__name__}: {e}")
            continue
        evs, rec = _events_from_detail(sess, det, pub, aid, title)
        updated[aid] = rec
        print(f"    生效 {rec.get('effective') or '-'}  解析 {rec.get('parsed_indexes')}")
        events.extend(evs)
        time.sleep(sleep)

    if only_periodic and events:
        keep, drop = [], []
        for e in events:
            (keep if pd.Timestamp(e.effective_date).month in (6, 12) else drop).append(e)
        for e in drop:
            print(f"    跳过非定期调整：{e.effective_date} {e.index} 调入 {len(e.adds)}")
        events = keep

    p = OUT_DIR / "announced.csv"
    merged = merge_existing(events, p)
    write_csv(merged)
    write_names(merged)
    data = [updated.get(int(r["id"]), r) for r in data]
    logp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n本次补到事件 {len(events)} 条；announced.csv 现 {len(merged)} 条")


def _wait_until_available(max_minutes: float, probe_id: int = 3006324,
                          interval: float = 300.0) -> None:
    """轮询等待 WAF 限流解除（默认每 5 分钟探一次）。"""
    sess = _session()
    deadline = time.time() + max_minutes * 60
    attempt = 0
    while time.time() < deadline:
        attempt += 1
        try:
            r = sess.get(URL_DETAIL, params={"id": probe_id, "lang": "cn"}, timeout=30)
            if r.status_code == 200 and "json" in r.headers.get("content-type", ""):
                print(f"WAF 已放行（第 {attempt} 次探测），开始抓取")
                return
            print(f"[{time.strftime('%H:%M:%S')}] 仍被限流（HTTP {r.status_code}），"
                  f"{int(interval // 60)} 分钟后重试")
        except Exception as e:
            print(f"[{time.strftime('%H:%M:%S')}] 探测异常 {type(e).__name__}，稍后重试")
        time.sleep(min(interval, max(1.0, deadline - time.time())))
    print("等待超时，仍按当前状态尝试抓取")


def _events_from_detail(sess, det: dict, pub: str, aid: int, title: str,
                        sleep: float = 0.0) -> tuple[list[Event], dict]:
    """把公告详情 JSON 解析成事件列表 + 一条日志记录。

    collect()（全量抓取）与 retry_failed()（补抓失败项）共用，保证口径一致。
    """
    content = det.get("content") or ""
    plain = re.sub(r"<[^>]+>", "", content)
    plain = plain.replace("&nbsp;", " ").replace("&amp;", "&")
    eff = parse_effective_date(plain)
    counts = count_from_body(plain)
    rec = {"id": aid, "publishDate": pub, "title": title,
           "effective": str(eff) if eff else None, "body_counts": counts}

    encs = det.get("enclosureList") or []
    pdf_enc = [e for e in encs if "调整名单" in str(e.get("fileName", ""))
               or str(e.get("fileUrl", "")).lower().endswith(".pdf")]
    parsed: dict[str, dict] = {}
    if pdf_enc:
        url = pdf_enc[0].get("fileUrl")
        try:
            pr = sess.get(url, timeout=60)
            pr.raise_for_status()
            if pr.content[:4] == b"%PDF":
                parsed = parse_rebalance_pdf(pr.content)
                rec["pdf"] = url
            else:
                # 附件有时是 xlsx（PK 开头），交给正文解析，避免 pypdf 刷 invalid header 报错
                rec["pdf_error"] = "附件非 PDF（可能为 xlsx），改用正文解析"
        except Exception as e:
            rec["pdf_error"] = f"{type(e).__name__}: {e}"
    if not parsed:
        # 2020-2024 版式：名单直接排在正文 HTML 表格里，没有 PDF 附件
        parsed = parse_rebalance_html(content)
        if parsed:
            rec["parsed_from"] = "html"
    if parsed:
        rec["parsed_from"] = rec.get("parsed_from") or "pdf"
    rec["parsed_indexes"] = {k: {"n_adds": len(v["adds"]), "n_rems": len(v["rems"])}
                             for k, v in parsed.items()}

    events: list[Event] = []
    if not eff:
        rec["skipped"] = "无生效日"
        return events, rec
    for key, data in parsed.items():
        # 名单为空的多为「临时调整/不实施」类公告，不构成主策略事件
        if not data["adds"] and not data["rems"]:
            continue
        events.append(Event(
            index=key,
            announcement_date=pub,
            effective_date=str(eff),
            adds=[c for c, _ in data["adds"]],
            rems=[c for c, _ in data["rems"]],
            adds_names=[n for _, n in data["adds"]],
            rems_names=[n for _, n in data["rems"]],
            title=str(det.get("title") or title or ""),
            announcement_id=aid,
            body_counts=counts,
        ))
    return events, rec


def run_collect(since: str = "2020-01-01", max_pages: int = 30,
                sleep: float = 3.0, no_merge: bool = False) -> None:
    """in-process 入口（桌面 GUI 调用）：复刻 main 的单次抓取流程，不经 argparse。"""
    print(f"抓取「指数调样」公告，起始 {since}，最多 {max_pages} 页")
    events, log = collect(since=since, max_pages=max_pages, sleep=sleep)
    print(f"\n公告记录 {len(log)} 条，解析出事件 {len(events)} 条")

    print("\n=== 只数校验（PDF 解析 vs 正文声明）===")
    bad = 0
    for e in events:
        exp = e.body_counts.get(e.index)
        got = len(e.adds)
        flag = ""
        if exp is not None and got != exp:
            flag = f"  <-- 不符（正文 {exp}，解析 {got}）"
            bad += 1
        print(f"  {e.effective_date} {e.index:<7} 调入 {got:>3} 调出 {len(e.rems):>3}{flag}")
    print(f"\n不符 {bad} 条")

    p1 = write_csv(events)
    if not no_merge:
        merged = merge_existing(events, p1)
        if len(merged) > len(events):
            print(f"\n合并已有记录：本次 {len(events)} + 历史 {len(merged) - len(events)} "
                  f"= {len(merged)} 条")
            events = merged
            p1 = write_csv(events)
    p2 = write_names(events)
    print(f"\n已写入：{p1}\n已写入：{p2}")

    by_idx = {}
    for e in events:
        by_idx[e.index] = by_idx.get(e.index, 0) + 1
    print("\n各指数事件数：", by_idx)


def run_retry_failed(sleep: float = 5.0) -> None:
    """in-process 入口：补抓 fetch_log.json 里被限流挡掉的公告详情。"""
    retry_failed(sleep=sleep)


def main():
    ap = argparse.ArgumentParser(description="中证调样公告抓取")
    ap.add_argument("--since", default="2020-01-01")
    ap.add_argument("--pages", type=int, default=30)
    ap.add_argument("--sleep", type=float, default=3.0,
                    help="每次详情请求后的等待秒数（该站有 WAF，勿调太小）")
    ap.add_argument("--no-merge", action="store_true", help="不合并已有 announced.csv，直接覆盖")
    ap.add_argument("--dump-raw", action="store_true", help="写出抓取日志 JSON")
    ap.add_argument("--wait-min", type=float, default=0.0,
                    help="开跑前最多等待多少分钟直到 WAF 解除（0=不等待）")
    ap.add_argument("--retry-failed", action="store_true",
                    help="只补抓 fetch_log.json 里上次被限流挡掉的公告详情")
    args = ap.parse_args()

    if args.retry_failed:
        if args.wait_min > 0:
            _wait_until_available(args.wait_min)
        retry_failed(sleep=args.sleep)
        return

    if args.wait_min > 0:
        _wait_until_available(args.wait_min)

    print(f"抓取「指数调样」公告，起始 {args.since}，最多 {args.pages} 页")
    events, log = collect(since=args.since, max_pages=args.pages, sleep=args.sleep)
    print(f"\n公告记录 {len(log)} 条，解析出事件 {len(events)} 条")

    # 校验：PDF 名单只数 vs 正文声明
    print("\n=== 只数校验（PDF 解析 vs 正文声明）===")
    bad = 0
    for e in events:
        exp = e.body_counts.get(e.index)
        got = len(e.adds)
        flag = ""
        if exp is not None and got != exp:
            flag = f"  <-- 不符（正文 {exp}，解析 {got}）"
            bad += 1
        print(f"  {e.effective_date} {e.index:<7} 调入 {got:>3} 调出 {len(e.rems):>3}{flag}")
    print(f"\n不符 {bad} 条")

    p1 = write_csv(events)
    if not args.no_merge:
        merged = merge_existing(events, p1)
        if len(merged) > len(events):
            print(f"\n合并已有记录：本次 {len(events)} + 历史 {len(merged) - len(events)} "
                  f"= {len(merged)} 条")
            events = merged
            p1 = write_csv(events)
    p2 = write_names(events)
    print(f"\n已写入：{p1}\n已写入：{p2}")

    by_idx = {}
    for e in events:
        by_idx[e.index] = by_idx.get(e.index, 0) + 1
    print("\n各指数事件数：", by_idx)

    if args.dump_raw:
        rp = OUT_DIR / "fetch_log.json"
        rp.write_text(json.dumps(log, ensure_ascii=False, indent=2), encoding="utf-8")
        print("抓取日志：", rp)


if __name__ == "__main__":
    main()
