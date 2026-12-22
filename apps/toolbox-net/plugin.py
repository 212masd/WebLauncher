"""toolbox-net · 网络诊断（WebLauncher 原生插件）

DNS 解析、TCP 端口连通性、HTTP 探活与本机地址查看。只做用户显式发起的探测，
不扫描网段、不执行系统命令、不修改任何配置。
"""
from __future__ import annotations

import concurrent.futures
import socket
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

_APPS = Path(__file__).resolve().parents[1]
if not (_APPS / "_toolbox").is_dir():
    _APPS = Path(r"D:\WebLauncher\apps")
if str(_APPS) not in sys.path:
    sys.path.insert(0, str(_APPS))

from _toolbox import core as tb  # noqa: E402
from fastapi import Request  # noqa: E402  （模块级：供路由注解解析，勿删）

PLUGIN = "toolbox-net"
MAX_PORTS = 50
MAX_TIMEOUT = 10.0
UA = "WebLauncher-toolbox-net/1.0"

META = {
    "title": "网络诊断",
    "description": "DNS 解析、TCP 端口连通性、HTTP 探活与本机地址查看；只探测用户显式填写的目标",
    "version": "1.0.0",
    "group": "toolbox",
    "icon": "📡",
}


def clean_host(value: str) -> str:
    s = (value or "").strip()
    if not s:
        raise ValueError("目标不能为空")
    if "://" in s:
        parsed = urllib.parse.urlsplit(s)
        s = parsed.hostname or ""
    s = s.strip("[]")
    if not s or len(s) > 255 or any(ch.isspace() for ch in s):
        raise ValueError("目标格式不正确")
    return s


def parse_ports(text: str) -> list:
    ports = []
    for part in (text or "").replace(";", ",").replace(" ", ",").split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            try:
                start, end = int(a), int(b)
            except ValueError:
                raise ValueError("端口范围格式不正确：%s" % part)
            if start > end:
                start, end = end, start
            for p in range(start, end + 1):
                ports.append(p)
        else:
            try:
                ports.append(int(part))
            except ValueError:
                raise ValueError("端口格式不正确：%s" % part)
    out = []
    for p in ports:
        if not 1 <= p <= 65535:
            raise ValueError("端口超出范围：%d" % p)
        if p not in out:
            out.append(p)
    if not out:
        raise ValueError("请填写至少一个端口")
    return out[:MAX_PORTS]


def do_dns(host: str) -> dict:
    host = clean_host(host)
    started = time.time()
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror as e:
        return {"ok": False, "host": host, "error": "解析失败：%s" % e,
                "elapsed_ms": round((time.time() - started) * 1000, 2)}
    addresses = []
    seen = set()
    for family, _type, _proto, _canon, sockaddr in infos:
        addr = sockaddr[0]
        key = (family, addr)
        if key in seen:
            continue
        seen.add(key)
        addresses.append({"address": addr,
                          "family": "IPv6" if family == socket.AF_INET6 else "IPv4"})
    for item in addresses[:10]:
        try:
            item["reverse"] = socket.gethostbyaddr(item["address"])[0]
        except (socket.herror, socket.gaierror, OSError):
            item["reverse"] = ""
    return {"ok": True, "host": host, "addresses": addresses,
            "count": len(addresses),
            "elapsed_ms": round((time.time() - started) * 1000, 2)}


def _check_port(host: str, port: int, timeout: float) -> dict:
    started = time.time()
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return {"port": port, "status": "open",
                    "latency_ms": round((time.time() - started) * 1000, 1)}
    except socket.timeout:
        return {"port": port, "status": "timeout", "latency_ms": None}
    except ConnectionRefusedError:
        return {"port": port, "status": "closed", "latency_ms": None}
    except OSError as e:
        return {"port": port, "status": "error", "latency_ms": None,
                "error": "%s: %s" % (type(e).__name__, e)}


def do_tcp(host: str, ports_text: str, timeout: float = 1.5) -> dict:
    host = clean_host(host)
    ports = parse_ports(ports_text)
    timeout = max(0.2, min(float(timeout or 1.5), MAX_TIMEOUT))
    started = time.time()
    results = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(10, len(ports))) as pool:
        futures = [pool.submit(_check_port, host, p, timeout) for p in ports]
        for f in futures:
            results.append(f.result())
    results.sort(key=lambda r: r["port"])
    return {"ok": True, "host": host, "results": results,
            "open": sum(1 for r in results if r["status"] == "open"),
            "elapsed_ms": round((time.time() - started) * 1000, 2)}


def do_http(url: str, method: str = "HEAD", timeout: float = 5.0) -> dict:
    url = (url or "").strip()
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("仅支持 http/https URL")
    method = (method or "HEAD").upper()
    if method not in ("GET", "HEAD", "OPTIONS"):
        method = "HEAD"
    timeout = max(0.5, min(float(timeout or 5.0), MAX_TIMEOUT))
    req = urllib.request.Request(url, method=method, headers={"User-Agent": UA})
    started = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout,
                                    context=ssl.create_default_context()) as resp:
            body = b""
            if method != "HEAD":
                body = resp.read(65536)
            headers = {k: v for k, v in resp.headers.items()}
            return {"ok": True, "url": url, "final_url": resp.geturl(),
                    "status": resp.getcode(), "reason": resp.reason,
                    "elapsed_ms": round((time.time() - started) * 1000, 2),
                    "content_type": resp.headers.get("Content-Type", ""),
                    "content_length": resp.headers.get("Content-Length", ""),
                    "headers": headers,
                    "body_preview": body.decode("utf-8", errors="replace") if body else ""}
    except urllib.error.HTTPError as e:
        return {"ok": False, "url": url, "status": e.code, "reason": str(e.reason),
                "elapsed_ms": round((time.time() - started) * 1000, 2),
                "headers": dict(e.headers.items()) if e.headers else {}}
    except urllib.error.URLError as e:
        return {"ok": False, "url": url, "error": str(e.reason),
                "elapsed_ms": round((time.time() - started) * 1000, 2)}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "url": url, "error": "%s: %s" % (type(e).__name__, e),
                "elapsed_ms": round((time.time() - started) * 1000, 2)}


def do_local() -> dict:
    host = socket.gethostname()
    addresses = []
    try:
        infos = socket.getaddrinfo(host, None)
        seen = set()
        for family, _t, _p, _c, sockaddr in infos:
            addr = sockaddr[0]
            if addr in seen:
                continue
            seen.add(addr)
            addresses.append({"address": addr,
                              "family": "IPv6" if family == socket.AF_INET6 else "IPv4"})
    except socket.gaierror:
        pass
    try:
        fqdn = socket.getfqdn(host)
    except OSError:
        fqdn = host
    return {"ok": True, "hostname": host, "fqdn": fqdn, "addresses": addresses}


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
                "max_ports": MAX_PORTS, "max_timeout": MAX_TIMEOUT,
                "note": "只探测你显式填写的目标；不做网段扫描、不执行系统命令"}

    @r.post("/dns")
    async def dns(request: Request):
        from starlette.concurrency import run_in_threadpool
        tb.require_session(request)
        b = await _body(request)
        try:
            result = await run_in_threadpool(do_dns, str(b.get("host", "")))
        except ValueError as e:
            raise HTTPException(400, str(e))
        tb.audit(PLUGIN, "dns", host=result.get("host"), ok=result.get("ok"))
        return result

    @r.post("/tcp")
    async def tcp(request: Request):
        from starlette.concurrency import run_in_threadpool
        tb.require_session(request)
        b = await _body(request)
        try:
            result = await run_in_threadpool(do_tcp, str(b.get("host", "")),
                                             str(b.get("ports", "")),
                                             b.get("timeout", 1.5))
        except ValueError as e:
            raise HTTPException(400, str(e))
        tb.audit(PLUGIN, "tcp", host=result.get("host"),
                 ports=len(result.get("results", [])), open=result.get("open", 0))
        return result

    @r.post("/http")
    async def http(request: Request):
        from starlette.concurrency import run_in_threadpool
        tb.require_session(request)
        b = await _body(request)
        try:
            result = await run_in_threadpool(do_http, str(b.get("url", "")),
                                             str(b.get("method") or "HEAD"),
                                             b.get("timeout", 5.0))
        except ValueError as e:
            raise HTTPException(400, str(e))
        tb.audit(PLUGIN, "http", url=result.get("url"), status=result.get("status"))
        return result

    @r.post("/local")
    async def local(request: Request):
        from starlette.concurrency import run_in_threadpool
        tb.require_session(request)
        return await run_in_threadpool(do_local)

    return r


if __name__ == "__main__":
    print(do_dns("localhost"))
    print(do_tcp("127.0.0.1", "8765, 1-3", 0.5))
    print(do_http("http://127.0.0.1:8765/login", "GET", 2))
    print(do_local())
