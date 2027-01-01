# -*- coding: utf-8 -*-
"""命令行版「文件名快速重绑」：指定一个目录，按 config.json 里的 EXE 名字秒级索引并重绑。

用法：
    python tools/fast_name_rebind.py "D:\\exe\\桌面宠物"          # 只预览，不改配置
    python tools/fast_name_rebind.py "D:\\exe\\桌面宠物" --apply  # 自动备份后一键重绑
    python tools/fast_name_rebind.py "D:\\exe\\桌面宠物" --unmatched  # 列出无同名候选的条目
    python tools/fast_name_rebind.py "D:\\exe\\桌面宠物" --save-index idx.json
    python tools/fast_name_rebind.py "D:\\exe\\桌面宠物" --use-index idx.json --apply
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
APPS_DIR = BASE_DIR / "apps"


def parse_args():
    p = argparse.ArgumentParser(description="按已知 EXE 文件名在指定目录建索引并一键重绑")
    p.add_argument("root", nargs="?", default="", help="要索引的单个目录（默认取 scan_roots[0]）")
    p.add_argument("--config", default="", help="指定 config.json 路径（默认项目内 config.json）")
    p.add_argument("--depth", type=int, default=12, help="最大目录深度（默认 12）")
    p.add_argument("--max-dirs", type=int, default=20000, help="最多遍历目录数（默认 20000）")
    p.add_argument("--seconds", type=float, default=20.0, help="遍历秒上限（默认 20）")
    p.add_argument("--apply", action="store_true", help="写回配置（默认只预览；执行前自动备份）")
    p.add_argument("--include-medium", action="store_true", help="把通用名等中置信候选也纳入重绑")
    p.add_argument("--unmatched", action="store_true", help="额外列出没有同名候选的条目")
    p.add_argument("--save-index", default="", help="把本次文件名索引保存为 JSON，供下次 --use-index 复用")
    p.add_argument("--use-index", default="", help="复用已保存的文件名索引 JSON（跳过遍历）")
    p.add_argument("--json", action="store_true", help="以 JSON 输出完整结果")
    return p.parse_args()


def main() -> int:
    args = parse_args()
    if args.config:
        os.environ["WELLAUNCHER_CONFIG"] = str(Path(args.config).resolve())
    for p in (str(APPS_DIR), str(APPS_DIR / "toolbox-nameindex"), str(BASE_DIR)):
        if p not in sys.path:
            sys.path.insert(0, p)

    import nameindex_core as core  # noqa: E402
    from weblauncher import config as wc  # noqa: E402

    cfg = wc.load_config()
    root = args.root or (wc.get_scan_roots(cfg)[0] if wc.get_scan_roots(cfg) else "")
    if not root or not os.path.isdir(root):
        print("索引目录不存在：%s" % root, file=sys.stderr)
        return 2

    index = None
    if args.use_index:
        with open(args.use_index, "r", encoding="utf-8") as f:
            data = json.load(f)
        index = data.get("index") if isinstance(data, dict) else None
        if not isinstance(index, dict):
            print("索引文件格式不正确：%s" % args.use_index, file=sys.stderr)
            return 2
        print("已加载缓存索引：%s（%d 个文件名）" % (args.use_index, len(index)))
    elif args.save_index:
        names = core.collect_target_names(cfg)
        index, istats = core.build_name_index(root, set(names), max_depth=args.depth,
                                              max_dirs=args.max_dirs, seconds=args.seconds)
        Path(args.save_index).write_text(
            json.dumps({"root": root, "generated": datetime.now().isoformat(timespec="seconds"),
                        "stats": istats, "index": index}, ensure_ascii=False), encoding="utf-8")
        print("索引已保存：%s（遍历 %d 目录，命中 %d 项，%.2fs）" % (
            args.save_index, istats["dirs"], istats["hits"], istats["elapsed"]))

    t0 = time.time()
    plan = core.make_plan(cfg, root, max_depth=args.depth, max_dirs=args.max_dirs,
                          seconds=args.seconds, top_k=3, index=index)
    stats = plan["stats"]

    if args.json:
        print(json.dumps(plan, ensure_ascii=False, indent=2))
        return 0

    print("目录：%s" % root)
    print("失效 %d 条 · 目标文件名 %d 个 · 精确命中 %d(高置信 %d) · 无候选 %d · 耗时 %.2fs" % (
        stats["dead"], stats["target_names"], stats["matched"], stats["high"],
        stats["unmatched"], time.time() - t0))
    if stats["index_truncated"]:
        print("⚠️ 本次遍历达到预算被截断，可调大 --seconds / --max-dirs")
    print("-" * 96)
    choices = core.default_choices(plan, include_medium=args.include_medium)
    for it in plan["items"]:
        cs = it["candidates"]
        if cs:
            best = cs[0]
            flag = "HIGH" if it["confidence"] == "high" and best["allowed"] else (
                "MED " if best["allowed"] else "ROOT?")
            mark = "*" if str(it["id"]) in choices else " "
            print("[%s]%s %-30s %-38s -> %s" % (
                flag, mark, it["name"][:30], it["target_name"][:38], best["path"]))
            for alt in cs[1:]:
                print("      备选(锚点 %d): %s" % (alt["score"], alt["path"]))
        elif args.unmatched:
            print("[NO ]  %-30s %-38s 原路径: %s" % (
                it["name"][:30], it["target_name"][:38], it["old_exe"] or it["old_dir"]))
    print("-" * 96)
    print("* 表示默认将重绑（高置信且允许绑定）；中置信需 --include-medium 才会纳入")

    if not args.apply:
        print("预览模式：未修改 config.json。确认无误后加 --apply 执行重绑。")
        return 0
    if not choices:
        print("没有可重绑的条目。")
        return 0

    backup_dir = wc.BASE_DIR / "config_backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup = backup_dir / ("fast_name_rebind_%s.json" % datetime.now().strftime("%Y%m%d_%H%M%S"))
    shutil.copy2(wc.CONFIG_PATH, backup)
    print("已备份：%s" % backup)

    ok_items, fail_items = core.apply_choices_local(cfg, choices)
    if ok_items:
        wc.save_config(cfg)
    print("重绑完成：成功 %d，失败 %d" % (len(ok_items), len(fail_items)))
    for x in fail_items:
        print("  [失败] %s -> %s : %s" % (x["id"], x["path"], x["detail"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
