# -*- coding: utf-8 -*-
"""稳定锚点与手动扫描重绑单测（weblauncher/anchor.py + scanner.merge_apps_with_stats）。

不触碰真实 config.json；全部在临时目录完成。
用法：
    D:\\WebLauncher\\.venv\\Scripts\\python.exe tools\\test_relocator.py -v
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from weblauncher import anchor, scanner  # noqa: E402


def touch(path: str, size: int = 1024) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(b"MZ" + b"\x00" * max(0, size - 2))


class AnchorTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.join(self.tmp.name, "apps")
        os.makedirs(self.root)
        self.old_dir = os.path.join(self.root, "01 DemoTool")
        self.exe = os.path.join(self.old_dir, "DemoTool.exe")
        touch(self.exe, 4096)
        self.url = os.path.join(self.old_dir, "DemoTool 官网.url")
        with open(self.url, "w", encoding="utf-8") as f:
            f.write("[InternetShortcut]\nURL=https://example.com/demo\n")
        self.lnk = os.path.join(self.old_dir, "DemoTool.lnk")
        touch(self.lnk, 600)

    def tearDown(self):
        self.tmp.cleanup()

    def _saved_app(self) -> dict:
        return {
            "id": "demo-tool", "name": "我的演示工具", "dir": self.old_dir,
            "exe": self.exe, "root": self.root, "kind": "exe",
            "category": "开发办公", "icon": "🚀", "enabled": True,
            "pinned": True, "favorite": True, "custom": True,
            "anchor": anchor.make_anchor(self.exe, "exe"), "stale": False,
        }

    def test_kind_and_anchor(self):
        self.assertEqual(anchor.kind_of(self.exe), "exe")
        self.assertEqual(anchor.kind_of(self.lnk), "lnk")
        self.assertEqual(anchor.kind_of(self.url), "url")
        self.assertIsNone(anchor.kind_of(os.path.join(self.old_dir, "readme.txt")))
        anc = anchor.make_anchor(self.exe, "exe")
        self.assertEqual(anc["stem"], "demotool")
        self.assertEqual(anc["dir"], "01 demotool")
        self.assertEqual(anc["size"], 4096)
        self.assertEqual(anchor.parse_url(self.url), "https://example.com/demo")

    def test_relocate_after_folder_rename(self):
        app = self._saved_app()
        new_dir = os.path.join(self.root, "99 MovedTool")
        shutil.move(self.old_dir, new_dir)
        self.assertFalse(os.path.exists(app["exe"]))
        # 旧路径已失效，但锚点仍在 -> 应自动找回
        self.assertTrue(anchor.relocate_entry(app, [self.root]))
        self.assertEqual(app["exe"], os.path.join(new_dir, "DemoTool.exe"))
        self.assertEqual(app["name"], "我的演示工具")
        self.assertTrue(app["favorite"])
        self.assertTrue(app["pinned"])
        self.assertFalse(app.get("stale"))

    def test_relocate_with_batch_index(self):
        app = self._saved_app()
        new_dir = os.path.join(self.root, "99 MovedTool")
        shutil.move(self.old_dir, new_dir)
        idx = anchor.build_index([self.root])
        self.assertTrue(anchor.relocate_entry(app, [self.root], index=idx))
        self.assertEqual(app["exe"], os.path.join(new_dir, "DemoTool.exe"))
        self.assertTrue(app["favorite"])

    def test_relocate_by_url_target(self):
        app = {
            "id": "demo-url", "name": "官网", "kind": "url",
            "exe": os.path.join(self.root, "gone", "Other.url"),
            "dir": os.path.join(self.root, "gone"),
            "anchor": {"stem": "other", "dir": "", "parent": "",
                       "target": "https://example.com/demo", "size": 0, "kind": "url"},
        }
        found, kind, _score = anchor.locate(app, [self.root])
        self.assertEqual(found, self.url)
        self.assertEqual(kind, "url")

    def test_merge_keeps_favorite_relinks_and_drops_ghost(self):
        fav = self._saved_app()  # 收藏条目：目录被移动后应自动重绑
        custom_gone = {
            "id": "gone-custom", "name": "已删除软件", "kind": "exe",
            "exe": os.path.join(self.root, "nonexistent", "Vanished.exe"),
            "dir": os.path.join(self.root, "nonexistent"),
            "custom": True, "favorite": False, "enabled": True,
            "anchor": anchor.make_anchor(os.path.join(self.root, "nonexistent", "Vanished.exe"), "exe"),
        }
        scan_ghost = {
            "id": "old-scan", "name": "旧扫描条目", "kind": "exe",
            "exe": os.path.join(self.root, "nonexistent", "OldScan.exe"),
            "dir": os.path.join(self.root, "nonexistent"),
            "custom": False, "favorite": False, "enabled": True,
        }
        shutil.move(self.old_dir, os.path.join(self.root, "99 MovedTool"))
        scanned = scanner.scan_root(self.root, force=True)
        merged, stats = scanner.merge_apps_with_stats(
            [fav, custom_gone, scan_ghost], scanned, [self.root])
        by_id = {a["id"]: a for a in merged}
        self.assertIn("demo-tool", by_id)
        self.assertEqual(by_id["demo-tool"]["name"], "我的演示工具")
        self.assertTrue(by_id["demo-tool"]["favorite"])
        self.assertFalse(by_id["demo-tool"].get("stale"))
        self.assertIn("gone-custom", by_id)
        self.assertTrue(by_id["gone-custom"].get("stale"))
        self.assertNotIn("old-scan", by_id)
        self.assertGreaterEqual(stats["kept"], 1)
        self.assertEqual(stats["stale"], 1)
        self.assertEqual(stats["dropped"], 1)

    def test_scan_recognizes_shortcuts(self):
        d1 = os.path.join(self.root, "OnlyLnk")
        os.makedirs(d1)
        touch(os.path.join(d1, "OnlyLnk.lnk"), 600)
        d2 = os.path.join(self.root, "OnlyUrl")
        os.makedirs(d2)
        with open(os.path.join(d2, "OnlyUrl.url"), "w", encoding="utf-8") as f:
            f.write("[InternetShortcut]\nURL=https://example.org\n")
        found = {a["folder"]: a for a in scanner.scan_root(self.root, force=True)}
        self.assertEqual(found["OnlyLnk"]["kind"], "lnk")
        self.assertTrue(found["OnlyLnk"]["exe"].lower().endswith(".lnk"))
        self.assertEqual(found["OnlyUrl"]["kind"], "url")
        self.assertTrue(found["OnlyUrl"]["exe"].lower().endswith(".url"))


if __name__ == "__main__":
    unittest.main()
