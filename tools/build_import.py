#!/usr/bin/env python3
"""路径 → 应用管家批量导入格式（JSON 数组）生成器。

解决"不想手写 config.json / 导入 JSON"的痛点：把你手上的各种路径丢进来，
自动扫描 exe、挑主程序、猜分类、生成可直接粘贴到网页「批量导入」框的 JSON。

支持的输入（可混用，位置参数）：
  1. 绝对路径文件   D:\\Games\\A\game.exe
  2. 绝对路径目录   D:\\Games\\A          （自动挑主 exe）
  2. 相对路径       ./Games/A           （相对 --base，默认当前目录）
  3. 通配符模式     "D:\\Games\\*\\*.exe"  （* ? [] 交给 glob）
  4. 模糊名称       Genshin / 原神        （在 --base 下按名字递归搜索，受预算限制）
  5. 文本清单文件   @list.txt            （每行一条，支持 # 注释，同样按上面规则解析）

输出：app-manager「批量导入」文本框可直接粘贴的 JSON 数组。
默认打印到 stdout；-o 写文件；--preview 只打印人类可读预览。

例子：
  python tools/build_import.py "D:\\Games\\原神" "C:\\Tools\\7z.exe"
  python tools/build_import.py --base "D:\\Games" "原神" "Genshin*"
  python tools/build_import.py --base "D:\\Games" "*.exe" -o import.json
  python tools/build_import.py @my_paths.txt --preview

安全：只读扫描；排除系统噪声 exe；模糊搜索有深度/目录数/时间预算；
生成的 exe 若在宿主扫描根之外会自动带 custom:true，确保能被启动。
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import os
import re
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from weblauncher import rules, scanner, config as wcfg  # noqa: E402

WILDCARD = re.compile(r"[*?\[\]]")


# ------------------------------------------------------------------ 路径解析
def _expand_user(p: str) -> str:
    return os.path.expandvars(os.path.expanduser(p))


def _looks_like_path(s: str) -> bool:
    """含路径分隔符、盘符、或 . 开头/点号且不像纯关键词 → 当路径处理。"""
    s = s.strip()
    return ("/" in s or "\\" in s or s.startswith(".")
            or bool(re.match(r"^[A-Za-z]:", s)) or s.endswith(".exe"))


def _resolve_one(raw: str, base: Path) -> list[Path]:
    """把一条输入解析为候选 Path 列表（可能是 exe、目录、或 glob 结果）。"""
    s = _expand_user(raw.strip().strip('"\'')).strip()
    if not s:
        return []

    # 相对路径：以 --base 为基准
    p = Path(s)
    if not p.is_absolute():
        p = base / p

    # 通配符模式：从第一个含通配符的组件之前的固定目录开始 glob，
    # 支持 "D:\\Games\\*\\*.exe" 这类多级通配（parent 直接 glob 会因目录名含 * 报错）。
    if WILDCARD.search(s):
        try:
            parts = p.parts
            idx = next((i for i, part in enumerate(parts) if WILDCARD.search(part)), len(parts))
            fixed = Path(p.anchor).joinpath(*parts[1:idx]) if p.is_absolute() \
                else Path(*parts[:idx])
            pattern = "/".join(parts[idx:])
            if not pattern:
                return [fixed] if fixed.exists() else []
            return [x for x in fixed.glob(pattern) if x.is_file() or x.is_dir()]
        except (OSError, ValueError, NotImplementedError):
            return []

    if p.exists():
        return [p]

    # 不确定名称：在 base 下按名字模糊递归搜索（受预算）
    return _fuzzy_find(s, base)


def _fuzzy_find(keyword: str, base: Path,
                max_depth: int = 4, max_dirs: int = 6000,
                seconds: float = 6.0, limit: int = 12) -> list[Path]:
    """按名称子串递归搜索目录/exe；深度/目录数/时间三重预算防止扫爆。"""
    if not base.is_dir():
        return []
    key = keyword.lower()
    hits: list[Path] = []
    visited = 0
    deadline = time.time() + seconds

    def walk(d: Path, depth: int):
        nonlocal visited
        if depth > max_depth or visited >= max_dirs or time.time() > deadline:
            return
        if len(hits) >= limit:
            return
        try:
            with os.scandir(d) as it:
                for e in it:
                    if visited >= max_dirs or len(hits) >= limit or time.time() > deadline:
                        return
                    visited += 1
                    try:
                        n = e.name.lower()
                        if key in n and (e.is_dir(follow_symlinks=False)
                                         or n.endswith(".exe")):
                            hits.append(Path(e.path))
                    except OSError:
                        continue
                    if e.is_dir(follow_symlinks=False) and depth < max_depth:
                        if e.name.lower() not in scanner.SKIP_DIRS and not e.name.startswith("$"):
                            walk(Path(e.path), depth + 1)
        except OSError:
            return

    walk(base, 0)
    return hits


# ------------------------------------------------------------------ 生成条目
def _choose_exe(path: Path, budget: dict) -> tuple[str, str]:
    """返回 (exe_path, kind)。"""
    if path.is_file() and path.suffix.lower() == ".exe":
        return str(path), "exe"
    if path.is_dir():
        exe, kind = scanner.pick_main_exe(str(path), path.name, budget)
        return exe or "", kind
    return "", "folder"


def _name_for(path: Path, exe: str, kind: str) -> str:
    if kind == "folder":
        return rules.clean_folder_name(path.name) or path.name
    stem = Path(exe).stem
    name = scanner.beautify_name(stem)
    # 若 exe 在子目录里且名字很泛（如 game/start），用上层目录名更有辨识度
    if len(name) <= 4 and path.is_dir():
        parent = rules.clean_folder_name(path.name) or path.name
        if parent and parent.lower() not in rules.generic_names():
            return parent
    return name or stem


def _category_for(path: Path, exe: str) -> str:
    dirname = path.name if path.is_dir() else (Path(exe).parent.name if exe else path.name)
    folder = ""
    # 扫描根下第一层目录名可当分类线索
    for root in wcfg.get_scan_roots(wcfg.load_config()):
        try:
            rel = Path(path).resolve().relative_to(Path(root).resolve())
            parts = rel.parts
            if parts:
                folder = parts[0] if Path(path).is_dir() else (parts[0] if parts else "")
            break
        except (ValueError, OSError):
            continue
    try:
        cat = scanner._categorize_entry(folder, dirname)
        if cat in rules.categories() and cat != "全部":
            return cat
    except Exception:
        pass
    for cat, kws in rules.keywords().items():
        hay = (dirname + " " + (Path(exe).stem if exe else "")).lower()
        if any(k.lower() in hay for k in kws):
            return cat
    return "其他"


def build_entry(path: Path, budget: dict, allow_outside: bool) -> dict | None:
    exe, kind = _choose_exe(path, budget)
    if not exe and kind != "folder":
        return None
    # 跳过噪声 exe（setup/卸载器/组件等）
    if exe and scanner.NOISE_EXE.search(os.path.basename(exe)):
        exe, kind = "", "folder"
    roots = wcfg.get_scan_roots(wcfg.load_config())
    inside = (not exe) or scanner.is_inside_any(exe, roots) or scanner.is_inside_any(str(path), roots)
    return {
        "name": _name_for(path, exe, kind),
        "exe": exe,
        "dir": str(path) if path.is_dir() else (str(Path(exe).parent) if exe else ""),
        "root": str(path.parent) if path.is_file() else str(path),
        "kind": kind,
        "category": _category_for(path, exe),
        "enabled": True,
        "custom": bool(allow_outside or not inside),
        "pinned": False,
        "tags": [],
        "rating": 0,
        "notes": "",
    }


# ------------------------------------------------------------------ 主流程
def _read_list_file(p: Path) -> list[str]:
    lines = []
    for line in p.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            lines.append(line)
    return lines


def main() -> None:
    ap = argparse.ArgumentParser(description="路径 → 应用管家批量导入 JSON")
    ap.add_argument("inputs", nargs="+", help="路径/通配/关键词，或 @清单文件")
    ap.add_argument("--base", default=str(Path.cwd()),
                    help="相对路径与模糊搜索的基准目录（默认当前目录）")
    ap.add_argument("-o", "--output", help="写入 JSON 文件；不写则打印到 stdout")
    ap.add_argument("--preview", action="store_true", help="打印人类可读预览而非 JSON")
    ap.add_argument("--no-fuzzy", action="store_true", help="关闭模糊名称搜索")
    ap.add_argument("--max-depth", type=int, default=3, help="挑主 exe 的扫描深度（默认 3）")
    ap.add_argument("--max-dirs", type=int, default=300, help="挑主 exe 的目录数预算")
    ap.add_argument("--seconds", type=float, default=2.0, help="挑主 exe 的时间预算（秒）")
    ap.add_argument("--outside", action="store_true", help="允许扫描根外程序（默认也允许，仅显式提醒）")
    args = ap.parse_args()

    base = Path(_expand_user(args.base)).resolve()
    if not base.is_dir():
        print(f"基准目录不存在：{base}", file=sys.stderr)
        sys.exit(2)

    budget = {"max_depth": args.max_depth, "max_dirs": args.max_dirs, "time": args.seconds}

    raw_inputs: list[str] = []
    for item in args.inputs:
        if item.startswith("@"):
            lf = Path(_expand_user(item[1:]))
            if not lf.is_file():
                print(f"清单文件不存在：{lf}", file=sys.stderr)
                sys.exit(2)
            raw_inputs.extend(_read_list_file(lf))
        else:
            raw_inputs.append(item)

    candidates: list[Path] = []
    seen: set[str] = set()
    for raw in raw_inputs:
        if not args.no_fuzzy and not _looks_like_path(raw):
            found = _fuzzy_find(raw, base)
        else:
            found = _resolve_one(raw, base)
        if not found:
            print(f"[跳过] 未找到匹配：{raw}", file=sys.stderr)
        for c in found:
            key = str(c).lower()
            if key not in seen:
                seen.add(key)
                candidates.append(c)

    entries = []
    for c in candidates:
        e = build_entry(c, budget, args.outside)
        if e:
            entries.append(e)

    # 去重（按 name+exe），稳定顺序
    dedup, keys = [], set()
    for e in entries:
        k = (e["name"].lower(), e["exe"].lower())
        if k in keys:
            continue
        keys.add(k)
        dedup.append(e)

    if args.preview:
        print(f"共 {len(dedup)} 条（基准：{base}）\n")
        for i, e in enumerate(dedup, 1):
            print(f"{i:2}. {e['name']}  [{e['category']}/{e['kind']}]")
            print(f"     exe : {e['exe'] or '(无，按文件夹打开)'}")
            print(f"     dir : {e['dir']}")
            print(f"     tags: {e['tags']}  custom={e['custom']}")
    else:
        payload = json.dumps(dedup, ensure_ascii=False, indent=2)
        if args.output:
            out = Path(_expand_user(args.output))
            if not out.is_absolute():
                out = base / out
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(payload, encoding="utf-8")
            print(f"已写入 {out}（{len(dedup)} 条），可直接粘贴到网页「批量导入」框。")
        else:
            print(payload)


if __name__ == "__main__":
    main()
