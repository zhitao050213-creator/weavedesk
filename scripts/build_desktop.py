"""Build standalone WeaveDesk desktop application with PyInstaller + pywebview.

Usage (from repository root):
    python scripts/build_desktop.py
    python scripts/build_desktop.py --onefile
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import shutil
import struct
import subprocess
import sys
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ICO_PATH = ROOT / 'app' / 'assets' / 'weavedesk.ico'
ICNS_PATH = ROOT / 'app' / 'assets' / 'weavedesk.icns'
ICON_PATH = ICO_PATH  # Backward-compatible alias


def _make_png_rgba(size: int, pixels: bytes) -> bytes:
    """Encode an RGBA pixel buffer as PNG using only Python stdlib."""
    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack('>I', len(data)) + tag + data + struct.pack('>I', crc)

    stride = size * 4
    raw = bytearray()
    for y in range(size):
        raw.append(0)  # filter type 0
        raw.extend(pixels[y * stride : (y + 1) * stride])
    ihdr = struct.pack('>IIBBBBB', size, size, 8, 6, 0, 0, 0)
    return (
        b'\x89PNG\r\n\x1a\n'
        + chunk(b'IHDR', ihdr)
        + chunk(b'IDAT', zlib.compress(bytes(raw), 9))
        + chunk(b'IEND', b'')
    )


def _render_icon_png(size: int) -> bytes:
    """Render the woven-loom WeaveDesk icon at any square resolution using only stdlib."""
    buf = bytearray(size * size * 4)
    scale = size / 64.0

    def put(x: int, y: int, r: int, g: int, b: int, a: int = 255):
        if 0 <= x < size and 0 <= y < size:
            idx = (y * size + x) * 4
            buf[idx : idx + 4] = bytes((r, g, b, a))

    radius = 14.0 * scale
    for y in range(size):
        for x in range(size):
            dx = max(radius - x, 0.0, x - (size - 1 - radius))
            dy = max(radius - y, 0.0, y - (size - 1 - radius))
            if dx * dx + dy * dy <= radius * radius:
                t = y / max(1, size - 1)
                r = int(30 * (1 - t) + 15 * t)
                g = int(41 * (1 - t) + 23 * t)
                b = int(59 * (1 - t) + 42 * t)
                put(x, y, r, g, b, 255)

    def sc(v: int) -> int:
        return int(round(v * scale))

    h_bars = [(sc(18), sc(24), (245, 158, 11)), (sc(30), sc(36), (56, 189, 248)), (sc(42), sc(48), (248, 250, 252))]
    v_bars = [(sc(18), sc(24), (248, 250, 252)), (sc(30), sc(36), (245, 158, 11)), (sc(42), sc(48), (56, 189, 248))]
    lo, hi = sc(12), sc(52)
    for y0, y1, color in h_bars:
        for y in range(y0, y1):
            for x in range(lo, hi):
                put(x, y, *color, 255)
    for vi, (x0, x1, color) in enumerate(v_bars):
        for x in range(x0, x1):
            for y in range(lo, hi):
                over = True
                for hi_idx, (y0, y1, _) in enumerate(h_bars):
                    if y0 <= y < y1 and (hi_idx + vi) % 2 == 0:
                        over = False
                        break
                if over:
                    put(x, y, *color, 255)

    return _make_png_rgba(size, bytes(buf))


def generate_app_icon(target: Path) -> Path:
    """Generate Windows .ico (64x64 PNG payload)."""
    png_bytes = _render_icon_png(64)
    ico_header = struct.pack('<HHH', 0, 1, 1)
    ico_entry = struct.pack('<BBBBHHII', 64, 64, 0, 0, 1, 32, len(png_bytes), 6 + 16)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(ico_header + ico_entry + png_bytes)
    return target


def generate_macos_icns(target: Path) -> Path:
    """Generate native Apple .icns (128x128 ic07 + 256x256 ic08 PNG chunks) using only stdlib."""
    chunks = bytearray()
    for tag, size in ((b'ic07', 128), (b'ic08', 256)):
        png_bytes = _render_icon_png(size)
        chunks.extend(tag)
        chunks.extend(struct.pack('>I', 8 + len(png_bytes)))
        chunks.extend(png_bytes)
    header = b'icns' + struct.pack('>I', 8 + len(chunks))
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(header + bytes(chunks))
    return target


def _check_macos_dependencies() -> None:
    required = {
        'PyInstaller': 'pyinstaller',
        'webview': 'pywebview',
        'objc': 'pyobjc-core',
        'AppKit': 'pyobjc-framework-Cocoa',
        'Foundation': 'pyobjc-framework-Cocoa',
        'WebKit': 'pyobjc-framework-WebKit',
    }
    missing = sorted({pkg for mod, pkg in required.items() if importlib.util.find_spec(mod) is None})
    if missing:
        raise SystemExit(f'缺少 macOS 打包依赖，请在当前环境运行 "{sys.executable}" -m pip install {" ".join(missing)}')


def build(onefile: bool = False, distpath: Path | None = None, *, target_arch: str = '') -> Path:
    if sys.platform == 'darwin':
        if onefile:
            raise SystemExit('macOS 使用 .app 目录包，请移除 --onefile')
        _check_macos_dependencies()
        icon = generate_macos_icns(ICNS_PATH)
    else:
        if target_arch:
            raise SystemExit('--target-arch 仅支持在 macOS 上打包')
        icon = generate_app_icon(ICO_PATH)
    sep = ';' if sys.platform == 'win32' else ':'
    dist_dir = (distpath or (ROOT / 'dist')).resolve()
    cmd = [
        sys.executable,
        '-m',
        'PyInstaller',
        '--noconfirm',
        '--clean',
        '--windowed',
        '--distpath',
        str(dist_dir),
        '--name',
        'WeaveDesk',
        '--icon',
        str(icon),
        '--paths',
        str(ROOT),
        '--paths',
        str(ROOT / 'app'),
        '--paths',
        str(ROOT / 'memory' / 'src'),
        '--add-data',
        f'{ROOT / "app" / "web"}{sep}app/web',
        '--add-data',
        f'{ROOT / "memory" / "setup_hooks.py"}{sep}memory',
        '--add-data',
        f'{ROOT / "memory" / "src" / "*.py"}{sep}memory/src',
        '--hidden-import',
        'server',
        '--hidden-import',
        'workspace',
        '--hidden-import',
        'associations',
        '--hidden-import',
        'config',
        '--hidden-import',
        'decisions',
        '--hidden-import',
        'dsh_adapter',
        '--hidden-import',
        'enrich',
        '--hidden-import',
        'granularity',
        '--hidden-import',
        'links',
        '--hidden-import',
        'paths',
        '--hidden-import',
        'question_model',
        '--hidden-import',
        'readback',
        '--hidden-import',
        'scheduler',
        '--hidden-import',
        'semantic',
        '--hidden-import',
        'store',
        '--collect-submodules',
        'harness',
        '--collect-data',
        'webview',
        '--exclude-module',
        'numpy',
        '--exclude-module',
        'tkinter',
    ]
    if sys.platform == 'darwin':
        cmd.extend([
            '--osx-bundle-identifier', 'com.weavedesk.desktop',
            '--hidden-import', 'webview.platforms.cocoa',
            '--hidden-import', 'WebKit',
            '--hidden-import', 'PyObjCTools.AppHelper',
        ])
        if target_arch:
            cmd.extend(['--target-arch', target_arch])
    else:
        cmd.extend(['--collect-submodules', 'webview'])
    cmd.append('--onefile' if onefile else '--onedir')
    cmd.append(str(ROOT / 'app' / 'desktop.py'))

    print('Running:', ' '.join(cmd), flush=True)
    subprocess.run(cmd, cwd=str(ROOT), check=True)
    if sys.platform == 'win32':
        out = dist_dir / ('WeaveDesk.exe' if onefile else 'WeaveDesk/WeaveDesk.exe')
    elif sys.platform == 'darwin':
        out = dist_dir / 'WeaveDesk.app'
        for file in ('Contents/MacOS/WeaveDesk', 'Contents/Info.plist', 'Contents/Resources/app/web/index.html'):
            if not (out / file).is_file():
                raise RuntimeError(f'macOS 应用包缺少文件：{out / file}')
    else:
        out = dist_dir / ('WeaveDesk' if onefile else 'WeaveDesk/WeaveDesk')
    return out


def install_local_windows(built_exe: Path, repo_root: Path = ROOT) -> Path:
    """Install the built Windows app into %LOCALAPPDATA%\\WeaveDesk\\App with clean permissions.

    Copying with shutil.copyfile() into %LOCALAPPDATA% avoids any Low Mandatory Level
    inherited from sandboxed workspace folders, writes launcher.json so the installed app
    connects directly to repo_root/.local-memory, and creates a Start Menu shortcut.
    """
    local_app = Path(os.environ.get('LOCALAPPDATA') or (Path.home() / 'AppData' / 'Local'))
    app_base = local_app / 'WeaveDesk'
    install_dir = app_base / 'App'
    src_dir = built_exe.parent if built_exe.is_file() else built_exe
    app_base.mkdir(parents=True, exist_ok=True)
    # Clean stale fallback install dirs from previous in-place updates if unlocked.
    for old in app_base.glob('App-*'):
        if old.is_dir():
            shutil.rmtree(old, ignore_errors=True)
    if install_dir.exists():
        try:
            shutil.rmtree(install_dir)
        except OSError:
            import time

            install_dir = app_base / f'App-{int(time.time())}'
    shutil.copytree(src_dir, install_dir, copy_function=shutil.copyfile)

    launcher_cfg = app_base / 'launcher.json'
    launcher_cfg.write_text(
        json.dumps(
            {
                'repo_root': str(repo_root.resolve()),
                'data_dir': str((repo_root / '.local-memory').resolve()),
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding='utf-8',
    )

    target_exe = install_dir / built_exe.name
    # Create Start Menu shortcut on Windows so WeaveDesk appears in Windows Search / Start.
    appdata = os.environ.get('APPDATA') or ''
    if appdata and target_exe.is_file():
        lnk = Path(appdata) / 'Microsoft' / 'Windows' / 'Start Menu' / 'Programs' / 'WeaveDesk.lnk'
        ps_script = (
            "$ws = New-Object -ComObject WScript.Shell; "
            f"$sc = $ws.CreateShortcut('{str(lnk)}'); "
            f"$sc.TargetPath = '{str(target_exe)}'; "
            f"$sc.WorkingDirectory = '{str(install_dir)}'; "
            f"$sc.IconLocation = '{str(target_exe)},0'; "
            "$sc.Description = 'WeaveDesk 本地多智能体协作工作台'; "
            "$sc.Save()"
        )
        subprocess.run(
            ['powershell', '-NoProfile', '-Command', ps_script],
            check=False,
            capture_output=True,
        )
    return target_exe


def main():
    parser = argparse.ArgumentParser(description='Build WeaveDesk desktop application')
    parser.add_argument('--onefile', action='store_true', help='Bundle into a single executable (slower startup)')
    parser.add_argument('--distpath', default='', help='Output directory (default: dist)')
    parser.add_argument('--target-arch', choices=('arm64', 'x86_64', 'universal2'),
                        help='macOS architecture (default: current Python architecture)')
    parser.add_argument(
        '--install-local',
        action='store_true',
        help='(Windows) Also install cleanly to %%LOCALAPPDATA%%\\WeaveDesk\\App and register Start Menu shortcut',
    )
    args = parser.parse_args()
    if args.install_local and sys.platform != 'win32':
        parser.error('--install-local 仅支持 Windows')
    out = build(onefile=args.onefile, distpath=Path(args.distpath) if args.distpath else None,
                target_arch=args.target_arch or '')
    print(f'Build complete: {out}', flush=True)
    if args.install_local and sys.platform == 'win32':
        installed = install_local_windows(out, ROOT)
        print(f'Installed locally: {installed}', flush=True)


if __name__ == '__main__':
    main()
