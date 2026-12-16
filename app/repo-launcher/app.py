# -*- coding: utf-8 -*-
"""RepoLauncher - 局域网 Web 工具：给一个目录，自动初始化 Git 仓库并推送到 GitHub。

启动：python app.py
然后同一局域网内访问 http://<本机IP>:8000
"""

import functools
import json
import os
import secrets
import string
import sys
import threading
import traceback
import uuid

from flask import Flask, jsonify, render_template, request, Response, redirect, session, url_for

import git_manager
import github_api

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(BASE_DIR, "config.json")


def load_config():
    defaults = {
        "host": "0.0.0.0",
        "port": 8000,
        "password": "",
        "secret_key": "",
        "default_branch": "main",
        "git_user_name": "",
        "git_user_email": "",
    }
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as fh:
                defaults.update(json.load(fh))
        except Exception as exc:  # noqa: BLE001
            print("[警告] 读取 config.json 失败: %s" % exc)
    return defaults


CONFIG = load_config()

app = Flask(__name__)
# 登录会话签名密钥：可在 config.json 里固定，留空则每次启动随机生成
app.secret_key = CONFIG.get("secret_key") or secrets.token_hex(32)


# ---------------------------------------------------------------------------
# 访问控制：config.json 中 password 非空时启用
# 网页登录（session）为主，同时兼容 Basic Auth，方便脚本调用
# ---------------------------------------------------------------------------
def password_enabled():
    return bool(CONFIG.get("password", ""))


def is_authed():
    if not password_enabled():
        return True
    if session.get("rl_authed"):
        return True
    auth = request.authorization
    if auth and auth.username == "admin" and auth.password == CONFIG.get("password"):
        return True
    return False


def requires_auth(view):
    @functools.wraps(view)
    def wrapper(*args, **kwargs):
        if is_authed():
            return view(*args, **kwargs)
        if request.path.startswith("/api/"):
            return jsonify({"error": "未登录或登录已过期", "login_required": True}), 401
        return redirect(url_for("login", next=request.full_path.rstrip("?") or request.path))
    return wrapper


@app.route("/login", methods=["GET", "POST"])
def login():
    if not password_enabled():
        return redirect(url_for("index"))
    error = None
    next_url = request.values.get("next", "")
    if request.method == "POST":
        if request.form.get("password", "") == CONFIG.get("password"):
            session["rl_authed"] = True
            if not next_url.startswith("/") or next_url.startswith("//"):
                next_url = url_for("index")
            return redirect(next_url)
        error = "密码错误，请重试"
    return render_template("login.html", error=error, next=next_url)


@app.route("/logout")
def logout():
    session.pop("rl_authed", None)
    return redirect(url_for("login"))


# ---------------------------------------------------------------------------
# 后台任务管理：提交推送任务后返回 task_id，前端轮询进度与日志
# ---------------------------------------------------------------------------
_tasks = {}
_tasks_lock = threading.Lock()


def _set_task(task_id, **changes):
    with _tasks_lock:
        _tasks.setdefault(task_id, {}).update(changes)


def _append_log(task_id, line):
    with _tasks_lock:
        task = _tasks.setdefault(task_id, {"logs": []})
        task.setdefault("logs", []).append(str(line))


def _run_push_task(task_id, params):
    def log(line):
        _append_log(task_id, line)

    try:
        _set_task(task_id, status="running")
        log("任务开始 ...")
        result = git_manager.publish(
            directory=params["directory"],
            token=params["token"],
            owner=params["owner"],
            repo=params["repo"],
            private=bool(params.get("private", False)),
            commit_message=params.get("commit_message", "Initial commit"),
            branch=params.get("branch") or "main",
            git_name=params.get("git_name", ""),
            git_email=params.get("git_email", ""),
            log=log,
        )
        _set_task(task_id, status="success", result=result)
    except Exception as exc:  # noqa: BLE001
        log("[错误] " + str(exc))
        log(traceback.format_exc().strip().splitlines()[-1])
        _set_task(task_id, status="error", error=str(exc))


# ---------------------------------------------------------------------------
# 页面与 API
# ---------------------------------------------------------------------------
@app.route("/")
@requires_auth
def index():
    return render_template(
        "index.html",
        default_branch=CONFIG.get("default_branch", "main"),
        git_user_name=CONFIG.get("git_user_name", ""),
        git_user_email=CONFIG.get("git_user_email", ""),
        auth_enabled=password_enabled(),
    )


@app.route("/api/drives")
@requires_auth
def api_drives():
    """列出 Windows 可用盘符。"""
    drives = []
    for letter in string.ascii_uppercase:
        path = letter + ":\\"
        if os.path.exists(path):
            drives.append(path)
    return jsonify({"drives": drives})


SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "AppData"}
MAX_LIST = 500
MAX_SEARCH = 200


def _entry(full, name):
    """构造一个目录条目（区分文件/文件夹，文件附带大小）。"""
    if os.path.isdir(full):
        return {"name": name, "path": full, "type": "dir", "size": 0}
    try:
        size = os.path.getsize(full)
    except OSError:
        size = 0
    return {"name": name, "path": full, "type": "file", "size": size}


@app.route("/api/browse")
@requires_auth
def api_browse():
    """浏览目录：不带 q 列出当前层，带 q 则在当前目录及子目录中按名称搜索。"""
    path = request.args.get("path", "").strip()
    query = request.args.get("q", "").strip().lower()
    if not path:
        return jsonify({"path": "", "parent": None, "entries": []})

    path = os.path.abspath(path)
    if not os.path.isdir(path):
        return jsonify({"error": "目录不存在: " + path}), 400

    parent = os.path.dirname(path.rstrip("\\/"))
    if parent == path:
        parent = None

    entries = []
    try:
        if not query:
            for name in sorted(os.listdir(path)):
                entries.append(_entry(os.path.join(path, name), name))
                if len(entries) >= MAX_LIST:
                    break
        else:
            for root, dirs, files in os.walk(path):
                # 限制深度并跳过常见的巨大/无关目录，避免搜索卡死
                depth = root[len(path):].count(os.sep)
                dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
                if depth >= 5:
                    dirs[:] = []
                for name in sorted(dirs + files):
                    if query in name.lower():
                        entries.append(_entry(os.path.join(root, name), name))
                        if len(entries) >= MAX_SEARCH:
                            break
                if len(entries) >= MAX_SEARCH:
                    break
    except PermissionError:
        if not entries:
            return jsonify({"error": "没有权限访问该目录"}), 403
    except Exception as exc:  # noqa: BLE001
        if not entries:
            return jsonify({"error": str(exc)}), 500

    return jsonify({"path": path, "parent": parent, "entries": entries,
                    "query": query, "count": len(entries)})


@app.route("/api/verify-token", methods=["POST"])
@requires_auth
def api_verify_token():
    data = request.get_json(silent=True) or {}
    token = (data.get("token") or "").strip()
    if not token:
        return jsonify({"error": "请先填写 Token"}), 400
    try:
        user = github_api.verify_token(token)
        try:
            orgs = github_api.list_orgs(token)
        except Exception:  # noqa: BLE001
            orgs = []
        return jsonify({"ok": True, "user": user, "orgs": orgs})
    except github_api.GitHubError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception as exc:  # noqa: BLE001
        return jsonify({"error": str(exc)}), 400


@app.route("/api/check-repo", methods=["POST"])
@requires_auth
def api_check_repo():
    """检查目录是否已初始化 Git（用于 UI 提示）。"""
    data = request.get_json(silent=True) or {}
    directory = (data.get("directory") or "").strip()
    if not directory or not os.path.isdir(directory):
        return jsonify({"exists": False, "is_repo": False})
    return jsonify({"exists": True, "is_repo": git_manager.is_git_repo(directory)})


@app.route("/api/push", methods=["POST"])
@requires_auth
def api_push():
    data = request.get_json(silent=True) or {}
    required = ["directory", "token", "owner", "repo"]
    missing = [k for k in required if not (data.get(k) or "").strip()]
    if missing:
        return jsonify({"error": "缺少必填项: " + ", ".join(missing)}), 400

    if not os.path.isdir(data["directory"].strip()):
        return jsonify({"error": "目录不存在: " + data["directory"]}), 400

    task_id = uuid.uuid4().hex
    _set_task(task_id, status="pending", logs=[], result=None, error=None)
    thread = threading.Thread(target=_run_push_task, args=(task_id, data), daemon=True)
    thread.start()
    return jsonify({"task_id": task_id})


@app.route("/api/task/<task_id>")
@requires_auth
def api_task(task_id):
    with _tasks_lock:
        task = dict(_tasks.get(task_id, {"status": "not_found", "logs": []}))
    return jsonify(task)


@app.route("/api/config")
@requires_auth
def api_config():
    """返回非敏感配置，供前端默认值使用。"""
    return jsonify({
        "default_branch": CONFIG.get("default_branch", "main"),
        "git_user_name": CONFIG.get("git_user_name", ""),
        "git_user_email": CONFIG.get("git_user_email", ""),
        "auth_enabled": password_enabled(),
    })


if __name__ == "__main__":
    host = CONFIG.get("host", "0.0.0.0")
    port = int(CONFIG.get("port", 8000))
    print("=" * 56)
    print(" RepoLauncher 已启动")
    print(" 本机访问:   http://127.0.0.1:%d" % port)
    print(" 局域网访问: http://<本机局域网IP>:%d" % port)
    if password_enabled():
        print(" 访问密码:   已启用（网页登录，密码见 config.json）")
    else:
        print(" 访问密码:   未启用")
    print(" 按 Ctrl+C 停止服务")
    print("=" * 56)
    try:
        app.run(host=host, port=port, threaded=True, use_reloader=False)
    except OSError as exc:
        print("[错误] 启动失败: %s" % exc)
        sys.exit(1)
