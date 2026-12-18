"""WebLauncher · toolbox-doctor（系统体检面板 · 全只读）

把 tool-bat 的「开机自启管家 / PATH 排障 / D 盘清单」思路收编为单端口原生 Web 体检：
- 端口：识别 LISTENING、IPv6 [::]:port、pid→进程名；标注主端口 / 旧插件端口 / 0.0.0.0 风险
- 启动项：只读枚举 HKCU/HKLM/WOW6432Node 的 Run 键与两个启动文件夹（不调 shell）
- PATH：拆分重复项 / 不存在目录 / 中文空格项 / 总长度 / 最后追加项
- 磁盘：ctypes GetDiskFreeSpaceExW 读各固定盘剩余空间，<10GB 告警

安全红线：
- 全程只读：不结束进程、不改注册表、不改 PATH、不新开端口
- winreg 权限失败优雅降级为「无权限读取」
- 唯一写动作：POST /export 落 Markdown + JSON 报告到 data/toolbox/reports/，需登录 + 审计
"""
from __future__ import annotations

import ctypes
import json
import os
import re
import sys
import time
from ctypes import wintypes
from datetime import datetime
from pathlib import Path

# ------------------------------------------------------------------ 内核挂载
_APPS = Path(__file__).resolve().parents[1]
if not (_APPS / "_toolbox").is_dir():
    _APPS = Path(r"D:\WebLauncher\apps")
if str(_APPS) not in sys.path:
    sys.path.insert(0, str(_APPS))

from _toolbox import core as tb  # noqa: E402
from fastapi import Request  # noqa: E402  （模块级：供路由注解解析，勿删）

NAME = "toolbox-doctor"

META = {
    "title": "系统体检 · 工具箱医生",
    "description": "只读体检：监听端口风险标注 / 开机自启项 / PATH 排障 / 磁盘剩余空间",
    "version": "1.0.0",
    "group": "toolbox",
    "icon": "🩺",
}

# 旧插件曾外放的端口（5000 / 9987 / 8000），主端口 8765
_MAIN_PORT = 8765
_LEGACY_PORTS = {5000, 9987, 8000}
_OPEN_ADDRS = {"0.0.0.0", "::", "0.0.0.0/0", "::/0"}

_CJK_RE = re.compile(r"[一-鿿]")
_TEMP_MARKS = (
    "appdata\\local\\temp",
    "\\windows\\temp",
    "\\tmp",
    "\\temp",
)

STORE = tb.Store("doctor_last")
REPORT_DIR = tb.DATA_DIR / "reports"


# ================================================================== 端口体检
def label_port(port):
    """给端口贴角色标签：主端口 / 旧插件端口 / None。"""
    try:
        port_i = int(port)
    except (TypeError, ValueError):
        return None
    if port_i == _MAIN_PORT:
        return "WebLauncher 主端口"
    if port_i in _LEGACY_PORTS:
        return "旧插件端口"
    return None


def annotate_listeners(listeners):
    """在 tb.tcp_listeners() 结果上叠加 role / risk 标注。

    listeners: [{addr, port, pid, proc}]
    返回 {list: [...], summary: {total, risky}}
    """
    rows = []
    risky = 0
    for raw in listeners or []:
        row = dict(raw)
        addr = str(row.get("addr", "")).strip("[]").strip()
        row["addr"] = addr
        row["role"] = label_port(row.get("port"))
        row["risk"] = ""
        if addr in _OPEN_ADDRS:
            row["risk"] = "对局域网开放（应收编为仅回环）"
            risky += 1
        rows.append(row)
    rows.sort(key=lambda r: (int(r.get("port", 0) or 0), str(r.get("addr", ""))))
    return {"list": rows, "summary": {"total": len(rows), "risky": risky}}


def collect_ports():
    return annotate_listeners(tb.tcp_listeners())


# ================================================================== 启动项体检
def _exe_candidate(command):
    """从命令行里抽出可执行文件候选路径（去掉引号 / 参数）。"""
    s = (command or "").strip()
    if not s:
        return ""
    if s.startswith('"'):
        end = s.find('"', 1)
        return s[1:end] if end > 1 else s[1:]
    first = s.split()[0]
    return first


def _is_suspect(command, exists):
    """判断启动项是否可疑：临时目录 / 编码命令 / 路径缺失。"""
    reasons = []
    low = (command or "").lower()
    if "-enc" in low or "-encodedcommand" in low:
        reasons.append("含 PowerShell 编码命令（-enc / -EncodedCommand）")
    if any(mark in low for mark in _TEMP_MARKS):
        reasons.append("指向临时目录（Temp）")
    if not exists:
        reasons.append("路径缺失（可执行文件不存在）")
    return reasons


def _read_run_key(hive, subkey, source):
    """只读枚举一个 Run 注册表值。权限 / 缺失时优雅降级。

    返回 (items, error)；error 为空表示成功。
    """
    import winreg

    items = []
    try:
        with winreg.OpenKey(hive, subkey, 0, winreg.KEY_READ) as key:
            idx = 0
            while True:
                try:
                    name, value, _ = winreg.EnumValue(key, idx)
                except OSError:
                    break
                items.append((name or "(未命名)", str(value or "")))
                idx += 1
    except PermissionError:
        return [], "无权限读取（需要管理员）"
    except FileNotFoundError:
        return [], "注册表键不存在"
    except OSError as e:
        return [], "读取失败：%s" % e
    return items, ""


def _startup_folder_entries(folder, source):
    """枚举启动文件夹内的文件（不调 shell，纯路径拼接 + scandir）。"""
    items = []
    try:
        if not os.path.isdir(folder):
            return items, "文件夹不存在"
        for entry in os.scandir(folder):
            if entry.is_file(follow_symlinks=False):
                items.append((entry.name, entry.path))
    except PermissionError:
        return items, "无权限读取（需要管理员）"
    except OSError as e:
        return items, "读取失败：%s" % e
    return items, ""


def collect_startup():
    """收集全部开机自启项（只读）。

    每条: {name, command, source, exists, suspect: [reasons], issues: str}
    """
    import winreg

    run_paths = [
        (winreg.HKEY_CURRENT_USER,
         r"SOFTWARE\Microsoft\Windows\CurrentVersion\Run", "HKCU Run"),
        (winreg.HKEY_LOCAL_MACHINE,
         r"SOFTWARE\Microsoft\Windows\CurrentVersion\Run", "HKLM Run"),
        (winreg.HKEY_LOCAL_MACHINE,
         r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Run",
         "HKLM Run (32位 WOW6432Node)"),
    ]

    folders = [
        (os.path.expandvars(
            r"%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup"),
         "用户启动文件夹（shell:startup）"),
        (os.path.expandvars(
            r"%ProgramData%\Microsoft\Windows\Start Menu\Programs\Startup"),
         "公共启动文件夹（shell:common startup）"),
    ]

    items = []
    notes = []

    for hive, subkey, source in run_paths:
        pairs, error = _read_run_key(hive, subkey, source)
        if error:
            notes.append({"source": source, "error": error})
            continue
        for name, command in pairs:
            cand = _exe_candidate(command)
            exists = bool(cand) and os.path.exists(cand)
            suspect = _is_suspect(command, exists)
            items.append({
                "name": name,
                "command": command,
                "source": source,
                "exists": exists,
                "suspect": suspect,
            })

    for folder, source in folders:
        pairs, error = _startup_folder_entries(folder, source)
        if error:
            notes.append({"source": source, "error": error})
            continue
        for name, command in pairs:
            exists = os.path.exists(command)
            suspect = _is_suspect(command, exists)
            items.append({
                "name": name,
                "command": command,
                "source": source,
                "exists": exists,
                "suspect": suspect,
            })

    return {"list": items, "count": len(items), "notes": notes}


# ================================================================== PATH 体检
def analyze_path(path_str):
    """拆分 PATH 并给出体检结论。

    返回 {items, conclusions, total_length, last_appended, summary}
    """
    raw_parts = [p for p in str(path_str or "").split(os.pathsep) if p.strip()]
    seen = {}
    items = []
    missing = 0
    duplicates = 0
    cjk_space = 0

    for idx, raw in enumerate(raw_parts):
        norm = os.path.normcase(os.path.normpath(raw))
        exists = os.path.isdir(norm)
        has_space = " " in raw
        has_cjk = bool(_CJK_RE.search(raw))
        dup = norm in seen
        if dup:
            duplicates += 1
        else:
            seen[norm] = idx
        if not exists:
            missing += 1
        if has_cjk or has_space:
            cjk_space += 1
        items.append({
            "index": idx,
            "raw": raw,
            "exists": exists,
            "has_space": has_space,
            "has_cjk": has_cjk,
            "duplicate": dup,
        })

    total_length = len(str(path_str or ""))
    conclusions = []
    if duplicates:
        conclusions.append({"level": "warn",
                            "text": "PATH 中有 %d 个重复目录（同名重复出现）" % duplicates})
    if missing:
        conclusions.append({"level": "warn",
                            "text": "%d 个目录不存在（已被删除或对应软件未安装）" % missing})
    if cjk_space:
        conclusions.append({"level": "info",
                            "text": "%d 个路径含中文或空格，脚本/命令调用时记得加引号" % cjk_space})
    if total_length > 2047:
        conclusions.append({"level": "warn",
                            "text": "PATH 总长度 %d 字符，超过 2047 上限，可能被系统截断" % total_length})
    if not conclusions:
        conclusions.append({"level": "info", "text": "PATH 未发现明显问题"})

    return {
        "items": items,
        "conclusions": conclusions,
        "total_length": total_length,
        "last_appended": raw_parts[-1] if raw_parts else "",
        "summary": {"entries": len(raw_parts), "duplicates": duplicates,
                    "missing": missing, "cjk_space": cjk_space,
                    "too_long": total_length > 2047},
    }


def collect_path():
    return analyze_path(os.environ.get("PATH", ""))


# ================================================================== 磁盘体检
def _drive_free(letter):
    """GetDiskFreeSpaceExW 读 (total, free)；失败返回 (-1, -1)。"""
    GetDiskFreeSpaceExW = ctypes.windll.kernel32.GetDiskFreeSpaceExW
    GetDiskFreeSpaceExW.restype = wintypes.BOOL
    free_avail = wintypes.ULARGE_INTEGER()
    total = wintypes.ULARGE_INTEGER()
    free_total = wintypes.ULARGE_INTEGER()
    ok = GetDiskFreeSpaceExW(
        ctypes.c_wchar_p("%s:\\" % letter),
        ctypes.byref(free_avail), ctypes.byref(total),
        ctypes.byref(free_total))
    if not ok:
        return -1, -1
    return int(total.value), int(free_total.value)


def collect_disk():
    """枚举固定盘，返回 total/free/free_human/warning。"""
    GetDriveTypeW = ctypes.windll.kernel32.GetDriveTypeW
    drive_mask = ctypes.windll.kernel32.GetLogicalDrives()
    rows = []
    for i in range(26):
        if not (drive_mask & (1 << i)):
            continue
        letter = chr(ord("A") + i)
        try:
            dtype = GetDriveTypeW(ctypes.c_wchar_p("%s:\\" % letter))
        except OSError:
            dtype = 0
        if dtype != 3:        # DRIVE_FIXED
            continue
        total, free = _drive_free(letter)
        row = {
            "drive": "%s:" % letter,
            "total": total,
            "free": free,
            "free_human": tb.human_size(free) if free >= 0 else "读取失败",
            "warning": False,
        }
        if free >= 0 and free < 10 * 1024 * 1024 * 1024:
            row["warning"] = True
        rows.append(row)
    rows.sort(key=lambda r: r["drive"])
    return {"list": rows, "summary": {
        "drives": len(rows),
        "low_space": sum(1 for r in rows if r["warning"]),
    }}


# ================================================================== 汇总 + 导出
def collect_overview():
    """一次汇总四项关键指标，并缓存进 Store doctor_last（供前端首屏）。"""
    ports = collect_ports()
    startup = collect_startup()
    path = collect_path()
    disk = collect_disk()

    overview = {
        "ts": tb.now_str(),
        "ports": ports["summary"],
        "ports_risky": [r for r in ports["list"] if r["risk"]],
        "startup": {"count": startup["count"], "notes": startup["notes"]},
        "path": path["summary"],
        "path_conclusions": path["conclusions"],
        "disk": disk["summary"],
        "disk_list": disk["list"],
    }
    try:
        STORE.save(overview)
    except Exception:
        pass
    return overview


def build_report():
    """生成 Markdown + JSON 报告内容（不落盘）。"""
    ports = collect_ports()
    startup = collect_startup()
    path = collect_path()
    disk = collect_disk()
    snapshot = {"ts": tb.now_str(), "ports": ports, "startup": startup,
                "path": path, "disk": disk}

    lines = ["# 工具箱医生 · 系统体检报告", "",
             "- 生成时间：%s" % snapshot["ts"],
             "- 体检范围：监听端口 / 开机自启项 / PATH / 固定盘剩余空间",
             "- 说明：本报告为只读快照，未对系统做任何修改。", ""]

    # 端口
    lines += ["## 一、监听端口", ""]
    lines += ["| 地址 | 端口 | PID | 进程 | 角色 | 风险 |",
              "|---|---:|---:|---|---|---|"]
    for r in ports["list"]:
        lines.append("| %s | %s | %s | %s | %s | %s |" % (
            r["addr"], r["port"], r["pid"], r.get("proc", "?"),
            r["role"] or "—", r["risk"] or "—"))
    lines += ["", "> 汇总：共 %d 个监听端口，其中 %d 个存在外放风险。" % (
        ports["summary"]["total"], ports["summary"]["risky"]), ""]

    # 启动项
    lines += ["## 二、开机自启项", ""]
    lines += ["| 名称 | 命令 | 来源 | 可执行存在 | 可疑点 |",
              "|---|---|---|---|---|"]
    for r in startup["list"]:
        lines.append("| %s | %s | %s | %s | %s |" % (
            r["name"], r["command"], r["source"],
            "是" if r["exists"] else "否",
            "；".join(r["suspect"]) or "—"))
    for note in startup["notes"]:
        lines.append("")
        lines.append("> ⚠ %s：%s" % (note["source"], note["error"]))
    lines += ["", "> 汇总：共 %d 个自启项。" % startup["count"], ""]

    # PATH
    lines += ["## 三、PATH 体检", ""]
    for c in path["conclusions"]:
        lines.append("- [%s] %s" % (c["level"], c["text"]))
    lines += ["", "| 序号 | 路径 | 存在 | 重复 | 中文/空格 |",
              "|---:|---|---|---|---|"]
    for it in path["items"]:
        lines.append("| %d | %s | %s | %s | %s |" % (
            it["index"], it["raw"], "是" if it["exists"] else "否",
            "是" if it["duplicate"] else "否",
            "是" if (it["has_cjk"] or it["has_space"]) else "否"))
    lines += ["", "- 最后追加项：%s" % (path["last_appended"] or "—"),
              "- PATH 总长度：%d 字符" % path["total_length"], ""]

    # 磁盘
    lines += ["## 四、磁盘剩余空间", ""]
    lines += ["| 盘符 | 总容量 | 剩余 | 告警 |",
              "|---|---:|---:|---|"]
    for r in disk["list"]:
        lines.append("| %s | %s | %s | %s |" % (
            r["drive"],
            tb.human_size(r["total"]) if r["total"] >= 0 else "读取失败",
            r["free_human"], "⚠ 剩余不足 10GB" if r["warning"] else "—"))
    lines += [""]

    return "\n".join(lines), snapshot


# ================================================================== 路由
def create_router():
    from fastapi import APIRouter, Request

    r = APIRouter()

    @r.get("/ports")
    def get_ports():
        return collect_ports()

    @r.get("/startup")
    def get_startup():
        return collect_startup()

    @r.get("/path")
    def get_path():
        return collect_path()

    @r.get("/disk")
    def get_disk():
        return collect_disk()

    @r.get("/overview")
    def get_overview():
        return collect_overview()

    @r.post("/export")
    def post_export(request: Request):
        tb.require_session(request)          # 写操作：必须登录
        REPORT_DIR.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        md_text, snapshot = build_report()
        md_path = REPORT_DIR / ("doctor_%s.md" % ts)
        json_path = REPORT_DIR / ("doctor_%s.json" % ts)
        md_path.write_text(md_text, encoding="utf-8")
        json_path.write_text(
            json.dumps(snapshot, ensure_ascii=False, indent=2),
            encoding="utf-8")
        tb.audit(NAME, "export_report", md=str(md_path), json=str(json_path),
                 startup_count=snapshot["startup"]["count"],
                 risky_ports=snapshot["ports"]["summary"]["risky"])
        return {"ok": True, "md": str(md_path), "json": str(json_path),
                "summary": {
                    "ports": snapshot["ports"]["summary"],
                    "startup": snapshot["startup"]["count"],
                    "path": snapshot["path"]["summary"],
                    "disk": snapshot["disk"]["summary"],
                }}

    return r


# ================================================================== 本地自检（python plugin.py 直接跑）
if __name__ == "__main__":
    t0 = time.time()
    ov = collect_overview()
    print("== overview（耗时 %.2fs） ==" % (time.time() - t0))
    print("端口汇总：", ov["ports"])
    print("启动项：", ov["startup"])
    print("PATH：", ov["path"])
    print("磁盘：", ov["disk"])
    print()
    print("== 监听端口 Top10 ==")
    ports = collect_ports()["list"]
    for row in ports[:10]:
        print("  %-15s :%-6s pid=%-6s proc=%-20s role=%s risk=%s" % (
            row["addr"], row["port"], row["pid"], row.get("proc", "?"),
            row["role"] or "-", row["risk"] or "-"))
    print()
    print("== 启动项明细 ==")
    for row in collect_startup()["list"]:
        print("  [%s] %s -> %s" % (row["source"], row["name"], row["command"]))
    print()
    print("== PATH 结论 ==")
    for c in collect_path()["conclusions"]:
        print("  [%s] %s" % (c["level"], c["text"]))
    print()
    print("== 磁盘 ==")
    for row in collect_disk()["list"]:
        print("  %s 剩余 %s / 总 %s %s" % (
            row["drive"], row["free_human"],
            tb.human_size(row["total"]),
            "⚠" if row["warning"] else ""))
