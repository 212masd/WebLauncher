# -*- coding: utf-8 -*-
"""接口宪法体检：扫描前端 fetch/api 调用路径，检查是否都在 docs/接口宪法.md 里登记过。

规则：
- 前端路径里的模板变量（``${...}``）统一抽象成 ``{}`` 占位；
- 宪法里的 ``{id}`` 之类占位同样抽象成 ``{}``；
- 只要前端调用能匹配上宪法里的某条路径（含占位）即通过；
- 额外检查：代码里声明的路由是否都写进了宪法（缺失只告警，不致命）。

用法：
    python tools/lint_contract.py            # 体检项目自身
    python tools/lint_contract.py --strict   # 有告警也返回非 0
"""

from __future__ import annotations

import argparse
import os
import re
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FRONTEND_DIR = os.path.join(BASE, "frontend")
DOC = os.path.join(BASE, "docs", "接口宪法.md")
SRC_FILES = [
    os.path.join(BASE, "weblauncher", "api.py"),
    os.path.join(BASE, "weblauncher", "main.py"),
]

FETCH_RE = re.compile(r"(?:fetch|api)\(\s*[`'\"]([^`'\"]+)[`'\"]")
HREF_RE = re.compile(r"location\.href\s*=\s*[`'\"]([^`'\"]+)[`'\"]")
DOC_PATH_RE = re.compile(r"`(/[A-Za-z0-9_\-/{}.]*)`")
ROUTE_RE = re.compile(r"@(?:router|app)\.(get|post|patch|delete|put)\(\s*[\"']([^\"']+)[\"']")


def norm(path: str) -> str:
    """把路径里的具体段抽象掉：/api/apps/abc -> /api/apps/{}；跳过静态资源。"""
    path = path.split("?")[0].strip()
    path = re.sub(r"\$\{[^}]*\}", "{}", path)
    if not path.startswith("/"):
        path = "/" + path
    parts = path.split("/")
    out = []
    for i, seg in enumerate(parts):
        if seg == "":
            out.append(seg)
            continue
        if seg.startswith("{") or seg.startswith("$"):
            out.append("{}")
        elif i >= 3 and "/" in path and path.split("/")[1] in ("api", "apps") and not seg.isdigit():
            # /api/apps/<id>、/apps/<name>/api/... 里的动态段
            out.append("{}" if "/api/apps/" in path or "api/" in path or "/apps/" in path else seg)
        else:
            out.append(seg)
    return "/".join(out)


def collect_frontend_paths():
    found = {}
    for root, _dirs, files in os.walk(FRONTEND_DIR):
        if "垃圾" in root:
            continue
        for f in files:
            if not f.endswith(".js"):
                continue
            full = os.path.join(root, f)
            try:
                text = open(full, encoding="utf-8", errors="replace").read()
            except Exception:
                continue
            for rx in (FETCH_RE, HREF_RE):
                for m in rx.finditer(text):
                    p = m.group(1)
                    if p.startswith("/") and not p.startswith("/static"):
                        found.setdefault(norm(p), set()).add(os.path.relpath(full, BASE))
    return found


def collect_doc_paths():
    if not os.path.exists(DOC):
        return set()
    text = open(DOC, encoding="utf-8").read()
    out = set()
    for m in DOC_PATH_RE.finditer(text):
        p = m.group(1)
        if not p.startswith("/api") and not p.startswith("/apps") and p not in ("/", "/login"):
            continue
        out.add(norm(p))
        out.add(norm(p.rstrip("/") or "/"))
    return out


def collect_routes():
    routes = set()
    for f in SRC_FILES:
        if not os.path.exists(f):
            continue
        text = open(f, encoding="utf-8").read()
        for m in ROUTE_RE.finditer(text):
            routes.add((m.group(1).upper(), norm(m.group(2))))
    return routes


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--strict", action="store_true")
    args = ap.parse_args()

    fe = collect_frontend_paths()
    doc = collect_doc_paths()
    routes = collect_routes()

    print("=" * 78)
    print("接口宪法体检 · %s" % os.path.relpath(DOC, BASE))
    print("=" * 78)
    print("前端调用路径：%d 个    宪法登记路径：%d 条    代码路由：%d 条"
          % (len(fe), len(doc), len(routes)))

    bad = []
    for p in sorted(fe):
        ok = p in doc or (p + "/") in doc or (p.rstrip("/")) in doc
        mark = "✅" if ok else "❌"
        print("%s %-40s  ← %s" % (mark, p, ", ".join(sorted(fe[p]))))
        if not ok:
            bad.append(p)

    warns = []
    for method, p in sorted(routes):
        if p not in doc and (p.rstrip("/")) not in doc:
            warns.append("%s %s" % (method, p))

    print("-" * 78)
    if bad:
        print("❌ 未登记的前端路径 %d 个：" % len(bad))
        for p in bad:
            print("   - %s" % p)
    else:
        print("✅ 前端所有 fetch/api 路径都已在宪法里登记")
    if warns:
        print("⚠️ 代码里有、宪法里没写的路由 %d 条：" % len(warns))
        for w in warns:
            print("   - %s" % w)
    else:
        print("✅ 代码路由全部在宪法里有对应条目")

    code = 0
    if bad:
        code = 1
    elif warns and args.strict:
        code = 1
    return code


if __name__ == "__main__":
    sys.exit(main())
