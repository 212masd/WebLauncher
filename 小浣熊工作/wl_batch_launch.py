#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""WebLauncher 批量启动器：按清单/分类一次启动多个应用。

安全设计：默认 dry-run（只打印计划，不真正启动），真正启动必须显式加 --yes。

用法：
    python wl_batch_launch.py --url http://192.168.1.3:8765 \\
        --username admin --password xxx \\
        --items "VS Code,PotPlayer" --yes          # 按名称启动
    python wl_batch_launch.py --file mylist.txt --yes --delay 1.0
    python wl_batch_launch.py --category 开发办公 --category 系统工具 --yes
    python wl_batch_launch.py --items "xxx"        # 不加 --yes 就是 dry-run

清单文件格式（--file）：
- .txt：每行一个名称或 id，# 开头是注释，空行忽略；
- .json：["名称1", "名称2"] 或 [{"name": "名称", "category": "分类"}, ...]。

说明：
- 名称解析走 wl_client.resolve_app：id 精确 > 名称精确 > 子串匹配；
  匹配到多个应用会报错并列出候选，不会乱启动。
- 已启用检查：分类展开只取 enabled != False 的条目。
- 退出码：全部成功 0；有失败/跳过 1；参数错误 2。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

from wl_client import (
    WebLauncherClient,
    WLBadRequestError,
    WLNotFoundError,
    WebLauncherError,
)


def _utf8_console():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def parse_list_file(path: Path) -> list:
    """解析清单文件，返回 [{"query": str, ...}, ...]。"""
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError as e:
        raise SystemExit(f"无法读取清单文件 {path}：{e}")
    if path.suffix.lower() == ".json":
        data = json.loads(text)
        if isinstance(data, dict):
            data = data.get("items", [])
        if not isinstance(data, list):
            raise SystemExit('JSON 清单格式错误：应为数组或 {"items": [...]}')
        items = []
        for it in data:
            if isinstance(it, str) and it.strip():
                items.append({"query": it.strip()})
            elif isinstance(it, dict) and (it.get("name") or it.get("id")):
                items.append({"query": str(it.get("name") or it.get("id")),
                              "category": it.get("category")})
            else:
                raise SystemExit(f"JSON 清单里出现不支持的元素：{it!r}")
        return items
    items = []
    for lineno, line in enumerate(text.splitlines(), 1):
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        items.append({"query": s, "line": lineno})
    return items


def build_plan(c: WebLauncherClient, args) -> tuple:
    """构造启动计划。返回 (plan, errors)。"""
    queries: list = []
    if args.items:
        queries.extend({"query": q.strip()}
                       for q in args.items.split(",") if q.strip())
    if args.file:
        queries.extend(parse_list_file(Path(args.file)))

    all_apps = c.apps().get("apps", [])
    plan, seen, errors = [], set(), []

    for cat in args.category or []:
        in_cat = [a for a in all_apps
                  if a.get("category") == cat and a.get("enabled", True)]
        if not in_cat:
            errors.append(f"分类「{cat}」下没有启用的应用")
            continue
        for a in in_cat:
            if a.get("id") not in seen:
                seen.add(a["id"])
                plan.append({"app": a, "source": f"分类[{cat}]"})

    for q in queries:
        try:
            app = c.resolve_app(q["query"], apps=all_apps)
        except (WLNotFoundError, WLBadRequestError) as e:
            errors.append(f"「{q['query']}」：{e}")
            continue
        if app.get("id") in seen:
            continue
        seen.add(app["id"])
        plan.append({"app": app, "source": "清单"})
    return plan, errors


def main(argv=None) -> int:
    _utf8_console()
    p = argparse.ArgumentParser(
        prog="wl_batch_launch",
        description="WebLauncher 批量启动器（默认 dry-run，加 --yes 才真正启动）")
    p.add_argument("--url", default=os.environ.get("WL_URL", "http://127.0.0.1:8765"))
    p.add_argument("--username", default=os.environ.get("WL_USER"))
    p.add_argument("--password", default=os.environ.get("WL_PASS"))
    p.add_argument("--timeout", type=float, default=10.0)
    p.add_argument("--items", help="逗号分隔的应用名称/id")
    p.add_argument("--file", help="清单文件（.txt 每行一个；.json 数组）")
    p.add_argument("--category", action="append", help="按分类批量启动，可重复")
    p.add_argument("--delay", type=float, default=0.8,
                   help="两次启动之间的间隔秒数（默认 0.8）")
    p.add_argument("--dry-run", action="store_true",
                   help="只打印计划（默认行为，可与 --yes 区分）")
    p.add_argument("--yes", action="store_true", help="真正执行启动")
    p.add_argument("--stop-on-error", action="store_true",
                   help="第一次失败就停止后续启动")
    args = p.parse_args(argv)

    if not (args.items or args.file or args.category):
        p.error("至少提供 --items / --file / --category 之一")
    execute = args.yes and not args.dry_run

    try:
        c = WebLauncherClient(args.url, args.username, args.password,
                              timeout=args.timeout)
        plan, errors = build_plan(c, args)
    except WebLauncherError as e:
        print(f"错误：{e}", file=sys.stderr)
        return 1

    for msg in errors:
        print(f"[跳过] {msg}", file=sys.stderr)

    if not plan:
        print("没有可启动的应用。")
        return 1 if errors else 0

    mode = "执行启动" if execute else "dry-run 预览（未真正启动；确认无误后加 --yes）"
    print(f"== 批量启动计划（{mode}，共 {len(plan)} 项）==")
    for i, item in enumerate(plan, 1):
        a = item["app"]
        print(f"{i:>3}. {a.get('name', '?')}  (id={a.get('id')},"
              f" 分类={a.get('category')}, 来源={item['source']})")
        print(f"      exe: {a.get('exe') or '(文件夹类型：将打开所在文件夹)'}")
    if not execute:
        print("== dry-run 结束 ==")
        return 1 if errors else 0

    ok_list, fail_list = [], []
    for i, item in enumerate(plan, 1):
        a = item["app"]
        try:
            r = c.launch(a["id"])
            ok_list.append(a.get("name"))
            print(f"[{i}/{len(plan)}] 已启动：{a.get('name')}  {r.get('message', '')}")
        except WebLauncherError as e:
            fail_list.append((a.get("name"), str(e)))
            print(f"[{i}/{len(plan)}] 失败：{a.get('name')}  {e}", file=sys.stderr)
            if args.stop_on_error:
                print("（--stop-on-error 生效，停止后续启动）", file=sys.stderr)
                break
        if i < len(plan) and args.delay > 0:
            time.sleep(args.delay)

    print(f"== 完成：成功 {len(ok_list)}，失败 {len(fail_list)} ==")
    return 1 if fail_list else 0


if __name__ == "__main__":
    sys.exit(main())
