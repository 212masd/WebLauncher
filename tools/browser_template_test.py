#!/usr/bin/env python3
"""真浏览器验证：AdminLTE 模板页面 + 原有 JS 功能是否正常。

复用 tools/browser_smoke.py 的极简 CDP 客户端，用进程内会话 Cookie 注入，
无需知道用户密码。会输出截图到 docs/screenshots/template_*.png。
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import uvicorn                                   # noqa: E402
from weblauncher import auth, plugins            # noqa: E402
from weblauncher.main import create_app          # noqa: E402
from browser_smoke import CDP, WS, find_page_ws, shoot   # noqa: E402

PORT, CDP_PORT = 18772, 9344
BASE = f"http://127.0.0.1:{PORT}"
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
SHOTS = ROOT / "docs" / "screenshots"
checks = []


def check(name, ok, detail=""):
    checks.append((name, bool(ok)))
    print(("  [OK]   " if ok else "  [FAIL] ") + name + (f"  {detail}" if detail else ""))


def main():
    SHOTS.mkdir(parents=True, exist_ok=True)
    plugins.refresh_plugins()
    token = auth.create_session("admin", ttl_hours=1)
    server = uvicorn.Server(uvicorn.Config(create_app(), host="127.0.0.1",
                                           port=PORT, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.1)

    userdir = tempfile.mkdtemp(prefix="wl_edge_tpl_")
    proc = subprocess.Popen(
        [EDGE, "--headless=new", f"--remote-debugging-port={CDP_PORT}",
         f"--user-data-dir={userdir}", "--no-first-run", "--no-default-browser-check",
         "--disable-gpu", "--hide-scrollbars", "--window-size=1440,1000", "about:blank"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    try:
        ws = WS(find_page_ws(CDP_PORT))
        cdp = CDP(ws)
        cdp.call("Page.enable")
        cdp.call("Runtime.enable")
        cdp.call("Network.enable")
        cdp.call("Page.addScriptToEvaluateOnNewDocument", source=(
            "window.__wl_err='';window.addEventListener('error',function(e){"
            "window.__wl_err=(window.__wl_err+' | '+e.message+' @'+(e.filename||'')+':'+(e.lineno||0));});"))

        print("\n=== 浏览器：登录页（无会话） ===")
        cdp.call("Page.navigate", url=BASE + "/")
        time.sleep(1.2)
        href = cdp.js("location.href")
        check("未登录跳转登录页", "/login" in href, href)
        check("登录表单可见", cdp.js("!!document.querySelector('#login-form #username')"))
        check("页面无 JS 异常（登录页）", not cdp.js("window.__wl_err || ''"))
        shoot(cdp, str(SHOTS / "template_03_login.png"))

        # 注入会话 Cookie 后进入主界面
        cdp.call("Network.setCookie", name="wl_session", value=token,
                 domain="127.0.0.1", path="/", httpOnly=True)
        cdp.call("Page.navigate", url=BASE + "/")
        time.sleep(2.0)
        for _ in range(40):
            if cdp.js("document.querySelectorAll('#grid .card').length") > 0:
                break
            time.sleep(0.4)

        print("\n=== 浏览器：首页 ===")
        check("登录后停留首页", cdp.js("location.href").rstrip("/").endswith(str(PORT)))
        cards = cdp.js("document.querySelectorAll('#grid .card').length")
        check("本机软件卡片渲染", cards > 0, f"{cards} 张")
        plug = cdp.js("document.querySelectorAll('#plugin-grid .cat-card').length")
        check("插件分类卡片渲染", plug > 0, f"{plug} 个分类")
        total = cdp.js("(document.querySelector('#plugin-count')||{}).textContent||''")
        check("插件总数/分类数显示", "插件" in total and "分类" in total, total)
        side = cdp.js("document.querySelectorAll('#side-plugins .nav-item').length")
        check("侧边栏插件分类入口", side > 0, f"{side} 条")
        check("AdminLTE jQuery 就绪", cdp.js("typeof jQuery !== 'undefined'"))
        check("AdminLTE 侧栏有宽度", cdp.js("document.querySelector('.main-sidebar').getBoundingClientRect().width") > 100)
        err = cdp.js("window.__wl_err || ''")
        check("页面无 JS 异常", not err, err[:160])
        cdp.js("location.hash='#plugins'")
        time.sleep(0.8)
        check("插件路由侧栏高亮", "全部插件" in cdp.js("(document.querySelector('#side-plugins .nav-link.active')||{}).textContent||''"))
        shoot(cdp, str(SHOTS / "template_01_main.png"))

        cdp.js("document.querySelector('#plugin-grid .cat-card').click()")
        time.sleep(0.7)
        rows = cdp.js("document.querySelectorAll('#plugin-grid .plugin-row').length")
        check("插件分类详情渲染", rows > 0, f"{rows} 条")
        check("插件分类 hash 路由", "#plugins/" in cdp.js("location.hash"), cdp.js("location.hash"))
        cdp.js("document.querySelector('#plugin-back').click()")
        time.sleep(0.5)
        check("插件分类返回总览", cdp.js("document.querySelectorAll('#plugin-grid .cat-card').length") > 0)

        print("\n=== 浏览器：插件路由（收藏 / 后退） ===")
        cat = cdp.js("(document.querySelector('#plugin-grid .cat-card')?.dataset?.cat) || ''")
        check("分类卡片带 data-cat", bool(cat), str(cat))
        cdp.call("Page.navigate", url=f"{BASE}/#plugins/{cat}")
        time.sleep(2.0)
        for _ in range(40):
            if cdp.js("document.querySelectorAll('#plugin-grid .plugin-row').length") > 0:
                break
            time.sleep(0.4)
        check("深链接直接进入分类", cdp.js("document.querySelectorAll('#plugin-grid .plugin-row').length") > 0)
        check("深链接侧栏高亮分类", cdp.js(
            "(document.querySelector('#side-plugins .nav-link.active')||{}).textContent||''").strip() != "全部插件")
        cdp.js("location.hash='#plugins'")
        time.sleep(0.5)
        cdp.js("document.querySelector('#plugin-grid .cat-card').click()")
        time.sleep(0.6)
        cdp.call("Runtime.evaluate", expression="history.back()")
        time.sleep(0.8)
        check("浏览器后退回到分类总览", cdp.js(
            "document.querySelectorAll('#plugin-grid .cat-card').length") > 0 and
            cdp.js("location.hash") == "#plugins", cdp.js("location.hash"))
        cdp.js("location.hash='#plugins/not-a-cat'")
        time.sleep(0.6)
        check("未知分类回落到总览", cdp.js("document.querySelectorAll('#plugin-grid .cat-card').length") > 0)
        cdp.js("location.hash='#plugins'")
        time.sleep(0.5)

        print("\n=== 浏览器：搜索 / 管理 / 编辑弹窗（卡片视图） ===")
        cdp.click("#btn-view-cards")
        time.sleep(0.4)
        check("可切换回卡片视图", cdp.js("!document.querySelector('#card-view').classList.contains('hidden')"))
        before = cdp.js("document.querySelectorAll('#grid .card').length")
        cdp.click("#search")
        cdp.insert_text("不存在的应用_zzz")
        time.sleep(0.6)
        after = cdp.js("document.querySelectorAll('#grid .card').length")
        check("搜索过滤生效", after == 0 and before > 0, f"{before} -> {after}")
        cdp.key("Escape", "Escape", 27)
        time.sleep(0.5)
        check("Esc 清空搜索", cdp.js("document.querySelectorAll('#grid .card').length") == before)
        cdp.click("#btn-admin")
        time.sleep(0.4)
        check("管理抽屉打开", cdp.js("!document.querySelector('#drawer').classList.contains('hidden')"))
        cdp.click("#btn-close-drawer")
        time.sleep(0.3)
        check("管理抽屉关闭", cdp.js("document.querySelector('#drawer').classList.contains('hidden')"))
        cdp.click("#grid .card [data-act='edit']")
        time.sleep(0.4)
        check("编辑弹窗打开", cdp.js("!document.querySelector('#wl-modal').classList.contains('hidden')"))
        cdp.click("#wl-modal-close")
        time.sleep(0.3)
        check("编辑弹窗关闭", cdp.js("document.querySelector('#wl-modal').classList.contains('hidden')"))

        print("\n=== 浏览器：插件页面 ===")
        cdp.call("Page.navigate", url=BASE + "/apps/app-manager/")
        time.sleep(2.5)
        check("应用管家 Vue 挂载", cdp.js("!!document.querySelector('#app') && document.querySelector('#app').children.length > 0"))
        check("应用管家卡片渲染", cdp.js("document.querySelectorAll('#app .card').length") > 0,
              str(cdp.js("document.querySelectorAll('#app .card').length")))
        shoot(cdp, str(SHOTS / "template_02_appmanager.png"))
        cdp.call("Page.navigate", url=BASE + "/apps/toolbox-logaudit/")
        time.sleep(2.0)
        check("日志分析台加载", cdp.js("!!document.querySelector('#fileList')"))

    finally:
        proc.terminate()
        try:
            proc.wait(timeout=8)
        except Exception:
            proc.kill()
        server.should_exit = True
        time.sleep(0.2)

    ok = sum(1 for _, v in checks if v)
    print(f"\n=== 浏览器结果：通过 {ok} / {len(checks)} ===")
    for name, v in checks:
        if not v:
            print("  失败：", name)
    return 0 if ok == len(checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())
