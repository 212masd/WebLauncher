"""WebLauncher 插件 · toolbox-links（链接工坊）

把 tool-bat「关键词 → 搜索链接生成」「网页批量打开」改写为单端口原生 Web 插件：
- 纯字符串处理，不做任何外网请求
- 生成搜索链接（支持分页参数追加）
- 清单清洗：去空白 / 补协议 / 去跟踪参数 / 保序去重 / 过滤非 http(s)
- 导出 txt / url(Windows 快捷方式) / html(书签页)
- 本机批量打开（登录 + 单次上限 10 条 + 确认文本校验）

路由不带 /api 前缀：网关把 /apps/<name>/api/x 映射到 router 的 /x。
"""
from __future__ import annotations

import datetime
import html
import os
import re
import sys
from pathlib import Path
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

# ------------------------------------------------------------------ 内核路径
_APPS = Path(__file__).resolve().parents[1]
if not (_APPS / "_toolbox").is_dir():
    _APPS = Path(r"D:\WebLauncher\apps")
if str(_APPS) not in sys.path:
    sys.path.insert(0, str(_APPS))

from _toolbox import core as tb  # noqa: E402
from fastapi import Request  # noqa: E402  （模块级：供路由注解解析，勿删）

META = {
    "title": "链接工坊",
    "description": "关键词生成搜索链接、批量清洗去重、导出 txt/url/html，本机批量打开（单次 10 条上限）",
    "version": "1.0.0",
    "group": "toolbox",
    "icon": "🔗",
}

PLUGIN_NAME = "toolbox-links"
HISTORY_STORE = "links_history"
REPORT_DIR = tb.DATA_DIR / "reports"
MAX_OPEN = 10

# ------------------------------------------------------------------ 内置模板
TEMPLATES = [
    {"id": "bilibili", "title": "B站搜索", "url": "https://search.bilibili.com/all?keyword={kw}"},
    {"id": "bing", "title": "Bing", "url": "https://www.bing.com/search?q={kw}"},
    {"id": "github", "title": "GitHub", "url": "https://github.com/search?q={kw}"},
    {"id": "youtube", "title": "YouTube", "url": "https://www.youtube.com/results?search_query={kw}"},
    {"id": "custom", "title": "自定义", "url": "https://example.com/search?q={kw}"},
]

# 跟踪参数：utm_ 前缀 + 常见精确名单
_TRACKING_EXACT = {
    "spm", "fbclid", "gclid", "gclsrc", "yclid", "msclkid",
    "mc_cid", "mc_eid", "igshid", "share_token", "ref", "referrer",
}


def _is_tracking_param(key: str) -> bool:
    k = (key or "").lower()
    return k.startswith("utm_") or k in _TRACKING_EXACT


# ------------------------------------------------------------------ 纯函数
def split_keywords(text: str) -> list:
    """按换行 / 逗号（中英文）拆分关键词，去首尾空白，丢空项，保序。"""
    out = []
    seen = set()
    for part in re.split(r"[\n,，;；]+", str(text or "")):
        kw = part.strip()
        if not kw:
            continue
        key = kw.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(kw)
    return out


def encode_keyword(kw: str, encoding: str) -> str:
    """url 模式：urllib.parse.quote 全量编码；raw 模式：仅空格 → %20 等最小转义。"""
    if encoding == "raw":
        return kw.replace(" ", "%20")
    return quote(kw, safe="")


def strip_tracking(url: str) -> tuple:
    """去掉跟踪参数，返回 (新URL, 是否删除了跟踪参数)。"""
    parts = urlsplit(url)
    if not parts.query:
        return url, False
    pairs = parse_qsl(parts.query, keep_blank_values=True)
    kept = [(k, v) for k, v in pairs if not _is_tracking_param(k)]
    removed = len(kept) != len(pairs)
    new_query = urlencode(kept)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, new_query, parts.fragment)), removed


def ensure_scheme(line: str) -> str:
    """补 https://：无协议但像域名的行补协议；协议相对 // 补 https:。"""
    s = line.strip().strip('"').strip("'").strip()
    if not s:
        return ""
    if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", s):
        return s
    if s.startswith("//"):
        return "https:" + s
    if re.match(r"^[\w-]+(\.[\w-]+)+(/[?#:]?|$)", s):
        return "https://" + s
    return s


def dedup_key(url: str) -> str:
    """归一化去重键：协议/主机小写、去尾斜杠、参数排序；忽略片段。"""
    parts = urlsplit(url)
    netloc = parts.netloc.lower()
    path = re.sub(r"/+$", "", parts.path)
    query = urlencode(sorted(parse_qsl(parts.query, keep_blank_values=True)))
    return "%s://%s%s?%s" % (parts.scheme.lower(), netloc, path, query)


def build_template_url(tpl_url: str, kw: str, encoding: str, pages: int,
                      start_page: int, page_param: str) -> list:
    """按模板 + 关键词生成 URL；pages>1 时逐页追加分页参数。"""
    filled = tpl_url.replace("{kw}", encode_keyword(kw, encoding))
    parts = urlsplit(filled)
    base_query = parse_qsl(parts.query, keep_blank_values=True)
    urls = []
    for p in range(start_page, start_page + pages):
        query = [(k, v) for k, v in base_query if k != page_param]
        if pages > 1:
            query.append((page_param, str(p)))
        urls.append(urlunsplit(
            (parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment)))
    return urls


def generate(keywords: list, tpl_url: str, encoding: str, pages: int,
             start_page: int, page_param: str) -> dict:
    """生成链接列表，保序去重（按归一化 URL）。"""
    items = []
    seen = set()
    for kw in keywords:
        for u in build_template_url(tpl_url, kw, encoding, pages, start_page, page_param):
            key = dedup_key(u)
            if key in seen:
                continue
            seen.add(key)
            items.append({"kw": kw, "url": u})
    return {"items": items, "count": len(items), "keywords": len(keywords)}


def _lines_text(value) -> str:
    """前端可能传字符串（一行一个）也可能传数组，这里统一成文本。"""
    if isinstance(value, (list, tuple)):
        return "\n".join(str(x) for x in value)
    return str(value or "")


def clean_lines(text: str) -> dict:
    """清洗清单：去空白 / 补协议 / 过滤非 http(s) / 去跟踪参数 / 保序去重。"""
    raw = [ln.strip() for ln in str(text or "").splitlines()]
    non_empty = [ln for ln in raw if ln]
    before = len(non_empty)

    http_lines = []
    dropped_non_http = 0
    for ln in non_empty:
        url = ensure_scheme(ln)
        if not re.match(r"^https?://", url, re.I):
            dropped_non_http += 1
            continue
        url, removed = strip_tracking(url)
        http_lines.append((url, removed))

    kept, seen = [], set()
    duplicates = 0
    tracking_stripped = 0
    for url, removed in http_lines:
        if removed:
            tracking_stripped += 1
        key = dedup_key(url)
        if key in seen:
            duplicates += 1
            continue
        seen.add(key)
        kept.append(url)

    return {
        "lines": kept,
        "before": before,
        "after": len(kept),
        "duplicates": duplicates,
        "dropped_non_http": dropped_non_http,
        "tracking_stripped": tracking_stripped,
    }


def _safe_name(name: str) -> str:
    s = re.sub(r"[^\w一-龥-]+", "_", str(name or "links")).strip("_")
    return s or "links"


def _html_doc(title: str, lines: list) -> str:
    rows = "\n".join(
        '      <li><a href="%s" target="_blank" rel="noopener noreferrer">%s</a></li>'
        % (html.escape(u, quote=True), html.escape(u))
        for u in lines
    )
    return (
        "<!DOCTYPE html>\n<html lang=\"zh-CN\">\n<head>\n<meta charset=\"utf-8\">\n"
        "<title>书签 · {title}</title>\n"
        "<style>body{{background:#0b1020;color:#e8ecf5;font-family:'Microsoft YaHei',sans-serif;"
        "max-width:860px;margin:0 auto;padding:32px}}h1{{font-size:22px}}"
        "ul{{list-style:none;padding:0}}li{{margin:10px 0;padding:12px 14px;"
        "background:rgba(255,255,255,.06);border-radius:14px}}"
        "a{{color:#22d3ee;text-decoration:none;word-break:break-all}}a:hover{{color:#6366f1}}"
        "</style>\n</head>\n<body>\n<h1>🔗 书签 · {title}</h1>\n<ul>\n{rows}\n</ul>\n</body>\n</html>"
    ).format(title=html.escape(title), rows=rows)


def export_files(lines: list, name: str, fmt: str, report_dir: Path) -> dict:
    """落盘导出物，返回绝对路径 / 字节数 / 文件清单。

    txt  → 一行一个纯文本
    url  → 每条一个 Windows .url 快捷方式（存于同名子文件夹）
    html → 书签式页面
    """
    report_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    base = _safe_name(name) + "_" + ts

    if fmt == "txt":
        p = report_dir / (base + ".txt")
        p.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return {"path": str(p), "bytes": p.stat().st_size, "format": "txt",
                "count": len(lines), "files": []}

    if fmt == "html":
        p = report_dir / (base + ".html")
        p.write_text(_html_doc(name, lines), encoding="utf-8")
        return {"path": str(p), "bytes": p.stat().st_size, "format": "html",
                "count": len(lines), "files": []}

    if fmt == "url":
        folder = report_dir / base
        folder.mkdir(parents=True, exist_ok=True)
        files = []
        for i, u in enumerate(lines, 1):
            fn = "%03d.url" % i
            fp = folder / fn
            fp.write_text("[InternetShortcut]\r\nURL=%s\r\n" % u, encoding="utf-8")
            files.append({"name": fn, "path": str(fp), "bytes": fp.stat().st_size})
        total = sum(f["bytes"] for f in files)
        return {"path": str(folder), "bytes": total, "format": "url",
                "count": len(lines), "files": files}

    raise ValueError("format 仅支持 txt/url/html")


# ------------------------------------------------------------------ 历史记录
def _history_store() -> tb.Store:
    return tb.Store(HISTORY_STORE, default={"records": []})


def add_history(action: str, template: str, count: int, filename: str) -> None:
    store = _history_store()
    data = store.load()
    data.setdefault("records", []).append({
        "ts": tb.now_str(), "action": action, "template": template,
        "count": count, "filename": filename,
    })
    data["records"] = data["records"][-300:]
    store.save(data)


def list_history(limit: int = 20) -> list:
    data = _history_store().load()
    return list(reversed(data.get("records", [])))[:limit]


# ------------------------------------------------------------------ 路由
def create_router():
    from fastapi import APIRouter, HTTPException, Request

    r = APIRouter()

    async def _body(request: Request) -> dict:
        try:
            return await request.json()
        except Exception:
            return {}

    @r.get("/templates")
    def templates():
        return {"templates": TEMPLATES}

    @r.post("/gen")
    async def gen(request: Request):
        tb.require_session(request)
        b = await _body(request)
        keywords = split_keywords(str(b.get("keywords", "")))
        tpl_id = str(b.get("template", "bilibili"))
        tpl = next((t for t in TEMPLATES if t["id"] == tpl_id), TEMPLATES[0])
        encoding = str(b.get("encoding", "url"))
        if encoding not in ("url", "raw"):
            raise HTTPException(400, "encoding 仅支持 url/raw")
        try:
            pages = int(b.get("pages", 1))
            start_page = int(b.get("start_page", 1))
        except (TypeError, ValueError):
            raise HTTPException(400, "pages/start_page 必须是整数")
        if pages < 1 or start_page < 1:
            raise HTTPException(400, "页码必须 >= 1")
        page_param = str(b.get("page_param", "page")) or "page"
        res = generate(keywords, tpl["url"], encoding, pages, start_page, page_param)
        res["template"] = tpl["title"]
        return res

    @r.post("/clean")
    async def clean(request: Request):
        tb.require_session(request)
        b = await _body(request)
        return clean_lines(_lines_text(b.get("lines")))

    @r.post("/export")
    async def export(request: Request):
        tb.require_session(request)
        b = await _body(request)
        cleaned = clean_lines(_lines_text(b.get("lines")))
        lines = cleaned["lines"]
        if not lines:
            raise HTTPException(400, "清单为空，没有可导出的链接")
        name = str(b.get("name", "links"))
        fmt = str(b.get("format", "txt"))
        if fmt not in ("txt", "url", "html"):
            raise HTTPException(400, "format 仅支持 txt/url/html")
        res = export_files(lines, name, fmt, REPORT_DIR)
        add_history("export", fmt, len(lines), res["path"])
        tb.audit(PLUGIN_NAME, "export", format=fmt, count=len(lines), path=res["path"])
        return res

    @r.post("/open")
    async def open_links(request: Request):
        tb.require_session(request)
        b = await _body(request)
        if str(b.get("confirm", "")) != "确认打开":
            raise HTTPException(400, "确认文本必须为「确认打开」")
        lines = clean_lines(_lines_text(b.get("lines")))["lines"]
        if not lines:
            raise HTTPException(400, "清单为空")
        if len(lines) > MAX_OPEN:
            raise HTTPException(400, "单次最多打开 %d 条，当前 %d 条，请拆分后再试"
                                % (MAX_OPEN, len(lines)))
        opened = 0
        errors = []
        for u in lines:
            try:
                if os.name == "nt":
                    os.startfile(u)  # noqa: S606 仅本机可信局域网环境
                else:
                    raise OSError("当前系统不支持 startfile")
                opened += 1
            except Exception as e:  # 单条失败不中断其余
                errors.append("%s: %s" % (u, e))
        add_history("open", "本机浏览器", opened, "")
        tb.audit(PLUGIN_NAME, "open", opened=opened, total=len(lines), errors=errors)
        return {"opened": opened, "total": len(lines), "errors": errors}

    @r.get("/history")
    def history(limit: int = 20):
        try:
            limit = int(limit)
        except (TypeError, ValueError):
            limit = 20
        limit = max(1, min(limit, 200))
        return {"records": list_history(limit)}

    return r
