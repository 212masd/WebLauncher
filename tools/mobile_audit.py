#!/usr/bin/env python3
"""移动端适配实测：用 CDP 模拟 iPhone 视口，检查溢出/触控目标/关键元素。

输出截图到 docs/screenshots/mobile_*.png，并打印结构化检查结果。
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

import uvicorn                                    # noqa: E402
from weblauncher import auth, plugins             # noqa: E402
from weblauncher.main import create_app           # noqa: E402
from browser_smoke import CDP, WS, find_page_ws, shoot   # noqa: E402

PORT = 18773
BASE = f"http://127.0.0.1:{PORT}"
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
CDP_PORT = 9346
SHOTS = ROOT / "docs" / "screenshots"

# 三种典型视口：iPhone SE / iPhone 14 / 平板
VIEWPORTS = [
    ("se", 375, 667, 2),
    ("iphone", 390, 844, 3),
    ("pad", 820, 1180, 2),
]

PROBE = r"""
(function(){
  var de=document.documentElement, w=window.innerWidth;
  var over=[];
  var all=document.querySelectorAll('body *');
  for(var i=0;i<all.length;i++){
    var el=all[i], r=el.getBoundingClientRect();
    if(r.width>0 && (r.right>w+2 || r.left<-2)){
      var st=getComputedStyle(el);
      if(st.position==='fixed'||st.position==='absolute') continue;
      over.push({tag:el.tagName, cls:(el.className&&el.className.toString().slice(0,40))||'',
                 l:Math.round(r.left), r:Math.round(r.right), w:Math.round(r.width)});
    }
  }
  var small=[];
  var clicks=document.querySelectorAll('button,a,input[type=button],[data-act]');
  for(var j=0;j<clicks.length;j++){
    var c=clicks[j], cr=c.getBoundingClientRect();
    if(cr.width>0 && cr.height>0 && cr.height<32 && cr.top>=0 && cr.top<w*2){
      small.push({tag:c.tagName,txt:(c.textContent||'').trim().slice(0,14),h:Math.round(cr.height)});
    }
  }
  return {
    viewport:w,
    scrollWidth:de.scrollWidth,
    overflowX:de.scrollWidth>w+2,
    overCount:over.length,
    overSample:over.slice(0,6),
    smallTargets:small.length,
    smallSample:small.slice(0,6),
    sidebarHidden:(function(){var s=document.querySelector('.main-sidebar');
      return s?getComputedStyle(s).display==='none'||getComputedStyle(s).position!=='fixed':null;})(),
    cards:document.querySelectorAll('.card').length,
    pluginCats:document.querySelectorAll('#plugin-grid .cat-card').length,
    pluginRows:document.querySelectorAll('#plugin-grid .plugin-row').length,
    hasHamburger:!!document.querySelector('[data-widget="pushmenu"],.pushmenu,.navbar-toggler'),
    title:document.title
  };
})()
"""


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
    userdir = tempfile.mkdtemp(prefix="wl_edge_mobile_")
    proc = subprocess.Popen(
        [EDGE, "--headless=new", f"--remote-debugging-port={CDP_PORT}",
         f"--user-data-dir={userdir}", "--no-first-run", "--no-default-browser-check",
         "--disable-gpu", "--hide-scrollbars", "about:blank"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        time.sleep(1.5)
        cdp = CDP(WS(find_page_ws(CDP_PORT)))
        cdp.call("Page.enable")
        cdp.call("Runtime.enable")
        cdp.call("Network.enable")
        # 先导航到本站建立域，再注入会话 Cookie（否则 domain cookie 不生效）
        cdp.call("Page.navigate", url=BASE + "/login")
        time.sleep(1.0)
        cdp.call("Network.setCookie", name="wl_session", value=token,
                 domain="127.0.0.1", path="/", httpOnly=True)
        cdp.call("Network.setCookie", name="wl_session", value=token,
                 domain="localhost", path="/", httpOnly=True)

        pages = [
            ("home", "/"),
            ("appmgr", "/apps/app-manager/"),
            ("logaudit", "/apps/toolbox-logaudit/"),
        ]
        report = {}
        for tag, vw, vh, scale in VIEWPORTS:
            cdp.call("Emulation.setDeviceMetricsOverride", width=vw, height=vh,
                     deviceScaleFactor=scale, mobile=True)
            report[tag] = {}
            for pname, path in pages:
                cdp.call("Page.navigate", url=BASE + path)
                # /api/apps 在 200+ 应用时要 1s 以上，固定等待会让首屏截图为空；
                # 改为轮询首屏卡片就绪（最多 20s），再做探测。
                for _ in range(100):
                    if cdp.js("document.querySelectorAll('.card').length") > 0:
                        break
                    time.sleep(0.2)
                time.sleep(0.3)
                data = cdp.js(PROBE)
                if not isinstance(data, dict):
                    data = {"raw": str(data)[:200]}
                report[tag][pname] = data
                shoot(cdp, str(SHOTS / f"mobile_{tag}_{pname}.png"))
                print(f"[{tag} {vw}x{vh}] {pname}: scroll={data.get('scrollWidth')} "
                      f"viewport={data.get('viewport')} overflowX={data.get('overflowX')} "
                      f"溢出元素={data.get('overCount')} 小触控={data.get('smallTargets')} "
                      f"卡片={data.get('cards')} 插件分类={data.get('pluginCats')} "
                      f"插件行={data.get('pluginRows')}")
                if data.get("overSample"):
                    print("    溢出样本:", json.dumps(data["overSample"], ensure_ascii=False)[:300])
                if data.get("smallSample"):
                    print("    小触控样本:", json.dumps(data["smallSample"], ensure_ascii=False)[:260])
        (SHOTS / "mobile_report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print("\n截图与报告已保存到", SHOTS)
    finally:
        proc.terminate()


if __name__ == "__main__":
    main()
