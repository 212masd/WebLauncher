#!/usr/bin/env python3
"""真浏览器验证：多窗格目录浏览器（Explorer View）。

复用 tools/browser_smoke.py 的极简 CDP 客户端；进程内 uvicorn + 注入同进程会话，
不碰用户密码与真实 config.json。输出截图到 docs/screenshots/explorer_*.png。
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

PORT, CDP_PORT = 18777, 9347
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

    # 先验证 /api/browse 安全边界
    from urllib.request import urlopen, Request
    from urllib.error import HTTPError
    import urllib.parse

    def http_get(p):
        try:
            with urlopen(Request(BASE + p), timeout=8) as r:
                return r.status, json.loads(r.read().decode("utf-8-sig"))
        except HTTPError as e:
            return e.code, e.read().decode("utf-8")[:120]

    print("\n=== HTTP：/api/browse ===")
    s, d = http_get("/api/browse")
    check("默认扫描根可浏览", s == 200 and isinstance(d.get("dirs"), list),
          f"{d.get('path')} dirs={len(d.get('dirs', []))}")
    s, d2 = http_get("/api/browse?path=" + urllib.parse.quote(r"C:\Windows", safe=""))
    check("越界目录被拒绝", s == 400, str(d2)[:60])
    s, d3 = http_get("/api/browse?path=" + urllib.parse.quote(r"D:\exe\..\Windows", safe=""))
    check("路径穿越被拒绝", s == 400, str(d3)[:60])

    userdir = tempfile.mkdtemp(prefix="wl_edge_exp_")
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
        cdp.call("Network.setCookie", name="wl_session", value=token,
                 domain="127.0.0.1", path="/", httpOnly=True)
        cdp.call("Page.navigate", url=BASE + "/")
        time.sleep(2.2)
        for _ in range(40):
            if cdp.js("document.querySelectorAll('#exp-tree .tree-item').length") > 0:
                break
            time.sleep(0.4)

        print("\n=== 浏览器：多窗格默认视图 ===")
        check("默认进入目录浏览视图", cdp.js("!document.querySelector('#explorer').classList.contains('hidden')")
              and cdp.js("document.querySelector('#card-view').classList.contains('hidden')"))
        check("目录树已渲染", cdp.js("document.querySelectorAll('#exp-tree .tree-item').length") > 0,
              str(cdp.js("document.querySelectorAll('#exp-tree .tree-item').length")) + " 节点")
        check("子文件夹窗格已渲染", cdp.js("document.querySelectorAll('#exp-dirs .dir-row').length") > 0,
              str(cdp.js("document.querySelectorAll('#exp-dirs .dir-row').length")) + " 个")
        check("面包屑已渲染", cdp.js("document.querySelectorAll('#exp-crumb .exp-crumb-btn').length") > 0,
              str(cdp.js("(document.querySelector('#exp-crumb')||{}).textContent||''"))[:70])
        check("详情窗格默认显示目录概览", cdp.js("!!document.querySelector('#exp-detail .detail-metrics')"))
        check("视图切换按钮高亮正确", cdp.js("document.querySelector('#btn-view-explorer').classList.contains('active')"))
        check("页面无 JS 异常", not cdp.js("window.__wl_err || ''"), str(cdp.js("window.__wl_err || ''"))[:140])
        cdp.js("window.scrollTo(0,0)")
        time.sleep(0.3)
        shoot(cdp, str(SHOTS / "explorer_01_main.png"))

        print("\n=== 浏览器：目录导航与选中 ===")
        # 点击目录树中一个与当前路径不同的含程序节点
        nav_ok = cdp.js("""(function(){
          var cur=window.WLExplorer.path;
          var nodes=Array.from(document.querySelectorAll('#exp-tree .tree-item'));
          var t=nodes.find(function(n){
            var b=n.querySelector('.tree-name');
            return b && b.dataset.path!==cur && Number((n.querySelector('.tree-count')||{}).textContent||0)>0;
          });
          if(!t) return '';
          t.querySelector('.tree-name').click(); return t.querySelector('.tree-name').dataset.path;
        })()""")
        time.sleep(0.9)
        check("目录树点击可导航", bool(nav_ok), str(nav_ok)[:70])
        check("导航后面包屑更新", bool(nav_ok) and nav_ok in str(cdp.js("document.querySelector('#exp-crumb').textContent")))
        # 再从子文件夹窗格逐级下钻，直到当前目录含程序
        for _ in range(4):
            if cdp.js("document.querySelectorAll('#exp-apps .app-row').length") > 0:
                break
            cdp.js("""(function(){
              var rows=Array.from(document.querySelectorAll('#exp-dirs .dir-row'));
              var r=rows.find(function(x){return Number((x.querySelector('.row-badge')||{}).textContent||0)>0;})||rows[0];
              if(r) r.click();
            })()""")
            time.sleep(0.7)
        # 点一个应用行 → 详情窗格更新
        app_ok = cdp.js("""(function(){
          var r=document.querySelector('#exp-apps .app-row');
          if(!r) return false; r.click(); return true;
        })()""")
        time.sleep(0.4)
        check("点应用行可查看详情", app_ok and cdp.js("!!document.querySelector('#exp-detail .detail-card h3')"),
              str(cdp.js("(document.querySelector('#exp-detail .detail-card h3')||{}).textContent||''"))[:60])
        check("选中行高亮", cdp.js("document.querySelectorAll('#exp-apps .app-row.selected').length") == 1)
        check("详情含启动按钮", cdp.js("!!document.querySelector('#exp-detail [data-act=launch]')"))
        shoot(cdp, str(SHOTS / "explorer_02_folder.png"))

        # 键盘 Backspace 返回上级（显式定位到已知深层目录，避免受前一步导航分支影响）
        cdp.js("window.WLExplorer.navigate('D:\\\\exe\\\\桌面宠物')")
        time.sleep(0.8)
        before_path = cdp.js("window.WLExplorer.path")
        cdp.call("Input.dispatchKeyEvent", type="keyDown", key="Backspace", code="Backspace", windowsVirtualKeyCode=8)
        cdp.call("Input.dispatchKeyEvent", type="keyUp", key="Backspace", code="Backspace", windowsVirtualKeyCode=8)
        time.sleep(0.8)
        after_path = cdp.js("window.WLExplorer.path")
        check("Backspace 返回上级目录", after_path != before_path and after_path.lower() == "d:\\exe",
              f"{before_path} -> {after_path}")

        print("\n=== 浏览器：搜索 / 视图切换 ===")
        cdp.click("#search")
        cdp.insert_text("微信")
        time.sleep(0.8)
        check("搜索在目录视图跨目录命中", cdp.js("document.querySelectorAll('#exp-apps .app-row').length") == 1,
              str(cdp.js("document.querySelectorAll('#exp-apps .app-row').length")) + " 项")
        cdp.key("Escape", "Escape", 27)
        time.sleep(0.5)
        cdp.click("#btn-view-cards")
        time.sleep(0.4)
        check("切换卡片视图", cdp.js("!document.querySelector('#card-view').classList.contains('hidden')")
              and cdp.js("document.querySelector('#explorer').classList.contains('hidden')"))
        cdp.click("#btn-view-explorer")
        time.sleep(0.6)
        check("切回目录视图", cdp.js("!document.querySelector('#explorer').classList.contains('hidden')")
              and cdp.js("document.querySelectorAll('#exp-dirs .dir-row, #exp-apps .app-row').length") > 0)

        print("\n=== 浏览器：移动端适配 ===")
        cdp.call("Emulation.setDeviceMetricsOverride", width=390, height=844,
                 deviceScaleFactor=2, mobile=True)
        time.sleep(0.8)
        overflow = cdp.js("""(function(){
          var w=document.documentElement.clientWidth;
          var bad=0;
          document.querySelectorAll('#explorer *').forEach(function(n){
            var r=n.getBoundingClientRect();
            if(r.width>0 && r.right>w+2 && r.left>=0
               && !n.closest('.exp-crumb') && !n.closest('.exp-dirs .exp-pane-body')) bad++;
          });
          return bad;
        })()""")
        scroll_ok = cdp.js("document.documentElement.scrollWidth <= document.documentElement.clientWidth")
        check("390px 下目录视图无横向溢出", overflow == 0 and scroll_ok,
              f"溢出元素 {overflow}, scrollWidth={cdp.js('document.documentElement.scrollWidth')}")
        check("移动端无 JS 异常", not cdp.js("window.__wl_err || ''"), str(cdp.js("window.__wl_err || ''"))[:140])
        shoot(cdp, str(SHOTS / "explorer_03_mobile.png"))
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
        server.should_exit = True

    passed = sum(1 for _, ok in checks if ok)
    print(f"\n=== 目录浏览器结果：通过 {passed} / {len(checks)} ===")
    for name, ok in checks:
        if not ok:
            print("  失败：", name)
    return 0 if passed == len(checks) else 1


if __name__ == "__main__":
    sys.exit(main())
