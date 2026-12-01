# -*- coding: utf-8 -*-
"""iFinD 数据适配器（先解决历史成分股，再扩行情/公告）。

工作流：
1. 在装有 iFinD 的电脑上运行 ifind_probe.py，得到 ifind_probe_report.json；
2. 运行本模块的 build-block-map，自动推断指数 → 板块代码；
3. 之后用 IFindAdapter.constituents(index_code, date) 取历史某日成分股。

用法：
    python -m structural_strategy.data_sources.ifind_adapter --build-block-map
    python -m structural_strategy.data_sources.ifind_adapter --index 000905 --date 2020-06-15

账号通过环境变量 IFIND_USER / IFIND_PASS 传入，不写进代码。
"""
from __future__ import annotations

import argparse
import json
import os
import re
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
PROBE_REPORT = HERE / "ifind_probe_report.json"
BLOCK_MAP = HERE / "ifind_block_codes.json"

EXPECTED_SIZE = {"000300": 300, "000905": 500, "000852": 1000, "000016": 50}
INDEX_NAMES = {"000300": "沪深300", "000905": "中证500",
               "000852": "中证1000", "000016": "上证50"}


def _import_ifind():
    try:
        import iFinDPy  # type: ignore
        return iFinDPy
    except Exception as exc:  # pragma: no cover
        raise SystemExit(f"未找到 iFinDPy：{exc}")


def _normalize(res) -> tuple[object, str, pd.DataFrame]:
    err = getattr(res, "errorcode", None)
    msg = getattr(res, "errmsg", "")
    data = getattr(res, "data", res)
    if isinstance(data, pd.DataFrame):
        df = data.copy()
    elif isinstance(data, dict):
        df = pd.DataFrame(data)
    elif isinstance(data, (list, tuple)):
        df = pd.DataFrame(list(data))
    else:
        df = pd.DataFrame()
    return err, str(msg), df


def build_block_map(report_path: Path = PROBE_REPORT,
                    out_path: Path = BLOCK_MAP) -> dict:
    """从探测报告里挑选每个指数最可能的板块代码。"""
    if not report_path.exists():
        raise SystemExit(f"找不到探测报告：{report_path}，请先运行 ifind_probe.py")
    report = json.loads(report_path.read_text(encoding="utf-8"))

    # key: datapool.block.{code}.{date}
    pattern = re.compile(r"^datapool\.block\.(.+?)\.(\d{4}-\d{2}-\d{2})$")
    hits: dict[str, dict[str, int]] = {}  # block_code -> {date: rows}
    for key, item in report.items():
        m = pattern.match(key)
        if not m or not isinstance(item, dict) or not item.get("ok"):
            continue
        code, d = m.group(1), m.group(2)
        hits.setdefault(code, {})[d] = int(item.get("rows", 0))

    mapping: dict[str, str] = {}
    details: dict[str, list] = {}
    for idx, expected in EXPECTED_SIZE.items():
        candidates = []
        for code, by_date in hits.items():
            counts = list(by_date.values())
            if not counts:
                continue
            # 允许 2% 误差，且每个探测日期都接近预期
            if all(abs(n - expected) <= max(3, expected * 0.02) for n in counts):
                candidates.append((code, counts))
        details[idx] = candidates
        if candidates:
            # 优先选两个日期都命中的
            candidates.sort(key=lambda x: (-len(x[1]), x[0]))
            mapping[idx] = candidates[0][0]

    out = {"mapping": mapping, "index_names": INDEX_NAMES,
           "expected_size": EXPECTED_SIZE, "candidates": details}
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"已写入板块代码映射：{out_path}")
    for idx, code in mapping.items():
        print(f"  {idx} {INDEX_NAMES.get(idx,'')}: {code}")
    if not mapping:
        print("没有自动识别出映射，请打开探测报告，看 datapool.block.* 的 rows 和 sample。")
    return out


def load_block_map(path: Path = BLOCK_MAP) -> dict[str, str]:
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    return data.get("mapping", {})


class IFindAdapter:
    """最小可用适配器：登录 + 历史成分股。"""

    def __init__(self, user: str | None = None, password: str | None = None,
                 block_map: dict[str, str] | None = None):
        self.user = user or os.environ.get("IFIND_USER")
        self.password = password or os.environ.get("IFIND_PASS")
        self.block_map = block_map or load_block_map()
        self.mod = None
        self.logged_in = False

    def login(self):
        if not self.user or not self.password:
            raise SystemExit("缺少 IFIND_USER / IFIND_PASS 环境变量")
        self.mod = _import_ifind()
        res = self.mod.THS_iFinDLogin(self.user, self.password)
        code = getattr(res, "errorcode", res)
        if code not in (0, -201):
            raise RuntimeError(f"iFinD 登录失败：errorcode={code}")
        self.logged_in = True
        return self

    def logout(self):
        if self.mod is not None and self.logged_in:
            try:
                self.mod.THS_iFinDLogout()
            finally:
                self.logged_in = False

    def __enter__(self):
        return self.login()

    def __exit__(self, *exc):
        self.logout()

    def _data_pool(self, pool_type: str, query: str, fields: str) -> pd.DataFrame:
        if self.mod is None:
            raise RuntimeError("请先 login()")
        res = self.mod.THS_DataPool(pool_type, query, fields)
        err, msg, df = _normalize(res)
        if err not in (0, None):
            raise RuntimeError(f"THS_DataPool 失败：errorcode={err} {msg}")
        return df

    def resolve_block_code(self, index_code: str, date: str = "2025-06-16") -> str:
        """如果映射里没有，尝试候选代码并按预期数量识别。"""
        if index_code in self.block_map:
            return self.block_map[index_code]
        expected = EXPECTED_SIZE.get(index_code)
        if expected is None:
            raise ValueError(f"未知指数：{index_code}")
        candidates = ["001005260", "001005261", "001005262", "001005263",
                      "001005264", "001005265", "001005266", "001005267",
                      "000300", "000905", "000852", index_code]
        for code in candidates:
            try:
                df = self._data_pool("block", f"{date};{code}",
                                     "date:Y,security_name:Y,thscode:Y")
            except Exception:
                continue
            if abs(len(df) - expected) <= max(3, expected * 0.02):
                self.block_map[index_code] = code
                return code
        raise RuntimeError(f"未能识别 {index_code} 的板块代码，请先跑探测脚本")

    def constituents(self, index_code: str, date: str) -> pd.DataFrame:
        """取某个指数在指定日期的成分股。返回列：code, name, thscode, date。"""
        block = self.resolve_block_code(index_code, date)
        df = self._data_pool("block", f"{date};{block}",
                             "date:Y,security_name:Y,thscode:Y")
        if df.empty:
            return pd.DataFrame(columns=["code", "name", "thscode", "date"])
        cols = {str(c).lower(): c for c in df.columns}
        code_col = cols.get("thscode") or df.columns[-1]
        name_col = cols.get("security_name") or (df.columns[1] if len(df.columns) > 1 else df.columns[0])
        date_col = cols.get("date")
        out = pd.DataFrame({
            "thscode": df[code_col].astype(str),
            "name": df[name_col].astype(str) if name_col in df.columns else "",
            "date": df[date_col].astype(str) if date_col and date_col in df.columns else date,
        })
        out["code"] = out["thscode"].str.extract(r"(\d{6})", expand=False)
        out = out.dropna(subset=["code"]).drop_duplicates("code")
        return out.reset_index(drop=True)

    def constituent_history(self, index_code: str, dates: list[str]) -> dict[str, set]:
        """批量取历史日期成分，返回 {date: set(codes)}。"""
        out = {}
        for d in dates:
            out[d] = set(self.constituents(index_code, d)["code"])
        return out


def main():
    ap = argparse.ArgumentParser(description="iFinD 适配器")
    ap.add_argument("--build-block-map", action="store_true",
                    help="从 ifind_probe_report.json 推断板块代码")
    ap.add_argument("--index", default=None, help="指数代码：000300/000905/000852")
    ap.add_argument("--date", default="2025-06-16")
    ap.add_argument("--out", default=None, help="成分股 CSV 输出路径")
    args = ap.parse_args()

    if args.build_block_map:
        build_block_map()
        return

    if not args.index:
        ap.error("需要 --index，或使用 --build-block-map")

    with IFindAdapter() as ad:
        df = ad.constituents(args.index, args.date)
        print(df.head(20).to_string(index=False))
        print(f"\n共 {len(df)} 只；板块代码={ad.block_map.get(args.index, '未映射')}")
        if args.out:
            df.to_csv(args.out, index=False, encoding="utf-8-sig")
            print(f"已保存：{args.out}")


if __name__ == "__main__":
    main()
