"""Install a self-contained Git hook for this WeaveDesk community clone."""
import hashlib
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import guard

LEGACY_HASHES = {
    "1604023feaf3d708fe133d70c760a96bfaeefabace27a9f25e10144d6576b7a5",
    "e063c2291ab1c285d7a3023aef1b0f52f58a463da30047e6d7ce7ec8c655a15b",
}
HEADER = b"#!/bin/sh\n# WeaveDesk community pre-push v1\n"


def git(*args):
    return subprocess.check_output(["git", "-C", str(HERE), *args]).decode("utf-8").strip()


def hook_path():
    root = Path(git("rev-parse", "--show-toplevel")).resolve()
    urls = git("remote", "get-url", "--push", "--all", "origin").splitlines()
    if len(urls) != 1 or urls[0] not in guard.DESTINATIONS:
        raise ValueError("origin 必须只有一个指向 WeaveDesk 社区仓的推送地址。")
    if git("rev-parse", "--is-shallow-repository") != "false":
        raise ValueError("请使用完整克隆。")
    git("merge-base", "--is-ancestor", guard.BASE, "HEAD")
    common = Path(git("rev-parse", "--path-format=absolute", "--git-common-dir")).resolve()
    hook = Path(git("rev-parse", "--path-format=absolute", "--git-path", "hooks/pre-push"))
    if not HERE.is_relative_to(root) or hook.parent != common / "hooks" or hook.parent.is_symlink():
        raise ValueError("检测到自定义钩子目录，请先核对 hooksPath 和目录链接。")
    if hook.is_symlink() or (hook.exists() and not hook.is_file()):
        raise ValueError("已有钩子不是普通文件，已保留。")
    return hook


def hook_bytes():
    # Git for Windows runs /bin/sh via Git Bash. Pin the installer interpreter
    # so GUI clients need neither a python3 alias nor the terminal's PATH.
    python = Path(sys.executable).resolve().as_posix()
    if any(char in python for char in "\r\n"):
        raise ValueError("Python 路径含换行。")
    command = f"""'''exec' {shlex.quote(python)} -I -B -X utf8 "$0" "$@"
' '''
"""
    body = (HERE / "guard.py").read_text(encoding="utf-8")
    return HEADER + (command + body).encode("utf-8")


def verify(directory=None):
    command = ["git", "-C", str(HERE)]
    if directory is not None:
        command.extend(["-c", f"core.hooksPath={directory}"])
    probe = subprocess.run(
        command + ["hook", "run", "pre-push", "--", "origin", "invalid-test-target"],
        stdin=subprocess.DEVNULL, capture_output=True,
    )
    if probe.returncode != 1 or b"[WeaveDesk]" not in probe.stderr:
        raise ValueError("Git 钩子自检失败，请检查 Git 版本、Python 路径及执行权限。")


def install():
    hook = hook_path()
    desired = hook_bytes()
    previous = hook.read_bytes() if hook.exists() else None
    if previous == desired and os.access(hook, os.X_OK):
        print("已安装，无需重复写入。")
    else:
        if previous is not None and previous != desired and hashlib.sha256(previous).hexdigest() not in LEGACY_HASHES:
            raise ValueError(f"已存在其他版本或自定义钩子，请先人工核对，已保留 {hook}")
        hook.parent.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=hook.parent) as directory:
            stage = Path(directory) / "pre-push"
            stage.write_bytes(desired)
            stage.chmod(0o755)
            compile(desired, str(stage), "exec")
            verify(directory)
            if hook.is_symlink() or (hook.read_bytes() if hook.exists() else None) != previous:
                raise ValueError("安装期间钩子已改变，请重新核对。")
            os.replace(stage, hook)
    print(f"钩子位置 {hook}")
    verify()
    print("安装验证通过。Git 已拒绝虚构目标，全程离线。")


if __name__ == "__main__":
    try:
        install()
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(f"安装未通过：{error}")
