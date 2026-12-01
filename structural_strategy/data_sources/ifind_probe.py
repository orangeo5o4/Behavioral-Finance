# -*- coding: utf-8 -*-
"""iFinD 接口探测脚本。

在装有 iFinD 终端 + iFinDPy 的电脑上运行，用来确认：
1. 登录、历史行情、基础数据、日期序列是否可用；
2. 沪深300 / 中证500 / 中证1000 对应的“板块代码”是哪一个；
3. 历史某一天（如 2020-06-15）的成分股能否取到；
4. 指数权重、公告数据是否有可用接口。

用法（PowerShell）：
    $env:IFIND_USER="你的数据接口账号"
    $env:IFIND_PASS="你的密码"
    python -m structural_strategy.data_sources.ifind_probe

也可以直接传参：
    python -m structural_strategy.data_sources.ifind_probe --user xxx --password yyy

先看会执行哪些探测、不登录：
    python -m structural_strategy.data_sources.ifind_probe --dry-run

只检查本机环境（不需要账号）：
    python -m structural_strategy.data_sources.ifind_probe --check-env

只测登录和基础数据权限（判断账号有没有接口权限）：
    python -m structural_strategy.data_sources.ifind_probe --login-only

输出：structural_strategy/data_sources/ifind_probe_report.json
报告里不会包含账号密码，可以直接发回来。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import traceback
from pathlib import Path

import pandas as pd

OUT_DEFAULT = Path(__file__).resolve().parent / "ifind_probe_report.json"

# 预期成分数量，用于自动判断哪个板块代码是对的
INDEX_EXPECT = {"000300": 300, "000905": 500, "000852": 1000, "000016": 50}

# 候选板块代码：iFinD 的 block 代码没有公开文档，逐个试
CANDIDATE_BLOCKS = [
    "001005260",  # 已知：上证50
    "001005261", "001005262", "001005263", "001005264",
    "001005265", "001005266", "001005267", "001005268",
    "001005269", "001005270",
    "000300", "000905", "000852", "000016",
    "000300.SH", "000905.SH", "000852.SH", "000016.SH",
    "沪深300", "中证500", "中证1000", "上证50",
]

# 历史日期：用来验证 DataPool 是否支持历史快照
PROBE_DATES = ["2025-06-16", "2020-06-15"]


def _import_ifind():
    try:
        import iFinDPy  # type: ignore
        return iFinDPy
    except Exception as exc:  # pragma: no cover - 依赖本机终端
        raise SystemExit(
            "未找到 iFinDPy。请确认：\n"
            "1) 已安装同花顺 iFinD 终端；\n"
            "2) 已开通 Python 数据接口；\n"
            "3) 当前 Python 环境能 import iFinDPy（必要时把 iFinD 安装目录加入 PYTHONPATH）。\n"
            f"原始错误：{exc}"
        )


def _normalize(res):
    """把 iFinD 返回对象统一成 (errorcode, errmsg, DataFrame)。"""
    err = getattr(res, "errorcode", None)
    msg = getattr(res, "errmsg", "")
    data = getattr(res, "data", res)

    df = pd.DataFrame()
    if isinstance(data, pd.DataFrame):
        df = data.copy()
    elif isinstance(data, dict):
        try:
            df = pd.DataFrame(data)
        except Exception:
            df = pd.DataFrame()
    elif isinstance(data, (list, tuple)):
        try:
            df = pd.DataFrame(list(data))
        except Exception:
            df = pd.DataFrame()
    return err, str(msg), df


def _attempt(report: dict, key: str, fn, *args, **kwargs):
    """执行一次接口调用并记录结果；失败不中断。"""
    try:
        res = fn(*args, **kwargs)
        err, msg, df = _normalize(res)
        item = {
            "ok": (err in (0, None)) and not df.empty,
            "errorcode": err,
            "errmsg": msg[:300],
            "rows": int(len(df)),
        }
        if not df.empty:
            item["columns"] = [str(c) for c in df.columns][:20]
            item["sample"] = df.head(3).astype(str).to_dict("records")
        report[key] = item
        return df, item
    except Exception as exc:
        report[key] = {
            "ok": False,
            "exception": f"{type(exc).__name__}: {exc}"[:400],
        }
        return pd.DataFrame(), report[key]


def _try_funcs(report, keys, mod, names, *args, **kwargs):
    """按顺序尝试多个函数名（不同版本 iFinD 命名不一致）。"""
    for name in names:
        fn = getattr(mod, name, None)
        if fn is None:
            report[f"{keys}.{name}"] = {"ok": False, "exception": "function not found"}
            continue
        df, item = _attempt(report, f"{keys}.{name}", fn, *args, **kwargs)
        if item.get("ok"):
            return name, df
    return None, pd.DataFrame()


def _login(mod, user: str, password: str, report: dict):
    fn = getattr(mod, "THS_iFinDLogin", None)
    if fn is None:
        report["login"] = {"ok": False, "exception": "THS_iFinDLogin not found"}
        return False
    try:
        res = fn(user, password)
        code = getattr(res, "errorcode", res)
        ok = code in (0, -201)
        report["login"] = {"ok": ok, "errorcode": code,
                           "note": "0=成功，-201=重复登录（也算已登录）"}
        return ok
    except Exception as exc:
        report["login"] = {"ok": False, "exception": f"{type(exc).__name__}: {exc}"}
        return False


def _logout(mod, report: dict):
    fn = getattr(mod, "THS_iFinDLogout", None)
    if fn is None:
        return
    try:
        res = fn()
        report["logout"] = {"errorcode": getattr(res, "errorcode", res)}
    except Exception as exc:
        report["logout"] = {"exception": f"{type(exc).__name__}: {exc}"}


# ── 环境自检（不需要账号，不登录） ──────────────────────
_INSTALL_HINTS = [
    r"C:\Program Files\THS\iFinD",
    r"C:\Program Files (x86)\THS\iFinD",
    r"C:\Program Files\同花顺\iFinD",
    r"C:\同花顺软件\iFinD",
    r"D:\同花顺软件\iFinD",
    r"D:\Program Files\THS\iFinD",
]
_TERMINAL_KEYWORDS = ("ifind", "hexin", "tonghuashun", "同花顺",
                      "thsclient", "thsdata", "thsinterface")


def _terminal_processes() -> list[str]:
    """列出疑似 iFinD 终端的进程名（Windows tasklist）。"""
    import subprocess
    try:
        out = subprocess.run(
            ["tasklist", "/FO", "CSV", "/NH"],
            capture_output=True, timeout=10,
        )
        text = out.stdout.decode("gbk", errors="ignore")
    except Exception:
        return []
    hits = []
    for line in text.splitlines():
        name = line.split(",")[0].strip('"').strip()
        if name and any(k in name.lower() for k in _TERMINAL_KEYWORDS):
            hits.append(name)
    return sorted(set(hits))


def check_env() -> dict:
    """检查本机是否具备运行 iFinDPy 的条件，并给出明确处置建议。

    不登录、不取数，因此不需要账号，也不消耗接口额度。
    """
    import platform
    import site

    info: dict = {
        "python": sys.version.split()[0],
        "python_bits": platform.architecture()[0],
        "platform": platform.platform(),
        "ifind_import": False,
        "ifind_path": "",
        "functions": [],
        "pth_files": [],
        "install_dirs": [],
        "terminal_processes": [],
    }

    # 1) iFinDPy 是否可导入
    try:
        import iFinDPy  # type: ignore
        info["ifind_import"] = True
        info["ifind_path"] = getattr(iFinDPy, "__file__", "")
        need = ["THS_iFinDLogin", "THS_iFinDLogout", "THS_HistoryQuotes",
                "THS_BD", "THS_DataPool"]
        info["functions"] = [f for f in need if hasattr(iFinDPy, f)]
    except Exception as exc:
        info["import_error"] = f"{type(exc).__name__}: {exc}"

    # 2) site-packages 里的 iFinDPy.pth（终端安装时会写）
    try:
        paths = list(site.getsitepackages()) + [site.getusersitepackages()]
    except Exception:
        paths = []
    for p in paths:
        try:
            pth = Path(p) / "iFinDPy.pth"
            if pth.exists():
                info["pth_files"].append(str(pth))
        except Exception:
            pass

    # 3) 常见安装目录
    for d in _INSTALL_HINTS:
        p = Path(d)
        if p.is_dir():
            info["install_dirs"].append(str(p))

    # 4) 终端进程是否在运行
    info["terminal_processes"] = _terminal_processes()

    # ── 结论 ──
    print("=== iFinD 环境自检 ===")
    print(f"Python：{info['python']} ({info['python_bits']})  {info['platform']}")
    print(f"iFinDPy 可导入：{'是' if info['ifind_import'] else '否'}")
    if info["ifind_import"]:
        print(f"  模块路径：{info['ifind_path']}")
        print(f"  已暴露函数：{', '.join(info['functions']) or '无'}")
    else:
        print(f"  导入错误：{info.get('import_error', '')}")
    print(f"iFinDPy.pth：{info['pth_files'] or '未找到'}")
    print(f"安装目录：{info['install_dirs'] or '未找到常见目录'}")
    print(f"终端进程：{info['terminal_processes'] or '未检测到'}")
    print()

    if not info["ifind_import"]:
        print("结论：本机还不能直接跑 iFinDPy。")
        print("原因：iFinDPy 不是纯 Python 包，它依赖本机安装并运行的 iFinD 终端")
        print("      （Python 代码通过终端的本地服务取数），无法只靠 pip 独立使用。")
        print("下一步：")
        print("  1) 到同花顺 iFinD 官网下载并安装 iFinD 终端（终端本身可免费下载）；")
        print("  2) 用你的账号登录终端，在终端里打开“数据接口 / 超级命令”，")
        print("     按提示安装 Python 接口（会生成 iFinDPy.pth）；")
        print("  3) 保持终端登录状态，重新运行本脚本 --check-env。")
    elif not info["terminal_processes"]:
        print("结论：Python 包在，但终端进程没检测到。")
        print("下一步：先启动 iFinD 终端并登录，再运行探测脚本。")
    else:
        print("结论：环境基本就绪，可以测试账号权限。")

    return info


def login_only(user: str, password: str) -> int:
    """只测登录 + 一次基础数据调用，用来判断账号/权限问题。"""
    mod = _import_ifind()
    report: dict = {}
    print("正在登录……")
    ok = _login(mod, user, password, report)
    print(f"登录结果：{json.dumps(report.get('login'), ensure_ascii=False)}")
    if not ok:
        print("\n登录失败。常见原因：")
        print("  - 账号或密码错误（注意区分终端登录密码与数据接口密码）；")
        print("  - 账号未开通 Python 数据接口权限；")
        print("  - iFinD 终端未启动或未登录。")
        print("请把上面这行原始返回发我，我按 errorcode 判断。")
        return 1

    print("登录成功，继续测试一个最基础的数据调用……")
    fn = getattr(mod, "THS_BD", None)
    if fn is None:
        print("当前模块没有 THS_BD，无法做权限小测试。")
        _logout(mod, report)
        return 0
    _, item = _attempt(report, "basic_data", fn, "600000.SH",
                       "ths_stock_short_name_stock",
                       "2025-11-14,100,2025-11-14")
    print(f"基础数据调用：{json.dumps(item, ensure_ascii=False)[:500]}")
    if item.get("ok"):
        print("\n结论：账号可登录，且至少有基础数据权限。")
        print("下一步：运行完整探测（不带 --login-only），确认成分股与公告接口。")
    else:
        print("\n结论：能登录，但这次取数没成功，可能是权限或参数问题。")
        print("请把上面的 errorcode/errmsg 发我。")
    _logout(mod, report)
    return 0


def probe_prices(mod, report: dict):
    params = "period:D,pricetype:1,rptcategory:0,fqdate:1900-01-01,hb:YSHB,fill:Previous"
    _try_funcs(report, "history_quotes", mod,
               ["THS_HistoryQuotes", "THS_HQ"],
               "000300.SH", "close,amount", params, "2025-11-01", "2025-11-14")
    _try_funcs(report, "date_sequence", mod,
               ["THS_DateSequence", "THS_DS"],
               "600000.SH", "amount", "CPS:0,Days:Tradedays,Fill:Previous,Interval:D",
               "2025-11-01", "2025-11-14")


def probe_basic(mod, report: dict):
    fn = getattr(mod, "THS_BD", None)
    if fn is None:
        report["basic_data"] = {"ok": False, "exception": "THS_BD not found"}
        return
    _attempt(report, "basic_data", fn, "600000.SH",
             "ths_stock_short_name_stock;ths_close_price_stock",
             "2025-11-14,100,2025-11-14;;2025-11-14,100,2025-11-14")


def probe_data_pool(mod, report: dict):
    """核心：找成分股板块代码，并验证历史日期。"""
    fn = getattr(mod, "THS_DataPool", None)
    if fn is None:
        report["data_pool"] = {"ok": False, "exception": "THS_DataPool not found"}
        return
    fields = "date:Y,security_name:Y,thscode:Y"
    for code in CANDIDATE_BLOCKS:
        for d in PROBE_DATES:
            key = f"datapool.block.{code}.{d}"
            df, item = _attempt(report, key, fn, "block", f"{d};{code}", fields)
            if item.get("ok"):
                item["n_unique_codes"] = int(df.iloc[:, 0].nunique()) if df.shape[1] else len(df)
                item["possible_index"] = [
                    idx for idx, n in INDEX_EXPECT.items()
                    if abs(len(df) - n) <= max(3, n * 0.02)
                ]
    # 权重字段尝试
    for field in ["weight:Y", "weight:1", "ths_weight:Y"]:
        _attempt(report, f"datapool.weight.{field}", fn, "block",
                 f"{PROBE_DATES[0]};001005260",
                 f"date:Y,security_name:Y,thscode:Y,{field}")
    # 其它可能的池类型（公告/资讯）
    for ptype in ["announcement", "notice", "news", "report", "公告"]:
        _attempt(report, f"datapool.type.{ptype}", fn, ptype,
                 "2025-01-01;2025-12-31;000300", "date:Y,thscode:Y,title:Y")


def main():
    ap = argparse.ArgumentParser(description="iFinD 接口探测")
    ap.add_argument("--user", default=os.environ.get("IFIND_USER"))
    ap.add_argument("--password", default=os.environ.get("IFIND_PASS"))
    ap.add_argument("--out", default=str(OUT_DEFAULT))
    ap.add_argument("--dry-run", action="store_true",
                    help="只打印将要执行的探测，不登录")
    ap.add_argument("--check-env", action="store_true",
                    help="只检查本机环境（不需要账号，不登录）")
    ap.add_argument("--login-only", action="store_true",
                    help="只测试登录与基础数据权限，不做完整探测")
    args = ap.parse_args()

    if args.check_env:
        check_env()
        return

    if args.dry_run:
        print("将探测以下内容（不会登录、不会取数）：")
        print("  - THS_iFinDLogin / THS_iFinDLogout")
        print("  - 历史行情：THS_HistoryQuotes / THS_HQ")
        print("  - 日期序列：THS_DateSequence / THS_DS")
        print("  - 基础数据：THS_BD")
        print(f"  - 成分股：THS_DataPool('block', '日期;板块代码', ...)，"
              f"{len(CANDIDATE_BLOCKS)} 个候选代码 × {len(PROBE_DATES)} 个日期")
        print("  - 权重字段 / 公告池类型")
        print(f"报告将写入：{args.out}")
        return

    if not args.user or not args.password:
        raise SystemExit("缺少账号密码：请设置环境变量 IFIND_USER / IFIND_PASS，"
                         "或使用 --user / --password。")

    if args.login_only:
        raise SystemExit(login_only(args.user, args.password))

    mod = _import_ifind()
    report: dict = {
        "python": sys.version,
        "ifind_module": getattr(mod, "__file__", ""),
        "probe_dates": PROBE_DATES,
        "candidate_blocks": CANDIDATE_BLOCKS,
    }

    if not _login(mod, args.user, args.password, report):
        print("登录失败，报告已保存，请检查账号/终端。")
        Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2),
                                  encoding="utf-8")
        return

    try:
        probe_prices(mod, report)
        probe_basic(mod, report)
        probe_data_pool(mod, report)
    except Exception:
        report["fatal"] = traceback.format_exc()
    finally:
        _logout(mod, report)

    Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2),
                              encoding="utf-8")

    # 控制台摘要
    print("\n=== 探测摘要 ===")
    print(f"登录：{report.get('login')}")
    ok_keys = [k for k, v in report.items() if isinstance(v, dict) and v.get("ok")]
    print(f"成功的调用数：{len(ok_keys)}")
    print("\n成分股候选（行数接近 300/500/1000 的）：")
    for k, v in report.items():
        if k.startswith("datapool.block.") and isinstance(v, dict) and v.get("ok"):
            if v.get("possible_index"):
                print(f"  {k}: rows={v['rows']} possible={v['possible_index']} "
                      f"cols={v.get('columns', [])[:6]}")
    print(f"\n完整报告：{args.out}")


if __name__ == "__main__":
    main()
