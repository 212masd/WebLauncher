"""toolbox-hash · 文件校验台（WebLauncher 原生插件）

批量计算文件哈希（MD5 / SHA-1 / SHA-256），导出清单，并按清单复核文件是否被改动。
只读文件；清单与报告写到 data/toolbox/reports/，不改动任何被扫描文件。
"""
from __future__ import annotations

import csv
import datetime as _dt
import hashlib
import json
import sys
from collections import defaultdict
from pathlib import Path

_APPS = Path(__file__).resolve().parents[1]
if not (_APPS / "_toolbox").is_dir():
    _APPS = Path(r"D:\WebLauncher\apps")
if str(_APPS) not in sys.path:
    sys.path.insert(0, str(_APPS))

from _toolbox import core as tb  # noqa: E402
from fastapi import Request  # noqa: E402  （模块级：供路由注解解析，勿删）

PLUGIN = "toolbox-hash"
REPORT_DIR = tb.DATA_DIR / "reports"
CACHE_STORE = "hash_last_scan"
ALGOS = ("md5", "sha1", "sha256")
MAX_FILES_DEFAULT = 2000

META = {
    "title": "文件校验台",
    "description": "批量计算 MD5/SHA-1/SHA-256、导出清单、按清单复核改动；只读文件，报告落 data/toolbox/reports",
    "version": "1.0.0",
    "group": "toolbox",
    "icon": "🔐",
}


def hash_file(path: Path, algo: str = "sha256", max_size: int = 0) -> str:
    """流式计算哈希；max_size>0 且文件更大时返回空串。"""
    if algo not in ALGOS:
        raise ValueError("不支持的算法：%s" % algo)
    try:
        size = path.stat().st_size
    except OSError:
        return ""
    if max_size and size > max_size:
        return ""
    h = hashlib.new(algo)
    try:
        with path.open("rb") as f:
            while True:
                chunk = f.read(1024 * 1024)
                if not chunk:
                    break
                h.update(chunk)
    except OSError:
        return ""
    return h.hexdigest()


def _row(path: Path, root: Path, algo: str, max_size: int) -> dict:
    try:
        st = path.stat()
    except OSError:
        return {}
    digest = hash_file(path, algo, max_size)
    try:
        rel = str(path.relative_to(root))
    except ValueError:
        rel = str(path)
    return {
        "path": str(path), "rel": rel, "size": st.st_size,
        "size_human": tb.human_size(st.st_size),
        "mtime": _dt.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
        "hash": digest,
        "skipped": bool(max_size and st.st_size > max_size),
    }


def scan_root(root: Path, exts="", algo="sha256", max_files: int = MAX_FILES_DEFAULT,
              max_size_mb: int = 2048) -> dict:
    algo = algo if algo in ALGOS else "sha256"
    max_size = max(0, int(max_size_mb or 0)) * 1024 * 1024
    max_files = max(1, min(int(max_files or MAX_FILES_DEFAULT), 20000))
    rows = []
    stats = {"dirs": 0, "files": 0, "truncated": False, "elapsed": 0.0, "skipped": 0}
    if root.is_file():
        row = _row(root, root.parent, algo, max_size)
        if row:
            rows.append(row)
        stats["files"] = 1
    else:
        files, _dirs, stats = tb.walk_files(root, exts=tb.parse_exts(exts) if exts else None,
                                            max_files=max_files, time_budget=45.0)
        for f in files:
            row = _row(f, root, algo, max_size)
            if row:
                rows.append(row)

    by_hash = defaultdict(list)
    for r in rows:
        if r["hash"]:
            by_hash[r["hash"]].append(r["path"])
    dup_groups = {h: paths for h, paths in by_hash.items() if len(paths) > 1}
    return {
        "root": str(root), "algo": algo,
        "summary": {
            "files": len(rows),
            "hashed": sum(1 for r in rows if r["hash"]),
            "skipped": sum(1 for r in rows if r.get("skipped")),
            "duplicate_groups": len(dup_groups),
            "truncated": bool(stats.get("truncated")),
            "elapsed": stats.get("elapsed", 0),
            "max_files": max_files,
        },
        "files": rows,
        "duplicates": [{"hash": h, "paths": p} for h, p in dup_groups.items()][:200],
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
                "algos": list(ALGOS), "report_dir": str(REPORT_DIR),
                "max_files": MAX_FILES_DEFAULT,
                "note": "只读计算：不会修改任何被扫描文件"}

    @r.post("/scan")
    async def scan(request: Request):
        tb.require_session(request)
        b = await _body(request)
        root_s = str(b.get("root", "")).strip()
        if not root_s:
            raise HTTPException(400, "请填写文件或目录的绝对路径")
        root, err = tb.check_target(root_s, must_exist=True)
        if err:
            raise HTTPException(400, err)
        result = scan_root(root, str(b.get("exts") or ""), str(b.get("algo") or "sha256"),
                           b.get("max_files", MAX_FILES_DEFAULT),
                           b.get("max_size_mb", 2048))
        tb.Store(CACHE_STORE).save(result)
        tb.audit(PLUGIN, "scan", root=str(root), files=result["summary"]["files"],
                 algo=result["algo"])
        return result

    @r.post("/manifest")
    async def manifest(request: Request):
        tb.require_session(request)
        b = await _body(request)
        cache = tb.Store(CACHE_STORE).load()
        if not cache or not cache.get("files"):
            raise HTTPException(400, "还没有可导出的扫描结果，请先扫描")
        REPORT_DIR.mkdir(parents=True, exist_ok=True)
        stamp = _dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        fmt = str(b.get("format") or "json").lower()
        if fmt == "csv":
            target = REPORT_DIR / ("hash_manifest_%s.csv" % stamp)
            with target.open("w", newline="", encoding="utf-8-sig") as f:
                w = csv.writer(f)
                w.writerow(["path", "size", "mtime", "algo", "hash"])
                for row in cache["files"]:
                    w.writerow([row["path"], row["size"], row["mtime"],
                                cache.get("algo"), row["hash"]])
        else:
            target = REPORT_DIR / ("hash_manifest_%s.json" % stamp)
            payload = {"generated": cache.get("generated"), "root": cache.get("root"),
                       "algo": cache.get("algo"), "files": cache["files"]}
            target.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                              encoding="utf-8")
        tb.audit(PLUGIN, "manifest", path=str(target), format=fmt)
        return {"ok": True, "path": str(target), "format": fmt}

    @r.post("/verify")
    async def verify(request: Request):
        tb.require_session(request)
        b = await _body(request)
        manifest_s = str(b.get("manifest_path", "")).strip()
        if not manifest_s:
            raise HTTPException(400, "请填写清单文件路径")
        path, err = tb.check_target(manifest_s, must_exist=True, allow_dangerous=True)
        if err:
            raise HTTPException(400, err)
        if not path.is_file():
            raise HTTPException(400, "清单路径必须是文件")
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception as e:  # noqa: BLE001
            raise HTTPException(400, "清单不是有效 JSON：%s" % e)
        algo = str(data.get("algo") or "sha256")
        if algo not in ALGOS:
            raise HTTPException(400, "清单中的算法不受支持：%s" % algo)
        rows = data.get("files") or []
        if not isinstance(rows, list):
            raise HTTPException(400, "清单格式不正确：files 必须是数组")
        checked = ok = 0
        results = []
        for item in rows:
            if not isinstance(item, dict) or not item.get("path"):
                continue
            checked += 1
            p = Path(str(item["path"]))
            expected = str(item.get("hash") or "")
            if not p.exists():
                results.append({"path": str(p), "status": "missing", "expected": expected})
                continue
            actual = hash_file(p, algo, 0)
            status = "ok" if actual and actual == expected else "mismatch"
            if status == "ok":
                ok += 1
            results.append({"path": str(p), "status": status,
                            "expected": expected, "actual": actual})
        tb.audit(PLUGIN, "verify", manifest=str(path), checked=checked, ok=ok)
        return {"ok": ok == checked, "manifest": str(path), "algo": algo,
                "checked": checked, "ok_count": ok,
                "missing": sum(1 for x in results if x["status"] == "missing"),
                "mismatch": sum(1 for x in results if x["status"] == "mismatch"),
                "results": results[:1000]}

    @r.post("/export")
    async def export(request: Request):
        tb.require_session(request)
        cache = tb.Store(CACHE_STORE).load()
        if not cache or not cache.get("files"):
            raise HTTPException(400, "还没有可导出的扫描结果，请先扫描")
        REPORT_DIR.mkdir(parents=True, exist_ok=True)
        stamp = _dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        target = REPORT_DIR / ("hash_report_%s.csv" % stamp)
        with target.open("w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(["路径", "大小", "大小(可读)", "修改时间", "算法", "哈希"])
            for row in cache["files"]:
                w.writerow([row["path"], row["size"], row["size_human"], row["mtime"],
                            cache.get("algo"), row["hash"] or "(已跳过)"])
        tb.audit(PLUGIN, "export", path=str(target))
        return {"ok": True, "path": str(target)}

    return r


if __name__ == "__main__":
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        p = Path(d)
        (p / "a.txt").write_text("hello", encoding="utf-8")
        print(scan_root(p, algo="md5")["summary"])
        print(hash_file(p / "a.txt", "sha256"))
