#!/usr/bin/env python3
"""Local WeaveDesk community push gate. Install outside the worktree."""
import os
import re
import subprocess
import sys

PUBLIC = "zhitao050213-creator/weavedesk"
DESTINATIONS = {prefix + PUBLIC + suffix
                for prefix in ("https://github.com/", "git@github.com:", "ssh://git@github.com/")
                for suffix in ("", ".git")}
BASE = "7418a4da5cb041bcd63e02c813d03c7857ba211c"
ZERO = "0" * len(BASE)
PRIVATE_PARTS = {"pro", "weavedesk-pro", "enterprise", "billing", "commercial",
                 "proprietary", "private", ".local-memory", ".memory", "私人原话",
                 "问答关联", "内部评测", "商业版", "闭源", "sync_config.json"}
MARKER = re.compile(rb"weavedesk[-_ ](private|pro[-_ ]only)|proprietary[-_ ]only|weavedesk[_]pro|weavedesk[-]pro/", re.I)


def stop(reason):
    sys.exit("[WeaveDesk] 已拦截推送：" + reason)


def git(*args):
    return subprocess.check_output(["git", "--no-replace-objects", *args])


def check_history(tip):
    if git("rev-parse", "--is-shallow-repository").strip() != b"false":
        stop("浅克隆无法完整检查历史。")
    if git("merge-base", BASE, tip).strip().decode() != BASE:
        stop("待推历史未基于已核实的社区版基线。")
    commits = git("rev-list", tip, "^" + BASE).decode().splitlines()
    for commit in commits:
        if MARKER.search(git("cat-file", "commit", commit)):
            stop(f"{commit[:12]} 的提交信息含私有标记。")
        paths = git("ls-tree", "-r", "-z", "--name-only", commit)
        for path in paths.split(b"\0"):
            parts = os.fsdecode(path).casefold().split("/")
            name = parts[-1]
            if (PRIVATE_PARTS.intersection(parts) or name.startswith(("weavedesk-pro.", "pro_", "weavedesk" + "_pro"))
                    or name == ".env"
                    or name.startswith(".env.") and name not in (".env.example", ".env.sample")
                    or name.endswith((".sqlite", ".sqlite-wal", ".sqlite-shm", ".pem", ".key", ".pro.py", ".pro.js"))):
                stop(f"{commit[:12]} 含受限路径 {os.fsdecode(path)!r}。")
        result = subprocess.run(["git", "--no-replace-objects", "grep", "-aliE",
                                 MARKER.pattern.decode(), commit, "--"], stdout=subprocess.DEVNULL)
        if result.returncode == 0:
            stop(f"{commit[:12]} 文件含私有标记。")
        if result.returncode != 1:
            stop("无法完成内容检查。")


def main():
    if len(sys.argv) != 3 or sys.argv[2] not in DESTINATIONS:
        stop("目标必须为指定的 GitHub 社区仓。")
    updates = sys.stdin.buffer.read().splitlines()
    if not updates:
        return
    if len(updates) != 1:
        stop("每次仅允许一个分支或标签。")
    source, new, ref, old = updates[0].decode().split()
    if not ref.startswith(("refs/heads/", "refs/tags/")) or new == ZERO:
        stop("拒绝删除或非分支、非标签引用。")
    if PRIVATE_PARTS.intersection(ref.casefold().split("/")) or MARKER.search(ref.encode()):
        stop("拒绝发布私有引用。")
    if not all(re.fullmatch("[0-9a-f]{40}", oid) for oid in (old, new)):
        stop("提交号无效。")
    tip = git("rev-parse", "--verify", new + "^{commit}").strip().decode()
    if ref.startswith("refs/tags/"):
        if old != ZERO:
            stop("拒绝覆盖已有标签。")
        if new != tip and MARKER.search(git("cat-file", "tag", new)):
            stop("标签含私有标记。")
    elif old != ZERO and git("merge-base", old, tip).strip().decode() != old:
        stop("拒绝非快进推送。")
    check_history(tip)
    expected = f"{ref}@{old}..{new}"
    if os.environ.get("WEAVEDESK_REVIEWED_PUSH") != expected:
        stop("缺少与本次目标和提交完全匹配的单次审核。请按 AGENTS.md 核对授权及全部待推历史。")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        stop(f"校验失败，暂缓外发（{type(error).__name__}）。")
