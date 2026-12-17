from __future__ import annotations

"""WebLauncher · 认证（PBKDF2 + Session Cookie + 登录限速 + 局域网白名单）"""
import ipaddress
import re
import secrets
import threading
import time
import hmac

from .config import verify_password

SESSION_TTL_DEFAULT = 12 * 3600
MAX_LOGIN_FAILS = 5
LOGIN_LOCK_SECONDS = 60

_sessions: dict[str, dict] = {}
_sessions_lock = threading.Lock()
_login_fail: dict[str, list] = {}
_fail_lock = threading.Lock()


def is_private_ip(ip: str | None) -> bool:
    if not ip:
        return False
    if ip in ("127.0.0.1", "::1", "localhost", "testclient"):
        return True
    try:
        addr = ipaddress.ip_address(ip)
        return addr.is_private or addr.is_loopback or addr.is_link_local
    except ValueError:
        return bool(ip.startswith("10.") or ip.startswith("192.168.")
                    or re.match(r"^172\.(1[6-9]|2\d|3[0-1])\.", ip)
                    or ip.startswith("fc") or ip.startswith("fd"))


def create_session(user: str, ttl_hours: int = 12) -> str:
    token = secrets.token_urlsafe(32)
    with _sessions_lock:
        # 清理过期会话
        now = time.time()
        for k in [k for k, v in _sessions.items() if v["expire"] < now]:
            _sessions.pop(k, None)
        _sessions[token] = {
            "user": user,
            "expire": now + max(1, ttl_hours) * 3600,
        }
    return token


def get_session(token: str | None) -> dict | None:
    if not token:
        return None
    with _sessions_lock:
        s = _sessions.get(token)
        if s and s["expire"] > time.time():
            return s
        if s:
            _sessions.pop(token, None)
    return None


def destroy_session(token: str | None):
    with _sessions_lock:
        _sessions.pop(token or "", None)


def login_check(ip: str) -> bool:
    """登录限速：连续失败 MAX_LOGIN_FAILS 次后锁定一段时间。"""
    with _fail_lock:
        rec = _login_fail.get(ip)
        if not rec:
            return True
        fails, locked_until = rec
        if locked_until and time.time() < locked_until:
            return False
        return True


def login_record_fail(ip: str):
    with _fail_lock:
        rec = _login_fail.get(ip, [0, 0.0])
        fails = rec[0] + 1
        locked_until = time.time() + LOGIN_LOCK_SECONDS if fails >= MAX_LOGIN_FAILS else 0
        _login_fail[ip] = [fails, locked_until]


def login_clear(ip: str):
    with _fail_lock:
        _login_fail.pop(ip, None)


def check_login(cfg: dict, username: str, password: str) -> bool:
    if not hmac.compare_digest(str(username), str(cfg.get("username", "admin"))):
        return False
    return verify_password(password, cfg.get("password_salt", ""),
                           cfg.get("password_hash", ""))


def change_password(cfg: dict, old: str, new: str) -> tuple[bool, str]:
    if len(new or "") < 6:
        return False, "新密码至少 6 位"
    if not check_login(cfg, cfg.get("username", "admin"), old):
        return False, "旧密码错误"
    from .config import hash_password
    salt, phash = hash_password(new)
    cfg["password_salt"], cfg["password_hash"] = salt, phash
    return True, "密码已修改"
