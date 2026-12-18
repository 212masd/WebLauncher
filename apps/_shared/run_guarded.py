from __future__ import annotations

"""run_guarded.py · 子进程"只回环"启动器（端口收编）

历史问题：被托管的老应用（魔王城 5000、BBDown 9987、repo-launcher 8000）
自己在代码里写死 `0.0.0.0` 监听，于是这些端口对整个局域网敞开，
既绕过了 WebLauncher 的登录，也躲过了"只走 8765"的初衷。

本启动器不改动老应用任何一行代码：先给 socket.bind 打一层补丁，
把 `0.0.0.0` / `::` 的通配绑定强制改成 `127.0.0.1` / `::1`，
再以 `__main__` 方式运行目标脚本。于是：

    外网/局域网 → 只能访问 8765（WebLauncher，带登录）
    localhost   → 子进程端口（仅本机，供插件反向代理使用）

用法： python run_guarded.py <目标脚本.py> [参数...]
"""
import os
import runpy
import socket
import sys
import traceback

_WILDCARD_V4 = {"0.0.0.0", ""}
_WILDCARD_V6 = {"::", "0:0:0:0:0:0:0:0", "::0"}

_orig_bind = socket.socket.bind


def _guarded_bind(self, address):
    try:
        if isinstance(address, tuple) and len(address) >= 2:
            host = address[0]
            if host in _WILDCARD_V4:
                address = ("127.0.0.1",) + tuple(address[1:])
                print("[run_guarded] 通配绑定已被收编为 %r（仅本机）" % (address,), flush=True)
            elif host in _WILDCARD_V6:
                address = ("::1",) + tuple(address[1:])
                print("[run_guarded] 通配绑定已被收编为 %r（仅本机）" % (address,), flush=True)
    except Exception:
        pass
    return _orig_bind(self, address)


def main() -> int:
    if len(sys.argv) < 2:
        print("用法：python run_guarded.py <目标脚本.py> [参数...]", file=sys.stderr)
        return 2
    target = os.path.abspath(sys.argv[1])
    if not os.path.isfile(target):
        print("[run_guarded] 目标不存在：%s" % target, file=sys.stderr)
        return 2

    socket.socket.bind = _guarded_bind          # 关键：只开本机回环
    os.environ["WL_LOOPBACK_ONLY"] = "1"

    sys.argv = [target] + sys.argv[2:]
    sys.path.insert(0, os.path.dirname(target))
    print("[run_guarded] 启动 %s（仅回环）" % target, flush=True)
    try:
        runpy.run_path(target, run_name="__main__")
    except SystemExit as e:
        return int(e.code or 0)
    except Exception:
        traceback.print_exc()
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
