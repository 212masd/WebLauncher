#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tools/ 目录索引生成器（只读）：从每个脚本的 docstring 与 argparse 提取说明。

用法：
    python tools/tools_index.py            # 打印 Markdown 表格
    python tools/tools_index.py --json     # 机器可读 JSON
    python tools/tools_index.py --check    # 文档体检：脚本要有说明，且被 README 收录
    python tools/tools_index.py --write tools/工具索引.generated.md

特点：
- 只读：不会 import 或执行被扫描的脚本，也不会改任何文件（--write 除外）；
- 纯标准库，Python 3.8+ 可用；
- --check 失败时退出码 1，方便接进 run_checks.py。
"""
from __future__ import annotations

import argparse
import ast
import json
import sys
import warnings
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parent
README = TOOLS_DIR / "README.md"
SKIP = {"__init__.py"}


def _ensure_utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass


def _summary(doc: str) -> str:
    """取 docstring 的第一段（遇到空行即停），压成一行。"""
    lines = []
    for line in (doc or "").splitlines():
        text = line.strip()
        if not text:
            if lines:
                break
            continue
        lines.append(text)
    return " ".join(lines)


def _argparse_flags(tree: ast.AST) -> list:
    """收集 add_argument 的选项字符串（字面量），最多 6 个。"""
    flags = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if not (isinstance(func, ast.Attribute) and func.attr == "add_argument"):
            continue
        for arg in node.args:
            if not isinstance(arg, ast.Constant) or not isinstance(arg.value, str):
                continue
            value = arg.value
            label = value if value.startswith("-") else "<%s>" % value
            if label not in flags:
                flags.append(label)
        if len(flags) >= 6:
            break
    return flags[:6]


def _tags(tree: ast.AST) -> list:
    """按 AST 特征打标签，帮助判断脚本会不会起服务 / 开浏览器 / 写文件。

    只看真实的 import 与调用，避免把源码里的字符串常量误当成行为。
    """
    found = set()
    imports = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imports.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                imports.add(node.module.split(".")[0])
            for alias in node.names:
                if alias.name == "CDP":
                    found.add("真浏览器")
        elif isinstance(node, ast.Name) and node.id == "CDP":
            found.add("真浏览器")
        elif isinstance(node, ast.Attribute):
            if node.attr in ("write_text", "write_bytes", "copyfile", "copy2"):
                found.add("会写文件")
            if node.attr in ("mkdtemp", "TemporaryDirectory"):
                found.add("临时目录")
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if (isinstance(target, ast.Subscript)
                        and isinstance(target.value, ast.Attribute)
                        and target.value.attr == "environ"):
                    slice_node = target.slice
                    if isinstance(slice_node, getattr(ast, "Index", ())):
                        slice_node = slice_node.value  # Python 3.8
                    key = getattr(slice_node, "value", "")
                    if isinstance(key, str) and "WELLAUNCHER_CONFIG" in key:
                        found.add("临时配置")
    if "unittest" in imports:
        found.add("单测")
    if "uvicorn" in imports:
        found.add("临时服务")
    order = ["单测", "临时服务", "真浏览器", "临时目录", "临时配置", "会写文件"]
    return [tag for tag in order if tag in found]


def collect() -> list:
    items = []
    for path in sorted(TOOLS_DIR.glob("*.py")):
        if path.name in SKIP:
            continue
        source = path.read_text(encoding="utf-8")
        item = {
            "script": path.name,
            "title": "",
            "summary": "",
            "flags": [],
            "tags": [],
            "lines": len(source.splitlines()),
            "syntax": "ok",
        }
        try:
            with warnings.catch_warnings():
                # 3.12 会对旧 docstring 里的 \G 之类转义报 SyntaxWarning，忽略即可
                warnings.simplefilter("ignore")
                tree = ast.parse(source)
        except SyntaxError as exc:
            item["syntax"] = "line %s: %s" % (exc.lineno, exc.msg)
            items.append(item)
            continue
        doc = ast.get_docstring(tree) or ""
        item["tags"] = _tags(tree)
        item["summary"] = _summary(doc)
        item["title"] = (doc.splitlines()[0].strip() if doc.strip() else "")
        item["flags"] = _argparse_flags(tree)
        items.append(item)
    return items


def to_markdown(items: list) -> str:
    lines = [
        "| 脚本 | 作用 | 主要参数 | 特征 |",
        "| --- | --- | --- | --- |",
    ]
    for it in items:
        summary = it["summary"].replace("|", "\\|") or "（缺少 docstring）"
        flags = " ".join("`%s`" % f for f in it["flags"]) or "—"
        tags = "、".join(it["tags"]) or "—"
        lines.append("| `%s` | %s | %s | %s |" % (it["script"], summary, flags, tags))
    return "\n".join(lines) + "\n"


def check(items: list) -> list:
    """返回问题列表；为空表示通过。"""
    problems = []
    readme = README.read_text(encoding="utf-8") if README.exists() else ""
    for it in items:
        name = it["script"]
        if it["syntax"] != "ok":
            problems.append("%s 语法错误：%s" % (name, it["syntax"]))
            continue
        if not it["summary"]:
            problems.append("%s 缺少模块 docstring（第一段会被当作一句话说明）" % name)
        if README.exists() and name not in readme:
            problems.append("%s 未出现在 tools/README.md" % name)
    return problems


def main() -> int:
    _ensure_utf8()
    ap = argparse.ArgumentParser(description="tools/ 目录索引生成器（只读）")
    ap.add_argument("--json", action="store_true", help="输出 JSON 而不是 Markdown")
    ap.add_argument("--check", action="store_true", help="文档体检，失败退出码 1")
    ap.add_argument("--write", metavar="PATH", help="把 Markdown 写入指定文件")
    args = ap.parse_args()

    items = collect()

    if args.check:
        problems = check(items)
        if problems:
            print("tools 文档体检：发现 %d 个问题" % len(problems))
            for p in problems:
                print("  -", p)
            return 1
        print("tools 文档体检通过：%d 个脚本都有说明，且已被 README 收录" % len(items))
        return 0

    text = json.dumps(items, ensure_ascii=False, indent=2) if args.json else to_markdown(items)
    if args.write:
        Path(args.write).write_text(text, encoding="utf-8")
        print("written:", args.write, "(%d 个脚本)" % len(items))
    else:
        print(text, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
