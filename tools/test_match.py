# -*- coding: utf-8 -*-
"""搜索匹配纯函数单测（weblauncher/match.py）。

覆盖用户点名要求：中文 / 大小写 / 首尾空格 / 空串；并校验与前端 matchApp 同规则。
用法：
    D:\\WebLauncher\\.venv\\Scripts\\python.exe tools\\test_match.py -v
"""

from __future__ import annotations

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from weblauncher.match import match_app, match_name, normalize_query  # noqa: E402


class MatchNameTest(unittest.TestCase):
    def test_chinese_substring(self):
        self.assertTrue(match_name("微信（空目录）", "微信"))
        self.assertTrue(match_name("微信工具", "微信"))
        self.assertFalse(match_name("QQ 客户端", "微信"))

    def test_case_insensitive(self):
        self.assertTrue(match_name("CLANNAD", "clannad"))
        self.assertTrue(match_name("clannad 汉化版", "CLANNAD"))
        self.assertTrue(match_name("WeiXinTool", "weixintool"))

    def test_trim_spaces(self):
        self.assertTrue(match_name("微信", "  微信  "))
        self.assertTrue(match_name(" 微信 ", "微信"))
        self.assertTrue(match_name("微信", "\t微信\n"))

    def test_empty_query_matches_all(self):
        for q in ("", "   ", "\t\n", None):
            self.assertTrue(match_name("任意名字", q))

    def test_name_only_not_dir(self):
        app = {"name": "QQ", "dir": "D:\\exe\\微信目录", "category": "微信分类"}
        self.assertTrue(match_app(app, "qq"))
        self.assertFalse(match_app(app, "微信"))

    def test_missing_name_field(self):
        self.assertTrue(match_app({}, ""))
        self.assertFalse(match_app({}, "x"))

    def test_normalize_query(self):
        self.assertEqual(normalize_query("  ABc  "), "abc")
        self.assertEqual(normalize_query(None), "")


class FrontendMirrorTest(unittest.TestCase):
    """前端 matchApp 必须存在且规则一致（静态检查，防止一边改了另一边忘改）。"""

    def setUp(self):
        self.js = open(os.path.join(ROOT, "frontend", "static", "app.js"),
                       encoding="utf-8").read()

    def test_has_pure_match_function(self):
        self.assertIn("function matchApp(", self.js)
        self.assertIn("function normalizeQ(", self.js)

    def test_only_name_is_used(self):
        body = self.js.split("function matchApp(", 1)[1].split("function filtered()", 1)[0]
        self.assertIn("a.name", body)
        self.assertNotIn("a.dir", body)
        self.assertNotIn("a.category", body)

    def test_frontend_trims_and_lowercases(self):
        self.assertIn(".trim().toLowerCase()", self.js)

    def test_static_version_bumped(self):
        """静态资源必须带版本号，避免浏览器缓存旧 JS/CSS；插件分类配置要先于 app.js 加载。"""
        with open(os.path.join(ROOT, "frontend", "index.html"), encoding="utf-8") as f:
            html = f.read()
        self.assertRegex(html, r'/static/app\.js\?v=\d+')
        self.assertRegex(html, r'/static/wl-adminlte\.css\?v=\d+')
        self.assertRegex(html, r'/static/plugin-categories\.js\?v=\d+')
        self.assertLess(html.index("/static/plugin-categories.js"), html.index("/static/app.js"),
                        "plugin-categories.js 必须在 app.js 之前加载，否则 WL_PLUGIN_CATS 为空")


if __name__ == "__main__":
    unittest.main(verbosity=2)
