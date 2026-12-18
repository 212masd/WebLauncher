"""WebLauncher · 工具箱公共内核（apps/_toolbox）

以 `_` 开头的目录不会被插件网关当作插件加载，只作为被插件 import 的公共库。
插件内用法：

    import sys
    from pathlib import Path
    _APPS = Path(__file__).resolve().parents[1]
    if str(_APPS) not in sys.path:
        sys.path.insert(0, str(_APPS))
    from _toolbox import core as tb
"""
from . import core  # noqa: F401

__all__ = ["core"]
__version__ = "1.0.0"
