"""toolbox-installed · 已安装软件清单（WebLauncher 原生插件）

只读枚举 Windows 注册表 Uninstall 键（HKLM 64/32 位 + HKCU），列出软件名称、版本、
发布者、安装日期、占用大小与安装目录，标记目录缺失/卸载命令缺失/重复项，可导出 CSV/MD。
"""
from __future__ import annotations

import collections
import csv
import datetime as _dt
import sys
from pathlib import Path

_APPS = Path(__file__).resolve().parents[1]
if not (_APPS / "_toolbox").is_dir():
    _APPS = Path(r"D:\WebLauncher\apps")
if str(_APPS) not in sys.path:
    sys.path.insert(0, str(_APPS))

from _toolbox import core as tb  # noqa: E402
from fastapi import Request  # noqa: E402  （模块级：供路由注解解析，勿删）

PLUGIN = "toolbox-installed"
REPORT_DIR = tb.DATA_DIR / "reports"
CACHE_STORE = "installed_last_scan"

try:
    import winreg  # type: ignore
except Exception:  # pragma: no cover - 非 Windows
    winreg = None

META = {
    "title": "已安装软件清单",
    "description": "只读枚举注册表 Uninstall 键：名称/版本/发布者/日期/大小/目录，标记缺失与重复，导出 CSV/MD",
    "version": "1.0.0",
    "group": "toolbox",
    "icon": "💽",
}

SOURCES = [
    ("HKLM-64", "HKEY_LOCAL_MACHINE", r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall", 0x0100),
    ("HKLM-32", "HKEY_LOCAL_MACHINE", r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall", 0x0100),
    ("HKCU", "HKEY_CURRENT_USER", r"Software\Microsoft\Windows\CurrentVersion\Uninstall", 0),
]


def _read_values(key) -> dict:
    out = {}
    i = 0
    while True:
        try:
            name, value, _kind = winreg.EnumValue(key, i)
        except OSError:
            break
        i += 1
        out[name] = value
    return out


def _fmt_date(value) -> str:
    s = str(value or "").strip()
    if len(s) == 8 and s.isdigit():
        return "%s-%s-%s" % (s[:4], s[4:6], s[6:])
    return s


def scan_registry(include_updates: bool = False) -> dict:
    if winreg is None:
        return {"platform": sys.platform, "rows": [], "summary": {
            "total": 0, "publishers": 0, "broken": 0, "no_uninstall": 0,
            "duplicates": 0, "note": "当前平台不是 Windows，注册表不可用"}}
    rows = []
    for label, hive_name, path, flags in SOURCES:
        hive = getattr(winreg, hive_name, None)
        if hive is None:
            continue
        try:
            root = winreg.OpenKey(hive, path, 0, winreg.KEY_READ | flags)
        except OSError:
            continue
        with root:
            i = 0
            while True:
                try:
                    sub_name = winreg.EnumKey(root, i)
                except OSError:
                    break
                i += 1
                try:
                    sub = winreg.OpenKey(root, sub_name, 0, winreg.KEY_READ | flags)
                except OSError:
                    continue
                with sub:
                    vals = _read_values(sub)
                name = str(vals.get("DisplayName") or "").strip()
                if not name:
                    continue
                if str(vals.get("SystemComponent") or "") == "1":
                    continue
                release = str(vals.get("ReleaseType") or "")
                if not include_updates and ("update" in release.lower() or vals.get("ParentKeyName")):
                    continue
                loc = str(vals.get("InstallLocation") or "").strip()
                loc_exists = True
                if loc:
                    try:
                        loc_exists = Path(loc.strip('"')).exists()
                    except OSError:
                        loc_exists = False
                try:
                    size_kb = int(vals.get("EstimatedSize") or 0)
                except (TypeError, ValueError):
                    size_kb = 0
                rows.append({
                    "name": name,
                    "version": str(vals.get("DisplayVersion") or ""),
                    "publisher": str(vals.get("Publisher") or ""),
                    "install_date": _fmt_date(vals.get("InstallDate")),
                    "install_location": loc,
                    "location_exists": loc_exists,
                    "size_kb": size_kb,
                    "size": size_kb * 1024,
                    "size_human": tb.human_size(size_kb * 1024) if size_kb else "",
                    "uninstall": str(vals.get("UninstallString") or ""),
                    "has_uninstall": bool(vals.get("UninstallString")),
                    "source": label,
                    "key": sub_name,
                })
    rows.sort(key=lambda r: (r["name"].lower(), r["version"]))
    seen = {}
    duplicates = 0
    for r in rows:
        k = (r["name"].lower(), r["version"].lower())
        if k in seen:
            duplicates += 1
            r["duplicate"] = True
        else:
            seen[k] = r
    publishers = collections.Counter(r["publisher"] for r in rows if r["publisher"])
    return {
        "platform": sys.platform,
        "rows": rows,
        "summary": {
            "total": len(rows),
            "publishers": len(publishers),
            "top_publishers": [{"name": k, "count": v} for k, v in publishers.most_common(10)],
            "broken": sum(1 for r in rows if r["install_location"] and not r["location_exists"]),
            "no_uninstall": sum(1 for r in rows if not r["has_uninstall"]),
            "duplicates": duplicates,
            "total_size": sum(r["size"] for r in rows),
            "total_size_human": tb.human_size(sum(r["size"] for r in rows)),
            "note": "",
        },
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
                "note": "只读注册表：不会卸载、修改或启动任何软件"}

    @r.post("/scan")
    async def scan(request: Request):
        tb.require_session(request)
        b = await _body(request)
        result = scan_registry(bool(b.get("include_updates")))
        q = str(b.get("q") or "").strip().lower()
        only_broken = bool(b.get("only_broken"))
        rows = result["rows"]
        if q:
            rows = [x for x in rows if q in x["name"].lower() or q in x["publisher"].lower()
                    or q in x["version"].lower()]
        if only_broken:
            rows = [x for x in rows if (x["install_location"] and not x["location_exists"])
                    or not x["has_uninstall"]]
        result["rows"] = rows
        result["summary"]["filtered"] = len(rows)
        tb.Store(CACHE_STORE).save(result)
        tb.audit(PLUGIN, "scan", total=result["summary"]["total"], filtered=len(rows))
        return result

    @r.post("/export")
    async def export(request: Request):
        tb.require_session(request)
        b = await _body(request)
        cache = tb.Store(CACHE_STORE).load()
        rows = cache.get("rows") or []
        if not rows:
            raise HTTPException(400, "还没有可导出的清单，请先扫描")
        fmt = str(b.get("format") or "csv").lower()
        REPORT_DIR.mkdir(parents=True, exist_ok=True)
        stamp = _dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        if fmt == "md":
            target = REPORT_DIR / ("installed_%s.md" % stamp)
            lines = ["# 已安装软件清单", "", "- 生成时间：%s" % tb.now_str(),
                     "- 条目：%d，发布者：%d，总占用：%s" % (
                         len(rows), len({r["publisher"] for r in rows if r["publisher"]}),
                         tb.human_size(sum(r["size"] for r in rows))),
                     "", "| 名称 | 版本 | 发布者 | 安装日期 | 大小 | 目录状态 |",
                     "| --- | --- | --- | --- | ---: | --- |"]
            for r in rows:
                state = "缺失" if (r["install_location"] and not r["location_exists"]) else ("正常" if r["install_location"] else "未记录")
                lines.append("| %s | %s | %s | %s | %s | %s |" % (
                    r["name"], r["version"], r["publisher"], r["install_date"],
                    r["size_human"], state))
            target.write_text("\n".join(lines), encoding="utf-8")
        else:
            target = REPORT_DIR / ("installed_%s.csv" % stamp)
            with target.open("w", newline="", encoding="utf-8-sig") as f:
                w = csv.writer(f)
                w.writerow(["名称", "版本", "发布者", "安装日期", "安装目录", "目录存在",
                            "大小(KB)", "卸载命令", "来源"])
                for r in rows:
                    w.writerow([r["name"], r["version"], r["publisher"], r["install_date"],
                                r["install_location"], "是" if r["location_exists"] else "否",
                                r["size_kb"], r["uninstall"], r["source"]])
        tb.audit(PLUGIN, "export", path=str(target), format=fmt, count=len(rows))
        return {"ok": True, "path": str(target), "format": fmt}

    return r


if __name__ == "__main__":
    res = scan_registry()
    print(res["summary"])
    print(res["rows"][:2])
