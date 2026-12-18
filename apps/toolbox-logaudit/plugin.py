"""WebLauncher 插件 · toolbox-logaudit（日志分析台）

参照 cPanel / Plesk / 宝塔面板的「网站日志分析」模块，给 WebLauncher 增加一个
只读的 access.log 分析工具：

- 解析 Apache/nginx combined / common 与 IIS W3C 扩展日志
- 统计请求总数、独立 IP、流量、状态码分布、小时分布、Top IP / Top URL / Top UA
- 识别常见攻击特征（SQL 注入、目录穿越、扫描器 UA 等），只标注不拦截
- 大文件走后台作业（JobRunner），前端轮询进度
- 导出 Markdown / JSON 报告，写操作验登录 + 审计

纯标准库 + 项目自带的 _toolbox.core，零外部依赖。
路由不带 /api 前缀：网关把 /apps/<name>/api/x 映射到 router 的 /x。
"""
from __future__ import annotations

import collections
import datetime
import html
import json
import re
import sys
from pathlib import Path
from urllib.parse import unquote

# ------------------------------------------------------------------ 内核路径
_APPS = Path(__file__).resolve().parents[1]
if not (_APPS / "_toolbox").is_dir():
    _APPS = Path(r"D:\WebLauncher\apps")
if str(_APPS) not in sys.path:
    sys.path.insert(0, str(_APPS))

from _toolbox import core as tb  # noqa: E402
from fastapi import Request  # noqa: E402  模块级：供路由注解解析，勿删

META = {
    "title": "日志分析台",
    "description": "解析 nginx/Apache/IIS 访问日志：IP/URL/状态码/流量/可疑请求统计，支持后台作业与报告导出（只读）",
    "version": "1.0.0",
    "group": "toolbox",
    "icon": "📊",
}

PLUGIN_NAME = "toolbox-logaudit"
REPORT_DIR = tb.DATA_DIR / "reports"
STATE_STORE = "logaudit_state"
DEFAULT_EXTS = ".log,.txt"
MAX_LINES = 200000
MAX_SUSPICIOUS = 300

# ------------------------------------------------------------------ 解析规则
# Apache/nginx combined：IP ident authuser [time] "REQ" status bytes "referer" "ua"
_COMBINED = re.compile(
    r'^(?P<ip>\S+)\s+\S+\s+\S+\s+\[(?P<ts>[^\]]+)\]\s+'
    r'"(?P<req>[^"]*)"\s+(?P<status>\d{3})\s+(?P<bytes>\S+)'
    r'(?:\s+"(?P<ref>[^"]*)"\s+"(?P<ua>[^"]*)")?'
)
# IIS W3C：date, time, sip, method, uri, status, bytes ...（逗号分隔）
_IIS_FIELDS = ("date", "time", "ip", "method", "uri", "status", "bytes")

_SUSPICIOUS_PATTERNS = [
    ("SQL 注入", re.compile(r"(union\s+select|information_schema|xp_cmdshell|or\s+1\s*=\s*1|sleep\s*\(|benchmark\s*\()", re.I)),
    ("目录穿越", re.compile(r"(\.\./|\.\.\\|%2e%2e|%252e|/etc/passwd|win\.ini|boot\.ini)", re.I)),
    ("命令执行", re.compile(r"(cmd\.exe|powershell|/bin/sh|\|sh\b|;\s*cat\s+)", re.I)),
    ("脚本注入", re.compile(r"(<script|javascript:|onerror\s*=)", re.I)),
    ("扫描器", re.compile(r"(sqlmap|acunetix|nikto|masscan|nmap|dirbuster|python-requests/2\.)", re.I)),
]


def detect_format(line: str) -> str:
    """判断单行日志格式：combined / common / iis_w3c / unknown。"""
    s = (line or "").strip()
    if not s:
        return "unknown"
    if _COMBINED.match(s):
        return "combined"
    if re.match(r"^\d{4}-\d{2}-\d{2},\s*\d{1,2}:\d{2}:\d{2},", s):
        return "iis_w3c"
    if re.match(r"^\S+\s+\S+\s+\S+\s+\[[^\]]+\]", s):
        return "common"
    return "unknown"


def parse_line(line: str) -> dict | None:
    """把一行日志解析为统一结构；解析失败返回 None。

    返回字段：ip, ts, hour, method, path, status, bytes, ua, referer, format
    """
    s = (line or "").strip()
    if not s:
        return None
    m = _COMBINED.match(s)
    if m:
        req = m.group("req") or ""
        parts = req.split()
        method = parts[0] if parts else "-"
        path = parts[1] if len(parts) > 1 else "-"
        ts = m.group("ts")
        hour = re.search(r":(\d{2}):\d{2}:\d{2}", ts)
        try:
            status = int(m.group("status"))
        except ValueError:
            status = 0
        raw_bytes = m.group("bytes")
        try:
            size = 0 if raw_bytes in ("-", "") else int(raw_bytes)
        except ValueError:
            size = 0
        return {
            "ip": m.group("ip"), "ts": ts,
            "hour": hour.group(1) if hour else "",
            "method": method, "path": path, "status": status,
            "bytes": size, "ua": m.group("ua") or "",
            "referer": m.group("ref") or "", "format": "combined",
        }
    if detect_format(s) == "iis_w3c":
        cols = [c.strip() for c in s.split(",")]
        if len(cols) < 6:
            return None
        try:
            status = int(cols[5])
            size = int(cols[6]) if len(cols) > 6 and cols[6].isdigit() else 0
        except ValueError:
            return None
        uri = cols[4]
        tm = re.search(r"(\d{1,2}):\d{2}:\d{2}", cols[1])
        return {
            "ip": cols[2], "ts": (cols[0] + " " + cols[1]),
            "hour": tm.group(1).zfill(2) if tm else "",
            "method": cols[3] or "-", "path": uri, "status": status,
            "bytes": size, "ua": cols[10] if len(cols) > 10 else "",
            "referer": cols[9] if len(cols) > 9 else "", "format": "iis_w3c",
        }
    return None


def status_bucket(status: int) -> str:
    """状态码归档：2xx / 3xx / 4xx / 5xx / 其他。"""
    try:
        s = int(status)
    except (TypeError, ValueError):
        return "其他"
    if 200 <= s < 300:
        return "2xx"
    if 300 <= s < 400:
        return "3xx"
    if 400 <= s < 500:
        return "4xx"
    if 500 <= s < 600:
        return "5xx"
    return "其他"


def suspicious_reason(rec: dict) -> str:
    """返回可疑原因（可能多项，用 + 连接）；正常请求返回空串。只标注，不拦截。"""
    # 解码两遍：兼容 %20 / %2520 等常见二次编码绕过
    raw_path = rec.get("path", "")
    decoded = unquote(unquote(raw_path))
    hay = raw_path + " " + decoded + " " + rec.get("ua", "")
    reasons = [label for label, pattern in _SUSPICIOUS_PATTERNS if pattern.search(hay)]
    if rec.get("status", 0) in (401, 403) and rec.get("path", "").startswith("/"):
        reasons.append("鉴权失败")
    return " + ".join(reasons)


def analyze_lines(lines, max_suspicious: int = MAX_SUSPICIOUS, job=None) -> dict:
    """核心统计：把日志行列表聚合成一份报告字典。

    job 为 _toolbox.core.Job 时可调用 progress() 上报进度并响应取消。
    """
    total = 0
    parsed = 0
    fmt_counter = collections.Counter()
    ip_counter = collections.Counter()
    path_counter = collections.Counter()
    ua_counter = collections.Counter()
    status_counter = collections.Counter()
    hour_counter = collections.Counter()
    bytes_total = 0
    suspicious = []
    first_ts = last_ts = ""
    chunk = max(1, len(lines) // 100)

    for i, line in enumerate(lines):
        total += 1
        if job is not None and i % chunk == 0:
            job.progress(done=i, total=total, message="已解析 %d 行" % i)
        rec = parse_line(line)
        if rec is None:
            continue
        parsed += 1
        fmt_counter[rec["format"]] += 1
        ip_counter[rec["ip"]] += 1
        path_counter[rec["path"]] += 1
        status_counter[status_bucket(rec["status"])] += 1
        if rec["hour"]:
            hour_counter[rec["hour"]] += 1
        bytes_total += rec["bytes"]
        if not first_ts:
            first_ts = rec["ts"]
        last_ts = rec["ts"]
        if rec["ua"]:
            ua_counter[rec["ua"]] += 1
        reason = suspicious_reason(rec)
        if reason and len(suspicious) < max_suspicious:
            suspicious.append({
                "ip": rec["ip"], "ts": rec["ts"], "method": rec["method"],
                "path": rec["path"][:240], "status": rec["status"],
                "reason": reason, "ua": rec["ua"][:160],
            })

    def top(counter, n=15):
        return [{"name": k, "count": v} for k, v in counter.most_common(n)]

    return {
        "generated": tb.now_str(),
        "summary": {
            "lines": total,
            "parsed": parsed,
            "unparsed": total - parsed,
            "unique_ips": len(ip_counter),
            "unique_paths": len(path_counter),
            "bytes": bytes_total,
            "bytes_human": tb.human_size(bytes_total),
            "first_ts": first_ts,
            "last_ts": last_ts,
            "suspicious_count": len(suspicious),
            "formats": dict(fmt_counter),
        },
        "top_ips": top(ip_counter),
        "top_paths": top(path_counter),
        "top_ua": top(ua_counter, 10),
        "status": [{"name": k, "count": status_counter.get(k, 0)}
                   for k in ("2xx", "3xx", "4xx", "5xx", "其他")],
        "hours": [{"hour": "%02d" % h, "count": hour_counter.get("%02d" % h, 0)}
                  for h in range(24)],
        "suspicious": suspicious,
    }


def scan_log_files(root: Path, exts: str = DEFAULT_EXTS, max_files: int = 500,
                   job=None) -> dict:
    """在指定目录（递归）里找日志文件，返回文件清单与统计。"""
    path, err = tb.check_target(root, must_exist=True)
    if err:
        return {"error": err, "files": []}
    if not path.is_dir():
        return {"error": "请选择一个目录，而不是文件", "files": []}
    files, _dirs, stats = tb.walk_files(path, exts=exts, max_files=max_files,
                                        time_budget=20)
    out = []
    for f in files:
        try:
            st = f.stat()
        except OSError:
            continue
        out.append({
            "path": str(f),
            "name": f.name,
            "size": st.st_size,
            "size_human": tb.human_size(st.st_size),
            "mtime": datetime.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
        })
    out.sort(key=lambda r: r["mtime"], reverse=True)
    if job is not None:
        job.progress(done=len(out), total=max_files, message="扫描完成")
    return {"files": out, "stats": stats}


def read_log_lines(path_str: str, max_lines: int = MAX_LINES) -> tuple:
    """读取日志文本并按行截断；返回 (lines, 编码, 是否截断)。"""
    path, err = tb.check_target(path_str, must_exist=True)
    if err:
        raise ValueError(err)
    if not path.is_file():
        raise ValueError("请选择一个日志文件")
    max_lines = max(1, min(int(max_lines), MAX_LINES))
    # 取前 max_lines 行所需的近似字节上限，避免一次读入超大文件
    limit = min(max_lines * 600 + 4096, 200_000_000)
    text, enc = tb.read_text_smart(path, limit=limit)
    lines = text.splitlines()
    return lines[:max_lines], enc, len(lines) > max_lines


def build_markdown(report: dict, source: str) -> str:
    """把统计结果渲染成 Markdown 报告。"""
    s = report["summary"]
    lines = [
        "# 访问日志分析报告",
        "",
        "- 生成时间：%s" % report["generated"],
        "- 日志文件：`%s`" % source,
        "- 解析格式：%s" % (", ".join("%s×%d" % (k, v) for k, v in s["formats"].items()) or "未识别"),
        "- 时间范围：%s ~ %s" % (s["first_ts"] or "—", s["last_ts"] or "—"),
        "",
        "## 总览",
        "",
        "| 指标 | 数值 |",
        "| --- | --- |",
        "| 总行数 | %d |" % s["lines"],
        "| 成功解析 | %d |" % s["parsed"],
        "| 未解析 | %d |" % s["unparsed"],
        "| 独立 IP | %d |" % s["unique_ips"],
        "| 独立 URL | %d |" % s["unique_paths"],
        "| 总流量 | %s |" % s["bytes_human"],
        "| 可疑请求 | %d |" % s["suspicious_count"],
        "",
        "## 状态码分布",
        "",
        "| 类别 | 次数 |",
        "| --- | --- |",
    ]
    lines += ["| %s | %d |" % (r["name"], r["count"]) for r in report["status"]]
    lines += ["", "## Top 访问 IP", "", "| IP | 次数 |", "| --- | --- |"]
    lines += ["| %s | %d |" % (r["name"], r["count"]) for r in report["top_ips"]]
    lines += ["", "## Top 请求路径", "", "| 路径 | 次数 |", "| --- | --- |"]
    lines += ["| `%s` | %d |" % (r["name"], r["count"]) for r in report["top_paths"]]
    lines += ["", "## 可疑请求（仅标注，不拦截）", "",
              "| 原因 | IP | 路径 | 状态 | 时间 |", "| --- | --- | --- | --- | --- |"]
    for r in report["suspicious"]:
        lines.append("| %s | %s | `%s` | %s | %s |" % (
            r["reason"], r["ip"], html.escape(r["path"]), r["status"], r["ts"]))
    if not report["suspicious"]:
        lines.append("| — | — | 未发现可疑请求 | — | — |")
    lines += ["", "---", "", "由 WebLauncher · 日志分析台生成（只读分析，未修改任何日志）", ""]
    return "\n".join(lines)


def export_report(report: dict, source: str, fmt: str = "md") -> dict:
    """导出报告到 data/toolbox/reports，返回路径。调用方需先验登录 + 审计。"""
    if fmt not in ("md", "json"):
        raise ValueError("fmt 仅支持 md / json")
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    if fmt == "md":
        target = REPORT_DIR / ("logaudit_%s.md" % ts)
        target.write_text(build_markdown(report, source), encoding="utf-8")
    else:
        target = REPORT_DIR / ("logaudit_%s.json" % ts)
        target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"ok": True, "path": str(target), "format": fmt}


def _state() -> tb.Store:
    return tb.Store(STATE_STORE, {"last_source": "", "last_report": None, "exports": []})


# ------------------------------------------------------------------ 路由
def create_router():
    from fastapi import APIRouter, HTTPException

    r = APIRouter()
    jobs = tb.JobRunner(PLUGIN_NAME)

    async def _body(request: Request) -> dict:
        try:
            return await request.json()
        except Exception:
            return {}

    def _report_from_body(b: dict) -> tuple:
        """从请求体恢复报告：优先用上一次分析结果，允许覆盖 summary.source。"""
        cached = _state().load().get("last_report")
        if not cached:
            raise HTTPException(400, "请先执行分析，再导出报告")
        return cached, str(b.get("source") or cached.get("source") or "")

    @r.get("/env")
    def env():
        return {
            "plugin": PLUGIN_NAME,
            "version": META["version"],
            "data_dir": str(tb.DATA_DIR),
            "report_dir": str(REPORT_DIR),
            "default_exts": DEFAULT_EXTS,
            "max_lines": MAX_LINES,
            "formats": ["nginx/apache combined", "common", "IIS W3C"],
            "note": "只读分析：不会修改、删除或移动任何日志文件",
        }

    @r.post("/scan")
    async def scan(request: Request):
        tb.require_session(request)
        b = await _body(request)
        root = str(b.get("root", "")).strip()
        if not root:
            raise HTTPException(400, "请填写日志目录的绝对路径")
        res = scan_log_files(root, str(b.get("exts") or DEFAULT_EXTS),
                             max_files=min(int(b.get("max_files", 500)), 2000))
        if res.get("error"):
            raise HTTPException(400, res["error"])
        tb.audit(PLUGIN_NAME, "scan", root=root, found=len(res["files"]))
        return res

    @r.post("/analyze")
    async def analyze(request: Request):
        tb.require_session(request)
        b = await _body(request)
        source = str(b.get("path", "")).strip()
        if not source:
            raise HTTPException(400, "请选择要分析的日志文件")
        try:
            max_lines = int(b.get("max_lines", MAX_LINES))
            lines, enc, truncated = read_log_lines(source, max_lines)
        except (ValueError, OSError) as e:
            raise HTTPException(400, str(e))
        if not lines:
            raise HTTPException(400, "日志文件为空")
        report = analyze_lines(lines, max_suspicious=MAX_SUSPICIOUS)
        report["source"] = source
        report["encoding"] = enc
        report["truncated"] = truncated
        st = _state()
        data = st.load()
        data["last_source"] = source
        data["last_report"] = report
        st.save(data)
        tb.audit(PLUGIN_NAME, "analyze", path=source, lines=report["summary"]["lines"],
                 suspicious=report["summary"]["suspicious_count"])
        return report

    @r.post("/job")
    async def submit_job(request: Request):
        """大文件后台分析：提交作业，前端轮询 /job/{id}。"""
        tb.require_session(request)
        b = await _body(request)
        source = str(b.get("path", "")).strip()
        if not source:
            raise HTTPException(400, "请选择要分析的日志文件")
        try:
            max_lines = int(b.get("max_lines", MAX_LINES))
            lines, _enc, truncated = read_log_lines(source, max_lines)
        except (ValueError, OSError) as e:
            raise HTTPException(400, str(e))

        def work(job):
            rep = analyze_lines(lines, job=job)
            rep["source"] = source
            rep["truncated"] = truncated
            st = _state()
            data = st.load()
            data["last_source"] = source
            data["last_report"] = rep
            st.save(data)
            tb.audit(PLUGIN_NAME, "job_analyze", path=source,
                     lines=rep["summary"]["lines"])
            return rep

        return jobs.submit("analyze", work, meta={"path": source})

    @r.get("/job/{job_id}")
    def get_job(job_id: str, request: Request):
        tb.require_session(request)
        info = jobs.get(job_id)
        if not info:
            raise HTTPException(404, "作业不存在或已过期")
        return info

    @r.get("/jobs")
    def list_jobs(request: Request, limit: int = 20):
        tb.require_session(request)
        return {"jobs": jobs.list(limit=min(limit, 50))}

    @r.post("/export")
    async def export(request: Request):
        tb.require_session(request)
        b = await _body(request)
        report, source = _report_from_body(b)
        report = dict(report)
        report["source"] = source
        fmt = str(b.get("format", "md"))
        try:
            res = export_report(report, source, fmt)
        except ValueError as e:
            raise HTTPException(400, str(e))
        st = _state()
        data = st.load()
        data.setdefault("exports", []).append({"path": res["path"], "ts": tb.now_str()})
        st.save(data)
        tb.audit(PLUGIN_NAME, "export", path=res["path"], format=fmt, source=source)
        return res

    @r.get("/audit")
    def audit_list(request: Request, limit: int = 30):
        tb.require_session(request)
        rows = [x for x in tb.audit_tail(limit=200) if x.get("plugin") == PLUGIN_NAME]
        return {"records": rows[:min(limit, 200)]}

    return r


# ------------------------------------------------------------------ 本地自检
if __name__ == "__main__":
    sample = [
        '127.0.0.1 - - [18/Dec/2026:10:12:33 +0800] "GET /index.html HTTP/1.1" 200 1536 "-" "Mozilla/5.0"',
        '10.0.0.8 - - [18/Dec/2026:10:13:01 +0800] "GET /?id=1 union select 1,2 HTTP/1.1" 403 512 "-" "sqlmap/1.5"',
        '2026-12-18, 10:14:00, 192.168.1.9, GET, /api/status, 200, 234, -, -, Mozilla/5.0',
        'this line is not a log',
    ]
    print("格式检测：", [detect_format(x) for x in sample])
    rep = analyze_lines(sample)
    print("总览：", rep["summary"])
    print("Top IP：", rep["top_ips"])
    print("可疑请求：", rep["suspicious"])
    print("\n--- Markdown 预览 ---\n")
    print(build_markdown(rep, "self-test"))
