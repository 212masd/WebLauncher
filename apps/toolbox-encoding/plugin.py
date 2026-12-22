"""toolbox-encoding · 文本编码侦探（WebLauncher 原生插件）

只读扫描文本文件的编码 / BOM / 换行 / 可疑字节；转换走 preview -> token -> apply，
写回前自动备份为 <文件名>.bak_时间戳，可一键还原。

支持目标编码：UTF-8、UTF-8 with BOM、GBK；换行：保持 / CRLF / LF。
"""
from __future__ import annotations

import codecs
import csv
import datetime as _dt
import hashlib
import shutil
import sys
import uuid
from pathlib import Path

_APPS = Path(__file__).resolve().parents[1]
if not (_APPS / "_toolbox").is_dir():
    _APPS = Path(r"D:\WebLauncher\apps")
if str(_APPS) not in sys.path:
    sys.path.insert(0, str(_APPS))

from _toolbox import core as tb  # noqa: E402
from fastapi import Request  # noqa: E402  （模块级：供路由注解解析，勿删）

PLUGIN = "toolbox-encoding"
REPORT_DIR = tb.DATA_DIR / "reports"
PLAN_STORE = "encoding_plans"
HISTORY_STORE = "encoding_history"
DEFAULT_EXTS = ".txt,.md,.csv,.log,.json,.ini,.yaml,.yml,.py,.js,.ts,.html,.css,.bat,.cmd,.xml,.sql,.conf"
MAX_FILES = 5000
MAX_CONVERT = 30 * 1024 * 1024
TARGETS = ("utf-8", "utf-8-sig", "gbk")
NEWLINES = ("keep", "crlf", "lf")

META = {
    "title": "文本编码侦探",
    "description": "识别文本编码/BOM/换行，预览后转 UTF-8/UTF-8-BOM/GBK；自动备份、可还原、全程审计",
    "version": "1.0.0",
    "group": "toolbox",
    "icon": "🔤",
}


def newline_kind(raw: bytes) -> str:
    crlf = raw.count(b"\r\n")
    lf = raw.count(b"\n") - crlf
    cr = raw.count(b"\r") - crlf
    kinds = [k for k, n in (("CRLF", crlf), ("LF", lf), ("CR", cr)) if n]
    if not kinds:
        return "NONE"
    return kinds[0] if len(kinds) == 1 else "MIXED"


def analyze_bytes(raw: bytes) -> dict:
    """返回 encoding / confidence / bom / binary / text / newline / nonascii。"""
    info = {"encoding": "unknown", "confidence": "low", "bom": "", "binary": False,
            "text": "", "newline": newline_kind(raw), "nonascii": 0, "replacements": 0}
    if not raw:
        info.update({"encoding": "empty", "confidence": "high", "text": ""})
        return info
    if raw.startswith(codecs.BOM_UTF8):
        info["bom"] = "utf-8"
        try:
            info["text"] = raw.decode("utf-8-sig")
            info.update({"encoding": "utf-8-bom", "confidence": "high"})
        except UnicodeDecodeError:
            info["text"] = raw[3:].decode("utf-8", errors="replace")
            info.update({"encoding": "utf-8-bom", "confidence": "medium"})
        info["replacements"] = info["text"].count("\ufffd")
        info["nonascii"] = sum(1 for ch in info["text"] if ord(ch) > 127)
        return info
    if raw.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        info["bom"] = "utf-16"
        try:
            info["text"] = raw.decode("utf-16")
            info.update({"encoding": "utf-16", "confidence": "high"})
        except UnicodeDecodeError:
            info["text"] = raw.decode("utf-16", errors="replace")
            info.update({"encoding": "utf-16", "confidence": "medium"})
        info["replacements"] = info["text"].count("\ufffd")
        info["nonascii"] = sum(1 for ch in info["text"] if ord(ch) > 127)
        return info

    sample = raw[:4096]
    if b"\x00" in sample:
        info.update({"encoding": "binary", "confidence": "high", "binary": True})
        return info

    utf8_ok = True
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        utf8_ok = False
        text = ""
    if utf8_ok:
        info["text"] = text
        info["nonascii"] = sum(1 for ch in text if ord(ch) > 127)
        if info["nonascii"] == 0:
            info.update({"encoding": "ascii", "confidence": "high"})
        else:
            info.update({"encoding": "utf-8", "confidence": "high"})
        return info

    try:
        text = raw.decode("gbk")
        info["text"] = text
        info["nonascii"] = sum(1 for ch in text if ord(ch) > 127)
        info.update({"encoding": "gbk", "confidence": "medium"})
        return info
    except UnicodeDecodeError:
        pass

    info["text"] = raw.decode("utf-8", errors="replace")
    info["replacements"] = info["text"].count("\ufffd")
    info["nonascii"] = sum(1 for ch in info["text"] if ord(ch) > 127)
    info.update({"encoding": "unknown", "confidence": "low"})
    return info


def scan_root(root: Path, exts: str = DEFAULT_EXTS, max_files: int = MAX_FILES) -> dict:
    exts = exts or DEFAULT_EXTS
    files, _dirs, stats = tb.walk_files(root, exts=tb.parse_exts(exts),
                                        max_files=max(1, min(int(max_files or MAX_FILES), 50000)),
                                        time_budget=30.0)
    rows = []
    counts = {}
    for f in files:
        try:
            st = f.stat()
            raw = f.read_bytes()[:256 * 1024]
        except OSError:
            continue
        info = analyze_bytes(raw)
        counts[info["encoding"]] = counts.get(info["encoding"], 0) + 1
        rows.append({
            "path": str(f), "size": st.st_size, "size_human": tb.human_size(st.st_size),
            "mtime": _dt.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
            "encoding": info["encoding"], "confidence": info["confidence"],
            "bom": info["bom"], "newline": info["newline"], "binary": info["binary"],
            "nonascii": info["nonascii"], "replacements": info["replacements"],
        })
    return {"root": str(root), "summary": {
        "files": len(rows), "by_encoding": counts,
        "binary": sum(1 for r in rows if r["binary"]),
        "low_confidence": sum(1 for r in rows if r["confidence"] == "low"),
        "truncated": bool(stats.get("truncated")), "elapsed": stats.get("elapsed", 0),
    }, "rows": rows, "generated": tb.now_str()}


def _backup_path(path: Path) -> Path:
    stamp = _dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    bak = path.with_name(path.name + ".bak_" + stamp)
    n = 1
    while bak.exists():
        bak = path.with_name("%s.bak_%s_%d" % (path.name, stamp, n))
        n += 1
    return bak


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
        return {"plugin": PLUGIN, "version": META["version"], "targets": list(TARGETS),
                "newlines": list(NEWLINES), "default_exts": DEFAULT_EXTS,
                "max_convert_mb": MAX_CONVERT // (1024 * 1024),
                "report_dir": str(REPORT_DIR),
                "note": "转换前自动备份为 .bak_时间戳；扫描本身只读"}

    @r.post("/scan")
    async def scan(request: Request):
        tb.require_session(request)
        b = await _body(request)
        root_s = str(b.get("root", "")).strip()
        if not root_s:
            raise HTTPException(400, "请填写目录绝对路径")
        root, err = tb.check_target(root_s, must_exist=True)
        if err:
            raise HTTPException(400, err)
        if not root.is_dir():
            raise HTTPException(400, "请选择一个目录")
        result = scan_root(root, str(b.get("exts") or DEFAULT_EXTS),
                           b.get("max_files", MAX_FILES))
        tb.audit(PLUGIN, "scan", root=str(root), files=result["summary"]["files"])
        return result

    @r.post("/preview")
    async def preview(request: Request):
        tb.require_session(request)
        b = await _body(request)
        path_s = str(b.get("path", "")).strip()
        target = str(b.get("target") or "utf-8")
        newline = str(b.get("newline") or "keep")
        if target not in TARGETS:
            raise HTTPException(400, "目标编码只支持 %s" % "/".join(TARGETS))
        if newline not in NEWLINES:
            raise HTTPException(400, "换行只支持 keep/crlf/lf")
        path, err = tb.check_target(path_s, must_exist=True)
        if err:
            raise HTTPException(400, err)
        if not path.is_file():
            raise HTTPException(400, "请选择文本文件")
        try:
            raw = path.read_bytes()
        except OSError as e:
            raise HTTPException(400, "读取失败：%s" % e)
        if len(raw) > MAX_CONVERT:
            raise HTTPException(400, "文件超过 %d MB，请先拆分" % (MAX_CONVERT // (1024 * 1024)))
        info = analyze_bytes(raw)
        if info["binary"]:
            raise HTTPException(400, "检测为二进制文件，已拒绝转换")
        text = info["text"]
        if newline == "crlf":
            text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\r\n")
        elif newline == "lf":
            text = text.replace("\r\n", "\n").replace("\r", "\n")
        try:
            payload = text.encode("gbk" if target == "gbk" else "utf-8")
        except UnicodeEncodeError as e:
            raise HTTPException(400, "目标编码无法表示部分字符：%s" % e)
        if target == "utf-8-sig":
            payload = codecs.BOM_UTF8 + payload
        token = tb.make_token(PLUGIN, {"path": str(path), "target": target,
                                       "newline": newline,
                                       "src": hashlib.sha256(raw).hexdigest()})
        store = tb.Store(PLAN_STORE)
        data = store.load()
        if not isinstance(data, dict):
            data = {}
        data[token] = {"path": str(path), "target": target, "newline": newline,
                       "src_sha256": hashlib.sha256(raw).hexdigest(),
                       "created": tb.now_str(), "applied": False}
        store.save(data)
        tb.audit(PLUGIN, "preview", path=str(path), target=target, newline=newline)
        return {"token": token, "path": str(path), "from": info["encoding"],
                "bom": info["bom"], "to": target, "newline": newline,
                "size_before": len(raw), "size_after": len(payload),
                "preview": text[:4000], "truncated_preview": len(text) > 4000}

    @r.post("/apply")
    async def apply(request: Request):
        tb.require_session(request)
        b = await _body(request)
        token = str(b.get("token", ""))
        if str(b.get("confirm", "")) != "确认转换编码":
            raise HTTPException(400, "需输入确认文本「确认转换编码」才能继续")
        store = tb.Store(PLAN_STORE)
        data = store.load()
        entry = data.get(token)
        if not entry:
            raise HTTPException(401, "计划令牌无效或已过期，请重新预览")
        if not tb.verify_token(PLUGIN, {"path": entry["path"], "target": entry["target"],
                                        "newline": entry["newline"],
                                        "src": entry["src_sha256"]}, token):
            raise HTTPException(401, "令牌与计划内容不匹配，已拒绝执行")
        if entry.get("applied"):
            raise HTTPException(400, "该计划已执行过，请重新预览")
        path = Path(entry["path"])
        if not path.is_file():
            raise HTTPException(400, "源文件已不存在")
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != entry["src_sha256"]:
            raise HTTPException(400, "源文件在预览后已变化，请重新预览")
        info = analyze_bytes(raw)
        if info["binary"]:
            raise HTTPException(400, "检测为二进制文件，已拒绝转换")
        text = info["text"]
        if entry["newline"] == "crlf":
            text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\r\n")
        elif entry["newline"] == "lf":
            text = text.replace("\r\n", "\n").replace("\r", "\n")
        try:
            payload = text.encode("gbk" if entry["target"] == "gbk" else "utf-8")
        except UnicodeEncodeError as e:
            raise HTTPException(400, "目标编码无法表示部分字符：%s" % e)
        if entry["target"] == "utf-8-sig":
            payload = codecs.BOM_UTF8 + payload
        bak = _backup_path(path)
        try:
            shutil.copy2(str(path), str(bak))
            if bak.read_bytes() != raw:
                raise OSError("备份校验失败")
            path.write_bytes(payload)
        except OSError as e:
            raise HTTPException(500, "写回失败：%s" % e)
        entry["applied"] = True
        data[token] = entry
        store.save(data)
        history = tb.Store(HISTORY_STORE)
        h = history.load().get("records", [])
        rec = {"id": _dt.datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:4], "ts": tb.now_str(),
               "path": str(path), "backup": str(bak), "from": info["encoding"],
               "to": entry["target"], "restored": False}
        h.append(rec)
        history.save({"records": h})
        tb.audit(PLUGIN, "apply", path=str(path), backup=str(bak),
                 target=entry["target"])
        return {"ok": True, "path": str(path), "backup": str(bak),
                "size_before": len(raw), "size_after": len(payload), "record_id": rec["id"]}

    @r.get("/history")
    def history():
        records = tb.Store(HISTORY_STORE).load().get("records", [])
        return {"records": [{"id": x["id"], "ts": x.get("ts"), "path": x.get("path"),
                             "backup": x.get("backup"), "from": x.get("from"),
                             "to": x.get("to"), "restored": x.get("restored", False)}
                            for x in reversed(records)]}

    @r.post("/restore")
    async def restore(request: Request):
        tb.require_session(request)
        b = await _body(request)
        rid = str(b.get("record_id", ""))
        if str(b.get("confirm", "")) != "确认还原":
            raise HTTPException(400, "需输入确认文本「确认还原」才能继续")
        store = tb.Store(HISTORY_STORE)
        data = store.load()
        records = data.get("records", [])
        rec = next((x for x in records if x["id"] == rid), None)
        if not rec:
            raise HTTPException(404, "转换记录不存在")
        if rec.get("restored"):
            raise HTTPException(400, "该记录已还原过")
        bak = Path(rec["backup"])
        if not bak.is_file():
            raise HTTPException(400, "备份文件已不存在：%s" % bak)
        try:
            shutil.copy2(str(bak), rec["path"])
        except OSError as e:
            raise HTTPException(500, "还原失败：%s" % e)
        rec["restored"] = True
        rec["restored_at"] = tb.now_str()
        store.save(data)
        tb.audit(PLUGIN, "restore", path=rec["path"], backup=str(bak))
        return {"ok": True, "path": rec["path"], "backup": str(bak)}

    @r.post("/export")
    async def export(request: Request):
        tb.require_session(request)
        b = await _body(request)
        rows = b.get("rows") or []
        if not isinstance(rows, list) or not rows:
            raise HTTPException(400, "没有可导出的扫描结果，请先扫描")
        REPORT_DIR.mkdir(parents=True, exist_ok=True)
        target = REPORT_DIR / ("encoding_%s.csv" % _dt.datetime.now().strftime("%Y%m%d_%H%M%S"))
        with target.open("w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(["路径", "大小", "编码", "置信度", "BOM", "换行", "非ASCII", "替换符"])
            for row in rows:
                w.writerow([row.get("path"), row.get("size"), row.get("encoding"),
                            row.get("confidence"), row.get("bom"), row.get("newline"),
                            row.get("nonascii"), row.get("replacements")])
        tb.audit(PLUGIN, "export", path=str(target), count=len(rows))
        return {"ok": True, "path": str(target)}

    return r


if __name__ == "__main__":
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        p = Path(d)
        (p / "utf8.txt").write_text("你好，世界\n", encoding="utf-8")
        (p / "gbk.txt").write_bytes("中文 GBK\r\n".encode("gbk"))
        (p / "bom.txt").write_bytes(codecs.BOM_UTF8 + "带 BOM".encode("utf-8"))
        res = scan_root(p)
        print(res["summary"])
        for row in res["rows"]:
            print(row["path"].split("\\")[-1], row["encoding"], row["newline"])
