#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""tools/test_favorites.py · toolbox-favorites 插件回归测试

用临时端口 + 临时目录 + 临时 Store，不碰用户真实收藏夹，也不弹出资源管理器窗口。
用法：.venv\\Scripts\\python.exe tools\\test_favorites.py
"""
from __future__ import annotations

import http.client
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
import uvicorn
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))

from weblauncher import auth, plugins as PL  # noqa: E402
from weblauncher.main import create_app  # noqa: E402

PORT = 8895
API = "/apps/toolbox-favorites/api"


def _load_plugin_module():
    spec = importlib.util.spec_from_file_location(
        "wl_fav_under_test", str(BASE / "apps" / "toolbox-favorites" / "plugin.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


PLUGIN_MOD = _load_plugin_module()
STORE_FILE = PLUGIN_MOD.STORE.path


class FavoritesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._store_backup = STORE_FILE.read_bytes() if STORE_FILE.exists() else None
        cls.tmp = tempfile.mkdtemp(prefix="wl_fav_test_")
        cls.d1 = os.path.join(cls.tmp, "游戏资料")
        cls.d2 = os.path.join(cls.tmp, "项目文档")
        cls.exe = os.path.join(cls.tmp, "MyTool.exe")
        for d in (cls.d1, cls.d2):
            os.makedirs(d)
        with open(cls.exe, "wb") as f:
            f.write(b"MZ" + b"\0" * 10)
        PL.refresh_plugins()
        cls.srv = uvicorn.Server(uvicorn.Config(
            create_app(), host="127.0.0.1", port=PORT, log_level="error"))
        cls.thread = threading.Thread(target=cls.srv.run, daemon=True)
        cls.thread.start()
        deadline = time.time() + 20
        while time.time() < deadline and not getattr(cls.srv, "started", False):
            time.sleep(0.1)
        if not getattr(cls.srv, "started", False):
            raise RuntimeError("临时测试服务启动失败")
        cls.cookie = "wl_session=" + auth.create_session("favorites-test", 1)

    @classmethod
    def tearDownClass(cls):
        cls.srv.should_exit = True
        cls.thread.join(timeout=5)
        shutil.rmtree(cls.tmp, ignore_errors=True)
        if cls._store_backup is None:
            STORE_FILE.unlink(missing_ok=True)
        else:
            STORE_FILE.write_bytes(cls._store_backup)

    def call(self, method, path, body=None, authed=True):
        conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=15)
        headers = {"Content-Type": "application/json"}
        if authed:
            headers["Cookie"] = self.cookie
        payload = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        try:
            conn.request(method, API + path, body=payload, headers=headers)
            resp = conn.getresponse()
            return resp.status, json.loads(resp.read().decode("utf-8", "replace") or "{}")
        finally:
            conn.close()

    def test_01_parse_and_import(self):
        text = ('"%s", %s；%s\n%s\n相对路径\\abc\n<bad>|path\n'
                % (self.d1, self.d2, self.exe, self.d1))
        st, pv = self.call("POST", "/preview", {"text": text})
        self.assertEqual(st, 200)
        self.assertEqual(pv["count"], 3)
        self.assertEqual(pv["new"], 3)
        self.assertEqual(pv["missing"], 0)
        st, im = self.call("POST", "/import", {"text": text})
        self.assertEqual(st, 200)
        self.assertEqual(im["added"], 3)
        self.assertEqual(im["duplicate"], 0)
        st, im2 = self.call("POST", "/import", {"text": text})
        self.assertEqual(im2["added"], 0)
        self.assertEqual(im2["duplicate"], 3)

    def test_02_overview_rename_open(self):
        st, ov = self.call("GET", "/overview")
        self.assertEqual(st, 200)
        self.assertEqual(ov["total"], 3)
        self.assertEqual((ov["dirs"], ov["files"]), (2, 1))
        item = next(x for x in ov["items"] if x["path"] == self.exe)
        st, rn = self.call("POST", "/rename", {"id": item["id"], "name": "我的工具"})
        self.assertEqual(st, 200)
        self.assertEqual(rn["item"]["name"], "我的工具")

        orig_start, orig_popen = PLUGIN_MOD.os.startfile, PLUGIN_MOD.subprocess.Popen
        opened, spawned = [], []
        PLUGIN_MOD.os.startfile = lambda p: opened.append(p)
        PLUGIN_MOD.subprocess.Popen = lambda a, **kw: spawned.append(a) or type("P", (), {"pid": 1})()
        try:
            st, res = self.call("POST", "/open", {"id": item["id"], "action": "auto"})
            self.assertEqual(st, 200)
            self.assertEqual(len(spawned), 1)
            self.assertEqual(spawned[0][0], self.exe)
            dir_item = next(x for x in ov["items"] if x["path"] == self.d1)
            st, res = self.call("POST", "/open", {"id": dir_item["id"], "action": "auto"})
            self.assertEqual(st, 200)
            self.assertEqual(opened, [self.d1])
        finally:
            PLUGIN_MOD.os.startfile = orig_start
            PLUGIN_MOD.subprocess.Popen = orig_popen

    def test_03_export_delete_restore_and_auth(self):
        self.assertEqual(self.call("POST", "/export", {}, authed=False)[0], 401)
        self.assertEqual(self.call("POST", "/open", {"id": "x"}, authed=False)[0], 401)
        st, ex = self.call("POST", "/export", {})
        self.assertEqual(st, 200)
        st, ov = self.call("GET", "/overview")
        item = next(x for x in ov["items"] if x["path"] == self.exe)
        st, dl = self.call("POST", "/delete", {"id": item["id"]})
        self.assertEqual(st, 200)
        self.assertIs(dl["deleted_files"], False)
        self.assertTrue(os.path.isfile(self.exe))
        st, rs = self.call("POST", "/import-json", {"json_text": ex["json_text"]})
        self.assertEqual(st, 200)
        self.assertEqual(rs["added"], 1)
        self.assertEqual(rs["duplicate"], 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
