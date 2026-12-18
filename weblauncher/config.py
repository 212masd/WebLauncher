from __future__ import annotations

"""WebLauncher · 配置管理（原子读写 + 兼容旧版字段）"""
import json
import hashlib
import os
import secrets
import threading
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
# 便携性：配置文件始终跟随项目目录（用相对定位，整个目录可搬走）；
# 另可用环境变量 WELLAUNCHER_CONFIG 指向别处（自动化测试 / 多实例用）。
CONFIG_PATH = Path(os.environ.get("WELLAUNCHER_CONFIG") or (BASE_DIR / "config.json"))

DEFAULT_PORT = 8765
DEFAULT_USERNAME = "admin"
DEFAULT_PASSWORD = "Soft@2026"

_lock = threading.Lock()


def hash_password(password: str, salt_hex: str | None = None):
    if salt_hex is None:
        salt = secrets.token_bytes(16)
        salt_hex = salt.hex()
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"),
                             bytes.fromhex(salt_hex), 200_000)
    return salt_hex, dk.hex()


def verify_password(password: str, salt_hex: str, hash_hex: str) -> bool:
    try:
        _, calc = hash_password(password, salt_hex)
        return secrets.compare_digest(calc, hash_hex)
    except Exception:
        return False


def default_config() -> dict:
    salt, phash = hash_password(DEFAULT_PASSWORD)
    return {
        "host": "0.0.0.0",
        "port": DEFAULT_PORT,
        # 兼容旧字段；新逻辑以 scan_roots 为准
        # 便携性：默认扫描根=项目自身目录，不写死某个盘符
        "scan_root": str(BASE_DIR),
        "scan_roots": [str(BASE_DIR)],
        "lan_only": True,
        "username": DEFAULT_USERNAME,
        "password_salt": salt,
        "password_hash": phash,
        "session_ttl_hours": 12,
        "apps": [],
        # 扫描器稳健性参数
        "scan_max_depth": 3,
        "scan_time_budget_seconds": 20,
        "scan_max_dirs": 4000,
    }


def load_config() -> dict:
    with _lock:
        cfg = default_config()
        if CONFIG_PATH.exists():
            try:
                disk = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
                if isinstance(disk, dict):
                    cfg.update(disk)
            except Exception:
                pass  # 配置损坏时回退默认，避免服务起不来
        return cfg


def save_config(cfg: dict):
    with _lock:
        tmp = CONFIG_PATH.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2),
                       encoding="utf-8")
        tmp.replace(CONFIG_PATH)


def get_scan_roots(cfg: dict) -> list[str]:
    roots = normalize_roots(cfg.get("scan_roots"))
    if not roots:
        roots = normalize_roots([cfg.get("scan_root")])
    return roots or [str(BASE_DIR)]


def normalize_roots(roots) -> list[str]:
    out: list[str] = []
    for r in roots or []:
        if not isinstance(r, str):
            continue
        r = r.strip().strip('"').strip("'")
        if not r:
            continue
        r = str(__import__("os").path.normpath(r))
        if r not in out:
            out.append(r)
    return out
