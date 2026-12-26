#!/usr/bin/env python3
"""实时刷新（SSE + 收藏）与轻代码编辑器插件 · 全链路回归测试。

特点：
- 使用临时 config.json 副本（WELLAUNCHER_CONFIG），绝不改动用户真实配置；
- 进程内 uvicorn + 真 Edge headless/CDP，覆盖 HTTP 安全边界与真实浏览器交互；
- 截图输出到 docs/screenshots/live_editor_*.png。

用法：
    python tools/live_editor_test.py
"""
from __future__ import annotations

import http.client
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

# 必须早于 weblauncher.config 导入：把配置指向临时副本
_TMP = Path(tempfile.mkdtemp(prefix="wl_live_editor_"))
_TEST_CFG = _TMP / "config.json"
shutil.copy2(ROOT / "config.json", _TEST_CFG)
os.environ["WELLAUNCHER_CONFIG"] = str(_TEST_CFG)

import uvicorn                                    # noqa: E402
from weblauncher import auth, plugins, scanner     # noqa: E402
from weblauncher.main import create_app            # noqa: E402
from browser_smoke import CDP, WS, find_page_ws, shoot  # noqa: E402

PORT, CDP_PORT = 18779, 9351
BASE = f"http://127.0.0.1:{PORT}"
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
SHOTS = ROOT / "docs" / "screenshots"
checks = []


def check(name, ok, detail=""):
    checks.append((name, bool(ok)))
    print(("  [OK]   " if ok else "  [FAIL] ") + name + (f"  {detail}" if detail else ""))


def req(method, path, body=None, cookie="", stream=False):
    conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=20)
    headers = {"Accept": "*/*"}
    payload = None
    if body is not None:
        payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if cookie:
        headers["Cookie"] = cookie
    try:
        conn.request(method, path, body=payload, headers=headers)
        resp = conn.getresponse()
        if stream:
            return resp.status, dict(resp.getheaders()), resp
        raw = resp.read().decode("utf-8", errors="replace")
        try:
            data = json.loads(raw)
        except Exception:
            data = raw
        return resp.status, dict(resp.getheaders()), data
    finally:
        if not stream:
            conn.close()


def sse_read_until(resp, event_name, timeout=5.0):
    """逐行读取 SSE 流直到指定 event，返回其 data 字符串；超时返回空串。"""
    deadline = time.time() + timeout
    try:
        resp.fp.raw._sock.settimeout(1.0)
    except Exception:
        pass
    cur_event, cur_data = "", ""
    while time.time() < deadline:
        try:
            line = resp.readline().decode("utf-8", errors="replace").rstrip("\r\n")
        except Exception:
            continue
        if not line:
            if cur_event == event_name:
                return cur_data
            cur_event, cur_data = "", ""
            continue
        if line.startswith("event: "):
            cur_event = line[7:]
        elif line.startswith("data: "):
            cur_data = line[6:]
    return ""


def main():
    SHOTS.mkdir(parents=True, exist_ok=True)
    plugins.refresh_plugins()
    token = auth.create_session("admin", ttl_hours=1)
    cookie = "wl_session=" + token
    server = uvicorn.Server(uvicorn.Config(create_app(), host="127.0.0.1",
                                           port=PORT, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.1)

    try:
        print("\n=== HTTP：SSE 实时刷新与收藏 ===")
        st, hdr, resp = req("GET", "/api/events", stream=True)
        ctype = dict((k.lower(), v) for k, v in hdr.items()).get("content-type", "")
        check("SSE 端点返回 text/event-stream", st == 200 and "text/event-stream" in ctype, ctype)
        ready = sse_read_until(resp, "ready", 3.0)
        check("SSE 首帧发送 ready 事件", '"ok": true' in ready, ready[:60])

        st, _, apps = req("GET", "/api/apps", cookie=cookie)
        target = next((a for a in apps["apps"] if a.get("enabled", True)), None)
        check("应用列表可读取", st == 200 and target is not None, f"共 {apps.get('total')} 条")
        app_id = target["id"]
        st, _, patched = req("PATCH", "/api/apps/" + urllib.parse.quote(app_id),
                             {"favorite": True}, cookie=cookie)
        check("PATCH favorite=true 成功", st == 200 and patched.get("app", {}).get("favorite") is True)
        evt = sse_read_until(resp, "config", 4.0)
        check("写操作后 SSE 推送 config 变更", '"version"' in evt, evt[:80])
        resp.close()
        req("PATCH", "/api/apps/" + urllib.parse.quote(app_id), {"favorite": False}, cookie=cookie)

        merged = scanner.merge_apps([{"id": "x", "dir": "D:\\T", "favorite": True, "pinned": True}],
                                    [{"id": "x", "dir": "D:\\T", "name": "T", "category": "其他"}])
        check("重新扫描保留 favorite / pinned", merged[0].get("favorite") is True and merged[0].get("pinned") is True)

        print("\n=== HTTP：轻代码编辑器插件 ===")
        st, _, env = req("GET", "/apps/toolbox-notes/api/env", cookie=cookie)
        check("编辑器环境含工作区根", st == 200 and len(env.get("editor", {}).get("roots", [])) >= 5,
              str(len(env.get("editor", {}).get("roots", []))) + " 个根")
        st, _, tree = req("GET", "/apps/toolbox-notes/api/tree", cookie=cookie)
        check("根目录树返回多个工作区", st == 200 and len(tree.get("roots", [])) >= 5,
              str(len(tree.get("roots", []))) + " 个")
        doc_root = next((r for r in tree["roots"] if r["name"].lower() == "docs"), None)
        check("docs 工作区含 MD 文件", bool(doc_root and any(f["ext"] == ".md" for f in doc_root["files"])),
              str(len(doc_root["files"]) if doc_root else 0) + " 个文件")
        ws_root = next((r for r in tree["roots"] if r["name"] == "editor-workspace"), None)
        check("可写工作区 editor-workspace 存在", ws_root is not None)

        scratch = Path(ws_root["path"]) / "wl_live_test.md"
        if scratch.exists():
            scratch.unlink()
        st, _, created = req("POST", "/apps/toolbox-notes/api/file/create",
                             {"path": str(scratch), "content": "# 测试文档\n\nHello Live Editor\n"}, cookie=cookie)
        check("新建 MD 文件成功", st == 200 and created.get("ok") is True, str(created.get("path", ""))[:70])
        st, _, content = req("GET", "/apps/toolbox-notes/api/file?path=" + urllib.parse.quote(str(scratch)),
                             cookie=cookie)
        check("读取文件内容正确", st == 200 and "Hello Live Editor" in content.get("content", ""),
              f"{content.get('lines')} 行 · {content.get('encoding')}")
        st, _, saved = req("POST", "/apps/toolbox-notes/api/file/save",
                           {"path": str(scratch), "content": "# 测试文档\n\nSaved OK\n",
                            "mtime": content.get("mtime")}, cookie=cookie)
        check("保存文件并生成备份", st == 200 and Path(saved.get("backup", "")).exists(),
              str(saved.get("backup", ""))[-40:])
        st, _, conflict = req("POST", "/apps/toolbox-notes/api/file/save",
                              {"path": str(scratch), "content": "stale", "mtime": 1}, cookie=cookie)
        check("过期 mtime 触发冲突保护 409", st == 409, str(conflict)[:70])
        st, _, hits = req("GET", "/apps/toolbox-notes/api/search?q=" + urllib.parse.quote("Saved OK"),
                          cookie=cookie)
        check("全文搜索命中测试文件", st == 200 and hits.get("count", 0) >= 1, f"命中 {hits.get('count')}")
        renamed = scratch.with_name("wl_live_test_renamed.ts")
        st, _, rn = req("POST", "/apps/toolbox-notes/api/file/rename",
                        {"path": str(scratch), "new_name": renamed.name}, cookie=cookie)
        time.sleep(0.2)
        check("重命名文件成功", st == 200 and renamed.exists(),
              f"st={st} exists={renamed.exists()} path={renamed} resp={str(rn)[:120]}")
        st, _, dele = req("POST", "/apps/toolbox-notes/api/file/delete",
                          {"path": str(renamed)}, cookie=cookie)
        check("删除文件进入回收站", st == 200 and not renamed.exists() and dele.get("trash_id"),
              str(dele.get("trash_id", "")))

        st, _, _ = req("GET", "/apps/toolbox-notes/api/file?path=" + urllib.parse.quote(r"C:\Windows\win.ini"),
                       cookie=cookie)
        check("系统目录读取被拒绝", st == 400)
        st, _, _ = req("GET", "/apps/toolbox-notes/api/file?path=" + urllib.parse.quote(str(ROOT / "config.json")),
                       cookie=cookie)
        check("项目配置文件被拒绝", st == 400)
        st, _, _ = req("POST", "/apps/toolbox-notes/api/file/save",
                       {"path": str(Path(ws_root["path"]) / "x.exe"), "content": "MZ"}, cookie=cookie)
        check("非文本扩展名被拒绝", st == 400)
        st, _, _ = req("POST", "/apps/toolbox-notes/api/file/save",
                       {"path": str(renamed), "content": "x"})
        check("编辑器写操作未登录返回 401", st == 401)

        print("\n=== 浏览器：实时刷新 / 收藏 / 编辑器 ===")
        userdir = tempfile.mkdtemp(prefix="wl_edge_live_")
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
            cdp.call("Page.addScriptToEvaluateOnNewDocument", source=(
                "window.__wl_err='';window.addEventListener('error',function(e){"
                "window.__wl_err=(window.__wl_err+' | '+e.message+' @'+(e.filename||'')+':'+(e.lineno||0));});"
                "window.addEventListener('unhandledrejection',function(e){"
                "window.__wl_err=(window.__wl_err+' | reject:'+(e.reason&&e.reason.message||e.reason));});"))
            cdp.call("Network.enable")
            cdp.call("Network.setCookie", name="wl_session", value=token,
                     domain="127.0.0.1", path="/", httpOnly=True)

            cdp.call("Page.navigate", url=BASE + "/")
            time.sleep(2.2)
            for _ in range(30):
                if cdp.js("!!(window.WLState && window.WLState.apps.length)"):
                    break
                time.sleep(0.3)
            check("EventSource 已连接实时通道", cdp.js("!!(window.WLState.rtEvent && window.WLState.rtEvent.readyState===1)"),
                  str(cdp.js("window.WLState && window.WLState.rtEvent && window.WLState.rtEvent.readyState")))
            check("实时开关默认开启", cdp.js("!!document.querySelector('#btn-live.active')"))
            check("目录视图收藏按钮已渲染", cdp.js("document.querySelectorAll('#exp-apps .app-row .exp-mini.star').length") > 0,
                  str(cdp.js("document.querySelectorAll('#exp-apps .app-row .exp-mini.star').length")) + " 个")
            check("收藏筛选芯片已渲染", cdp.js("!!document.querySelector('#cat-bar .fav-chip')"),
                  str(cdp.js("(document.querySelector('#cat-bar .fav-chip')||{}).textContent||''")))

            # 点目录视图中的收藏星标 → 验证 config 变更 + SSE 自动同步
            fav_ok = cdp.js("""(function(){
              var b=document.querySelector('#exp-apps .app-row[data-unimported="0"] .exp-mini.star')||
                    document.querySelector('#exp-apps .app-row .exp-mini.star');
              if(!b)return false;b.click();return true;})()""")
            fav_count = 0
            for _ in range(20):
                time.sleep(0.3)
                fav_count = cdp.js("window.WLState.apps.filter(function(a){return a.favorite}).length") or 0
                if fav_count > 0:
                    break
            toast_txt = str(cdp.js("(document.querySelector('#toast')||{}).textContent||''"))
            js_err = str(cdp.js("window.__wl_err || ''"))[:100]
            check("点击星标可收藏 EXE", fav_ok and fav_count > 0,
                  f"{fav_count} 个收藏 | toast={toast_txt} err={js_err}")
            fav_chip = str(cdp.js("(document.querySelector('#cat-bar .fav-chip')||{}).textContent||''"))
            fav_detail = str(cdp.js("JSON.stringify(window.WLState.apps.filter(function(a){return a.favorite}).map(function(a){return [a.name,a.enabled]}))"))
            fav_chip = ""
            for _ in range(15):
                time.sleep(0.3)
                fav_chip = str(cdp.js("(document.querySelector('#cat-bar .fav-chip')||{}).textContent||''"))
                if "1" in fav_chip:
                    break
            check("收藏芯片计数同步更新", "1" in fav_chip, fav_chip)
            check("实时同步时间已显示", bool(cdp.js("(document.querySelector('#rt-text')||{}).textContent||''")))

            cdp.js("document.querySelector('#btn-live').click()")
            check("实时开关可暂停", cdp.js("!document.querySelector('#btn-live').classList.contains('active')"))
            cdp.js("document.querySelector('#btn-live').click()")
            check("实时开关可恢复", cdp.js("!!document.querySelector('#btn-live.active')"))
            cdp.js("document.querySelector('#btn-manual-refresh').click()")
            time.sleep(0.8)
            check("手动刷新按钮可用", not cdp.js("window.__wl_err || ''"), str(cdp.js("window.__wl_err || ''"))[:100])
            cdp.js("window.scrollTo(0,0)")
            shoot(cdp, str(SHOTS / "live_editor_01_main.png"))

            # 切到轻代码编辑器页面
            cdp.call("Page.navigate", url=BASE + "/apps/toolbox-notes/")
            time.sleep(1.5)
            cdp.js("document.querySelector('#modeCode').click()")
            for _ in range(30):
                if cdp.js("document.querySelectorAll('#tree .tree-row').length") > 0:
                    break
                time.sleep(0.3)
            check("编辑器模式已切换", not cdp.js("document.querySelector('#codeView').classList.contains('hidden')"))
            check("编辑器目录树已渲染", cdp.js("document.querySelectorAll('#tree .tree-row').length") > 3,
                  str(cdp.js("document.querySelectorAll('#tree .tree-row').length")) + " 行")
            check("工作区根下拉已填充", cdp.js("document.querySelectorAll('#rootSelect option').length") > 3,
                  str(cdp.js("document.querySelectorAll('#rootSelect option').length")) + " 项")

            opened = cdp.js("""(function(){
              var f=Array.from(document.querySelectorAll('#tree [data-file]'))
                .find(function(x){return /\\.md$/i.test(x.getAttribute('data-file'))});
              if(!f)return '';f.click();return f.getAttribute('data-file');})()""")
            time.sleep(1.2)
            check("从目录树打开 MD 文件", bool(opened) and cdp.js("document.querySelector('#code').value.length") > 20,
                  str(opened)[-50:] + " / " + str(cdp.js("document.querySelector('#code').value.length")) + " 字符")
            check("行号槽已渲染", cdp.js("document.querySelector('#gutter').textContent.split('\\n').length") > 3)
            check("代码高亮层已渲染", cdp.js("document.querySelector('#highlight').innerHTML.length") > 20)
            cdp.js("document.querySelector('#btnPreview').click()")
            time.sleep(0.4)
            check("Markdown 预览可用", cdp.js("!document.querySelector('#mdPreview').classList.contains('hidden')")
                  and cdp.js("document.querySelector('#mdPreview').innerHTML.length") > 20)
            check("编辑器页面无 JS 异常", not cdp.js("window.__wl_err || ''"), str(cdp.js("window.__wl_err || ''"))[:140])
            shoot(cdp, str(SHOTS / "live_editor_02_editor.png"))
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except Exception:
                proc.kill()

        passed = sum(1 for _, ok in checks if ok)
        print(f"\n=== 实时刷新 + 编辑器结果：通过 {passed} / {len(checks)} ===")
        for name, ok in checks:
            if not ok:
                print("  失败：", name)
        return 0 if passed == len(checks) else 1
    finally:
        server.should_exit = True
        shutil.rmtree(_TMP, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
