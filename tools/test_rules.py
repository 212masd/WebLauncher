#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""tools/test_rules.py · 分类规则层纯逻辑单测（标准库 unittest，Python 3.9 兼容）

覆盖：
- 序号前缀清洗（01  / 01_ / 1、 / 03.）
- folder_map 显式命中、keywords 兜底、未知目录 -> 其他
- ``scanner.categorize()`` 向后兼容（同名同签名）
- JSON 损坏 / 文件缺失回退内置默认，不抛异常
- ``scan_root()`` 新增 rel_dir / folder 字段，第一层目录名参与分类
- mtime 热加载：规则文件改动后下次访问自动刷新

用法：
    D:\\WebLauncher\\.venv\\Scripts\\python.exe tools\\test_rules.py -v
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from weblauncher import rules          # noqa: E402
import weblauncher.scanner as scanner  # noqa: E402


class CleanFolderNameTest(unittest.TestCase):
    """清洗规则：去掉开头的序号前缀。"""

    def test_space_prefix(self):
        self.assertEqual(rules.clean_folder_name("01 实用工具"), "实用工具")

    def test_underscore_prefix(self):
        self.assertEqual(rules.clean_folder_name("01_实用工具"), "实用工具")

    def test_chinese_comma_prefix(self):
        self.assertEqual(rules.clean_folder_name("1、工具"), "工具")

    def test_dot_prefix(self):
        self.assertEqual(rules.clean_folder_name("03.影音"), "影音")

    def test_no_prefix_kept(self):
        self.assertEqual(rules.clean_folder_name("PotPlayer"), "PotPlayer")

    def test_hyphen_name_not_stripped(self):
        # 7-zip 这类带连字符的名字不能被当成序号前缀剥掉
        self.assertEqual(rules.clean_folder_name("7-zip"), "7-zip")

    def test_empty(self):
        self.assertEqual(rules.clean_folder_name(""), "")


class CategoryRulesTest(unittest.TestCase):
    """folder_map / keywords / 兜底归类。"""

    def test_folder_map_exact_hit(self):
        self.assertEqual(scanner.categorize("qbittorrent"), "下载工具")
        self.assertEqual(scanner.categorize("clash verge"), "网络网盘")
        self.assertEqual(scanner.categorize("telegram desktop"), "通讯社交")
        self.assertEqual(scanner.categorize("7-zip"), "系统工具")

    def test_keywords_fallback(self):
        self.assertEqual(scanner.categorize("迅雷下载工具"), "下载工具")
        self.assertEqual(scanner.categorize("赛车模拟器"), "游戏娱乐")
        self.assertEqual(scanner.categorize("网易云音乐"), "影音娱乐")

    def test_unknown_falls_back_to_other(self):
        self.assertEqual(scanner.categorize("zzxqwv非知名目录名"), "其他")

    def test_categorize_backward_compat_signature(self):
        # 同名同签名：旧调用 scanner.categorize(dirname) 必须仍可用
        self.assertEqual(scanner.categorize("notepad++"), "开发办公")
        self.assertEqual(scanner.categorize("ecloud"), "网络网盘")
        self.assertEqual(scanner.categorize(""), "其他")

    def test_rule_tables_exposed(self):
        self.assertIn("全部", scanner.CATEGORIES)
        self.assertEqual(scanner.CATEGORY_EMOJI["其他"], "✨")
        self.assertIn("linear-gradient", scanner.CATEGORY_GRADIENT["影音娱乐"])


class RulesJsonTest(unittest.TestCase):
    """JSON 加载 / 回退 / 热加载。"""

    def setUp(self):
        self._saved_env = os.environ.get("WELLAUNCHER_RULES")

    def tearDown(self):
        if self._saved_env is None:
            os.environ.pop("WELLAUNCHER_RULES", None)
        else:
            os.environ["WELLAUNCHER_RULES"] = self._saved_env
        rules._cache["path"] = None
        rules._cache["mtime"] = None
        rules._cache["data"] = None

    def _write(self, path: Path, payload: str):
        path.write_text(payload, encoding="utf-8")

    def test_broken_json_fallback_no_exception(self):
        tmp = Path(tempfile.mkdtemp(prefix="wl_rules_bad_"))
        bad = tmp / "broken.json"
        self._write(bad, "{this is not json !!!")
        os.environ["WELLAUNCHER_RULES"] = str(bad)

        # 任何一个访问器都不应抛异常，且回退内置默认
        self.assertIn("全部", rules.categories())
        self.assertEqual(rules.emoji()["其他"], "✨")
        self.assertEqual(rules.gradient()["其他"],
                         "linear-gradient(135deg,#a78bfa,#f0abfc)")
        self.assertEqual(len(rules.folder_map()), 68)
        self.assertEqual(rules.clean_folder_name("01 工具"), "工具")

    def test_missing_file_fallback(self):
        tmp = Path(tempfile.mkdtemp(prefix="wl_rules_miss_"))
        os.environ["WELLAUNCHER_RULES"] = str(tmp / "no-such-file.json")
        self.assertIn("下载工具", rules.categories())
        self.assertEqual(rules.keywords().get("安装包"),
                         ["_installers", "安装包", "installer", "setup"])

    def test_thermal_reload_reflects_json_change(self):
        tmp = Path(tempfile.mkdtemp(prefix="wl_rules_hot_"))
        good = tmp / "rules.json"
        payload = {
            "categories": ["全部", "测试分类"],
            "emoji": {"测试分类": "🧪"},
            "gradient": {"测试分类": "linear-gradient(135deg,#000,#111)"},
            "folder_map": {"demoapp": "测试分类"},
            "keywords": {"测试分类": ["demo"]},
            "generic_names": ["app", "tools"],
            "clean_rules": {"prefix_patterns": [r"^\s*\d{1,3}\s*[ 　_\\-—–、.．:：)]\s*"],
                            "max_passes": 3},
        }
        self._write(good, json.dumps(payload, ensure_ascii=False, indent=2))
        os.environ["WELLAUNCHER_RULES"] = str(good)

        self.assertEqual(rules.categories(), ["全部", "测试分类"])
        self.assertEqual(rules.folder_map()["demoapp"], "测试分类")

        # 改 JSON 内容后，mtime 变化应触发热加载
        payload["categories"] = ["全部", "改过的分类"]
        time.sleep(0.02)
        self._write(good, json.dumps(payload, ensure_ascii=False, indent=2))
        self.assertEqual(rules.categories(), ["全部", "改过的分类"])


class ScanRootFieldsTest(unittest.TestCase):
    """scan_root() 条目新增 rel_dir / folder，原字段不丢。"""

    def test_entry_fields_and_level_one_category(self):
        tmp = Path(tempfile.mkdtemp(prefix="wl_scan_"))
        cat_dir = tmp / "01 实用工具"
        app_dir = cat_dir / "DemoApp"
        app_dir.mkdir(parents=True)
        (app_dir / "DemoApp.exe").write_bytes(b"MZ fake")
        # 通用目录名：下探走 folder_map / keywords
        junk = tmp / "新建文件夹"
        junk.mkdir()

        apps = scanner.scan_root(str(tmp), force=True)
        by_name = {a["folder"]: a for a in apps}
        self.assertIn("01 实用工具", by_name)
        entry = by_name["01 实用工具"]

        # 原有字段一个都不缺
        for field in ("id", "name", "root", "dir", "exe", "kind",
                      "category", "icon", "enabled", "custom"):
            self.assertIn(field, entry)
        # 新增字段
        self.assertEqual(entry["rel_dir"], "01 实用工具")
        self.assertEqual(entry["folder"], "01 实用工具")
        # 第一层目录名清洗后命中分类
        self.assertEqual(entry["category"], "实用工具")

    def test_generic_folder_falls_through(self):
        tmp = Path(tempfile.mkdtemp(prefix="wl_scan_junk_"))
        junk = tmp / "新建文件夹"
        junk.mkdir()
        apps = scanner.scan_root(str(tmp), force=True)
        self.assertEqual(len(apps), 1)
        # 通用目录名不当分类，落到 keywords / folder_map 兜底
        self.assertEqual(apps[0]["category"], "其他")


if __name__ == "__main__":
    unittest.main(verbosity=2)
