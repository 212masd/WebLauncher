"""toolbox-env · 环境变量透视（WebLauncher 原生插件）

只读汇总进程 / 用户 / 系统三套环境变量，默认对敏感键脱敏；分析 PATH 的重复、失效、
空格与中文路径，导出 CSV/Markdown。不会修改任何环境变量。
"""
from __future__ import annotations

import csv
import datetime as _dt
import os
import re
import sys
from pathlib import Path

_APPS = Path(__file__).resolve().parents[1]
if not (_APPS / "_toolbox").is_dir():
    _APPS = Path(r"D:\WebLauncher\apps")
if str(_APPS) not in sys.path:
    sys.path.insert(0, str(_APPS))

from _toolbox import core as tb  # noqa: E402
from fastapi import Request  # noqa: E402  （模块级：供路由注解解析，勿删）

PLUGIN = "toolbox-env"
REPORT_DIR = tb.DATA_DIR / "reports"
CACHE_STORE = "env_last_scan"
SENSITIVE = re.compile(r"(PASS|PWD|SECRET|TOKEN|KEY|CREDENTIAL|AUTH|PROXY)", re.I)

try:
    import winreg  # type: ignore
except Exception:  # pragma: no cover
    winreg = None

META = {
    "title": "环境变量透视",
    "description": "只读汇总进程/用户/系统环境变量，敏感键脱敏，分析 PATH 重复/失效/空格/中文路径",
    "version": "1.0.0",
    "group": "toolbox",
    "icon": "🌱",
}


def _mask(key: str, value: str) -> str:
    if SENSITIVE.search(key or ""):
        return "***（已脱敏，长度 %d）" % len(value or "")
    return value


def read_user_env() -> dict:
    if winreg is None:
        return {}
    out = {}
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_READ)
    except OSError:
        return out
    with key:
        i = 0
        while True:
            try:
                name, value, _kind = winreg.EnumValue(key, i)
            except OSError:
                break
            i += 1
            if isinstance(value, str):
                out[name] = value
    return out


def read_machine_env() -> dict:
    if winreg is None:
        return {}
    out = {}
    path = r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"
    try:
        key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path, 0,
                             winreg.KEY_READ | 0x0100)
    except OSError:
        return out
    with key:
        i = 0
        while True:
            try:
                name, value, _kind = winreg.EnumValue(key, i)
            except OSError:
                break
            i += 1
            if isinstance(value, str):
                out[name] = value
    return out


def analyze_path(path_value: str) -> dict:
    entries = []
    seen = {}
    for i, raw in enumerate((path_value or "").split(";")):
        if raw == "" and i == len((path_value or "").split(";")) - 1:
            continue
        cleaned = raw.strip().strip('"')
        norm = os.path.normcase(os.path.normpath(cleaned)) if cleaned else ""
        exists = bool(cleaned) and Path(cleaned).exists()
        duplicate = bool(norm and norm in seen)
        if norm and norm not in seen:
            seen[norm] = i
        entries.append({
            "index": i, "raw": raw, "path": cleaned,
            "exists": exists, "duplicate": duplicate,
            "duplicate_of": seen.get(norm) if duplicate else None,
            "has_space": " " in cleaned,
            "has_cjk": any(ord(ch) > 127 for ch in cleaned),
            "length": len(raw),
        })
    missing = [x for x in entries if x["raw"].strip() and not x["exists"]]
    dupes = [x for x in entries if x["duplicate"]]
    conclusions = []
    if dupes:
        conclusions.append({"level": "warn", "text": "PATH 中存在 %d 个重复目录" % len(dupes)})
    if missing:
        conclusions.append({"level": "warn", "text": "%d 个目录不存在或不可访问" % len(missing)})
    if len(path_value or "") > 2047:
        conclusions.append({"level": "warn", "text": "PATH 长度超过 2047 字符，部分旧程序可能截断"})
    if any(x["has_space"] for x in entries):
        conclusions.append({"level": "info", "text": "部分目录含空格，命令行引用时需加引号"})
    if any(x["has_cjk"] for x in entries):
        conclusions.append({"level": "info", "text": "部分目录含中文，个别旧工具可能不兼容"})
    if not conclusions:
        conclusions.append({"level": "info", "text": "未发现明显 PATH 问题"})
    return {"entries": entries, "missing": len(missing), "duplicates": len(dupes),
            "total_length": len(path_value or ""), "conclusions": conclusions}


def scan_env(mask: bool = True) -> dict:
    process = dict(os.environ)
    user = read_user_env()
    machine = read_machine_env()
    keys = sorted(set(process) | set(user) | set(machine), key=lambda x: x.upper())
    rows = []
    masked_count = 0
    for k in keys:
        src = []
        if k in process:
            src.append("process")
        if k in user:
            src.append("user")
        if k in machine:
            src.append("machine")
        value = process.get(k, user.get(k, machine.get(k, "")))
        masked = bool(mask and SENSITIVE.search(k))
        if masked:
            masked_count += 1
        rows.append({"name": k, "value": _mask(k, value) if masked else value,
                     "masked": masked, "sources": src,
                     "shadowed": len(src) > 1})
    path_value = process.get("Path", process.get("PATH", ""))
    path_info = analyze_path(path_value)
    return {
        "rows": rows,
        "path": path_info,
        "summary": {
            "process": len(process), "user": len(user), "machine": len(machine),
            "merged": len(rows), "masked": masked_count,
            "shadowed": sum(1 for r in rows if r["shadowed"]),
            "path_entries": len(path_info["entries"]),
            "path_missing": path_info["missing"],
            "path_duplicates": path_info["duplicates"],
            "path_length": path_info["total_length"],
        },
        "generated": tb.now_str(),
    }


def create_router():
    from fastapi import APIRouter, HTTPException

    r = APIRouter()

    async def _body(request: Request) -> dict:
        try:
            data = await request.json()
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    @r.get("/env")
    def env():
        return {"plugin": PLUGIN, "version": META["version"],
                "platform": sys.platform, "registry_available": winreg is not None,
                "report_dir": str(REPORT_DIR),
                "note": "只读：不会修改任何环境变量；敏感键默认脱敏"}

    @r.post("/scan")
    async def scan(request: Request):
        tb.require_session(request)
        b = await _body(request)
        result = scan_env(bool(b.get("mask", True)))
        tb.Store(CACHE_STORE).save(result)
        tb.audit(PLUGIN, "scan", merged=result["summary"]["merged"],
                 path_missing=result["summary"]["path_missing"])
        return result

    @r.post("/export")
    async def export(request: Request):
        tb.require_session(request)
        b = await _body(request)
        cache = tb.Store(CACHE_STORE).load()
        if not cache or not cache.get("rows"):
            raise HTTPException(400, "还没有可导出的扫描结果，请先扫描")
        fmt = str(b.get("format") or "csv").lower()
        REPORT_DIR.mkdir(parents=True, exist_ok=True)
        stamp = _dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        if fmt == "md":
            target = REPORT_DIR / ("env_%s.md" % stamp)
            s = cache.get("summary", {})
            lines = ["# 环境变量透视报告", "", "- 生成时间：%s" % cache.get("generated", ""),
                     "- 进程 %d / 用户 %d / 系统 %d，合并 %d，脱敏 %d" % (
                         s.get("process", 0), s.get("user", 0), s.get("machine", 0),
                         s.get("merged", 0), s.get("masked", 0)),
                     "", "## PATH 分析", "",
                     "- 条目：%d，缺失：%d，重复：%d，总长度：%d" % (
                         s.get("path_entries", 0), s.get("path_missing", 0),
                         s.get("path_duplicates", 0), s.get("path_length", 0)),
                     ""]
            for c in (cache.get("path") or {}).get("conclusions", []):
                lines.append("- %s" % c["text"])
            lines += ["", "## 变量", "", "| 名称 | 值 | 来源 |", "| --- | --- | --- |"]
            for row in cache.get("rows", []):
                lines.append("| %s | `%s` | %s |" % (
                    row["name"], str(row["value"]).replace("|", "\\|"),
                    ", ".join(row["sources"])))
            target.write_text("\n".join(lines), encoding="utf-8")
        else:
            target = REPORT_DIR / ("env_%s.csv" % stamp)
            with target.open("w", newline="", encoding="utf-8-sig") as f:
                w = csv.writer(f)
                w.writerow(["名称", "值", "来源", "已脱敏"])
                for row in cache.get("rows", []):
                    w.writerow([row["name"], row["value"], "|".join(row["sources"]),
                                "是" if row["masked"] else "否"])
        tb.audit(PLUGIN, "export", path=str(target), format=fmt)
        return {"ok": True, "path": str(target), "format": fmt}

    return r


if __name__ == "__main__":
    res = scan_env()
    print(res["summary"])
    print(res["path"]["conclusions"])
    print([r for r in res["rows"] if r["masked"]][:3])
