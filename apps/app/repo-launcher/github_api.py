# -*- coding: utf-8 -*-
"""GitHub REST API 封装（仅使用 Python 标准库）。

负责：校验 Token、查询仓库、创建仓库、列出组织。
所有网络错误都会转换成 GitHubError，便于上层统一展示。
"""

import json
import urllib.error
import urllib.parse
import urllib.request

API_BASE = "https://api.github.com"
TIMEOUT = 30


class GitHubError(Exception):
    """GitHub API 调用失败。"""


def _request(method, path, token, data=None):
    url = API_BASE + path
    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": "Bearer " + token,
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "RepoLauncher/1.0",
    }
    body = None
    if data is not None:
        body = json.dumps(data).encode("utf-8")
        headers["Content-Type"] = "application/json"

    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw) if raw else None
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        message = raw
        try:
            obj = json.loads(raw)
            message = obj.get("message", raw)
            errors = obj.get("errors")
            if errors:
                details = [e.get("message", str(e)) for e in errors]
                message = message + " - " + "; ".join(details)
        except Exception:
            pass
        raise GitHubError("GitHub API %s %s 失败 (HTTP %s): %s"
                          % (method, path, exc.code, message))
    except urllib.error.URLError as exc:
        raise GitHubError("无法连接 GitHub API，请检查网络: %s" % exc.reason)
    except Exception as exc:  # noqa: BLE001
        raise GitHubError("GitHub API 请求异常: %s" % exc)


def verify_token(token):
    """校验 Token 是否有效，返回当前登录用户信息。"""
    user = _request("GET", "/user", token)
    return {
        "login": user.get("login", ""),
        "name": user.get("name") or user.get("login", ""),
        "avatar_url": user.get("avatar_url", ""),
    }


def list_orgs(token):
    """列出 Token 可访问的组织（用于 owner 下拉框）。"""
    orgs = _request("GET", "/user/orgs?per_page=100", token) or []
    return [o.get("login", "") for o in orgs if o.get("login")]


def get_repo(token, owner, repo):
    """仓库存在则返回其信息，不存在返回 None。"""
    path = "/repos/%s/%s" % (urllib.parse.quote(owner), urllib.parse.quote(repo))
    try:
        return _request("GET", path, token)
    except GitHubError as exc:
        if "HTTP 404" in str(exc):
            return None
        raise


def create_repo(token, name, private, owner=None, login=None):
    """创建仓库。owner 为个人时走 /user/repos，为组织时走 /orgs/{org}/repos。"""
    payload = {
        "name": name,
        "private": bool(private),
        "description": "Created by RepoLauncher",
        "auto_init": False,
    }
    if owner and login and owner != login:
        path = "/orgs/%s/repos" % urllib.parse.quote(owner)
    else:
        path = "/user/repos"
    return _request("POST", path, token, payload)
