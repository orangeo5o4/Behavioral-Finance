# -*- coding: utf-8 -*-
"""iFinD HTTP API 客户端（不需要安装终端 / SDK）。

鉴权链路：
    refresh_token（长期，随账号到期） -> access_token（7 天，最多绑 20 个 IP） -> 取数

refresh_token 获取方式（二选一）：
    1) 网页版超级命令 -> 账号信息 -> refresh_token 查询/更新；
    2) Windows 数据接口包 -> SuperCommand -> 工具 -> refresh_token 查询/更新。

配置：
    set IFIND_REFRESH_TOKEN=xxxxx
    或把 token 写进 structural_strategy/data_sources/refresh_token.txt（不要提交）。

用法：
    python -m structural_strategy.data_sources.ifind_http --check
    python -m structural_strategy.data_sources.ifind_http --probe
    python -m structural_strategy.data_sources.ifind_http --history 000300.SH 2025-01-01 2025-11-14
"""
from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
TOKEN_CACHE = HERE / ".access_token.json"
REFRESH_FILE = HERE / "refresh_token.txt"

BASE = "https://quantapi.51ifind.com/api/v1"
URL_GET_TOKEN = f"{BASE}/get_access_token"
URL_HISTORY = f"{BASE}/cmd_history_quotation"
URL_BASIC = f"{BASE}/basic_data_service"
URL_DATE_SEQ = f"{BASE}/date_sequence"
URL_DATA_POOL = f"{BASE}/data_pool"
URL_REPORT = f"{BASE}/report_query"
URL_TRADE_DATES = f"{BASE}/get_trade_dates"
URL_VOLUME = f"{BASE}/get_data_volume"

# access_token 官方有效期 7 天，这里提前 1 天刷新，避免边界失效
TOKEN_TTL = 6 * 24 * 3600


def _mask(s: str, keep: int = 6) -> str:
    if not s:
        return ""
    return s[:keep] + "..." + s[-4:] if len(s) > keep + 4 else "***"


def _clean_token(raw: str) -> str:
    """去掉复制时常带的 BOM、首尾空白、成对引号和 Bearer 前缀。"""
    s = (raw or "").replace("\ufeff", "").strip()
    if s.lower().startswith("bearer "):
        s = s[7:].strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'":
        s = s[1:-1].strip()
    return s


def resolve_refresh_token(explicit: str | None = None) -> tuple[str, str]:
    """返回 (token, 来源说明)。"""
    if explicit and explicit.strip():
        return _clean_token(explicit), "命令行参数 --refresh-token"
    env = os.environ.get("IFIND_REFRESH_TOKEN", "")
    if env.strip():
        return _clean_token(env), "环境变量 IFIND_REFRESH_TOKEN"
    if REFRESH_FILE.exists():
        raw = REFRESH_FILE.read_text(encoding="utf-8-sig")
        return _clean_token(raw), f"文件 {REFRESH_FILE}"
    if TOKEN_CACHE.exists():
        try:
            data = json.loads(TOKEN_CACHE.read_text(encoding="utf-8"))
            tok = _clean_token(data.get("refresh_token", ""))
            if tok:
                return tok, f"缓存 {TOKEN_CACHE.name}"
        except Exception:
            pass
    raise SystemExit(
        "缺少 refresh_token。请任选一种方式配置：\n"
        "  $env:IFIND_REFRESH_TOKEN=\"你的 refresh_token\"\n"
        f"  或写入文件：{REFRESH_FILE}\n"
        "refresh_token 可从网页版超级命令的“账号信息”里查询/更新。"
    )


def load_refresh_token(explicit: str | None = None) -> str:
    return resolve_refresh_token(explicit)[0]


def token_info(explicit: str | None = None,
               access_token: str | None = None) -> dict:
    """只输出 token 的结构特征，不泄露内容，用来排查 -1301。"""
    if access_token and access_token.strip():
        tok, source = _clean_token(access_token), "access_token 参数"
    elif os.environ.get("IFIND_ACCESS_TOKEN", "").strip():
        tok, source = _clean_token(os.environ["IFIND_ACCESS_TOKEN"]), "环境变量 IFIND_ACCESS_TOKEN"
    else:
        tok, source = resolve_refresh_token(explicit)
    dots = tok.count(".")
    looks_refresh = tok.startswith("eyJ") and dots == 2
    looks_access = len(tok) in (32, 40) and all(c in "0123456789abcdefABCDEF" for c in tok)
    info = {
        "source": source,
        "length": len(tok),
        "prefix": tok[:3],
        "dot_count": dots,
        "has_whitespace": any(c.isspace() for c in tok),
        "has_quote": any(c in "\"'" for c in tok),
        "looks_like_refresh_token": looks_refresh,
        "looks_like_access_token": looks_access,
    }
    print("=== token 结构自检（不显示完整内容） ===")
    for k, v in info.items():
        print(f"{k}: {v}")
    if info["looks_like_access_token"]:
        print("\n这看起来是 access_token，不是 refresh_token。")
        print("请到网页版超级命令的“账号信息”里找 refresh_token。")
    elif not looks_refresh:
        print("\n这不像标准的 refresh_token（通常以 eyJ 开头、含两个点、长度 200+）。")
        print("常见原因：复制不完整、复制了别的字段、或 token 已被更新失效。")
    else:
        print("\n格式看起来正常；若仍报 -1301，说明该 token 已失效，请重新查询/更新。")
    return info




def _import_requests():
    try:
        import requests  # type: ignore
        return requests
    except Exception as exc:  # pragma: no cover
        raise SystemExit(f"需要 requests：pip install requests（{exc}）")


def _table_to_df(payload: dict) -> pd.DataFrame:
    """把 iFinD 返回的 tables 结构尽量转成 DataFrame。"""
    tables = payload.get("tables")
    if not tables:
        return pd.DataFrame()
    if isinstance(tables, dict):
        tables = [tables]
    frames = []
    for t in tables:
        if not isinstance(t, dict):
            continue
        code = t.get("thscode") or t.get("code")
        table = t.get("table", t)
        time_series = t.get("time") or t.get("date")
        df = pd.DataFrame()
        try:
            if isinstance(table, dict):
                cols = {}
                for k, v in table.items():
                    cols[k] = v if isinstance(v, (list, tuple)) else [v]
                df = pd.DataFrame(cols)
            elif isinstance(table, list):
                df = pd.DataFrame(table)
        except Exception:
            continue
        if df.empty:
            continue
        # 历史行情的时间序列在 table 外层，单独补回来
        if time_series is not None and "time" not in df.columns and "date" not in df.columns:
            if isinstance(time_series, (list, tuple)) and len(time_series) == len(df):
                df.insert(0, "time", list(time_series))
        if df.empty:
            continue
        if code is not None and "thscode" not in df.columns:
            df.insert(0, "thscode", code)
        frames.append(df)
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


class IFindHTTP:
    """最小可用的 HTTP 取数客户端。"""

    def __init__(self, refresh_token: str | None = None,
                 access_token: str | None = None, timeout: int = 30):
        self.requests = _import_requests()
        self.timeout = timeout
        self._access = ""
        self._access_expire = 0.0
        # 直接给 access_token 时跳过换取步骤（7 天后需自行更新）
        self._direct_access = _clean_token(
            access_token or os.environ.get("IFIND_ACCESS_TOKEN", ""))
        if self._direct_access:
            self.refresh_token = ""
            self._access = self._direct_access
            self._access_expire = float("inf")
            return
        self.refresh_token = load_refresh_token(refresh_token)
        self._load_cache()

    # ── token ──────────────────────────────────────────
    def _load_cache(self):
        if not TOKEN_CACHE.exists():
            return
        try:
            data = json.loads(TOKEN_CACHE.read_text(encoding="utf-8"))
        except Exception:
            return
        if data.get("refresh_token") != self.refresh_token:
            return
        if float(data.get("expire_at", 0)) > time.time():
            self._access = data.get("access_token", "")
            self._access_expire = float(data["expire_at"])

    def _save_cache(self):
        TOKEN_CACHE.write_text(json.dumps({
            "refresh_token": self.refresh_token,
            "access_token": self._access,
            "expire_at": self._access_expire,
        }, ensure_ascii=False), encoding="utf-8")

    def access_token(self, force: bool = False) -> str:
        if self._direct_access:
            return self._direct_access
        if not force and self._access and time.time() < self._access_expire:
            return self._access
        resp = self.requests.post(
            URL_GET_TOKEN,
            headers={"Content-Type": "application/json",
                     "refresh_token": self.refresh_token},
            timeout=self.timeout,
        )
        payload = resp.json()
        err = payload.get("errorcode")
        if err not in (0, None):
            hint = ""
            if err == -1301:
                hint = ("\n  含义：refresh_token 已失效或不合法。"
                        "请到网页版超级命令“账号信息”重新查询/更新。")
            elif err == -1300:
                hint = "\n  含义：User token 无效。"
            elif err == -1305:
                hint = "\n  含义：当天获取 access_token 的次数超限。"
            raise RuntimeError(f"获取 access_token 失败：errorcode={err} "
                               f"errmsg={payload.get('errmsg')}{hint}")
        token = (payload.get("data") or {}).get("access_token", "")
        if not token:
            raise RuntimeError(f"返回中没有 access_token：{payload}")
        self._access = token
        self._access_expire = time.time() + TOKEN_TTL
        self._save_cache()
        return token

    # ── 通用请求 ───────────────────────────────────────
    def post(self, url: str, payload: dict) -> dict:
        token = self.access_token()
        resp = self.requests.post(
            url,
            headers={"Content-Type": "application/json", "access_token": token},
            json=payload,
            timeout=self.timeout,
        )
        try:
            return resp.json()
        except Exception:
            raise RuntimeError(f"返回不是 JSON（HTTP {resp.status_code}）：{resp.text[:300]}")

    # ── 业务接口 ───────────────────────────────────────
    def history_quotes(self, codes: str, indicators: str, start: str, end: str,
                       functionpara: dict | None = None) -> pd.DataFrame:
        para = {"codes": codes, "indicators": indicators,
                "startdate": start, "enddate": end}
        if functionpara:
            para["functionpara"] = functionpara
        return _table_to_df(self.post(URL_HISTORY, para))

    def basic_data(self, codes: str, indipara: list[dict]) -> pd.DataFrame:
        return _table_to_df(self.post(URL_BASIC, {"codes": codes, "indipara": indipara}))

    def date_sequence(self, codes: str, indipara: list[dict], start: str, end: str,
                      functionpara: dict | None = None) -> pd.DataFrame:
        para = {"codes": codes, "indipara": indipara,
                "startdate": start, "enddate": end}
        if functionpara:
            para["functionpara"] = functionpara
        return _table_to_df(self.post(URL_DATE_SEQ, para))

    def report_query(self, codes: str = "", report_type: str | None = None,
                     begin: str | None = None, end: str | None = None,
                     keyword: str | None = None, mode: str | None = None,
                     outputpara: str = ("reportDate:Y,thscode:Y,secName:Y,"
                                        "ctime:Y,reportTitle:Y,pdfURL:Y,seq:Y")) -> pd.DataFrame:
        """公告查询。codes 为空时必须给 mode（如 allAStock）。"""
        functionpara: dict = {}
        if report_type:
            functionpara["reportType"] = report_type
        if mode:
            functionpara["mode"] = mode
        if keyword:
            functionpara["keyWord"] = keyword
        para = {"codes": codes, "functionpara": functionpara, "outputpara": outputpara}
        if begin:
            para["beginrDate"] = begin
        if end:
            para["endrDate"] = end
        return _table_to_df(self.post(URL_REPORT, para))

    def data_pool(self, reportname: str, functionpara: dict, outputpara: str) -> pd.DataFrame:
        return _table_to_df(self.post(URL_DATA_POOL, {
            "reportname": reportname,
            "functionpara": functionpara,
            "outputpara": outputpara,
        }))

    def trade_dates(self, start: str, offset: int = 0, period: str = "D",
                    date_type: str = "0", output: str = "sequencedate") -> pd.DataFrame:
        para = {
            "marketcode": "212001",
            "functionpara": {"dateType": date_type, "period": period,
                             "offset": str(offset), "dateFormat": "0",
                             "output": output},
            "startdate": start,
        }
        return _table_to_df(self.post(URL_TRADE_DATES, para))

    def data_volume(self) -> dict:
        return self.post(URL_VOLUME, {})

    # ── 诊断 ───────────────────────────────────────────
    def check(self) -> dict:
        token = self.access_token(force=True)
        vol = self.data_volume()
        cache_note = "" if self._direct_access else f"（已缓存至 {TOKEN_CACHE.name}）"
        print(f"access_token：{_mask(token)}{cache_note}")
        print(f"数据量查询：errorcode={vol.get('errorcode')} errmsg={vol.get('errmsg', '')}")
        data = vol.get("data") or vol
        for k in ("dataVol", "usedDataVol", "remainDataVol", "totalDataVol"):
            if isinstance(data, dict) and k in data:
                print(f"  {k} = {data[k]}")
        return vol

    def probe(self) -> list[dict]:
        """逐项测试常用接口，输出 errorcode，用来确认权限。"""
        tests = [
            ("历史行情 000300.SH",
             lambda: self.history_quotes("000300.SH", "close,amount", "2025-11-01", "2025-11-14")),
            ("交易日历",
             lambda: self.trade_dates("2025-11-14", offset=-1)),
            ("基础数据 600000.SH",
             lambda: self.basic_data("600000.SH", [
                 {"indicator": "ths_stock_short_name_stock", "indiparams": ["2025-11-14"]}])),
            ("公告查询 600000.SH",
             lambda: self.report_query(codes="600000.SH",
                                       begin="2025-01-01", end="2025-11-14",
                                       keyword="")),
        ]
        results = []
        for name, fn in tests:
            try:
                df = fn()
                ok = not df.empty
                results.append({"name": name, "ok": ok, "rows": int(len(df)),
                                "columns": list(df.columns)[:10]})
                print(f"[{'OK' if ok else 'EMPTY'}] {name}: rows={len(df)} "
                      f"cols={list(df.columns)[:8]}")
                if ok:
                    print(df.head(2).to_string(index=False))
            except Exception as exc:
                results.append({"name": name, "ok": False, "error": str(exc)[:300]})
                print(f"[FAIL] {name}: {exc}")
        return results


def main():
    ap = argparse.ArgumentParser(description="iFinD HTTP API 客户端")
    ap.add_argument("--refresh-token", default=None, help="不填则读环境变量/文件")
    ap.add_argument("--access-token", default=None,
                    help="已有 access_token 时可直接使用（7 天有效）")
    ap.add_argument("--token-info", action="store_true",
                    help="只检查 token 的结构与来源，不联网")
    ap.add_argument("--check", action="store_true", help="测试 token 与数据量")
    ap.add_argument("--probe", action="store_true", help="逐项测试接口权限")
    ap.add_argument("--history", nargs=3, metavar=("CODE", "START", "END"),
                    help="取历史行情，如 --history 000300.SH 2025-01-01 2025-11-14")
    ap.add_argument("--announce", metavar="CODE",
                    help="查公告，如 --announce 000300.SH")
    ap.add_argument("--keyword", default=None, help="公告标题关键词，如 调整/样本")
    ap.add_argument("--start", default="2020-01-01", help="公告起始日期")
    ap.add_argument("--end", default="2025-11-30", help="公告截止日期")
    args = ap.parse_args()

    if args.token_info:
        token_info(args.refresh_token, args.access_token)
        return

    client = IFindHTTP(args.refresh_token, args.access_token)

    if args.check:
        client.check()
    elif args.probe:
        client.probe()
    elif args.history:
        code, start, end = args.history
        df = client.history_quotes(code, "close,amount", start, end)
        print(df.tail(10).to_string(index=False))
        print(f"共 {len(df)} 行")
    elif args.announce:
        df = client.report_query(codes=args.announce, begin=args.start,
                                 end=args.end, keyword=args.keyword)
        if df.empty:
            print("没有查到公告（可能是该标的没有公告，或接口不覆盖指数公告）。")
        else:
            show = [c for c in ("reportDate", "thscode", "secName",
                                "reportTitle") if c in df.columns]
            print(df[show].head(30).to_string(index=False))
        print(f"共 {len(df)} 条")
    else:
        ap.print_help()


if __name__ == "__main__":
    main()
