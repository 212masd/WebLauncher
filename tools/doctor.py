#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""WebLauncher 环境体检（只读）：Python / 依赖 / 配置 / 插件 / 端口 / Edge。

用法：
    .venv\\Scripts\\python.exe tools\\doctor.py
    .venv\\Scripts\\python.exe tools\\doctor.py --json
    .venv\\Scripts\\python.exe tools\\doctor.py --port 8765

检查项：
  1. Python 版本与解释器（是否 venv）
  2. requirements.txt 里的四个依赖是否可导入
  3. config.json 是否可解析、关键字段是否齐全（不打印任何密码/哈希）
  4. config/分类规则.json 是否可解析
  5. apps/*/plugin.py 插件数量与空目录
  6. 8765 端口当前是否被占用（只探测，不启动服务）
  7. Edge 可执行文件（三个浏览器脚本需要）
  8. data / logs / docs/screenshots 目录是否可写

只读：不启动服务、不写配置、不改任何文件。
退出码：有 FAIL 项返回 1，否则 0（WARN 不影响退出码）。
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import socket
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REQUIRED = [
    ("fastapi", "FastAPI"),
    ("uvicorn", "uvicorn"),
    ("pydantic", "pydantic"),
    ("flask", "Flask"),
]
EDGE_CANDIDATES = [
    Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
    Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
]
RESULTS = []


def _ensure_utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass


def add(status: str, name: str, detail: str, hint: str = "") -> None:
    RESULTS.append({"status": status, "name": name, "detail": detail, "hint": hint})


def _version_of(module: str) -> str:
    try:
        from importlib import metadata

        return metadata.version(module)
    except Exception:
        return "unknown"


def check_python() -> None:
    vi = sys.version_info
    ok = vi >= (3, 8)
    in_venv = sys.prefix != getattr(sys, "base_prefix", sys.prefix)
    detail = "%d.%d.%d @ %s%s" % (
        vi.major, vi.minor, vi.micro, sys.executable,
        "（venv）" if in_venv else "（非 venv）",
    )
    hint = "" if in_venv else "建议用 .venv\\Scripts\\python.exe 运行服务与自检"
    add("OK" if ok else "FAIL", "Python 版本", detail, "" if ok else "需要 3.8+，请升级 Python")
    if hint:
        add("WARN", "解释器", "当前不是项目 venv", hint)


def check_deps() -> None:
    missing = []
    for module, label in REQUIRED:
        try:
            found = importlib.util.find_spec(module) is not None
        except (ImportError, ValueError):
            found = False
        if found:
            add("OK", "依赖 · %s" % label, _version_of(module))
        else:
            missing.append(label)
            add("FAIL", "依赖 · %s" % label, "未安装",
                "用 .venv\\Scripts\\python.exe -m pip install -r requirements.txt")
    if missing:
        add("WARN", "依赖汇总", "缺少 %s；server/browser 组自检会失败" % "、".join(missing),
            "纯逻辑单测（test_match/test_rules/lint_contract）仍可运行")


def check_config() -> None:
    cfg_path = ROOT / "config.json"
    if not cfg_path.exists():
        add("FAIL", "config.json", "不存在", "先运行一次 run.py 或启动软件中心.bat 生成")
    else:
        try:
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        except Exception as exc:
            add("FAIL", "config.json", "解析失败：%s" % exc, "从 config.example.json 重建")
        else:
            required = ["username", "password_hash", "apps"]
            missing = [k for k in required if not cfg.get(k) and cfg.get(k) != []]
            apps = cfg.get("apps")
            count = len(apps) if isinstance(apps, list) else -1
            if missing:
                add("FAIL", "config.json", "缺少字段：%s" % "、".join(missing))
            else:
                add("OK", "config.json", "可解析，apps=%d，用户=%s" % (count, cfg.get("username")))
            roots = cfg.get("scan_roots") or []
            add("OK" if roots else "WARN", "扫描目录",
                "scan_roots=%d 个" % len(roots),
                "" if roots else "还没配置扫描目录，首页会是空的")


def check_rules() -> None:
    path = ROOT / "config" / "分类规则.json"
    if not path.exists():
        add("WARN", "分类规则", "config/分类规则.json 不存在，将回退内置默认规则")
        return
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        add("WARN", "分类规则", "解析失败，将回退内置默认：%s" % exc)
        return
    add("OK", "分类规则", "categories=%d，keywords 分组=%d" % (
        len(data.get("categories") or []), len(data.get("keywords") or {})))


def check_plugins() -> None:
    apps_dir = ROOT / "apps"
    if not apps_dir.is_dir():
        add("FAIL", "插件目录", "apps/ 不存在")
        return
    plugins = sorted(p.parent.name for p in apps_dir.glob("*/plugin.py"))
    active = [name for name in plugins if not name.startswith("_")]
    dirs = sorted(p.name for p in apps_dir.iterdir() if p.is_dir())
    # 下划线开头的是基础设施；app/ 是历史嵌套应用目录，不是插件
    infra = {"_shared", "_toolbox", "_插件模板", "app"}
    missing = [d for d in dirs if d not in plugins and d not in infra]
    add("OK", "插件目录", "已注册 plugin.py 的插件 %d 个" % len(active))
    if missing:
        add("WARN", "插件目录", "有目录但没有 plugin.py：%s" % "、".join(missing),
            "可能是静态页或未完成的插件")


def check_port(port: int) -> None:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(0.6)
    try:
        code = sock.connect_ex(("127.0.0.1", port))
    finally:
        sock.close()
    if code == 0:
        add("WARN", "端口 %d" % port, "已被占用（可能 WebLauncher 正在运行）",
            "自检脚本都用临时端口，不冲突；只有 browser_smoke 需要它")
    else:
        add("OK", "端口 %d" % port, "空闲")


def check_edge() -> None:
    for path in EDGE_CANDIDATES:
        if path.exists():
            add("OK", "Edge", str(path))
            return
    add("WARN", "Edge", "未找到 msedge.exe",
        "browser_smoke / browser_template_test / mobile_audit 需要 Edge")


def check_dirs() -> None:
    for rel in ("data", "logs", "docs/screenshots"):
        path = ROOT / rel
        if not path.exists():
            add("WARN", "目录 · %s" % rel, "不存在", "运行时会自动创建（logs/data），截图目录需手动建")
        elif not os.access(str(path), os.W_OK):
            add("FAIL", "目录 · %s" % rel, "不可写")
        else:
            add("OK", "目录 · %s" % rel, "可写")


def check_tools() -> None:
    scripts = sorted(p.name for p in (ROOT / "tools").glob("*.py"))
    add("OK", "tools 脚本", "%d 个" % len(scripts))
    if not (ROOT / "tools" / "README.md").exists():
        add("WARN", "tools 文档", "缺少 tools/README.md")


def main() -> int:
    _ensure_utf8()
    ap = argparse.ArgumentParser(description="WebLauncher 环境体检（只读）")
    ap.add_argument("--port", type=int, default=8765, help="要探测的端口（默认 8765）")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    args = ap.parse_args()

    check_python()
    check_deps()
    check_config()
    check_rules()
    check_plugins()
    check_port(args.port)
    check_edge()
    check_dirs()
    check_tools()

    fails = [r for r in RESULTS if r["status"] == "FAIL"]
    warns = [r for r in RESULTS if r["status"] == "WARN"]

    if args.json:
        print(json.dumps({
            "root": str(ROOT),
            "python": sys.version,
            "results": RESULTS,
            "summary": {"ok": len(RESULTS) - len(fails) - len(warns),
                        "warn": len(warns), "fail": len(fails)},
        }, ensure_ascii=False, indent=2))
    else:
        print("=" * 78)
        print("WebLauncher 环境体检 · %s" % ROOT)
        print("=" * 78)
        marks = {"OK": "✅", "WARN": "⚠️ ", "FAIL": "❌"}
        width = max(len(r["name"]) for r in RESULTS) if RESULTS else 10
        for r in RESULTS:
            print("%s %-*s %s" % (marks[r["status"]], width, r["name"], r["detail"]))
            if r["hint"] and r["status"] != "OK":
                print("   %s└ %s" % (" " * width, r["hint"]))
        print("-" * 78)
        print("通过 %d · 警告 %d · 失败 %d" % (
            len(RESULTS) - len(fails) - len(warns), len(warns), len(fails)))
        if fails:
            print("失败项需要先修，否则 server/browser 组自检会连带失败。")

    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
