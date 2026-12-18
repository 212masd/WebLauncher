# -*- coding: utf-8 -*-
"""toolbox-clean 自检脚本（纯函数直调，不走 HTTP / httpx / TestClient）

运行（必须用 WebLauncher 自带 venv，Python 3.9.1）：
  D:\\WebLauncher\\.venv\\Scripts\\python.exe selftest.py

流程：
  造测试目录（1 空目录 + 3 个 .tmp + 2 个重名同大小 + 1 个广告文件名）
  → preview 只读扫描
  → 错误 confirm 必须被拒且不产生任何磁盘改动
  → 正确 confirm 进回收站
  → 回收站记录与字节数校验
  → restore 原样还原（文件名 + 字节数校验）
  → 彻底删除前置条件 / 危险目录拦截校验
"""
from __future__ import annotations

import importlib.util
import shutil
import sys
import time
from pathlib import Path

PLUGIN_DIR = Path(__file__).resolve().parent
FIX = PLUGIN_DIR / "_selftest" / "fixture"


def load_plugin():
    spec = importlib.util.spec_from_file_location("toolbox_clean_plugin", PLUGIN_DIR / "plugin.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def build_fixture():
    if FIX.exists():
        shutil.rmtree(FIX)
    (FIX / "sub").mkdir(parents=True)
    (FIX / "empty_dir").mkdir()
    # 3 个 .tmp
    for i in range(1, 4):
        (FIX / ("cache%d.tmp" % i)).write_bytes(("tmp-%d-" % i).encode("utf-8") * 20)
    # 2 个重名同大小文件
    jpg = b"JPEG-DATA-" * 16
    (FIX / "photo.jpg").write_bytes(jpg)
    (FIX / "sub" / "photo.jpg").write_bytes(jpg)
    # 1 个广告文件名
    (FIX / "广告弹窗素材.txt").write_bytes(("广告" * 30).encode("utf-8"))


def snapshot_files():
    out = {}
    for p in FIX.rglob("*"):
        if p.is_file():
            out[str(p)] = p.stat().st_size
    return out


def main():
    mod = load_plugin()
    print("== 加载插件：%s ==" % mod.META["title"])
    print("== META：%s ==" % mod.META)

    build_fixture()
    before_files = snapshot_files()
    print("== 夹具：%d 个文件，根目录 %s ==" % (len(before_files), FIX))

    # 1) 预览（只读）
    rules = {
        "empty_dirs": True,
        "exts": [".tmp"],
        "name_patterns": ["*广告*"],
        "older_than_days": 0,
        "larger_than_mb": 0,
        "duplicate": True,
        "list_file": "",
    }
    plan = mod.build_plan(str(FIX), rules, 2000)
    print("\n[预览] plan_id=%s token=%s" % (plan["plan_id"], plan["token"]))
    print("[预览] 命中总数=%d 合计=%s" % (plan["total"], plan["total_size_human"]))
    print("[预览] 分类统计=%s" % plan["breakdown"])
    for it in plan["items"]:
        print("  - [%s] %s (%d B)" % (",".join(it["reasons"]), it["path"], it["size"]))

    assert plan["total"] == 7, "预期 7 项（3 tmp + 2 重复 + 1 广告 + 1 空目录），实际 %d" % plan["total"]
    assert plan["breakdown"]["exts"] == 3
    assert plan["breakdown"]["name_patterns"] == 1
    assert plan["breakdown"]["duplicate"] == 2
    assert plan["breakdown"]["empty_dirs"] == 1

    # 2) 错误 confirm：必须 400 拒绝，且零磁盘改动
    trash_before = {r["id"] for r in mod.list_trash()}
    try:
        mod.apply_plan(plan["plan_id"], plan["token"], "随便填的确认词")
        raise SystemExit("[FAIL] 错误确认文本未被拒绝！")
    except ValueError as e:
        print("\n[PASS] 错误 confirm 被拒绝（400 语义）：%s" % e)

    trash_after = {r["id"] for r in mod.list_trash()}
    assert trash_before == trash_after, "拒绝后回收站记录发生变化！"
    after_files = snapshot_files()
    assert before_files == after_files, "拒绝后夹具文件发生改动！"
    print("[PASS] 拒绝确认词前后：回收站无新增、夹具文件字节数一致，零磁盘改动")

    # 3) 正确 confirm：进回收站（后台作业）
    snap = mod.apply_plan(plan["plan_id"], plan["token"], "确认删除")
    job_id = snap["id"]
    print("\n[应用] job_id=%s，等待后台作业…" % job_id)
    job = None
    for _ in range(80):
        job = mod._runner.get(job_id)
        if job["state"] in ("done", "error", "cancelled"):
            break
        time.sleep(0.3)
    assert job["state"] == "done", "作业未完成：%s" % job
    res = job["result"]
    print("[应用] 成功=%d 失败=%d 跳过=%d" % (res["ok"], res["fail"], res["skipped"]))
    assert res["fail"] == 0 and res["skipped"] == 0

    # 4) 回收站记录 + 字节数校验
    records = [r for r in mod.list_trash() if r["src"].startswith(str(FIX))]
    assert len(records) == plan["total"], "回收站记录数 %d != 计划 %d" % (len(records), plan["total"])
    size_map = {it["path"]: it["size"] for it in plan["items"]}
    for rec in records:
        assert rec["size"] == size_map[rec["src"]], "字节数不一致：%s" % rec["src"]
        trash_path = Path(rec["trash"])
        assert trash_path.exists(), "回收站文件不存在：%s" % rec["trash"]
        if not rec["is_dir"]:
            assert trash_path.stat().st_size == rec["size"]
    print("[PASS] 回收站 %d 条记录，文件名与字节数与预览一致" % len(records))

    # 原位置应已清空（文件已被移走）
    moved_files = snapshot_files()
    assert len(moved_files) == 0, "移走后夹具仍残留文件：%s" % list(moved_files)
    print("[PASS] 应用后原位置文件均已移入回收站")

    # 5) 逐条 restore：文件名 + 字节数还原校验
    for rec in records:
        out = mod.restore_trash(rec["id"])
        assert out["ok"], out
        p = Path(rec["src"])
        assert p.exists(), "恢复后原路径不存在：%s" % rec["src"]
        if not rec["is_dir"]:
            assert p.stat().st_size == rec["size"], "恢复后字节数不一致：%s" % rec["src"]
    restored_files = snapshot_files()
    assert restored_files == before_files, "还原后文件集合/字节数与初始不一致"
    print("[PASS] 全部记录已原样还原：%d 个文件，文件名与字节数与初始一致" % len(restored_files))

    # 自检收尾：把已还原的记录从回收站索引清掉，不留自检残留
    for rec in records:
        out = mod.purge_trash(rec["id"])
        assert out["ok"], out
    print("[PASS] 已还原记录已从回收站索引清除")

    # 6) 彻底删除前置条件校验
    plan2 = mod.build_plan(str(FIX), {"list_file": ""}, 2000)
    cases = [
        ("错误确认文本", plan2["plan_id"], plan2["token"], "彻底删除X", True, False),
        ("未勾选二次确认", plan2["plan_id"], plan2["token"], "彻底删除", False, False),
        ("未先 /apply", plan2["plan_id"], plan2["token"], "彻底删除", True, False),
    ]
    for label, pid, tok, confirm, hard, force in cases:
        try:
            mod.purge_plan(pid, tok, confirm, hard, force)
            print("[FAIL] %s 未被拦截" % label)
        except ValueError as e:
            print("[PASS] %s 被拦截：%s" % (label, e))

    # force=true 允许跳过 apply 前置（仅本次自检语境）
    purged = mod.purge_plan(plan2["plan_id"], plan2["token"], "彻底删除", True, True)
    print("[信息] force=true 彻底删除返回：purged=%d" % purged["purged"])

    # 7) 危险目录 / 盘符根拦截
    for bad in ["C:\\", "D:\\", "C:\\Windows", ""]:
        try:
            mod.build_plan(bad, {})
            print("[FAIL] 危险目标未拦截：%r" % bad)
        except ValueError as e:
            print("[PASS] 危险目标被拦截 %r：%s" % (bad, e))

    # 8) 环境信息
    env = mod.env_info()
    print("\n[环境] 回收站路径=%s" % env["trash_dir"])
    print("[环境] 回收站占用=%s（%d 条）" % (env["trash_used_human"], env["trash_count"]))
    print("[环境] 跳过目录=%s" % ", ".join(env["skipped_dirs"][:8]))

    # 9) 审计落盘
    audit = mod.tb.audit_tail(limit=50)
    acts = [a for a in audit if a.get("plugin") == "toolbox-clean"]
    print("[审计] toolbox-clean 最近记录 %d 条：%s" % (len(acts), [a["action"] for a in acts]))
    assert any(a["action"] == "apply" for a in acts), "缺少 apply 审计记录"

    # 清理自检夹具（回收站记录已 restored，不影响其余数据）
    shutil.rmtree(FIX, ignore_errors=True)
    print("\n== 自检通过：preview → 错误 confirm 拒绝 → 回收站 → restore 校验，全部符合预期 ==")


if __name__ == "__main__":
    main()
