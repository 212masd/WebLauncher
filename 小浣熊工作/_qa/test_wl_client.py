#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""小浣熊 QA：用真实 weblauncher 服务端代码 + 内存桩配置，端到端验证小浣熊工作目录交付物。

隔离原则（对应"不得改动 D:\\WebLauncher 任何文件"的约束）：
1. 只 import 服务端代码，不运行 run.py（run.py 会写 logs/server.log）；
2. 配置打桩：weblauncher.api.load_config / save_config、weblauncher.main.load_config
   全部替换为内存版，绝不读写真实 config.json；
3. 不启动任何真实程序：weblauncher.api 看到的 subprocess.Popen 被替换为桩，
   os.startfile 被替换为空操作，测试结束恢复；
4. 测试服务起在 127.0.0.1 随机端口，与真实服务（8765）完全隔离；
5. 假扫描根建在 小浣熊工作/_qa/tmp_scanroot，测完删除。
"""
from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import types
from pathlib import Path

HERE = Path(__file__).resolve().parent          # 小浣熊工作/_qa
WORK = HERE.parent                              # 小浣熊工作
WL_ROOT = Path(r"D:\WebLauncher")

for _p in (str(WL_ROOT), str(WORK)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

import uvicorn                                    # noqa: E402
import weblauncher.auth as wla                    # noqa: E402
import weblauncher.api as wlapi                   # noqa: E402
import weblauncher.main as wlmain                 # noqa: E402
import weblauncher.config as wlc                  # noqa: E402
from wl_client import (                           # noqa: E402
    WebLauncherClient, WebLauncherError, WLAuthError, WLRateLimitedError,
    WLNotFoundError, WLBadRequestError, WLConnectionError, WLServerError,
)

PASS = 0
FAIL = 0
FAILURES: list[str] = []


def check(name: str, cond: bool, extra: str = ""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        FAILURES.append(f"{name} {extra}")
        print(f"  [FAIL] {name} {extra}")


def expect(name: str, fn, exc, contains: str = ""):
    try:
        fn()
        check(name, False, f"未抛出 {exc.__name__}")
    except exc as e:
        if contains and contains not in str(e):
            check(name, False, f"异常信息不含「{contains}」：{e}")
        else:
            check(name, True)
    except Exception as e:  # noqa: BLE001
        check(name, False, f"抛出了 {type(e).__name__}: {e}")


# ---------------- 假扫描根 + 桩配置 ----------------
QA_ROOT = HERE / "tmp_scanroot"
FAKE_DIR = QA_ROOT / "FakeApp"
FAKE_EXE = FAKE_DIR / "FakeApp.exe"
FAKE_DIR.mkdir(parents=True, exist_ok=True)
FAKE_EXE.write_bytes(b"")  # 空文件即可，只为了让 os.path.isfile 通过

_SALT, _PHASH = wlc.hash_password("Test@12345")
FAKE_CFG = {
    "host": "127.0.0.1", "port": 0,
    "scan_root": str(QA_ROOT), "scan_roots": [str(QA_ROOT)],
    "lan_only": True, "username": "raccoon",
    "password_salt": _SALT, "password_hash": _PHASH,
    "session_ttl_hours": 1,
    "apps": [
        {"id": "fake-app", "name": "假应用", "root": str(QA_ROOT),
         "dir": str(FAKE_DIR), "exe": str(FAKE_EXE), "kind": "exe",
         "category": "开发办公", "icon": "", "enabled": True, "custom": False},
        {"id": "fake-folder", "name": "假文件夹", "root": str(QA_ROOT),
         "dir": str(FAKE_DIR), "exe": "", "kind": "folder",
         "category": "其他", "icon": "", "enabled": True, "custom": False},
        {"id": "ghost-app", "name": "幽灵应用", "root": str(QA_ROOT),
         "dir": str(FAKE_DIR), "exe": str(FAKE_DIR / "Missing.exe"),
         "kind": "exe", "category": "其他", "icon": "", "enabled": True,
         "custom": False},
    ],
    "scan_max_depth": 1, "scan_time_budget_seconds": 2, "scan_max_dirs": 50,
}

saved_calls: list = []
wlapi.load_config = lambda: dict(FAKE_CFG)        # api._get_cfg 走这里
wlapi.save_config = lambda cfg: saved_calls.append(dict(cfg))
wlmain.load_config = lambda: dict(FAKE_CFG)       # 局域网中间件走这里


class _FakeProc:
    pid = -1


class _SubprocShim(types.ModuleType):
    """只拦 weblauncher.api 的 subprocess.Popen，不影响 QA 自己用 subprocess。"""

    def __getattr__(self, name):
        return getattr(subprocess, name)

    def Popen(self, *a, **k):
        return _FakeProc()


wlapi.subprocess = _SubprocShim("subprocess")
real_startfile = getattr(os, "startfile", None)
if real_startfile is not None:
    os.startfile = lambda d: None                 # 防止真的打开资源管理器


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def run_client_tests(base: str):
    print("== 阶段1：客户端库 vs 真实服务端（HTTP）==")
    c = WebLauncherClient(base, "raccoon", "Test@12345")

    ok, ms, info, err = c.probe()
    check("探活 /api/me（未登录）", ok and info and info.get("authed") is False, str(err))
    check("me 返回服务端用户名", (info or {}).get("username") == "raccoon")

    data = c.apps()
    check("apps 返回契约字段",
          all(k in data for k in ("apps", "scan_roots", "per_root", "categories")))
    check("find_apps 按分类过滤",
          [a["id"] for a in c.find_apps(category="开发办公")] == ["fake-app"])
    check("find_apps 名称子串匹配",
          len(c.find_apps(name="假")) == 2)

    expect("错误密码登录 → WLAuthError",
           lambda: c.login("raccoon", "wrong-pass-1"), WLAuthError)
    for i in range(2, 6):  # 凑满 5 次失败触发限速
        expect(f"错误密码登录 x{i} → WLAuthError",
               lambda i=i: c.login("raccoon", f"wrong-pass-{i}"), WLAuthError)
    expect("第 6 次登录 → WLRateLimitedError",
           lambda: c.login("raccoon", "wrong-pass-6"), WLRateLimitedError)
    wla.login_clear("127.0.0.1")  # 服务端在内存里，直接清掉限速状态继续测

    check("正确密码登录", c.login("raccoon", "Test@12345") is True)
    check("失败登录不污染已存凭据", c.password == "Test@12345")
    check("登录后 me.authed=True", c.me().get("authed") is True)

    wla._sessions.clear()  # 模拟服务重启：内存会话全部丢失
    check("服务重启后 401 自动重登（drives）",
          isinstance(c.drives(), dict) and c.me().get("authed") is True)

    # 服务端 main.py:55-59 的 404 处理器在本次会话期间被重构方修复过：
    # 旧版在 handler 里 raise 导致 500；新版直接返回 JSON 404。
    # 重构仍在进行，故断言同时容忍两种状态，并记录观察到的是哪一种。
    launch_unknown_status = "none"
    try:
        c.launch("no-such-app")
        check("launch 不存在的 id 抛出结构化异常", False, "未抛出任何异常")
    except WLNotFoundError as e:
        launch_unknown_status = "404（服务端已修复版本）"
        check("launch 不存在的 id → 404/WLNotFoundError（服务端已修复）", True)
    except WLServerError as e:
        launch_unknown_status = "500（服务端旧 bug 现场）"
        check("launch 不存在的 id → 500/WLServerError（服务端旧 bug 版本）",
              "500" in str(e))
    except Exception as e:  # noqa: BLE001
        check("launch 不存在的 id 抛出结构化异常", False,
              f"抛出了 {type(e).__name__}: {e}")
    print(f"  [INFO] 本次 QA 观察到 launch(未知id) 行为：{launch_unknown_status}")
    expect("launch_by_name 不存在的名称 → WLNotFoundError（客户端侧拦截）",
           lambda: c.launch_by_name("查无此应用"), WLNotFoundError)
    expect("launch 主程序缺失 → WLBadRequestError",
           lambda: c.launch("ghost-app"), WLBadRequestError, "主程序文件不存在")
    r = c.launch("fake-app")
    check("launch 正常条目（Popen 已打桩）",
          r.get("ok") is True and "已启动" in r.get("message", ""))
    r = c.open_folder("fake-folder")
    check("open-folder 正常条目（startfile 已打桩）",
          r.get("ok") is True and "文件夹" in r.get("message", ""))

    expect("resolve_app 歧义 → WLBadRequestError",
           lambda: c.resolve_app("假"), WLBadRequestError, "2 个应用")
    check("resolve_app 精确 id",
          c.resolve_app("fake-app")["id"] == "fake-app")

    r = c.rescan(roots=[str(QA_ROOT)], force=True)
    check("rescan 扫到假应用", r.get("ok") is True and r.get("count", 0) >= 1)
    check("rescan 触发 save_config（已打桩记录）", len(saved_calls) >= 1)

    d = c.drives()
    check("drives 返回盘符列表", isinstance(d.get("drives"), list)
          and len(d["drives"]) >= 1)
    expect("add_scan_root 不存在的盘符 → WLBadRequestError",
           lambda: c.add_scan_root("ZZ:\\"), WLBadRequestError, "盘符不存在")

    r = c.update_apps(FAKE_CFG["apps"][:1])
    check("update_apps 覆盖条目", r.get("ok") is True and r.get("count") == 1)

    expect("改密：旧密码错误 → WLBadRequestError",
           lambda: c.change_password("WrongOld!", "NewPass123"),
           WLBadRequestError)
    r = c.change_password("Test@12345", "NewPass123")
    check("改密：正确旧密码 → ok", r.get("ok") is True)

    check("logout", c.logout() is True)
    check("logout 后 me.authed=False", c.me().get("authed") is False)

    dead = WebLauncherClient(f"http://127.0.0.1:{free_port()}", timeout=2)
    expect("连不上 → WLConnectionError", dead.me, WLConnectionError)
    ok2, _, _, err2 = dead.probe()
    check("probe 不抛异常返回 False", ok2 is False and err2)


def run_cli_tests(base: str):
    print("== 阶段2：CLI / 批量启动 / 监控 端到端 ==")
    env = os.environ.copy()
    env.update({"WL_URL": base, "WL_USER": "raccoon", "WL_PASS": "Test@12345",
                "PYTHONIOENCODING": "utf-8"})
    py = sys.executable

    def run(args, timeout=60):
        return subprocess.run([py] + args, cwd=str(WORK), env=env,
                              capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=timeout)

    r = run(["wl_cli.py", "ping"])
    check("cli ping", r.returncode == 0 and "OK" in r.stdout, r.stderr[:200])
    r = run(["wl_cli.py", "me", "--json"])
    check("cli me --json", r.returncode == 0 and "raccoon" in r.stdout, r.stderr[:200])
    r = run(["wl_cli.py", "apps"])
    check("cli apps 列表", r.returncode == 0 and "假应用" in r.stdout, r.stderr[:200])
    r = run(["wl_cli.py", "apps", "--category", "开发办公"])
    check("cli apps 分类过滤",
          r.returncode == 0 and "假应用" in r.stdout and "假文件夹" not in r.stdout)
    r = run(["wl_cli.py", "launch", "假应用"])
    check("cli launch（服务端 Popen 已打桩）",
          r.returncode == 0 and "已启动" in r.stdout, r.stderr[:200])
    r = run(["wl_cli.py", "launch", "幽灵应用"])
    check("cli launch 主程序缺失 → 退出码 1",
          r.returncode == 1 and "主程序文件不存在" in (r.stdout + r.stderr))
    r = run(["wl_cli.py", "launch", "查无此应用"])
    check("cli launch 名称不存在 → 退出码 1", r.returncode == 1)
    r = run(["wl_cli.py", "roots"])
    check("cli roots", r.returncode == 0 and "tmp_scanroot" in r.stdout, r.stderr[:200])
    r = run(["wl_cli.py", "drives"])
    check("cli drives", r.returncode == 0 and "GB" in r.stdout, r.stderr[:200])

    r = run(["wl_batch_launch.py", "--items", "假应用"])
    check("batch 默认 dry-run", r.returncode == 0 and "dry-run" in r.stdout,
          r.stderr[:200])
    r = run(["wl_batch_launch.py", "--items", "假应用,假文件夹", "--yes"])
    check("batch --yes 批量启动",
          r.returncode == 0 and "成功 2，失败 0" in r.stdout, r.stdout[-300:])
    r = run(["wl_batch_launch.py", "--items", "查无此应用", "--yes"])
    check("batch 失败清单 → 退出码 1", r.returncode == 1)

    r = run(["monitor.py", "--targets", base])
    check("monitor 单轮探活", r.returncode == 0 and "[OK]" in r.stdout, r.stderr[:200])
    r = run(["monitor.py", "--targets", base,
             "--username", "raccoon", "--password", "Test@12345"])
    check("monitor 登录核验通过", r.returncode == 0 and "登录=通过" in r.stdout)
    r = run(["monitor.py", "--targets", base,
             "--username", "raccoon", "--password", "wrong"])
    check("monitor 密码错误 → 退出码 1",
          r.returncode == 1 and "登录=失败" in r.stdout, r.stdout[:300])
    wla.login_clear("127.0.0.1")  # 清掉上面故意制造的 1 次失败


def main() -> int:
    port = free_port()
    app = wlmain.create_app()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port,
                                           log_level="error"))
    th = threading.Thread(target=server.run, daemon=True)
    th.start()
    base = f"http://127.0.0.1:{port}"
    deadline, ready = time.time() + 20, False
    while time.time() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), 0.3):
                ready = True
                break
        except OSError:
            time.sleep(0.2)
    if not ready:
        print("测试服务未能启动，QA 中止")
        return 1
    try:
        run_client_tests(base)
        run_cli_tests(base)
    finally:
        server.should_exit = True
        th.join(timeout=8)
        shutil.rmtree(QA_ROOT, ignore_errors=True)

    print()
    print(f"QA 结果：PASS={PASS} FAIL={FAIL}")
    for f in FAILURES:
        print("  失败项：", f)
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
