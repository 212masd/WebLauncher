"""（已迁移）共享适配层位于 apps/_shared/spawn.py

本文件仅为兼容旧引用保留：真正的逻辑（AppManager / forward / run_guarded 端口收编）
都在 apps/_shared/spawn.py，请勿在这里改代码。
"""
import importlib.util
from pathlib import Path

_TARGET = Path(__file__).resolve().parents[1] / "_shared" / "spawn.py"
_spec = importlib.util.spec_from_file_location("shared_spawn_adapter", str(_TARGET))
_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)

AppManager = _mod.AppManager
forward = _mod.forward

__all__ = ["AppManager", "forward"]
