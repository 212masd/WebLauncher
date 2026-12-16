# -*- coding: utf-8 -*-
"""Git 操作封装：把一个目录初始化为仓库并推送到 GitHub。"""

import os
import subprocess

import github_api


class PushError(Exception):
    """推送流程中任一环节失败。"""


def _mask(text, secrets):
    """把敏感字符串（Token）替换成 ******，避免写进日志。"""
    for secret in secrets:
        if secret:
            text = text.replace(secret, "******")
    return text


def run_git(args, cwd, log, secrets=None):
    """执行一条 git 命令并实时记录输出。"""
    secrets = secrets or []
    log("$ git " + _mask(" ".join(args), secrets))
    try:
        proc = subprocess.run(
            ["git"] + args,
            cwd=cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except FileNotFoundError:
        raise PushError("未找到 git 命令，请先安装 Git 并确保它在 PATH 中")

    out = _mask(proc.stdout.strip(), secrets)
    err = _mask(proc.stderr.strip(), secrets)
    if out:
        log(out)
    if err:
        log(err)
    if proc.returncode != 0:
        raise PushError("git %s 执行失败（退出码 %s）" % (args[0], proc.returncode))
    return out


def _has_commit(cwd, log, secrets):
    proc = subprocess.run(
        ["git", "rev-parse", "--verify", "HEAD"],
        cwd=cwd, capture_output=True, text=True,
        encoding="utf-8", errors="replace",
    )
    return proc.returncode == 0


def is_git_repo(directory):
    return os.path.isdir(os.path.join(directory, ".git"))


def publish(directory, token, owner, repo, private, commit_message,
            branch, git_name, git_email, log):
    """完整流程：初始化 -> 配置 -> 关联远端 -> 提交 -> 推送。

    :param directory: 目标目录绝对路径
    :param token: GitHub Personal Access Token
    :param owner: 仓库所有者（个人或组织）
    :param repo: 仓库名
    :param private: 是否私有仓库
    :param commit_message: 提交信息
    :param branch: 分支名
    :param git_name: git user.name（可空，使用全局配置）
    :param git_email: git user.email（可空，使用全局配置）
    :param log: 回调函数，接收一行日志字符串
    """
    secrets = [token]
    directory = os.path.abspath(directory)

    if not os.path.isdir(directory):
        raise PushError("目录不存在或不是文件夹: " + directory)
    log("目标目录: " + directory)

    # 1. 初始化仓库
    if is_git_repo(directory):
        log("检测到已是 Git 仓库，跳过初始化。")
    else:
        log("正在初始化 Git 仓库 ...")
        run_git(["init"], directory, log, secrets)

    # 2. 配置提交身份
    if git_name:
        run_git(["config", "user.name", git_name], directory, log, secrets)
    if git_email:
        run_git(["config", "user.email", git_email], directory, log, secrets)

    # 3. 校验 Token 并确认/创建远端仓库
    log("正在校验 GitHub Token ...")
    user = github_api.verify_token(token)
    log("Token 有效，当前用户: " + user["login"])

    existing = github_api.get_repo(token, owner, repo)
    if existing is None:
        log("GitHub 上不存在 %s/%s，正在创建%s仓库 ..."
            % (owner, repo, "私有" if private else "公开"))
        github_api.create_repo(token, repo, private, owner, user["login"])
        log("仓库创建成功: https://github.com/%s/%s" % (owner, repo))
    else:
        log("仓库已存在，将直接推送: https://github.com/%s/%s" % (owner, repo))

    # 4. 关联远端（临时把 Token 放进 URL 用于推送，完成后清除）
    remote_with_token = "https://%s@github.com/%s/%s.git" % (token, owner, repo)
    remote_clean = "https://github.com/%s/%s.git" % (owner, repo)
    remotes = run_git(["remote"], directory, log, secrets)
    if "origin" in remotes.split():
        run_git(["remote", "set-url", "origin", remote_with_token], directory, log, secrets)
    else:
        run_git(["remote", "add", "origin", remote_with_token], directory, log, secrets)

    try:
        # 5. 提交变更
        status = run_git(["status", "--porcelain"], directory, log, secrets)
        has_commit = _has_commit(directory, log, secrets)
        if status:
            run_git(["add", "-A"], directory, log, secrets)
            run_git(["commit", "-m", commit_message or "Initial commit"], directory, log, secrets)
        elif not has_commit:
            log("目录中没有可提交的文件，创建一个空初始提交以便推送。")
            run_git(["commit", "--allow-empty", "-m", commit_message or "Initial commit"],
                    directory, log, secrets)
        else:
            log("没有新的变更需要提交。")

        # 6. 设置分支并推送
        run_git(["branch", "-M", branch], directory, log, secrets)
        log("正在推送到 GitHub（可能需要几秒）...")
        run_git(["push", "-u", "origin", branch], directory, log, secrets)
    finally:
        # 7. 清除远端 URL 中的 Token，避免明文保存在 .git/config
        run_git(["remote", "set-url", "origin", remote_clean], directory, log, secrets)
        log("已清除远端地址中的 Token，本地配置安全。")

    log("完成！仓库地址: https://github.com/%s/%s" % (owner, repo))
    return {
        "url": "https://github.com/%s/%s" % (owner, repo),
        "owner": owner,
        "repo": repo,
    }
