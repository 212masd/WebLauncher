"""应用管家 · SQLite 数据层

把原来写死在 config.json 的 apps[] 迁到嵌入式数据库：
- 真正的 CRUD（事务 / 索引 / 分页 / 排序 / 多条件筛选）
- 软删除 + 恢复 + 回收站
- 使用统计（启动次数、最近启动）、评分、标签、收藏
- 全量审计（谁在什么时候改了什么）

零外部依赖：只用 Python 标准库 sqlite3。config.json 保留为「服务设置 + 兼容旧版」，
新插件的增删改查不再直接写它。
"""
from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import datetime
from pathlib import Path

# ------------------------------------------------------------------ 路径
try:
    from weblauncher.config import BASE_DIR, load_config
except Exception:  # 自检时从 apps/ 直接跑
    BASE_DIR = Path(__file__).resolve().parents[2]
    def load_config():
        return json.loads((BASE_DIR / "config.json").read_text(encoding="utf-8"))

DATA_DIR = BASE_DIR / "data" / "appmanager"
DB_PATH = DATA_DIR / "apps.db"

FIELDS = ("id", "name", "root", "dir", "exe", "kind", "category", "icon",
          "enabled", "custom", "pinned", "tags", "rating", "play_count",
          "last_launched", "notes", "deleted", "created_at", "updated_at")
LIST_FIELDS = ("id", "name", "root", "dir", "exe", "kind", "category", "icon",
               "enabled", "custom", "pinned", "tags", "rating", "play_count",
               "last_launched", "notes", "updated_at")

_LOCK = threading.RLock()
_CONN: sqlite3.Connection | None = None


def now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def connect() -> sqlite3.Connection:
    """单例连接（check_same_thread=False + RLock），供 FastAPI 线程池安全共享。"""
    global _CONN
    with _LOCK:
        if _CONN is None:
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            _CONN = sqlite3.connect(str(DB_PATH), check_same_thread=False, timeout=15)
            _CONN.row_factory = sqlite3.Row
            _CONN.execute("PRAGMA journal_mode=WAL")
            _CONN.execute("PRAGMA foreign_keys=ON")
            _init_schema(_CONN)
        return _CONN


def _init_schema(c: sqlite3.Connection) -> None:
    c.executescript("""
    CREATE TABLE IF NOT EXISTS apps (
        id            TEXT PRIMARY KEY,
        name          TEXT NOT NULL,
        root          TEXT DEFAULT '',
        dir           TEXT DEFAULT '',
        exe           TEXT DEFAULT '',
        kind          TEXT DEFAULT 'exe',
        category      TEXT DEFAULT '其他',
        icon          TEXT DEFAULT '',
        enabled       INTEGER DEFAULT 1,
        custom        INTEGER DEFAULT 0,
        pinned        INTEGER DEFAULT 0,
        tags          TEXT DEFAULT '[]',
        rating        INTEGER DEFAULT 0,
        play_count    INTEGER DEFAULT 0,
        last_launched TEXT DEFAULT '',
        notes         TEXT DEFAULT '',
        deleted       INTEGER DEFAULT 0,
        created_at    TEXT,
        updated_at    TEXT
    );
    CREATE INDEX IF NOT EXISTS idx_apps_category ON apps(category);
    CREATE INDEX IF NOT EXISTS idx_apps_name ON apps(name);
    CREATE INDEX IF NOT EXISTS idx_apps_deleted ON apps(deleted);
    CREATE INDEX IF NOT EXISTS idx_apps_play ON apps(play_count DESC);
    CREATE TABLE IF NOT EXISTS audit (
        id      INTEGER PRIMARY KEY AUTOINCREMENT,
        ts      TEXT,
        action  TEXT,
        app_id  TEXT,
        detail  TEXT
    );
    CREATE TABLE IF NOT EXISTS meta (
        key   TEXT PRIMARY KEY,
        value TEXT
    );
    """)
    c.commit()


def _row(row: sqlite3.Row) -> dict:
    d = {k: row[k] for k in row.keys()}
    for k in ("enabled", "custom", "pinned", "deleted"):
        d[k] = bool(d.get(k))
    for k in ("rating", "play_count"):
        d[k] = int(d.get(k) or 0)
    try:
        d["tags"] = json.loads(d.get("tags") or "[]")
    except Exception:
        d["tags"] = []
    return d


def audit(action: str, app_id: str = "", **detail) -> None:
    """审计永不抛异常，避免影响主流程。"""
    try:
        with _LOCK:
            c = connect()
            c.execute("INSERT INTO audit(ts, action, app_id, detail) VALUES(?,?,?,?)",
                      (now_str(), action, app_id,
                       json.dumps(detail, ensure_ascii=False, default=str)))
            c.commit()
    except Exception:
        pass


# ------------------------------------------------------------------ 查询
def list_apps(q: str = "", category: str = "", kind: str = "", tag: str = "",
              enabled: str = "", pinned: str = "", sort: str = "updated_at", order: str = "desc",
              page: int = 1, page_size: int = 24, include_deleted: bool = False) -> dict:
    """多条件筛选 + 排序 + 分页。革新原 api_apps：原来是整表返回 + 单关键字过滤。"""
    where, args = [], []
    if not include_deleted:
        where.append("deleted = 0")
    if q:
        where.append("(LOWER(name) LIKE ? OR LOWER(exe) LIKE ? OR LOWER(notes) LIKE ?)")
        kw = "%" + q.lower() + "%"
        args += [kw, kw, kw]
    if category:
        where.append("category = ?")
        args.append(category)
    if kind:
        where.append("kind = ?")
        args.append(kind)
    if enabled in ("1", "0", 1, 0):
        where.append("enabled = ?")
        args.append(1 if str(enabled) == "1" else 0)
    if pinned in ("1", "0", 1, 0):
        where.append("pinned = ?")
        args.append(1 if str(pinned) == "1" else 0)
    if tag:
        where.append("tags LIKE ?")
        args.append('%' + tag + '%')
    clause = (" WHERE " + " AND ".join(where)) if where else ""

    allowed = {"updated_at", "created_at", "name", "category", "play_count", "rating"}
    sort = sort if sort in allowed else "updated_at"
    order = "ASC" if str(order).lower() == "asc" else "DESC"
    page = max(1, int(page or 1))
    page_size = max(1, min(int(page_size or 24), 200))
    offset = (page - 1) * page_size

    with _LOCK:
        c = connect()
        total = c.execute("SELECT COUNT(*) FROM apps" + clause, args).fetchone()[0]
        rows = c.execute(
            "SELECT %s FROM apps%s ORDER BY %s %s LIMIT ? OFFSET ?" % (
                ", ".join(LIST_FIELDS), clause, sort, order),
            args + [page_size, offset]).fetchall()
    return {"items": [_row(r) for r in rows], "total": total, "page": page,
            "page_size": page_size, "pages": (total + page_size - 1) // page_size}


def get_app(app_id: str, include_deleted: bool = True) -> dict | None:
    with _LOCK:
        row = connect().execute("SELECT * FROM apps WHERE id=?", (app_id,)).fetchone()
    if not row:
        return None
    d = _row(row)
    if d["deleted"] and not include_deleted:
        return None
    return d


def create_app(data: dict) -> dict:
    """革新原 api_app_create：自动生成 id、时间戳、标签规范化、审计。"""
    app_id = str(data.get("id") or "").strip() or (uuid.uuid4().hex[:10])
    ts = now_str()
    values = {
        "id": app_id, "name": str(data.get("name") or "").strip() or "未命名",
        "root": str(data.get("root") or ""), "dir": str(data.get("dir") or ""),
        "exe": str(data.get("exe") or ""), "kind": str(data.get("kind") or "exe"),
        "category": str(data.get("category") or "其他"), "icon": str(data.get("icon") or ""),
        "enabled": int(bool(data.get("enabled", 1))), "custom": int(bool(data.get("custom", 0))),
        "pinned": int(bool(data.get("pinned", 0))),
        "tags": json.dumps(_norm_tags(data.get("tags")), ensure_ascii=False),
        "rating": max(0, min(5, int(data.get("rating") or 0))),
        "play_count": 0, "last_launched": "", "notes": str(data.get("notes") or ""),
        "deleted": 0, "created_at": ts, "updated_at": ts,
    }
    with _LOCK:
        c = connect()
        exists = c.execute("SELECT 1 FROM apps WHERE id=?", (app_id,)).fetchone()
        if exists:
            raise ValueError("ID 已存在：%s" % app_id)
        c.execute("INSERT INTO apps (%s) VALUES (%s)" % (
            ",".join(values), ",".join("?" * len(values))), list(values.values()))
        c.commit()
    audit("create", app_id, name=values["name"])
    return get_app(app_id)


def update_app(app_id: str, patch: dict) -> dict | None:
    """革新原 api_app_patch：只改传入字段、事务更新、自动 updated_at。"""
    allowed = {"name", "root", "dir", "exe", "kind", "category", "icon", "enabled",
               "custom", "pinned", "rating", "notes"}
    sets, args = [], []
    for k, v in patch.items():
        if k not in allowed:
            continue
        if k in ("enabled", "custom", "pinned"):
            v = int(bool(v))
        elif k == "rating":
            v = max(0, min(5, int(v or 0)))
        else:
            v = str(v or "")
        sets.append("%s=?" % k)
        args.append(v)
    if "tags" in patch:
        sets.append("tags=?")
        args.append(json.dumps(_norm_tags(patch["tags"]), ensure_ascii=False))
    if not sets:
        return get_app(app_id)
    sets.append("updated_at=?")
    args.append(now_str())
    args.append(app_id)
    with _LOCK:
        c = connect()
        if not c.execute("SELECT 1 FROM apps WHERE id=?", (app_id,)).fetchone():
            return None
        c.execute("UPDATE apps SET %s WHERE id=?" % ",".join(sets), args)
        c.commit()
    audit("update", app_id, fields=list(patch.keys()))
    return get_app(app_id)


def soft_delete(app_id: str) -> bool:
    with _LOCK:
        c = connect()
        cur = c.execute("UPDATE apps SET deleted=1, updated_at=? WHERE id=? AND deleted=0",
                        (now_str(), app_id))
        c.commit()
    ok = cur.rowcount > 0
    if ok:
        audit("delete", app_id, mode="soft")
    return ok


def restore_app(app_id: str) -> bool:
    with _LOCK:
        c = connect()
        cur = c.execute("UPDATE apps SET deleted=0, updated_at=? WHERE id=? AND deleted=1",
                        (now_str(), app_id))
        c.commit()
    ok = cur.rowcount > 0
    if ok:
        audit("restore", app_id)
    return ok


def purge_app(app_id: str) -> bool:
    with _LOCK:
        c = connect()
        cur = c.execute("DELETE FROM apps WHERE id=?", (app_id,))
        c.commit()
    ok = cur.rowcount > 0
    if ok:
        audit("purge", app_id, mode="hard")
    return ok


def record_launch(app_id: str) -> dict | None:
    """启动后原子 +1 并记录最近启动时间（原宿主没有使用统计）。"""
    ts = now_str()
    with _LOCK:
        c = connect()
        cur = c.execute("UPDATE apps SET play_count=play_count+1, last_launched=?, "
                        "updated_at=? WHERE id=? AND deleted=0", (ts, ts, app_id))
        c.commit()
    if cur.rowcount:
        audit("launch", app_id, ts=ts)
    return get_app(app_id)


def toggle_field(app_id: str, field: str) -> dict | None:
    if field not in ("enabled", "pinned"):
        raise ValueError("only enabled / pinned can be toggled")
    with _LOCK:
        c = connect()
        row = c.execute("SELECT %s FROM apps WHERE id=?" % field, (app_id,)).fetchone()
        if not row:
            return None
        new = 0 if row[0] else 1
        c.execute("UPDATE apps SET %s=?, updated_at=? WHERE id=?" % field,
                  (new, now_str(), app_id))
        c.commit()
    audit("toggle", app_id, field=field, value=new)
    return get_app(app_id)


def stats() -> dict:
    """革新：分类分布、收藏/启用数、热门应用、最近更新。"""
    with _LOCK:
        c = connect()
        total = c.execute("SELECT COUNT(*) FROM apps WHERE deleted=0").fetchone()[0]
        cats = [dict(r) for r in c.execute(
            "SELECT category, COUNT(*) n FROM apps WHERE deleted=0 "
            "GROUP BY category ORDER BY n DESC")]
        hot = [_row(r) for r in c.execute(
            "SELECT %s FROM apps WHERE deleted=0 ORDER BY play_count DESC LIMIT 8"
            % ",".join(LIST_FIELDS))]
        recent = [_row(r) for r in c.execute(
            "SELECT %s FROM apps WHERE deleted=0 ORDER BY updated_at DESC LIMIT 8"
            % ",".join(LIST_FIELDS))]
        extra = c.execute("SELECT "
            "SUM(enabled) enabled, SUM(pinned) pinned, SUM(play_count) launches, "
            "SUM(CASE WHEN last_launched<>'' THEN 1 ELSE 0 END) ever_launched "
            "FROM apps WHERE deleted=0").fetchone()
        trash = c.execute("SELECT COUNT(*) FROM apps WHERE deleted=1").fetchone()[0]
    return {"total": total, "categories": cats, "hot": hot, "recent": recent,
            "enabled": extra["enabled"] or 0, "pinned": extra["pinned"] or 0,
            "launches": extra["launches"] or 0,
            "ever_launched": extra["ever_launched"] or 0, "trash": trash}


def audit_list(limit: int = 50, action: str = "") -> list:
    with _LOCK:
        c = connect()
        if action:
            rows = c.execute("SELECT * FROM audit WHERE action=? ORDER BY id DESC LIMIT ?",
                             (action, limit)).fetchall()
        else:
            rows = c.execute("SELECT * FROM audit ORDER BY id DESC LIMIT ?",
                             (limit,)).fetchall()
    return [dict(r) for r in rows]


def meta_get(key: str, default: str = "") -> str:
    with _LOCK:
        row = connect().execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row[0] if row else default


def meta_set(key: str, value: str) -> None:
    with _LOCK:
        c = connect()
        c.execute("INSERT INTO meta(key,value) VALUES(?,?) "
                  "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))
        c.commit()


# ------------------------------------------------------------------ 迁移 / 导入导出
def _norm_tags(value) -> list:
    if isinstance(value, (list, tuple, set)):
        items = value
    else:
        items = str(value or "").replace("，", ",").split(",")
    out, seen = [], set()
    for t in items:
        t = str(t).strip()
        if t and t not in seen:
            seen.add(t)
            out.append(t)
    return out[:20]


def migrate_from_config() -> dict:
    """把 config.json 的 apps[] 迁入 SQLite；按 id 幂等，不覆盖已改过的数据。"""
    cfg = load_config()
    source = cfg.get("apps", [])
    added, skipped = 0, 0
    with _LOCK:
        c = connect()
        for a in source:
            aid = str(a.get("id") or uuid.uuid4().hex[:10])
            if c.execute("SELECT 1 FROM apps WHERE id=?", (aid,)).fetchone():
                skipped += 1
                continue
            c.execute("INSERT INTO apps (%s) VALUES (%s)" % (
                ",".join(FIELDS), ",".join("?" * len(FIELDS))), (
                aid, str(a.get("name") or "未命名"), str(a.get("root") or ""),
                str(a.get("dir") or ""), str(a.get("exe") or ""),
                str(a.get("kind") or "exe"), str(a.get("category") or "其他"),
                str(a.get("icon") or ""), int(bool(a.get("enabled", 1))),
                int(bool(a.get("custom", 0))), 0, "[]", 0, 0, "", "", 0,
                now_str(), now_str()))
            added += 1
        c.commit()
    meta_set("last_migration", now_str())
    meta_set("migration_source_count", str(len(source)))
    audit("migrate", "", added=added, skipped=skipped)
    return {"source": len(source), "added": added, "skipped": skipped,
            "total": stats()["total"], "at": meta_get("last_migration")}


def export_apps(include_deleted: bool = False) -> list:
    with _LOCK:
        rows = connect().execute("SELECT * FROM apps%s ORDER BY name" % (
            "" if include_deleted else " WHERE deleted=0")).fetchall()
    return [_row(r) for r in rows]


def import_apps(items: list) -> dict:
    """批量导入：已存在 id 则跳过，不覆盖；返回成功/跳过/失败数。"""
    added = skipped = failed = 0
    for a in items:
        if not isinstance(a, dict) or not str(a.get("name") or "").strip():
            failed += 1
            continue
        try:
            create_app(a)
            added += 1
        except ValueError:
            skipped += 1
        except Exception:
            failed += 1
    audit("import", "", added=added, skipped=skipped, failed=failed)
    return {"added": added, "skipped": skipped, "failed": failed,
            "total": stats()["total"]}


if __name__ == "__main__":
    print("DB:", DB_PATH)
    print("schema tables:", [r[0] for r in connect().execute(
        "SELECT name FROM sqlite_master WHERE type='table'")])
    print("stats:", stats())
