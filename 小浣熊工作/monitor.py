#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""WebLauncher 服务监控：同时探测多个 WebLauncher 实例（可选登录态与告警）。

用法：
    # 探测本机 + 局域网另一台（不登录，只看服务是否存活与延迟）
    python monitor.py --targets http://127.0.0.1:8765 http://192.168.1.3:8765

    # 带账号密码（WL_PASS 环境变量更安全），核对登录与会话状态
    python monitor.py --targets http://127.0.0.1:8765 --username admin

    # 循环监控 + 写状态文件（供其他面板/脚本读取）+ 退出码语义
    python monitor.py --targets http://127.0.0.1:8765 --watch 60 \\
                      --state-file status.json

退出码：0=全部目标正常；1=有目标异常或不可达；2=参数错误。

说明：
- /api/me 无需登录即可探活；提供凭据时会真实登录一次核对（失败的登录会
  计入服务端限速，5 次失败锁 60 秒，因此本工具每次探测只尝试一次登录）。
- 延迟阈值 --latency-warn-ms 仅用于告警标注，不影响退出码（可达即正常）。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime

from wl_client import (
    WebLauncherClient,
    WebLauncherError,
    WLAuthError,
    WLLanBlockedError,
    WLConnectionError,
)


def _utf8_console():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def probe_target(url: str, username: str | None, password: str | None,
                 timeout: float, latency_warn_ms: float,
                 check_login: bool) -> dict:
    """探测单个目标，返回结构化结果 dict。"""
    result = {
        "target": url,
        "alive": False,
        "latency_ms": None,
        "username": None,
        "auth_ok": None,        # None=未要求登录核验
        "app_count": None,
        "lan_only": None,
        "status": "UNKNOWN",
        "error": None,
        "checked_at": datetime.now().isoformat(timespec="seconds"),
    }
    c = WebLauncherClient(url, username, password, timeout=timeout,
                          auto_relogin=False)
    ok, ms, info, err = c.probe()
    result["latency_ms"] = round(ms, 1)
    if not ok:
        result["status"] = ("LAN_BLOCKED" if isinstance(err, WLLanBlockedError)
                            else ("AUTH" if isinstance(err, WLAuthError)
                                  else "DOWN"))
        if isinstance(err, WLConnectionError):
            result["status"] = "DOWN"
        result["error"] = err
        return result
    result["alive"] = True
    result["username"] = (info or {}).get("username")
    result["lan_only"] = (info or {}).get("lan_only")
    try:
        result["app_count"] = len(c.apps().get("apps", []))
    except WebLauncherError as e:
        result["error"] = f"/api/apps 失败：{e}"

    if check_login:
        try:
            c.login()
            result["auth_ok"] = True
        except (WLAuthError, WebLauncherError) as e:
            result["auth_ok"] = False
            result["error"] = result["error"] or f"登录核验失败：{e}"

    if not result["alive"]:
        pass
    elif result["error"]:
        result["status"] = "DEGRADED"
    elif check_login and result["auth_ok"] is False:
        result["status"] = "AUTH"
    elif result["latency_ms"] is not None and result["latency_ms"] > latency_warn_ms:
        result["status"] = "SLOW"
    else:
        result["status"] = "OK"
    return result


def print_report(results: list):
    icon = {"OK": "[OK]", "SLOW": "[慢]", "DEGRADED": "[降级]",
            "AUTH": "[密码]", "LAN_BLOCKED": "[网段]", "DOWN": "[宕]",
            "UNKNOWN": "[?]"}
    print(f"-- WebLauncher 监控 {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} --")
    for r in results:
        lat = f"{r['latency_ms']:.0f}ms" if r["latency_ms"] is not None else "-"
        auth = ""
        if r["auth_ok"] is not None:
            auth = "  登录=通过" if r["auth_ok"] else "  登录=失败"
        apps = f"  条目={r['app_count']}" if r["app_count"] is not None else ""
        line = (f"{icon.get(r['status'], '[?]')} {r['target']:<32} {lat:>7}"
                f"  用户={r['username'] or '-'}{auth}{apps}")
        print(line)
        if r["error"]:
            print(f"     └─ {r['error']}")


def write_state(path: str, results: list):
    """把最近一轮结果写成 JSON 状态文件（原子替换）。"""
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"checked_at": datetime.now().isoformat(timespec="seconds"),
                   "targets": results},
                  f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def main(argv=None) -> int:
    _utf8_console()
    p = argparse.ArgumentParser(
        prog="monitor", description="WebLauncher 服务监控（多目标、可选登录核验）")
    p.add_argument("--targets", nargs="+", required=True,
                   help="WebLauncher 服务地址列表，如 http://192.168.1.3:8765")
    p.add_argument("--username", default=os.environ.get("WL_USER"),
                   help="提供后对每个目标做真实登录核验")
    p.add_argument("--password", default=os.environ.get("WL_PASS"))
    p.add_argument("--timeout", type=float, default=5.0)
    p.add_argument("--latency-warn-ms", type=float, default=500.0,
                   help="延迟超过该值标 SLOW（不影响退出码）")
    p.add_argument("--watch", type=int, metavar="SECONDS",
                   help="循环监控间隔秒数；不带则只探测一轮")
    p.add_argument("--state-file", metavar="PATH",
                   help="把最近一轮结果写入 JSON 文件（原子替换）")
    args = p.parse_args(argv)
    if args.watch is not None and args.watch < 5:
        p.error("--watch 最小 5 秒（登录核验受服务端限速保护，不宜过频）")

    def once() -> list:
        results = [probe_target(t, args.username, args.password, args.timeout,
                                args.latency_warn_ms,
                                check_login=bool(args.username))
                   for t in args.targets]
        print_report(results)
        if args.state_file:
            write_state(args.state_file, results)
            print(f"-- 状态已写入 {args.state_file} --")
        return results

    if not args.watch:
        results = once()
        return 0 if all(r["status"] == "OK" for r in results) else 1

    print(f"循环监控中：每 {args.watch}s 一轮，Ctrl+C 退出。")
    while True:
        once()
        try:
            time.sleep(args.watch)
        except KeyboardInterrupt:
            print("已退出。")
            return 0


if __name__ == "__main__":
    sys.exit(main())
