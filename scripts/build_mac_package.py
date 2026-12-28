"""Build a clean, zero-dependency macOS double-clickable WeaveDesk.app trial archive.

The generated zip contains:
  - WeaveDesk.app          Standard macOS Application Bundle (double-click to open,
                           no Terminal window, automatic single-instance reuse)
  - 启动织台-Mac.command   One-click quarantine helper & fallback Terminal launcher
  - Mac使用说明.txt        Concise Chinese quick-start guide

Usage (from repository root):
    python -B scripts/build_mac_package.py
    python -B scripts/build_mac_package.py --output /path/to/WeaveDesk-Alpha-0.2-macOS-Local.zip
"""
from __future__ import annotations

import argparse
import plistlib
import stat
from pathlib import Path
import zipfile

ROOT = Path(__file__).resolve().parent.parent
PACKAGE_NAME = 'WeaveDesk-Alpha-0.2-macOS-Local'
APP_BUNDLE_NAME = 'WeaveDesk.app'
APP_PAYLOAD_REL = f'{APP_BUNDLE_NAME}/Contents/Resources/weavedesk'
DEFAULT_OUTPUT = ROOT / 'dist' / f'{PACKAGE_NAME}.zip'

COMMAND_FILENAME = '启动织台-Mac.command'
README_FILENAME = 'Mac使用说明.txt'

EXCLUDED_DIR_NAMES = frozenset({
    '.local-memory',
    '.archify',
    '.git',
    '.worktrees',
    '__pycache__',
    '.pytest_cache',
    '.mypy_cache',
    '.ruff_cache',
    '.venv',
    'venv',
    'node_modules',
    '.idea',
    '.vscode',
    'dist',
    'build',
})

EXCLUDED_REL_PATHS = frozenset({
    'memory/data',
    'memory/tests',
})

EXCLUDED_FILE_NAMES = frozenset({
    '.DS_Store',
    'Thumbs.db',
    '.env',
})

EXCLUDED_SUFFIXES = frozenset({
    '.pyc',
    '.pyo',
    '.pyd',
    '.sqlite',
    '.sqlite3',
    '.db',
    '.log',
    '.pem',
    '.key',
    '.secret',
    '.bak',
    '.tmp',
})

SOURCE_DIRS = ('app', 'harness', 'memory')
SOURCE_FILES = ('scripts/mac_local.py', 'AGENTS.md')

FIND_PYTHON_SNIPPET = """PYTHON_BIN=""
PATH_PY="$(command -v python3 2>/dev/null || true)"
if [ "$PATH_PY" = "/usr/bin/python3" ]; then
  PATH_PY=""
fi

for candidate in \\
  "/opt/homebrew/bin/python3" \\
  "/Library/Frameworks/Python.framework/Versions/Current/bin/python3" \\
  "/usr/local/bin/python3" \\
  "$PATH_PY" \\
  "/usr/bin/python3"; do
  if [ -z "$candidate" ] || [ ! -x "$candidate" ]; then
    continue
  fi
  if [ "$candidate" = "/usr/bin/python3" ] && ! xcode-select -p >/dev/null 2>&1; then
    continue
  fi
  if "$candidate" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >/dev/null 2>&1; then
    PYTHON_BIN="$candidate"
    break
  fi
done
"""

APP_BUNDLE_EXECUTABLE_CONTENT = f"""#!/usr/bin/env bash
set -euo pipefail

MACOS_DIR="$(cd "$(dirname "$0")" && pwd)"
PAYLOAD_DIR="$(cd "$MACOS_DIR/../Resources/weavedesk" && pwd)"
DATA_BASE="$HOME/Library/Application Support/WeaveDesk/Mac-Local"
mkdir -p "$DATA_BASE"
LOG_FILE="$DATA_BASE/weavedesk.log"

{FIND_PYTHON_SNIPPET}
if [ -z "$PYTHON_BIN" ]; then
  /usr/bin/osascript <<'APPLESCRIPT' >/dev/null 2>&1 || true
set dialogResult to display dialog "未检测到可用的 Python 3（需 Python 3.10 及以上版本）。\\n\\n点击「前往下载」打开 Python 官方 macOS 安装包页面，安装完成后重新双击 WeaveDesk 即可直接启动。" buttons {{"关闭", "前往下载"}} default button "前往下载" with title "WeaveDesk · 织台" with icon caution
if button returned of dialogResult is "前往下载" then
  open location "https://www.python.org/downloads/macos/"
end if
APPLESCRIPT
  exit 1
fi

if "$PYTHON_BIN" -B -X utf8 "$PAYLOAD_DIR/scripts/mac_local.py" --reuse-only --base "$DATA_BASE" >/dev/null 2>&1; then
  exit 0
fi

nohup "$PYTHON_BIN" -B -X utf8 "$PAYLOAD_DIR/scripts/mac_local.py" --base "$DATA_BASE" >>"$LOG_FILE" 2>&1 </dev/null &
exit 0
"""

LAUNCHER_COMMAND_CONTENT = f"""#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR"

if [ -d "$SCRIPT_DIR/{APP_BUNDLE_NAME}" ]; then
  xattr -dr com.apple.quarantine "$SCRIPT_DIR/{APP_BUNDLE_NAME}" >/dev/null 2>&1 || true
  if command -v codesign >/dev/null 2>&1; then
    codesign --force --deep --sign - "$SCRIPT_DIR/{APP_BUNDLE_NAME}" >/dev/null 2>&1 || true
  fi
fi

PAYLOAD_DIR="$SCRIPT_DIR/{APP_PAYLOAD_REL}"
{FIND_PYTHON_SNIPPET}
if [ -z "$PYTHON_BIN" ]; then
  echo "============================================================"
  echo "未检测到可用的 Python 3（需要 Python 3.10 及以上版本）。"
  echo ""
  echo "请使用以下任一方式安装 Python 3 后，再重新双击 WeaveDesk.app："
  echo "  1. 前往官网下载 macOS 安装包：https://www.python.org/downloads/macos/"
  echo "  2. 若已安装 Homebrew，可在终端运行：brew install python"
  echo "============================================================"
  echo ""
  read -r -p "按回车键关闭窗口..." _
  exit 1
fi

if [ -d "$SCRIPT_DIR/{APP_BUNDLE_NAME}" ] && [ $# -eq 0 ]; then
  echo "已自动解除 macOS 安全隔离，正在启动 WeaveDesk.app（后续可直接双击 WeaveDesk 图标）..."
  open "$SCRIPT_DIR/{APP_BUNDLE_NAME}"
  exit 0
fi

echo "正在使用 $PYTHON_BIN 启动 WeaveDesk（织台）..."
exec "$PYTHON_BIN" -B -X utf8 "$PAYLOAD_DIR/scripts/mac_local.py" "$@"
"""

MAC_README_CONTENT = """WeaveDesk（织台）Alpha 0.2 · macOS 双击即用版
==================================================

适用机型：Apple Silicon（M1 / M2 / M3 / M4）及 Intel Mac（最新 macOS）。
压缩包解压后直接提供标准的「WeaveDesk.app」应用图标，无需安装任何第三方依赖。

一、最快打开方式（两步搞定）
----------------------------
1. 双击解压本压缩包，打开解压出来的文件夹。
2. 直接双击「WeaveDesk」（WeaveDesk.app）图标，工作台会自动在默认浏览器中打开（不会弹出黑框终端；重复双击会自动唤醒已有页面，不会重复后台多开）。

【首次打开若遇到 macOS 提示“无法打开 / Apple 无法验证”】：
- 方法 A（macOS 15 及更新版本图形界面放行，只需一次）：
  先点击弹窗里的「完成」-> 打开「系统设置」->「隐私与安全性」-> 滑到页面底部 -> 找到被拦截的 WeaveDesk（或「启动织台-Mac.command」），点击「仍要打开」并验证本机密码，后续直接双击「WeaveDesk」图标即可。
- 方法 B（终端一行彻底解除隔离并添加本机临时签名）：
  在当前解压目录打开终端运行：
  xattr -dr com.apple.quarantine . && codesign --force --deep --sign - WeaveDesk.app
- 方法 C（macOS 12–14 快捷方式）：
  右键点击旁边的「启动织台-Mac.command」-> 点「打开」，脚本会自动解除安全隔离、补签并启动 WeaveDesk.app。

二、环境说明与数据位置
----------------------
- 需要本机装有 Python 3.10+（若未安装，双击 WeaveDesk 时会弹出原生中文提示窗，点「前往下载」安装官方 macOS 安装包即可）。
- 本地工作区与记忆数据保存在：~/Library/Application Support/WeaveDesk/Mac-Local
  （替换升级新版 WeaveDesk.app 不会丢失任何历史对话或决定记录）。
- 运行日志位置：~/Library/Application Support/WeaveDesk/Mac-Local/weavedesk.log
- 终端无头自检命令：
  python3 -B -X utf8 WeaveDesk.app/Contents/Resources/weavedesk/scripts/mac_local.py --check

三、可选：在 Mac 上编译独立窗口原生版（不走浏览器）
---------------------------------------------------
如需使用 WKWebView 独立原生桌面窗口，可在完整源码仓库根目录执行：
1. python3 -m pip install pyinstaller pywebview pyobjc-core pyobjc-framework-Cocoa pyobjc-framework-WebKit
2. python3 scripts/build_desktop.py --target-arch arm64
"""


def _build_info_plist_bytes() -> bytes:
    plist_obj = {
        'CFBundleDevelopmentRegion': 'zh_CN',
        'CFBundleDisplayName': 'WeaveDesk 织台',
        'CFBundleExecutable': 'WeaveDesk',
        'CFBundleIdentifier': 'com.weavedesk.local',
        'CFBundleInfoDictionaryVersion': '6.0',
        'CFBundleName': 'WeaveDesk',
        'CFBundlePackageType': 'APPL',
        'CFBundleShortVersionString': '0.2.0',
        'CFBundleVersion': '0.2.0',
        'LSMinimumSystemVersion': '12.0',
        'LSUIElement': True,
        'NSHighResolutionCapable': True,
    }
    return plistlib.dumps(plist_obj, fmt=plistlib.FMT_XML, sort_keys=True)


def _is_excluded(rel_path: Path) -> bool:
    rel_posix = rel_path.as_posix()
    for excluded_rel in EXCLUDED_REL_PATHS:
        if rel_posix == excluded_rel or rel_posix.startswith(f'{excluded_rel}/'):
            return True
    parts = rel_path.parts
    if any(part in EXCLUDED_DIR_NAMES for part in parts[:-1]):
        return True
    name = rel_path.name
    if name in EXCLUDED_FILE_NAMES or name.startswith('.env.'):
        return True
    if rel_path.suffix.lower() in EXCLUDED_SUFFIXES:
        return True
    return False


def _collect_source_files(repo_root: Path) -> list[tuple[Path, str]]:
    collected: list[tuple[Path, str]] = []
    for rel_dir in SOURCE_DIRS:
        base = repo_root / rel_dir
        if not base.is_dir():
            raise FileNotFoundError(f'缺少必要源码目录：{base}')
        for path in sorted(base.rglob('*')):
            if not path.is_file():
                continue
            rel = path.relative_to(repo_root)
            if _is_excluded(rel):
                continue
            collected.append((path, rel.as_posix()))

    for rel_file in SOURCE_FILES:
        path = repo_root / rel_file
        if not path.is_file():
            raise FileNotFoundError(f'缺少必要文件：{path}')
        rel = Path(rel_file)
        if _is_excluded(rel):
            continue
        collected.append((path, rel.as_posix()))

    return collected


def _write_zip_bytes(
    zf: zipfile.ZipFile,
    arcname: str,
    data: bytes,
    mode: int = 0o644,
) -> None:
    info = zipfile.ZipInfo(arcname)
    info.create_system = 3  # Unix, so macOS Archive Utility / unzip preserves permission bits
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = (stat.S_IFREG | mode) << 16
    zf.writestr(info, data)


def build_mac_package(
    output_path: Path | None = None,
    repo_root: Path = ROOT,
    *,
    package_name: str = PACKAGE_NAME,
) -> Path:
    repo_root = repo_root.resolve()
    target = (output_path or (repo_root / 'dist' / f'{package_name}.zip')).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)

    files = _collect_source_files(repo_root)
    info_plist_bytes = _build_info_plist_bytes().replace(b'\r\n', b'\n')
    app_exec_bytes = APP_BUNDLE_EXECUTABLE_CONTENT.replace('\r\n', '\n').encode('utf-8')
    launcher_bytes = LAUNCHER_COMMAND_CONTENT.replace('\r\n', '\n').encode('utf-8')
    readme_bytes = MAC_README_CONTENT.replace('\r\n', '\n').encode('utf-8')

    with zipfile.ZipFile(target, 'w', compression=zipfile.ZIP_DEFLATED) as zf:
        _write_zip_bytes(
            zf,
            f'{package_name}/{APP_BUNDLE_NAME}/Contents/Info.plist',
            info_plist_bytes,
            mode=0o644,
        )
        _write_zip_bytes(
            zf,
            f'{package_name}/{APP_BUNDLE_NAME}/Contents/MacOS/WeaveDesk',
            app_exec_bytes,
            mode=0o755,
        )
        for src_path, rel_posix in files:
            arcname = f'{package_name}/{APP_PAYLOAD_REL}/{rel_posix}'
            mode = 0o755 if rel_posix == 'scripts/mac_local.py' else 0o644
            _write_zip_bytes(zf, arcname, src_path.read_bytes(), mode=mode)
        _write_zip_bytes(zf, f'{package_name}/{COMMAND_FILENAME}', launcher_bytes, mode=0o755)
        _write_zip_bytes(zf, f'{package_name}/{README_FILENAME}', readme_bytes, mode=0o644)

    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description='构建 WeaveDesk macOS 双击即用 WeaveDesk.app 试用压缩包',
    )
    parser.add_argument(
        '--output',
        type=Path,
        default=None,
        help=f'输出 zip 路径（默认：{DEFAULT_OUTPUT}）',
    )
    args = parser.parse_args(argv)
    out = build_mac_package(output_path=args.output, repo_root=ROOT)
    print(f'macOS 双击即用包构建完成：{out}', flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
