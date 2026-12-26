# -*- coding: utf-8 -*-
"""真浏览器冒烟测试（纯标准库）：用 Edge headless + CDP 登录 WebLauncher 并验证搜索。

用法：
    python tools/browser_smoke.py --base http://127.0.0.1:8765 --password Browser@2026 \
        --shots docs/screenshots --tag after

产出：
    docs/screenshots/<tag>_01_login.png / _02_main.png / _03_search_ime.png / _04_search_esc.png
    以及 stdout 的 JSON 报告（可见卡片名称、计数文本、焦点、input 值）
"""
import argparse
import base64
import json
import os
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request

EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"


# ---------------- 极简 WebSocket 客户端（RFC6455，够用即可） ----------------
class WS:
    def __init__(self, url):
        u = url[5:]
        hostport, _, path = u.partition("/")
        host, _, port = hostport.partition(":")
        self.sock = socket.create_connection((host, int(port)), timeout=30)
        key = base64.b64encode(os.urandom(16)).decode()
        req = (
            "GET /%s HTTP/1.1\r\nHost: %s\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
            "Sec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\n\r\n" % (path, hostport, key)
        )
        self.sock.sendall(req.encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise RuntimeError("ws handshake: connection closed")
            buf += chunk
        head, _, rest = buf.partition(b"\r\n\r\n")
        if b"101" not in head.split(b"\r\n")[0]:
            raise RuntimeError("ws handshake failed: %r" % head[:200])
        self.buf = rest

    def _read(self, n):
        while len(self.buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise RuntimeError("ws closed")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def send_text(self, text):
        data = text.encode("utf-8")
        hdr = bytearray([0x81])
        n = len(data)
        if n < 126:
            hdr.append(0x80 | n)
        elif n < 65536:
            hdr.append(0x80 | 126)
            hdr += struct.pack(">H", n)
        else:
            hdr.append(0x80 | 127)
            hdr += struct.pack(">Q", n)
        mask = os.urandom(4)
        hdr += mask
        body = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        self.sock.sendall(bytes(hdr) + body)

    def recv_msg(self):
        while True:
            b1, b2 = self._read(2)
            op = b1 & 0x0F
            ln = b2 & 0x7F
            if ln == 126:
                ln = struct.unpack(">H", self._read(2))[0]
            elif ln == 127:
                ln = struct.unpack(">Q", self._read(8))[0]
            payload = self._read(ln) if ln else b""
            if op == 0x8:
                raise RuntimeError("ws closed by server")
            if op in (0x1, 0x2):
                return payload.decode("utf-8", "replace")

    def close(self):
        try:
            self.sock.close()
        except Exception:
            pass


class CDP:
    def __init__(self, ws):
        self.ws = ws
        self.mid = 0

    def call(self, method, **params):
        self.mid += 1
        self.ws.send_text(json.dumps({"id": self.mid, "method": method, "params": params}))
        while True:
            msg = json.loads(self.ws.recv_msg())
            if msg.get("id") == self.mid:
                if "error" in msg:
                    raise RuntimeError("%s -> %s" % (method, msg["error"]))
                return msg.get("result", {})

    def js(self, expr):
        r = self.call("Runtime.evaluate", expression=expr, returnByValue=True, awaitPromise=True)
        if r.get("exceptionDetails"):
            raise RuntimeError("JS error: %s" % json.dumps(r["exceptionDetails"], ensure_ascii=False)[:400])
        return (r.get("result") or {}).get("value")

    # --- 输入动作 ---
    def center(self, sel):
        return self.js(
            "(function(){var e=document.querySelector(%s);if(!e)return null;"
            "e.scrollIntoView({block:'center'});var r=e.getBoundingClientRect();"
            "return {x:r.left+r.width/2,y:r.top+r.height/2,w:r.width,h:r.height};})()" % json.dumps(sel)
        )

    def click(self, sel):
        c = self.center(sel)
        if not c:
            raise RuntimeError("元素不存在：%s" % sel)
        for t in ("mousePressed", "mouseReleased"):
            self.call(
                "Input.dispatchMouseEvent",
                type=t, x=c["x"], y=c["y"], button="left", clickCount=1,
                buttons=1 if t == "mousePressed" else 0,
            )
        time.sleep(0.12)

    def insert_text(self, text):
        self.call("Input.insertText", text=text)
        time.sleep(0.08)

    def key(self, key, code, vk):
        base = {"key": key, "code": code, "windowsVirtualKeyCode": vk, "nativeVirtualKeyCode": vk}
        self.call("Input.dispatchKeyEvent", type="keyDown", **base)
        self.call("Input.dispatchKeyEvent", type="keyUp", **base)
        time.sleep(0.1)

    def ime(self, text):
        """模拟中文输入法组合态：先组成再提交，触发 compositionend。"""
        self.call("Input.imeSetComposition", text=text, selectionStart=len(text), selectionEnd=len(text))
        time.sleep(0.15)
        self.call("Input.insertText", text=text)
        time.sleep(0.35)


def wait_http(url, timeout=25):
    end = time.time() + timeout
    while time.time() < end:
        try:
            with urllib.request.urlopen(url, timeout=2) as r:
                return r.read().decode("utf-8", "replace")
        except Exception:
            time.sleep(0.3)
    raise RuntimeError("等待超时：%s" % url)


def find_page_ws(port):
    data = json.loads(wait_http("http://127.0.0.1:%d/json/list" % port))
    for t in data:
        if t.get("type") == "page" and t.get("webSocketDebuggerUrl"):
            return t["webSocketDebuggerUrl"]
    raise RuntimeError("未找到 page target")


def shoot(cdp, path):
    r = cdp.call("Page.captureScreenshot", format="png", captureBeyondViewport=False)
    with open(path, "wb") as f:
        f.write(base64.b64decode(r["data"]))
    return path


CARD_NAME_SEL = "#grid .card h3"


def visible_cards(cdp):
    return cdp.js(
        "(function(){var out=[];document.querySelectorAll(%s).forEach(function(n){"
        "var c=n.closest('.card');if(c&&c.offsetParent!==null)out.push(n.textContent.trim());});return out;})()"
        % json.dumps(CARD_NAME_SEL)
    )


def diag(cdp):
    """抓前端状态，定位“页面空白”这类问题。"""
    return cdp.js(
        "(function(){try{"
        "var g=document.querySelector('#grid');"
        "return {grid_children:g?g.children.length:-1,"
        " empty_el:!!document.querySelector('#empty'),"
        " catbar_children:(document.querySelector('#cat-bar')||{children:[]}).children.length,"
        " toast:(document.querySelector('#toast')||{}).textContent||'',"
        " state_apps:(typeof state!=='undefined')?state.apps.length:-1,"
        " state_cats:(typeof state!=='undefined')?state.cats.length:-1,"
        " typeof_load:(typeof load),"
        " js_err:(window.__wl_err||'')};"
        "}catch(e){return {error:String(e)};}})()"
    )


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8765")
    ap.add_argument("--user", default="admin")
    ap.add_argument("--password", default="Browser@2026")
    ap.add_argument("--query", default="微信")
    ap.add_argument("--shots", default="docs/screenshots")
    ap.add_argument("--tag", default="run")
    ap.add_argument("--port", type=int, default=9333)
    args = ap.parse_args()

    os.makedirs(args.shots, exist_ok=True)
    report = {"tag": args.tag, "base": args.base, "query": args.query, "steps": []}
    userdir = tempfile.mkdtemp(prefix="wl_edge_")
    proc = subprocess.Popen(
        [
            EDGE, "--headless=new", "--remote-debugging-port=%d" % args.port,
            "--user-data-dir=%s" % userdir, "--no-first-run", "--no-default-browser-check",
            "--disable-gpu", "--hide-scrollbars", "--window-size=1440,1000", "about:blank",
        ],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    cdp = None
    try:
        ws = WS(find_page_ws(args.port))
        cdp = CDP(ws)
        cdp.call("Page.enable")
        cdp.call("Runtime.enable")
        # 抓页面内未捕获异常，便于定位“白屏/空列表”
        cdp.call(
            "Page.addScriptToEvaluateOnNewDocument",
            source="window.__wl_err='';window.addEventListener('error',function(e){"
                   "window.__wl_err=(window.__wl_err+' | '+e.message+' @'+(e.filename||'')+':'+(e.lineno||0));});",
        )

        # 1) 打开首页 -> 未登录应跳 /login
        cdp.call("Page.navigate", url=args.base + "/")
        time.sleep(1.8)
        report["steps"].append({"step": "open_root", "href": cdp.js("location.href")})
        shoot(cdp, os.path.join(args.shots, "%s_01_login.png" % args.tag))

        # 2) 登录
        cdp.click("#username")
        cdp.insert_text(args.user)
        cdp.click("#password")
        cdp.insert_text(args.password)
        cdp.click("#login-form button[type=submit]")
        time.sleep(2.2)
        report["steps"].append({
            "step": "login",
            "href": cdp.js("location.href"),
            "has_search": bool(cdp.js("!!document.querySelector('#search')")),
        })
        if not cdp.js("!!document.querySelector('#search')"):
            report["error"] = "登录后未进入主界面：" + str(cdp.js("location.href"))
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 2
        # 新版默认进入多窗格目录浏览；卡片视图相关断言先显式切换
        if cdp.js("!!document.querySelector('#btn-view-cards')"):
            cdp.click("#btn-view-cards")
            time.sleep(0.3)
        # 等首屏卡片渲染出来（避免把“还在加载”误判成“空白页”）
        for _ in range(40):
            if cdp.js("document.querySelectorAll('#grid .card').length") > 0:
                break
            time.sleep(0.5)
        time.sleep(0.5)
        report["all_cards"] = len(visible_cards(cdp))
        report["diag"] = diag(cdp)
        report["count_text"] = cdp.js("(document.querySelector('#count')||{}).textContent||''")
        shoot(cdp, os.path.join(args.shots, "%s_02_main.png" % args.tag))

        # 3) 中文输入法输入查询词（composition 流程）
        cdp.click("#search")
        cdp.ime(args.query)
        time.sleep(0.5)
        names = visible_cards(cdp)
        report["steps"].append({
            "step": "search_ime",
            "input_value": cdp.js("document.querySelector('#search').value"),
            "visible": names,
            "visible_n": len(names),
            "count_text": cdp.js("(document.querySelector('#count')||{}).textContent||''"),
            "wrong": [n for n in names if args.query not in n],
        })
        cdp.js("window.scrollTo(0, document.querySelector('#grid').getBoundingClientRect().top + window.scrollY - 70)")
        time.sleep(0.35)
        shoot(cdp, os.path.join(args.shots, "%s_03_search_ime.png" % args.tag))

        # 4) 带首尾空格 + 大小写（ASCII 名字场景）
        cdp.js(
            "(function(){var e=document.querySelector('#search');e.value='  %s  ';"
            "e.dispatchEvent(new Event('input',{bubbles:true}));})()" % args.query
        )
        time.sleep(0.4)
        names2 = visible_cards(cdp)
        report["steps"].append({
            "step": "search_padded_space",
            "visible_n": len(names2),
            "wrong": [n for n in names2 if args.query not in n],
        })

        # 5) Esc 清空
        cdp.click("#search")
        cdp.key("Escape", "Escape", 27)
        time.sleep(0.5)
        report["steps"].append({
            "step": "esc_clear",
            "input_value": cdp.js("document.querySelector('#search').value"),
            "visible_n": len(visible_cards(cdp)),
        })
        shoot(cdp, os.path.join(args.shots, "%s_04_search_esc.png" % args.tag))

        # 6) "/" 聚焦
        cdp.click("#grid")
        cdp.key("/", "Slash", 191)
        time.sleep(0.3)
        report["steps"].append({
            "step": "slash_focus",
            "active": cdp.js("(document.activeElement&&document.activeElement.id)||''"),
            "input_value": cdp.js("document.querySelector('#search').value"),
        })

        # 7) 编辑浮层（C：单条 CRUD 的 UI）
        opened = cdp.js(
            "(function(){var b=document.querySelector('#grid .card .actions button[data-act=\\'edit\\']');"
            "if(!b)return false;b.click();return true;})()"
        )
        time.sleep(0.5)
        report["steps"].append({
            "step": "edit_modal",
            "opened": opened,
            "visible": not cdp.js("document.querySelector('#wl-modal').classList.contains('hidden')"),
            "name_value": cdp.js("document.querySelector('#wl-edit-name').value"),
            "cat_options": cdp.js("document.querySelector('#wl-edit-cat').options.length"),
        })
        shoot(cdp, os.path.join(args.shots, "%s_05_edit_modal.png" % args.tag))
        cdp.js("document.querySelector('#wl-modal-close').click()")
    finally:
        if cdp:
            try:
                cdp.call("Browser.close")
            except Exception:
                pass
        time.sleep(0.6)
        try:
            proc.terminate()
        except Exception:
            pass
        time.sleep(0.5)

    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
