#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""WebLauncher 命令行客户端。

用法示例：
    set WL_URL=http://192.168.1.3:8765        # 或每次用 --url
    set WL_USER=admin
    set WL_PASS=你的密码
    python wl_cli.py ping
    python wl_cli.py apps --category 开发办公
    python wl_cli.py launch vscode --dry-run   # 先看会启动什么
    python wl_cli.py launch vscode             # 真正启动
    python wl_cli.py open vscode               # 打开所在文件夹
    python wl_cli.py rescan                    # 重新扫描
    python wl_cli.py roots                     # 查看扫描根
    python wl_cli.py roots set D:\\EXE E:\\Soft
    python wl_cli.py drives --add G:           # 把 G 盘加入扫描根
    python wl_cli.py login                     # 测试账号密码是否正确
    python wl_cli.py me --json

说明：
- 密码只从 --password / 环境变量 WL_PASS / 交互输入读取，不写入任何文件。
- apps/me/ping 不需要登录；launch/open/rescan/roots set/drives 需要凭据
  （客户端会在需要时自动登录，服务重启后也能自动重登）。
- 退出码：0 成功；1 失败；2 参数错误。
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
import sys

from wl_client import (
    WebLauncherClient,
    WLRateLimitedError,
    WebLauncherError,
)


def _utf8_console():
    """Windows 控制台中文/emoji 输出保护。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="wl_cli",
        description="WebLauncher（软件召唤阵）命令行客户端，"
                    "基于 wl_client.py 的零依赖实现")
    p.add_argument("--url", default=os.environ.get("WL_URL", "http://127.0.0.1:8765"),
                   help="服务地址，默认取 WL_URL 或 http://127.0.0.1:8765")
    p.add_argument("--username", default=os.environ.get("WL_USER"),
                   help="用户名，默认取 WL_USER")
    p.add_argument("--password", default=os.environ.get("WL_PASS"),
                   help="密码，默认取 WL_PASS（不会落盘）")
    p.add_argument("--timeout", type=float, default=10.0)
    p.add_argument("--no-auto-relogin", action="store_true",
                   help="禁止 401 时自动重登")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("ping", help="探活：GET /api/me 并显示延迟")
    pm = sub.add_parser("me", help="查看服务/会话信息")
    pm.add_argument("--json", action="store_true", help="输出 JSON")
    sub.add_parser("login", help="测试登录（凭据来自参数/环境/交互输入）")
    sub.add_parser("logout", help="登出当前会话")
    pa = sub.add_parser("apps", help="列出应用（支持过滤）")
    pa.add_argument("--name", help="按名称/id/路径子串过滤")
    pa.add_argument("--category", help="按分类过滤（如 开发办公）")
    pa.add_argument("--enabled-only", action="store_true")
    pa.add_argument("--json", action="store_true", help="输出 JSON")
    pl = sub.add_parser("launch", help="启动应用（按 id 或名称，支持子串匹配）")
    pl.add_argument("app")
    pl.add_argument("--dry-run", action="store_true", help="只显示将启动什么")
    po = sub.add_parser("open", help="打开应用所在文件夹")
    po.add_argument("app")
    pr = sub.add_parser("rescan", help="重新扫描")
    pr.add_argument("--roots", nargs="*", help="只扫这些根目录（默认用服务端配置）")
    pr.add_argument("--no-force", action="store_true", help="允许使用服务端缓存")
    ps = sub.add_parser("roots", help="查看/设置扫描根目录")
    ps.add_argument("set_roots", nargs="*", metavar="ROOT",
                    help="不带参数=查看；带参数=设置为这些根目录")
    pd = sub.add_parser("drives", help="盘符列表")
    pd.add_argument("--add", metavar="DRIVE", help="把盘符加入扫描根，如 --add G:")
    return p


def cmd_ping(c: WebLauncherClient, args) -> int:
    ok, ms, info, err = c.probe()
    if ok:
        print(f"OK  {c.base_url}  {ms:.0f} ms  服务端用户: {info.get('username')}"
              f"  仅局域网: {info.get('lan_only')}")
        return 0
    print(f"FAIL {c.base_url}  {ms:.0f} ms  {err}", file=sys.stderr)
    return 1


def cmd_me(c: WebLauncherClient, args) -> int:
    info = c.me()
    if getattr(args, "json", False):
        print(json.dumps(info, ensure_ascii=False, indent=2))
        return 0
    print("已登录: {authed}  用户: {username}  端口: {port}  仅局域网: {lan_only}"
          .format(authed=info.get("authed"), username=info.get("username"),
                  port=info.get("port"), lan_only=info.get("lan_only")))
    print("局域网地址: " + ", ".join(info.get("lan_ips") or []))
    return 0


def cmd_login(c: WebLauncherClient, args) -> int:
    if not c.username:
        c.username = input("用户名: ").strip()
    if c.password is None and sys.stdin.isatty():
        c.password = getpass.getpass("密码: ")
    c.login()
    print(f"登录成功：{c.base_url}（会话 Cookie 只保存在本进程内）")
    return 0


def cmd_logout(c: WebLauncherClient, args) -> int:
    c.logout()
    print("已登出")
    return 0


def cmd_apps(c: WebLauncherClient, args) -> int:
    hits = c.find_apps(name=args.name, category=args.category,
                       enabled_only=args.enabled_only)
    if args.json:
        print(json.dumps(hits, ensure_ascii=False, indent=2))
        return 0
    if not hits:
        print("（没有匹配的应用；试试 rescan，或用 roots 检查扫描根目录）")
        return 0
    width = max(len(str(a.get("name", ""))) for a in hits)
    for a in hits:
        mark = "" if a.get("enabled", True) else "  [已禁用]"
        print(f"{str(a.get('id', '?')):<28}  {str(a.get('name', '')):<{width}}"
              f"  [{a.get('category', '?')}|{a.get('kind', '?')}]{mark}")
    print(f"-- 共 {len(hits)} 个")
    return 0


def cmd_launch(c: WebLauncherClient, args) -> int:
    app = c.resolve_app(args.app)
    if args.dry_run:
        print(f"[dry-run] 将启动：{app.get('name')}（id={app.get('id')}）")
        print(f"    exe: {app.get('exe') or '(文件夹类型，将打开所在文件夹)'}")
        return 0
    r = c.launch(app["id"])
    print(r.get("message", "已发送启动请求"))
    return 0


def cmd_open(c: WebLauncherClient, args) -> int:
    app = c.resolve_app(args.app)
    r = c.open_folder(app["id"])
    print(r.get("message", "已发送打开请求"))
    return 0


def cmd_rescan(c: WebLauncherClient, args) -> int:
    r = c.rescan(roots=args.roots, force=not args.no_force)
    parts = "，".join(f"{p['root']}({p['count']})" for p in r.get("per_root", []))
    print(f"重扫完成：{parts}；当前共 {r.get('count')} 个条目")
    return 0


def cmd_roots(c: WebLauncherClient, args) -> int:
    if args.set_roots:
        r = c.set_scan_roots(args.set_roots)
        print("已设置扫描根：" + "，".join(r.get("scan_roots", [])))
        return 0
    info = c.apps()
    for p in info.get("per_root", []):
        print(f"{p['root']}  存在={p['exists']}  条目数={p['count']}")
    new_drives = info.get("new_drives") or []
    if new_drives:
        print("发现未加入扫描的固定磁盘："
              + "，".join(d["drive"] for d in new_drives)
              + "（可用 drives --add 加入）")
    return 0


def cmd_drives(c: WebLauncherClient, args) -> int:
    if args.add:
        r = c.add_scan_root(args.add)
        print("已加入扫描根：" + "，".join(r.get("scan_roots", [])))
        return 0
    d = c.drives()
    for x in d.get("drives", []):
        print(f"{x.get('drive', '?'):<4} {str(x.get('type', '?')):<6}"
              f" 总 {x.get('total_gb', 0):>8} GB  剩余 {x.get('free_gb', 0):>8} GB")
    new_drives = d.get("new_drives") or []
    if new_drives:
        print("未加入扫描的固定磁盘：" + "，".join(x["drive"] for x in new_drives))
    return 0


HANDLERS = {
    "ping": cmd_ping, "me": cmd_me, "login": cmd_login, "logout": cmd_logout,
    "apps": cmd_apps, "launch": cmd_launch, "open": cmd_open,
    "rescan": cmd_rescan, "roots": cmd_roots, "drives": cmd_drives,
}


def main(argv=None) -> int:
    _utf8_console()
    args = build_parser().parse_args(argv)
    client = WebLauncherClient(args.url, args.username, args.password,
                               timeout=args.timeout,
                               auto_relogin=not args.no_auto_relogin)
    try:
        return HANDLERS[args.cmd](client, args)
    except WLRateLimitedError as e:
        print(f"错误：{e}\n提示：登录连续失败会被限速 60 秒，请稍后再试，不要连续重试。",
              file=sys.stderr)
        return 1
    except WebLauncherError as e:
        print(f"错误：{e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
