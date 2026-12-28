"""WeaveDesk native desktop launcher (pywebview + local loopback server).

Runs WeaveDesk in an independent OS native window (WebView2 on Windows,
WKWebView on macOS, GTK/QT WebKit on Linux) without needing a browser.

Source usage:
    python app/desktop.py

Packaged usage:
    Double-click dist/WeaveDesk/WeaveDesk.exe (or WeaveDesk.app on macOS).
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.request
from pathlib import Path

BUNDLE_ROOT = (
    Path(sys._MEIPASS)
    if (getattr(sys, 'frozen', False) and hasattr(sys, '_MEIPASS'))
    else Path(__file__).resolve().parent.parent
)
APP_DIR = BUNDLE_ROOT / 'app'
MEMORY_SRC = BUNDLE_ROOT / 'memory' / 'src'
for _p in (str(BUNDLE_ROOT), str(APP_DIR), str(MEMORY_SRC)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

WINDOW_TITLE = 'WeaveDesk · 织台'
DEFAULT_WIDTH = 1360
DEFAULT_HEIGHT = 860
MIN_WIDTH = 1024
MIN_HEIGHT = 680


def default_user_data_dir() -> Path:
    if sys.platform == 'win32':
        base = os.environ.get('LOCALAPPDATA') or str(Path.home() / 'AppData' / 'Local')
        return Path(base) / 'WeaveDesk'
    if sys.platform == 'darwin':
        return Path.home() / 'Library' / 'Application Support' / 'WeaveDesk'
    base = os.environ.get('XDG_DATA_HOME') or str(Path.home() / '.local' / 'share')
    return Path(base) / 'weavedesk'


def _looks_like_repo(candidate: Path) -> bool:
    return (
        (candidate / '.local-memory').is_dir()
        or ((candidate / 'app' / 'server.py').is_file() and (candidate / 'memory' / 'src' / 'store.py').is_file())
    )


def _augment_macos_path() -> None:
    """Ensure Finder/Dock-launched macOS .app bundles can locate Homebrew, npm, Ollama, and CLI tools."""
    if sys.platform != 'darwin':
        return
    current = [p for p in os.environ.get('PATH', '').split(':') if p]
    seen = set(current)

    def add_dir(entry: str) -> None:
        d = (entry or '').strip()
        if d.startswith('/') and d not in seen and Path(d).is_dir():
            seen.add(d)
            current.append(d)

    # Probe login shell PATH briefly so nvm/pyenv/custom CLI installs work from Finder.
    shell = os.environ.get('SHELL') or '/bin/zsh'
    try:
        res = subprocess.run(
            [shell, '-lc', 'printf "\\n%s\\n" "$PATH"'],
            capture_output=True,
            text=True,
            timeout=1.5,
            check=False,
        )
        if res.returncode == 0 and res.stdout.strip():
            # Login profiles can print a greeting before the actual PATH.
            for item in res.stdout.strip().splitlines()[-1].split(':'):
                add_dir(item)
    except Exception:
        pass

    home = Path.home()
    for candidate in (
        '/usr/bin',
        '/bin',
        '/opt/homebrew/bin',
        '/opt/homebrew/sbin',
        '/usr/local/bin',
        '/usr/local/sbin',
        str(home / '.local' / 'bin'),
        str(home / '.npm-global' / 'bin'),
        str(home / '.cargo' / 'bin'),
        str(home / '.volta' / 'bin'),
        str(home / '.nvm' / 'current' / 'bin'),
        str(home / 'Applications' / 'Ollama.app' / 'Contents' / 'Resources'),
        '/Applications/Ollama.app/Contents/Resources',
        '/Library/Frameworks/Python.framework/Versions/Current/bin',
    ):
        add_dir(candidate)

    os.environ['PATH'] = ':'.join(current)


def _discover_repo_root() -> Path | None:
    starts = []
    if getattr(sys, 'frozen', False):
        starts.append(Path(sys.executable).resolve().parent)
    else:
        starts.append(Path(__file__).resolve().parent.parent)
    try:
        starts.append(Path.cwd().resolve())
    except OSError:
        pass

    seen = set()
    for base in starts:
        cur = base
        # Depth 7 covers repo/dist/WeaveDesk.app/Contents/MacOS/WeaveDesk on macOS.
        for _ in range(7):
            key = os.path.normcase(str(cur))
            if key not in seen:
                seen.add(key)
                if _looks_like_repo(cur):
                    return cur
            if cur.parent == cur:
                break
            cur = cur.parent
    return None


def resolve_runtime_paths(
    root_arg: str = '',
    data_dir_arg: str = '',
) -> tuple[Path, Path]:
    """Resolve (repo_root, data_dir) cleanly for both source runs and packaged .exe/.app."""
    env_root = (root_arg or os.environ.get('WEAVEDESK_ROOT') or '').strip()
    env_data = (data_dir_arg or os.environ.get('WEAVEDESK_DATA_DIR') or '').strip()

    if env_root:
        repo_root = Path(env_root).expanduser().resolve()
        data_dir = Path(env_data).expanduser().resolve() if env_data else (repo_root / '.local-memory')
        data_dir.mkdir(parents=True, exist_ok=True)
        return repo_root, data_dir

    discovered = _discover_repo_root()
    if discovered is not None:
        data_dir = Path(env_data).expanduser().resolve() if env_data else (discovered / '.local-memory')
        data_dir.mkdir(parents=True, exist_ok=True)
        return discovered, data_dir

    # Standalone installed binary outside any repo: persist under OS user data directory.
    user_base = default_user_data_dir().expanduser().resolve()
    user_base.mkdir(parents=True, exist_ok=True)
    launcher_cfg = user_base / 'launcher.json'
    saved_root = ''
    saved_data = ''
    if launcher_cfg.is_file():
        try:
            cfg_obj = json.loads(launcher_cfg.read_text(encoding='utf-8'))
            saved_root = str(cfg_obj.get('repo_root') or '').strip()
            saved_data = str(cfg_obj.get('data_dir') or '').strip()
        except Exception:
            saved_root = ''
            saved_data = ''

    if saved_root and Path(saved_root).expanduser().is_dir():
        repo_root = Path(saved_root).expanduser().resolve()
    else:
        repo_root = user_base / 'workspace'
        repo_root.mkdir(parents=True, exist_ok=True)

    if env_data:
        data_dir = Path(env_data).expanduser().resolve()
    elif saved_data:
        data_dir = Path(saved_data).expanduser().resolve()
    elif _looks_like_repo(repo_root):
        data_dir = repo_root / '.local-memory'
    else:
        data_dir = user_base / 'local-memory'
    data_dir.mkdir(parents=True, exist_ok=True)
    return repo_root, data_dir


def wait_for_health(url: str, timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    health_url = url.rstrip('/') + '/api/health'
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(health_url, timeout=1.0) as resp:
                if resp.status == 200:
                    return True
        except Exception:
            time.sleep(0.05)
    return False


class DesktopBridge:
    """Minimal JS <-> Python bridge exposed at window.pywebview.api."""

    def __init__(self, window_ref: list):
        self._window_ref = window_ref

    def _win(self):
        return self._window_ref[0] if self._window_ref else None

    def pick_directory(self) -> str:
        import webview

        win = self._win()
        if win is None:
            return ''
        res = win.create_file_dialog(webview.FileDialog.FOLDER)
        if isinstance(res, (list, tuple)) and res:
            return str(res[0])
        return ''

    def pick_file(self) -> str:
        import webview

        win = self._win()
        if win is None:
            return ''
        res = win.create_file_dialog(webview.FileDialog.OPEN)
        if isinstance(res, (list, tuple)) and res:
            return str(res[0])
        return ''

    def start_native_dictation(self) -> dict:
        """Trigger OS native voice typing on Windows desktop (WebView2 lacks Chromium Speech API keys)."""
        if sys.platform != 'win32':
            return {'ok': False, 'mode': 'web_speech'}
        try:
            import ctypes

            user32 = ctypes.windll.user32
            VK_CONTROL = 0x11
            VK_LCONTROL = 0xA2
            VK_RCONTROL = 0xA3
            VK_LWIN = 0x5B
            VK_H = 0x48
            KEYEVENTF_KEYUP = 0x0002

            # Wait briefly if triggered via Ctrl+M so Ctrl is released before sending Win+H.
            deadline = time.monotonic() + 0.35
            while time.monotonic() < deadline:
                ctrl_down = (
                    (user32.GetAsyncKeyState(VK_CONTROL) & 0x8000)
                    or (user32.GetAsyncKeyState(VK_LCONTROL) & 0x8000)
                    or (user32.GetAsyncKeyState(VK_RCONTROL) & 0x8000)
                )
                if not ctrl_down:
                    break
                time.sleep(0.02)

            # Explicitly release Ctrl keys in case key-up hasn't flushed yet, then send Win+H.
            user32.keybd_event(VK_LCONTROL, 0, KEYEVENTF_KEYUP, 0)
            user32.keybd_event(VK_RCONTROL, 0, KEYEVENTF_KEYUP, 0)
            user32.keybd_event(VK_LWIN, 0, 0, 0)
            user32.keybd_event(VK_H, 0, 0, 0)
            time.sleep(0.03)
            user32.keybd_event(VK_H, 0, KEYEVENTF_KEYUP, 0)
            user32.keybd_event(VK_LWIN, 0, KEYEVENTF_KEYUP, 0)
            return {'ok': True, 'mode': 'win_voice_typing'}
        except Exception as exc:
            return {'ok': False, 'mode': 'web_speech', 'error': str(exc)}


def start_embedded_server(
    host: str,
    port: int,
    repo_root: Path,
    data_dir: Path,
) -> tuple[object, str, threading.Thread]:
    # Import after Finder PATH setup, inside the launcher's error handler.
    import server as app_server

    httpd = app_server.create_server(host, port, repo_root=repo_root, data_dir=data_dir)
    actual_port = httpd.server_address[1]
    url = f'http://{host}:{actual_port}'
    thread = threading.Thread(target=httpd.serve_forever, kwargs={'poll_interval': 0.2}, daemon=True)
    thread.start()
    if not wait_for_health(url, timeout=10.0):
        httpd.shutdown()
        httpd.server_close()
        raise RuntimeError(f'WeaveDesk local server failed health check at {url}')
    return httpd, url, thread


def _sync_dir_files(src: Path, dst: Path) -> None:
    if not src.is_dir():
        return
    for item in src.rglob('*'):
        if not item.is_file():
            continue
        rel = item.relative_to(src)
        target = dst / rel
        if target.is_file() and target.stat().st_size == item.stat().st_size:
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(item, target)


def _is_webview_dir_locked(candidate: Path) -> bool:
    """Return True if another WebView2 instance holds an exclusive lock on candidate."""
    lockfile = candidate / 'EBWebView' / 'lockfile'
    if not lockfile.exists():
        return False
    try:
        with lockfile.open('r+b'):
            return False
    except OSError:
        return True


def _resolve_webview_storage_path() -> str:
    """Return a writable, unlocked per-user directory for WebView2 / WKWebView persistent storage."""
    for base in (default_user_data_dir(), Path(tempfile.gettempdir()) / 'WeaveDesk'):
        try:
            base.mkdir(parents=True, exist_ok=True)
            # Clean up stale per-PID folders from previous concurrent sessions.
            for stale in base.glob('webview_data_pid_*'):
                if stale.is_dir() and not _is_webview_dir_locked(stale):
                    shutil.rmtree(stale, ignore_errors=True)
            candidate = base / 'webview_data'
            if _is_webview_dir_locked(candidate):
                candidate = base / f'webview_data_pid_{os.getpid()}'
            candidate.mkdir(parents=True, exist_ok=True)
            probe = candidate / '.write_probe'
            probe.write_text('ok', encoding='utf-8')
            probe.unlink(missing_ok=True)
            return str(candidate)
        except OSError:
            continue
    return str(Path(tempfile.gettempdir()) / 'WeaveDesk' / f'webview_data_pid_{os.getpid()}')


def _write_crash_log(tb_text: str) -> Path | None:
    stamp = time.strftime('%Y-%m-%d %H:%M:%S')
    entry = f'[{stamp}]\n{tb_text}\n'
    for base in (default_user_data_dir(), Path(tempfile.gettempdir()) / 'WeaveDesk'):
        try:
            base.mkdir(parents=True, exist_ok=True)
            log_path = base / 'desktop_crash.log'
            with log_path.open('a', encoding='utf-8') as fh:
                fh.write(entry)
            return log_path
        except OSError:
            continue
    return None


def _prepare_windows_webview_runtime() -> None:
    """Mirror managed .NET assemblies into %LOCALAPPDATA%\\WeaveDesk\\runtime_cache when frozen.

    Windows .NET Framework refuses Assembly.LoadFrom on DLLs carrying Low Mandatory Level
    or Mark-of-the-Web (e.g. inside sandboxed build directories or freshly downloaded ZIPs).
    Copying via copyfile() strips low-integrity metadata so pywebview/WebView2 loads cleanly
    from any folder on any Windows machine.
    """
    if sys.platform != 'win32' or not getattr(sys, 'frozen', False):
        return
    meipass = Path(getattr(sys, '_MEIPASS', ''))
    if not meipass.is_dir():
        return
    cache = default_user_data_dir() / 'runtime_cache'
    pynet_src = meipass / 'pythonnet' / 'runtime'
    wv_src = meipass / 'webview' / 'lib'
    pynet_dst = cache / 'pythonnet' / 'runtime'
    wv_dst = cache / 'webview' / 'lib'
    try:
        _sync_dir_files(pynet_src, pynet_dst)
        _sync_dir_files(wv_src, wv_dst)
    except OSError:
        cache = Path(tempfile.gettempdir()) / 'WeaveDesk' / 'runtime_cache'
        pynet_dst = cache / 'pythonnet' / 'runtime'
        wv_dst = cache / 'webview' / 'lib'
        try:
            _sync_dir_files(pynet_src, pynet_dst)
            _sync_dir_files(wv_src, wv_dst)
        except OSError:
            return

    if (pynet_dst / 'Python.Runtime.dll').is_file():
        import pythonnet

        pythonnet.__file__ = str(cache / 'pythonnet' / '__init__.py')

    if wv_dst.is_dir():
        import webview.util as wv_util

        orig_interop = wv_util.interop_dll_path

        def _cached_interop_dll_path(dll_name: str) -> str:
            mapped = dll_name
            if mapped == 'WebBrowserInterop.dll':
                import platform

                mapped = (
                    'WebBrowserInterop.x64.dll'
                    if platform.architecture()[0] == '64bit'
                    else 'WebBrowserInterop.x86.dll'
                )
            direct = wv_dst / mapped
            if direct.is_file():
                return str(direct)
            native = wv_dst / 'runtimes' / mapped / 'native'
            if native.is_dir():
                return str(native)
            return orig_interop(dll_name)

        wv_util.interop_dll_path = _cached_interop_dll_path


_WINDOWS_MIC_PERM_PATCHED = False


def _install_windows_webview_permissions(url: str) -> None:
    """Auto-grant Microphone permission for local 127.0.0.1 WeaveDesk pages in Edge WebView2.

    Without handling CoreWebView2.PermissionRequested, SpeechRecognition / getUserMedia inside
    an embedded pywebview WebView2 window can stall silently without showing a prompt.
    """
    global _WINDOWS_MIC_PERM_PATCHED
    if sys.platform != 'win32' or _WINDOWS_MIC_PERM_PATCHED:
        return
    try:
        from webview.platforms import edgechromium as ec
        from Microsoft.Web.WebView2.Core import CoreWebView2PermissionKind, CoreWebView2PermissionState
    except Exception:
        return

    orig_ready = ec.EdgeChrome.on_webview_ready

    def _patched_on_webview_ready(self, sender, args):
        orig_ready(self, sender, args)
        try:
            cwv = sender.CoreWebView2
            if cwv is None:
                return

            def _on_permission_requested(_s, ev):
                try:
                    uri = str(ev.Uri or '')
                    if (
                        uri.partition('?')[0].rstrip('/') == url
                        and ev.PermissionKind == CoreWebView2PermissionKind.Microphone
                    ):
                        ev.State = CoreWebView2PermissionState.Allow
                except Exception:
                    pass

            cwv.PermissionRequested += _on_permission_requested
        except Exception:
            pass

    ec.EdgeChrome.on_webview_ready = _patched_on_webview_ready
    _WINDOWS_MIC_PERM_PATCHED = True


def _load_webview():
    _prepare_windows_webview_runtime()
    try:
        import webview
        if sys.platform == 'darwin':
            import webview.platforms.cocoa
        return webview
    except ImportError as exc:
        if getattr(sys, 'frozen', False):
            raise RuntimeError(f'桌面组件加载失败，请重新安装完整的织台应用。{exc}') from exc
        packages = 'pywebview'
        if sys.platform == 'darwin':
            packages += ' pyobjc-framework-Cocoa pyobjc-framework-WebKit'
        raise RuntimeError(f'桌面组件加载失败，请在当前 Python 环境安装 {packages}。{exc}') from exc


def _show_macos_error(error: BaseException, log_path: Path | None) -> None:
    message = str(error)[:500] or type(error).__name__
    if log_path:
        message += f'\n\n错误日志：{log_path}'
    # Pass error text as data, including paths containing quotes or line breaks.
    script = (
        'on run argv\n'
        'display alert "织台启动失败" message (item 1 of argv) as critical\n'
        'end run'
    )
    try:
        subprocess.run(['/usr/bin/osascript', '-e', script, message], check=False)
    except OSError:
        pass


def run_desktop(
    *,
    host: str = '127.0.0.1',
    port: int = 0,
    root: str = '',
    data_dir: str = '',
    debug: bool = False,
    check_startup: bool = False,
    check_file: str = '',
    check_webview: bool = False,
    check_gui: bool = False,
) -> int:
    _augment_macos_path()
    repo_root, resolved_data = resolve_runtime_paths(root, data_dir)
    httpd, url, thread = start_embedded_server(host, port, repo_root, resolved_data)

    try:
        if (check_startup or check_file or check_webview) and not check_gui:
            with urllib.request.urlopen(url + '/api/home', timeout=5.0) as resp:
                home = json.loads(resp.read().decode('utf-8'))
            wv_ok = None
            if check_webview:
                _load_webview()

                if sys.platform == 'win32':
                    from webview.platforms import edgechromium  # noqa: F401
                wv_ok = True
            report = json.dumps(
                {
                    'ok': True,
                    'url': url,
                    'repo_root': str(repo_root),
                    'data_dir': str(resolved_data),
                    'projects': len(home.get('projects') or []),
                    'frozen': bool(getattr(sys, 'frozen', False)),
                    'webview_ok': wv_ok,
                },
                ensure_ascii=False,
            )
            if check_file:
                Path(check_file).write_text(report, encoding='utf-8')
            else:
                print(report, flush=True)
            return 0
        webview = _load_webview()
        _install_windows_webview_permissions(url)
        return _run_window(webview, url, repo_root, resolved_data, debug, check_gui, check_file)
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=2.0)


def _run_window(webview, url, repo_root, resolved_data, debug, check_gui, check_file):
    window_ref: list = []
    bridge = DesktopBridge(window_ref)
    window = webview.create_window(
        WINDOW_TITLE,
        url=url,
        width=DEFAULT_WIDTH,
        height=DEFAULT_HEIGHT,
        min_size=(MIN_WIDTH, MIN_HEIGHT),
        resizable=True,
        text_select=True,
        js_api=bridge,
    )
    window_ref.append(window)

    gui_result: dict = {}
    storage_path = _resolve_webview_storage_path()
    options = {'private_mode': False, 'storage_path': storage_path}
    if sys.platform == 'darwin':
        options['gui'] = 'cocoa'

    if check_gui:
        loaded = threading.Event()
        window.events.loaded += lambda: loaded.set()

        def _gui_probe():
            ok_loaded = loaded.wait(timeout=12.0)
            title = ''
            err = '' if ok_loaded else '桌面窗口未在 12 秒内完成页面加载'
            if ok_loaded:
                try:
                    title = str(window.evaluate_js('document.title') or '')
                    deadline = time.monotonic() + 30
                    while not window.evaluate_js("document.documentElement.dataset.workspaceReady === 'true'"):
                        if time.monotonic() >= deadline:
                            err = '工作台未完成首页初始化'
                            break
                        time.sleep(0.25)
                except Exception as exc:
                    err = repr(exc)
            gui_result.update(
                {
                    'ok': bool(ok_loaded and not err),
                    'loaded': bool(ok_loaded),
                    'title': title,
                    'error': err,
                    'url': url,
                    'repo_root': str(repo_root),
                    'data_dir': str(resolved_data),
                    'storage_path': storage_path,
                    'frozen': bool(getattr(sys, 'frozen', False)),
                }
            )
            try:
                window.destroy()
            except Exception:
                pass

        webview.start(func=_gui_probe, debug=False, **options)
        report = json.dumps(gui_result, ensure_ascii=False)
        if check_file:
            Path(check_file).write_text(report, encoding='utf-8')
        else:
            print(report, flush=True)
        return 0 if gui_result.get('ok') else 1

    webview.start(debug=debug, **options)
    return 0


def main():
    parser = argparse.ArgumentParser(description='WeaveDesk native desktop application')
    parser.add_argument('--host', default='127.0.0.1', help='Loopback bind address (default: 127.0.0.1)')
    parser.add_argument('--port', type=int, default=0, help='Bind port (0 = auto free port)')
    parser.add_argument('--root', default='', help='Workspace/project root directory')
    parser.add_argument('--data-dir', default='', help='Local memory directory')
    parser.add_argument('--debug', action='store_true', help='Enable WebView developer tools')
    parser.add_argument('--check-startup', action='store_true', help='Start server, verify /api/home, and exit')
    parser.add_argument('--check-webview', action='store_true', help='Verify pywebview and the native desktop backend')
    parser.add_argument('--check-gui', action='store_true', help='Open real WebView window, verify page load, and exit')
    parser.add_argument('--check-file', default='', help='Write startup check JSON to a file and exit')
    argv = sys.argv[1:]
    if sys.platform == 'darwin' and argv and argv[0].startswith('-psn_'):
        argv = argv[1:]
    args = parser.parse_args(argv)
    try:
        code = run_desktop(
            host=args.host,
            port=args.port,
            root=args.root,
            data_dir=args.data_dir,
            debug=args.debug,
            check_startup=args.check_startup,
            check_file=args.check_file,
            check_webview=args.check_webview,
            check_gui=args.check_gui,
        )
    except BaseException as exc:
        tb = traceback.format_exc()
        log_path = _write_crash_log(tb)
        if (sys.platform == 'darwin' and getattr(sys, 'frozen', False)
                and not (args.check_file or args.check_gui or args.check_webview or args.check_startup)
                and not isinstance(exc, KeyboardInterrupt)):
            _show_macos_error(exc, log_path)
        if args.check_file:
            try:
                Path(args.check_file).write_text(
                    json.dumps({'ok': False, 'traceback': tb}, ensure_ascii=False),
                    encoding='utf-8',
                )
            except OSError:
                pass
        raise
    raise SystemExit(code)


if __name__ == '__main__':
    main()
