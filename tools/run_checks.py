#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""按组串行运行 tools/ 下的自检脚本，汇总通过 / 失败 / 耗时。

用法：
    python tools/run_checks.py                    # fast 组（默认，约几秒）
    python tools/run_checks.py --list             # 看所有检查项
    python tools/run_checks.py --group server     # 插件 + 三个 e2e（临时端口）
    python tools/run_checks.py --group browser    # 需要 Edge
    python tools/run_checks.py --group all        # 全部（含 full_function_test）
    python tools/run_checks.py --only rules,contract
    python tools/run_checks.py --group server --verbose

说明：
- 一律用当前解释器（sys.executable）跑子脚本，所以请用 .venv\\Scripts\\python.exe 调用；
- 只编排现有脚本，不修改配置、不写业务文件；各脚本自己用临时端口/临时目录；
- 任一检查失败或超时，退出码为 1。
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = ROOT / "tools"

CHECKS = [
    # ---- fast：纯逻辑 / 静态检查，几秒完成 ----
    {"id": "doctor", "name": "环境体检", "script": "doctor.py", "args": [],
     "group": "fast", "timeout": 60},
    {"id": "index", "name": "工具文档体检", "script": "tools_index.py", "args": ["--check"],
     "group": "fast", "timeout": 60},
    {"id": "match", "name": "单测 · 搜索匹配", "script": "test_match.py", "args": ["-v"],
     "group": "fast", "timeout": 120},
    {"id": "rules", "name": "单测 · 分类规则", "script": "test_rules.py", "args": ["-v"],
     "group": "fast", "timeout": 120},
    {"id": "relocator", "name": "单测 · 锚点重绑", "script": "test_relocator.py", "args": ["-v"],
     "group": "fast", "timeout": 120},
    {"id": "contract", "name": "接口宪法体检", "script": "lint_contract.py", "args": [],
     "group": "fast", "timeout": 120},
    {"id": "favorites", "name": "单测 · 路径收藏夹", "script": "test_favorites.py", "args": [],
     "group": "fast", "timeout": 120},
    # ---- server：自己起临时 uvicorn，不碰 8765 ----
    {"id": "plugins", "name": "插件 HTTP 自检", "script": "selfcheck_plugins.py",
     "args": ["8899"], "group": "server", "timeout": 240},
    {"id": "launcher", "name": "宿主层 e2e", "script": "e2e_launcher.py",
     "args": ["8897"], "group": "server", "timeout": 240},
    {"id": "crud", "name": "CRUD / 搜索镜像 e2e", "script": "e2e_crud.py",
     "args": ["8892"], "group": "server", "timeout": 240},
    {"id": "relocate", "name": "重绑 / 快捷方式 e2e", "script": "e2e_relocate.py",
     "args": ["8891"], "group": "server", "timeout": 240},
    {"id": "toolbox", "name": "工具箱插件 e2e", "script": "e2e_toolbox.py",
     "args": [], "group": "server", "timeout": 300},
    # ---- browser：需要本机 Edge ----
    {"id": "template", "name": "模板页真浏览器", "script": "browser_template_test.py",
     "args": [], "group": "browser", "timeout": 300},
    {"id": "mobile", "name": "移动端实测", "script": "mobile_audit.py",
     "args": [], "group": "browser", "timeout": 300},
    # ---- full：覆盖面最大，会临时备份/恢复 config.json ----
    {"id": "full", "name": "全功能测试", "script": "full_function_test.py",
     "args": [], "group": "full", "timeout": 600},
]

GROUPS = ["fast", "server", "browser", "full"]
KNOWN = {}
SEVERITY_MARK = {"PASS": "✅", "FAIL": "❌", "TIMEOUT": "⏱️ ", "SKIP": "⏭️ "}


def _ensure_utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass


def _select(group: str, only: str) -> list:
    if group == "all":
        pool = list(CHECKS)
    else:
        pool = [c for c in CHECKS if c["group"] == group]
    if only:
        wanted = {x.strip() for x in only.split(",") if x.strip()}
        pool = [c for c in pool if c["id"] in wanted]
    return pool


def _tail(text: str, lines: int = 25, width: int = 260) -> str:
    """取最后若干行，并把超长行截断，避免整页 HTML 刷屏。"""
    rows = [row for row in (text or "").splitlines() if row.strip()]
    kept = []
    for row in rows[-lines:]:
        kept.append(row if len(row) <= width else row[:width] + " …")
    return "\n".join(kept)


def _run_one(check: dict, verbose: bool, timeout: int) -> dict:
    script = TOOLS_DIR / check["script"]
    if not script.exists():
        return {"id": check["id"], "name": check["name"], "status": "SKIP",
                "seconds": 0.0, "output": "脚本不存在：%s" % script}
    cmd = [sys.executable, str(script)] + list(check["args"])
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    started = time.time()
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(ROOT),
            env=env,
            timeout=timeout,
            capture_output=not verbose,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        seconds = time.time() - started
        status = "PASS" if proc.returncode == 0 else "FAIL"
        output = "" if verbose else ((proc.stdout or "") + (proc.stderr or ""))
        return {"id": check["id"], "name": check["name"], "status": status,
                "seconds": seconds, "output": output, "returncode": proc.returncode}
    except subprocess.TimeoutExpired:
        return {"id": check["id"], "name": check["name"], "status": "TIMEOUT",
                "seconds": time.time() - started,
                "output": "超过 %d 秒未结束（可用 --timeout 放宽）" % timeout}
    except Exception as exc:
        return {"id": check["id"], "name": check["name"], "status": "FAIL",
                "seconds": time.time() - started, "output": "启动失败：%s" % exc}


def main() -> int:
    _ensure_utf8()
    ap = argparse.ArgumentParser(description="按组运行 tools/ 自检")
    ap.add_argument("--group", default="fast", choices=GROUPS + ["all"])
    ap.add_argument("--only", default="", help="逗号分隔的检查 id，如 rules,contract")
    ap.add_argument("--timeout", type=int, default=0, help="覆盖单个检查的超时秒数")
    ap.add_argument("--verbose", action="store_true", help="实时输出子脚本日志")
    ap.add_argument("--list", action="store_true", help="列出检查项后退出")
    args = ap.parse_args()

    if args.list:
        print("%-10s %-24s %-6s %s" % ("ID", "名称", "组", "脚本"))
        for c in CHECKS:
            print("%-10s %-24s %-6s %s" % (c["id"], c["name"], c["group"], c["script"]))
        return 0

    selected = _select(args.group, args.only)
    if not selected:
        print("没有匹配的检查项（--group %s --only %s）" % (args.group, args.only))
        return 2

    print("=" * 78)
    print("tools 自检 · 组=%s · 解释器=%s" % (args.group, sys.executable))
    print("=" * 78)

    results = []
    started = time.time()
    for i, check in enumerate(selected, 1):
        timeout = args.timeout or check["timeout"]
        print("[%d/%d] %-24s ..." % (i, len(selected), check["name"]), end="", flush=True)
        res = _run_one(check, args.verbose, timeout)
        results.append(res)
        print("\r[%d/%d] %s %-24s %6.2fs" % (
            i, len(selected), SEVERITY_MARK.get(res["status"], "?"),
            res["name"], res["seconds"]))

    total = time.time() - started
    failed = [r for r in results if r["status"] in ("FAIL", "TIMEOUT")]
    passed = [r for r in results if r["status"] == "PASS"]

    print("-" * 78)
    print("结果：通过 %d · 失败 %d · 总计 %d · 用时 %.2fs" % (
        len(passed), len(failed), len(results), total))

    if failed:
        print("\n失败明细（最后 25 行输出）：")
        for res in failed:
            print("\n%s %s" % (SEVERITY_MARK.get(res["status"], "?"), res["name"]))
            if res["id"] in KNOWN:
                print("   已知问题：%s" % KNOWN[res["id"]])
            for line in _tail(res.get("output", "")).splitlines():
                print("   " + line)
        return 1

    print("全部通过。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
