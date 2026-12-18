"""toolbox-bat · BAT 格式体检与修复（WebLauncher 原生插件）

设计原则：
- 只做静态解析，绝不执行任何 .bat/.cmd；不新开端口、不常驻子进程。
- 流程：先体检（只读）→ 预览修复计划（dry-run，绑定 token）→ 确认后可逆写回（先备份 .bak_时间戳）。
- DANGEROUS 命中项一律只告警、绝不改动。

路由（宿主统一挂在 /apps/toolbox-bat/api/ 下，本文件内不带 /api 前缀）：
  POST /scan          {root, max_files=3000, include_cmd=true}
  POST /preview-fix   {root, path?}
  POST /apply-fix     {token}
  POST /export
  GET  /sample-report
"""
from __future__ import annotations

import csv
import datetime as _dt
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

# ------------------------------------------------------------------ 内核接入
_APPS = Path(__file__).resolve().parents[1]
if not (_APPS / "_toolbox").exists():
    _APPS = Path(r"D:\WebLauncher\apps")
if str(_APPS) not in sys.path:
    sys.path.insert(0, str(_APPS))
from _toolbox import core as tb  # noqa: E402
from fastapi import Request  # noqa: E402  （模块级：供路由注解解析，勿删）

PLUGIN = "toolbox-bat"
META = {
    "title": "BAT 格式体检与修复",
    "description": "静态体检 .bat/.cmd：编码/换行/chcp/暂停/目录/危险命令；先预览、再可逆修复，危险命令只告警不改",
    "version": "1.0.0",
    "group": "toolbox",
    "icon": "🧪",
}

REPORT_DIR = tb.DATA_DIR / "reports"
CHCP_LINE = "chcp 936 >nul"
LONG_LINE_LIMIT = 8000          # cmd 单行上限 8191，留余量按 8000 告警
MAX_FILES_DEFAULT = 3000

# ------------------------------------------------------------------ 危险命令
# 命中即 DANGEROUS，修复流程一律跳过，只在报告里标红。
_DANGEROUS: List[tuple] = [
    ("DEL_FORCE", re.compile(r"\bdel\b[^\n/]*?/[fsq]", re.I)),
    ("RD_R", re.compile(r"\b(rd|rmdir)\b[^\n/]*?/s", re.I)),
    ("FORMAT", re.compile(r"\bformat\b\s+[a-z]:", re.I)),
    ("DISKPART", re.compile(r"\bdiskpart\b", re.I)),
    ("REG_DELETE", re.compile(r"\breg\s+delete\b", re.I)),
    ("BCDEDIT", re.compile(r"\bbcdedit\b", re.I)),
    ("SHUTDOWN", re.compile(r"\bshutdown\b", re.I)),
    ("TASKKILL_F", re.compile(r"\btaskkill\b[^\n/]*?/f", re.I)),
]

# 问题码分级（前端标签配色用）
DANGEROUS_CODE = "DANGEROUS"
FIXABLE_CODES = {"LF_ONLY", "HAS_BOM", "NON_ASCII_NO_CHCP", "ENCODING_MIX", "LONG_LINE"}
HINT_CODES = {"NO_CHCP", "NO_PAUSE", "NO_CD"}


# ==================================================================
# 纯函数区（独立可单测，不依赖 HTTP）
# ==================================================================

def detect_encoding(raw: bytes) -> Dict[str, Any]:
    """独立编码嗅探：先看 BOM，再试 utf-8 / gbk。

    返回 dict：
      encoding      utf-8-bom / utf-16 / utf-8 / gbk / binary
      bom           是否带 BOM
      bom_kind      BOM 类型说明
      text          解码后的文本（binary 用 utf-8 replace 兜底）
      has_nonascii  是否含非 ASCII 字符
      utf8_ok / gbk_ok  两种编码各自能否解出（供单测/前端判断歧义）
    """
    info: Dict[str, Any] = {
        "encoding": "binary", "bom": False, "bom_kind": "",
        "text": "", "has_nonascii": False,
        "utf8_ok": False, "gbk_ok": False,
    }
    if not raw:
        return info

    if raw.startswith(b"\xef\xbb\xbf"):
        info["bom"] = True
        info["bom_kind"] = "utf-8-bom"
        body = raw[3:]
        try:
            info["text"] = body.decode("utf-8")
            info["encoding"] = "utf-8-bom"
            info["utf8_ok"] = True
        except UnicodeDecodeError:
            info["text"] = body.decode("utf-8", errors="replace")
        info["has_nonascii"] = any(ord(c) > 127 for c in info["text"])
        return info

    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        info["bom"] = True
        info["bom_kind"] = "utf-16"
        body = raw[2:]
        try:
            info["text"] = body.decode("utf-16")
            info["encoding"] = "utf-16"
        except UnicodeDecodeError:
            info["text"] = body.decode("utf-16", errors="replace")
        info["has_nonascii"] = any(ord(c) > 127 for c in info["text"])
        return info

    body = raw
    try:
        body.decode("utf-8")
        info["utf8_ok"] = True
    except UnicodeDecodeError:
        info["utf8_ok"] = False
    try:
        body.decode("gbk")
        info["gbk_ok"] = True
    except UnicodeDecodeError:
        info["gbk_ok"] = False

    non_ascii = any(b >= 0x80 for b in body)
    if info["utf8_ok"]:
        info["encoding"] = "utf-8"
        info["text"] = body.decode("utf-8")
    elif info["gbk_ok"]:
        info["encoding"] = "gbk"
        info["text"] = body.decode("gbk")
    else:
        info["encoding"] = "binary"
        info["text"] = body.decode("utf-8", errors="replace")
    info["has_nonascii"] = non_ascii
    return info


def line_ending(raw: bytes) -> str:
    """CRLF / LF_ONLY / MIXED / EMPTY"""
    crlf = raw.count(b"\r\n")
    lf = raw.count(b"\n") - crlf
    if crlf and lf:
        return "MIXED"
    if crlf:
        return "CRLF"
    if lf:
        return "LF_ONLY"
    return "EMPTY"


def _find_dangerous(text: str) -> List[Dict[str, str]]:
    """逐行匹配危险命令；echo/rem/:: 注释或展示行不算执行命令。"""
    hits: List[Dict[str, str]] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        low = line.lower()
        if low.startswith(("@echo", "echo", "rem", "::")):
            continue
        for label, rx in _DANGEROUS:
            m = rx.search(line)
            if m:
                hits.append({"code": label, "snippet": m.group(0).strip()})
    return hits


def audit_bat(path: Path, include_cmd: bool = True) -> Dict[str, Any]:
    """体检单个 bat/cmd 文件。纯静态解析，不执行文件。"""
    row: Dict[str, Any] = {
        "path": str(path), "size": 0, "encoding": "?", "bom": False,
        "line_ending": "?", "has_nonascii": False, "has_chcp": False,
        "has_chcp_936": False, "has_chcp_65001": False, "has_pause": False,
        "has_cd": False, "issues": [], "dangerous": [], "dangerous_hits": [],
        "long_line": 0, "error": "",
    }
    try:
        raw = path.read_bytes()
    except Exception as e:  # noqa: BLE001
        row["error"] = "%s: %s" % (type(e).__name__, e)
        return row

    row["size"] = len(raw)
    info = detect_encoding(raw)
    row["encoding"] = info["encoding"]
    row["bom"] = info["bom"]
    row["line_ending"] = line_ending(raw)
    row["has_nonascii"] = info["has_nonascii"]
    text = info["text"]
    low = text.lower()

    row["has_chcp_936"] = ("chcp" in low and "936" in low)
    row["has_chcp_65001"] = ("chcp" in low and "65001" in low)
    row["has_chcp"] = row["has_chcp_936"] or row["has_chcp_65001"]
    row["has_pause"] = re.search(r"\bpause\b", low) is not None
    row["has_cd"] = re.search(r"cd\s*/d\s*[\"']?%~dp0", low) is not None

    issues: List[str] = []
    if info["bom"]:
        issues.append("HAS_BOM")
    if row["line_ending"] == "LF_ONLY":
        issues.append("LF_ONLY")
    if row["line_ending"] == "MIXED":
        issues.append("LF_ONLY")  # 混用按 LF 类问题合并告警，修复时一并规范化为 CRLF
    if info["encoding"] == "binary":
        issues.append("ENCODING_MIX")
    if not row["has_chcp"]:
        issues.append("NO_CHCP")
        if row["has_nonascii"]:
            issues.append("NON_ASCII_NO_CHCP")
    if not row["has_pause"]:
        issues.append("NO_PAUSE")
    if not row["has_cd"]:
        issues.append("NO_CD")

    if include_cmd:
        hits = _find_dangerous(text)
        if hits:
            row["dangerous"] = [h["code"] for h in hits]
            row["dangerous_hits"] = [h["snippet"] for h in hits]
            issues.append(DANGEROUS_CODE)

    longest = max((len(ln) for ln in text.splitlines()), default=0)
    row["long_line"] = longest
    if longest > LONG_LINE_LIMIT:
        issues.append("LONG_LINE")

    row["issues"] = issues
    return row


def scan_root(root: Path, max_files: int = MAX_FILES_DEFAULT,
              include_cmd: bool = True) -> Dict[str, Any]:
    """遍历 .bat/.cmd 并逐个体检，返回汇总 + 明细。"""
    files, _dirs, stats = tb.walk_files(
        root, exts={".bat", ".cmd"}, max_files=max_files)
    rows: List[Dict[str, Any]] = []
    for p in sorted(files):
        rows.append(audit_bat(p, include_cmd=include_cmd))

    counts: Dict[str, int] = {}
    danger = 0
    for r in rows:
        for code in r["issues"]:
            counts[code] = counts.get(code, 0) + 1
        if DANGEROUS_CODE in r["issues"]:
            danger += 1

    summary: Dict[str, Any] = {
        "total": len(rows),
        "clean": sum(1 for r in rows if not r["issues"]),
        "with_issues": sum(1 for r in rows if r["issues"]),
        "dangerous_files": danger,
        "by_code": counts,
        "stats": stats,
    }
    return {"summary": summary, "files": rows}


def build_fix_plan(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """只列"可自动修复"的计划；DANGEROUS / 二进制 / UTF-16 / GBK 一律跳过。

    可自动修复动作：
      CRLF_NORMALIZE  LF/混用 → CRLF
      STRIP_BOM       去掉 BOM 字节头
      INSERT_CHCP     含中文且无 chcp → 在 @echo off 之后插入 chcp 936 >nul
    """
    plan: List[Dict[str, Any]] = []
    for r in rows:
        if DANGEROUS_CODE in r["issues"]:
            continue  # 危险项只告警，绝不进修复计划
        if r["encoding"] in ("binary", "utf-16", "gbk"):
            continue  # 解码不可靠 / 另一套编码体系，留人工确认

        path = Path(r["path"])
        try:
            raw = path.read_bytes()
        except Exception:  # noqa: BLE001
            continue
        info = detect_encoding(raw)
        lines = info["text"].splitlines()
        actions: List[str] = []
        details: List[Dict[str, str]] = []

        if r["bom"]:
            actions.append("STRIP_BOM")
            details.append({"action": "STRIP_BOM",
                            "detail": "去掉 BOM 字节头（避免首行乱码/9009）"})

        if r["line_ending"] in ("LF_ONLY", "MIXED"):
            actions.append("CRLF_NORMALIZE")
            details.append({"action": "CRLF_NORMALIZE",
                            "detail": "换行规范化为 CRLF（避免 label/goto/括号块错乱）"})

        if "NON_ASCII_NO_CHCP" in r["issues"]:
            idx: Optional[int] = None
            for i, ln in enumerate(lines[:5]):
                if ln.strip().lower() == "@echo off":
                    idx = i + 1
                    break
            if idx is None:
                idx = 0
            lines.insert(idx, CHCP_LINE)
            actions.append("INSERT_CHCP")
            details.append({"action": "INSERT_CHCP",
                            "detail": "在 @echo off 之后插入 `%s`" % CHCP_LINE})

        if not actions:
            continue

        fixed_text = "\r\n".join(lines)
        plan.append({
            "path": r["path"],
            "actions": actions,
            "before": {"encoding": r["encoding"], "line_ending": r["line_ending"],
                       "bom": r["bom"]},
            "after": {"encoding": "utf-8", "line_ending": "CRLF",
                      "bom": False, "chcp": True},
            "diff": details,
            "fixed_text": fixed_text,
        })
    return plan


def apply_plan(plan: List[Dict[str, Any]]) -> Dict[str, Any]:
    """逐文件备份为 <name>.bak_YYYYMMDD_HHMMSS 后写回；备份内容必须与改前字节一致。"""
    stamp = _dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    results: List[Dict[str, Any]] = []
    for item in plan:
        p = Path(item["path"])
        rec: Dict[str, Any] = {
            "path": str(p), "ok": False, "backup": "",
            "actions": item["actions"], "note": "",
        }
        try:
            original = p.read_bytes()
            bak = p.with_name(p.name + ".bak_" + stamp)
            bak.write_bytes(original)
            # 可逆性校验：备份字节必须与被改前完全一致
            if bak.read_bytes() != original:
                rec["note"] = "备份校验失败，已跳过该文件"
                results.append(rec)
                continue
            rec["backup"] = str(bak)
            payload = item["fixed_text"].encode("utf-8")
            p.write_bytes(payload)
            rec["ok"] = True
            rec["size_before"] = len(original)
            rec["size_after"] = len(payload)
        except Exception as e:  # noqa: BLE001
            rec["note"] = "%s: %s" % (type(e).__name__, e)
        results.append(rec)

    return {
        "stamp": stamp,
        "results": results,
        "fixed": sum(1 for x in results if x["ok"]),
        "failed": sum(1 for x in results if not x["ok"]),
    }


def export_reports(rows: List[Dict[str, Any]], summary: Dict[str, Any]) -> Dict[str, str]:
    """生成 CSV + Markdown 报告到 data/toolbox/reports/，返回绝对路径。"""
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = _dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    csv_path = REPORT_DIR / ("bat_audit_%s.csv" % stamp)
    md_path = REPORT_DIR / ("bat_audit_%s.md" % stamp)

    with csv_path.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["路径", "大小", "编码", "换行", "问题码", "危险命令"])
        for r in rows:
            w.writerow([
                r["path"], r["size"], r["encoding"], r["line_ending"],
                "|".join(r["issues"]), "|".join(r["dangerous_hits"]),
            ])

    md: List[str] = []
    md.append("# BAT 格式体检报告")
    md.append("")
    md.append("- 生成时间：%s" % tb.now_str())
    md.append("- 文件总数：%d（合规 %d，有问题 %d，危险命令 %d）" % (
        summary.get("total", 0), summary.get("clean", 0),
        summary.get("with_issues", 0), summary.get("dangerous_files", 0)))
    md.append("")
    md.append("## 问题码分布")
    md.append("")
    for code, n in sorted(summary.get("by_code", {}).items(), key=lambda kv: -kv[1]):
        md.append("- `%s`：%d" % (code, n))
    md.append("")
    md.append("## 明细")
    md.append("")
    md.append("| 路径 | 大小 | 编码 | 换行 | 问题码 | 危险命令 |")
    md.append("|---|---:|---|---|---|---|")
    for r in rows:
        md.append("| %s | %d | %s | %s | %s | %s |" % (
            r["path"], r["size"], r["encoding"], r["line_ending"],
            " ".join("`%s`" % c for c in r["issues"]),
            " ".join(r["dangerous_hits"])))
    md_path.write_text("\n".join(md), encoding="utf-8")

    return {"csv": str(csv_path), "md": str(md_path)}


# ==================================================================
# 路由层（薄封装：解析入参 → 调纯函数 → 审计/缓存）
# ==================================================================

def create_router():
    from fastapi import APIRouter, HTTPException, Request

    r = APIRouter()

    @r.post("/scan")
    async def scan(request: Request):
        tb.require_session(request)          # 只读但会暴露目录结构，仍需登录
        body = await request.json() or {}
        root_s = str(body.get("root", "")).strip()
        try:
            max_files = int(body.get("max_files", MAX_FILES_DEFAULT) or MAX_FILES_DEFAULT)
        except (TypeError, ValueError):
            max_files = MAX_FILES_DEFAULT
        include_cmd = bool(body.get("include_cmd", True))

        root, err = tb.check_target(root_s, must_exist=True)
        if err:
            raise HTTPException(status_code=400, detail=err)

        result = scan_root(root, max_files=max_files, include_cmd=include_cmd)
        cache = tb.Store("bat_last_scan")
        cache.save({
            "summary": result["summary"],
            "files": result["files"],
            "ts": tb.now_str(),
            "root": str(root),
        })
        tb.audit(PLUGIN, "scan", root=str(root),
                 total=result["summary"]["total"])
        return result

    @r.post("/preview-fix")
    async def preview_fix(request: Request):
        tb.require_session(request)
        body = await request.json() or {}
        root_s = str(body.get("root", "")).strip()
        only = body.get("path")

        root, err = tb.check_target(root_s, must_exist=True)
        if err:
            raise HTTPException(status_code=400, detail=err)

        result = scan_root(root)
        rows = result["files"]
        if only:
            only_s = str(only).strip()
            rows = [x for x in rows if x["path"] == only_s]

        plan = build_fix_plan(rows)
        token = tb.make_token(PLUGIN, plan)

        store = tb.Store("bat_fix_plan")
        data = store.load()
        data[token] = {"plan": plan, "created": tb.now_str(), "root": str(root)}
        store.save(data)

        tb.audit(PLUGIN, "preview_fix", root=str(root), items=len(plan))
        return {
            "token": token,
            "plan": plan,
            "count": len(plan),
            "skipped_dangerous": [x["path"] for x in rows
                                   if DANGEROUS_CODE in x["issues"]],
        }

    @r.post("/apply-fix")
    async def apply_fix(request: Request):
        tb.require_session(request)
        body = await request.json() or {}
        token = str(body.get("token", ""))

        store = tb.Store("bat_fix_plan")
        data = store.load()
        entry = data.get(token)
        if not entry:
            raise HTTPException(status_code=401,
                                detail="计划令牌无效或已过期，请重新预览修复")
        plan = entry.get("plan") or []
        if not tb.verify_token(PLUGIN, plan, token):
            raise HTTPException(status_code=401,
                                detail="令牌与计划内容不匹配，已拒绝执行")

        out = apply_plan(plan)
        tb.audit(PLUGIN, "apply_fix", fixed=out["fixed"], failed=out["failed"],
                 token_prefix=token[:8])
        return out

    @r.post("/export")
    async def export(request: Request):
        tb.require_session(request)
        cache = tb.Store("bat_last_scan").load()
        if not cache or not cache.get("files"):
            raise HTTPException(status_code=400,
                                detail="还没有可导出的扫描结果，请先体检")
        paths = export_reports(cache["files"], cache["summary"])
        tb.audit(PLUGIN, "export", **paths)
        return paths

    @r.get("/sample-report")
    async def sample_report():
        cache = tb.Store("bat_last_scan").load()
        if not cache:
            return {"summary": None, "files": [], "ts": "",
                    "note": "暂无扫描缓存"}
        return cache

    return r
