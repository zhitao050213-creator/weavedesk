"""Tests for WeaveDesk native desktop launcher and icon builder (no GUI display required)."""
import importlib.util
import json
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from types import ModuleType
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parent.parent
for p in (str(ROOT), str(ROOT / 'app'), str(ROOT / 'scripts')):
    if p not in sys.path:
        sys.path.insert(0, p)

import build_desktop  # noqa: E402

# Load app/desktop.py explicitly so unittest discovery never collides with memory/src/desktop.py.
_DESKTOP_SPEC = importlib.util.spec_from_file_location('weavedesk_app_desktop', ROOT / 'app' / 'desktop.py')
desktop = importlib.util.module_from_spec(_DESKTOP_SPEC)
_DESKTOP_SPEC.loader.exec_module(desktop)


class DesktopLauncherTest(unittest.TestCase):
    def test_resolve_runtime_paths_explicit_and_isolated(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = base / 'proj'
            root.mkdir()
            data = base / 'mem'
            got_root, got_data = desktop.resolve_runtime_paths(str(root), str(data))
            self.assertEqual(got_root, root.resolve())
            self.assertEqual(got_data, data.resolve())
            self.assertTrue(got_data.is_dir())

            # Standalone binary outside any repo falls back to user data dir.
            user_dir = base / 'user_appdata'
            with patch.object(desktop, '_discover_repo_root', return_value=None), patch.object(
                desktop, 'default_user_data_dir', return_value=user_dir
            ):
                s_root, s_data = desktop.resolve_runtime_paths()
            self.assertEqual(s_root, (user_dir / 'workspace').resolve())
            self.assertEqual(s_data, (user_dir / 'local-memory').resolve())
            self.assertTrue(s_root.is_dir())
            self.assertTrue(s_data.is_dir())

            # launcher.json pointing to an existing repo connects to repo/.local-memory.
            linked_repo = base / 'linked_repo'
            (linked_repo / '.local-memory').mkdir(parents=True)
            (user_dir / 'launcher.json').write_text(
                json.dumps({'repo_root': str(linked_repo)}),
                encoding='utf-8',
            )
            with patch.object(desktop, '_discover_repo_root', return_value=None), patch.object(
                desktop, 'default_user_data_dir', return_value=user_dir
            ):
                l_root, l_data = desktop.resolve_runtime_paths()
            self.assertEqual(l_root, linked_repo.resolve())
            self.assertEqual(l_data, (linked_repo / '.local-memory').resolve())

    def test_embedded_server_starts_on_free_port_serves_ui_and_stops(self):
        with tempfile.TemporaryDirectory() as tmp, patch('server.AppWorkspace._build_agent_catalog', return_value=[]):
            base = Path(tmp)
            root = base / 'proj'
            root.mkdir()
            data = base / 'mem'
            data.mkdir()
            httpd, url, thread = desktop.start_embedded_server('127.0.0.1', 0, root, data)
            try:
                self.assertGreater(httpd.server_address[1], 0)
                with urllib.request.urlopen(url + '/', timeout=10.0) as resp:
                    html = resp.read().decode('utf-8')
                    self.assertEqual(resp.status, 200)
                    self.assertIn('WeaveDesk', html)
                    self.assertIn('data-voice-target="proj-input-box"', html)
                with urllib.request.urlopen(url + '/api/home', timeout=10.0) as resp:
                    home = json.loads(resp.read().decode('utf-8'))
                    self.assertIn('projects', home)
                request = urllib.request.Request(url + '/api/home', headers={'Origin': 'https://example.invalid'})
                with self.assertRaises(urllib.error.HTTPError) as rejected:
                    urllib.request.urlopen(request, timeout=5)
                self.assertEqual(rejected.exception.code, 403)
                rejected.exception.close()
            finally:
                httpd.shutdown()
                httpd.server_close()
                thread.join(timeout=2.0)
            self.assertFalse(thread.is_alive())

    def test_generate_app_icon_valid_ico_with_png_payload(self):
        with tempfile.TemporaryDirectory() as tmp:
            ico = build_desktop.generate_app_icon(Path(tmp) / 'weavedesk.ico')
            raw = ico.read_bytes()
            self.assertEqual(raw[:4], b'\x00\x00\x01\x00')  # ICO magic + 1 image
            self.assertIn(b'\x89PNG\r\n\x1a\n', raw)

            icns = build_desktop.generate_macos_icns(Path(tmp) / 'weavedesk.icns')
            mac_raw = icns.read_bytes()
            self.assertEqual(mac_raw[:4], b'icns')
            self.assertIn(b'ic07', mac_raw)
            self.assertIn(b'ic08', mac_raw)
            self.assertIn(b'\x89PNG\r\n\x1a\n', mac_raw)

    def test_macos_app_bundle_discovers_repo_root_and_augments_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / 'weavedesk'
            (repo / '.local-memory').mkdir(parents=True)
            fake_exe = repo / 'dist' / 'WeaveDesk.app' / 'Contents' / 'MacOS' / 'WeaveDesk'
            fake_exe.parent.mkdir(parents=True)
            fake_exe.write_bytes(b'')
            with patch.object(desktop.sys, 'frozen', True, create=True), patch.object(
                desktop.sys, 'executable', str(fake_exe)
            ), patch.object(desktop.Path, 'cwd', return_value=Path(tmp)):
                found = desktop._discover_repo_root()
            self.assertEqual(found, repo.resolve())

            fake_res = type('Proc', (), {'returncode': 0, 'stdout': 'Welcome\n/custom/cli:.:/opt/homebrew/bin'})()
            orig_is_dir = desktop.Path.is_dir
            with patch.object(desktop.sys, 'platform', 'darwin'), patch.dict(
                desktop.os.environ, {'PATH': '/usr/bin:/bin'}, clear=False
            ), patch.object(desktop.subprocess, 'run', return_value=fake_res), patch.object(
                desktop.Path, 'is_dir', lambda self: str(self).replace('\\', '/') in ('/opt/homebrew/bin', '/custom/cli') or orig_is_dir(self)
            ):
                desktop._augment_macos_path()
                parts = desktop.os.environ['PATH'].split(':')
                self.assertIn('/opt/homebrew/bin', parts)
                self.assertIn('/custom/cli', parts)
                self.assertNotIn('.', parts)

    def test_finder_login_timeout_keeps_fallback_paths(self):
        timeout = desktop.subprocess.TimeoutExpired('zsh', 1.5)
        with patch.object(sys, 'platform', 'darwin'), patch.dict(
            desktop.os.environ, {'PATH': '/bin'}
        ), patch.object(desktop.subprocess, 'run', side_effect=timeout), patch.object(
            desktop.Path, 'is_dir', return_value=True
        ):
            desktop._augment_macos_path()
            paths = desktop.os.environ['PATH'].split(':')
            self.assertEqual(paths.count('/bin'), 1)
            self.assertIn('/opt/homebrew/bin', paths)
            self.assertIn('/usr/local/bin', paths)

    def test_macos_requires_cocoa_and_selects_it_for_window(self):
        platforms = ModuleType('webview.platforms')
        view = MagicMock()
        with patch.object(sys, 'platform', 'darwin'), patch.dict(
            sys.modules, {'webview': view, 'webview.platforms': platforms, 'webview.platforms.cocoa': None}
        ), patch.object(desktop, '_resolve_webview_storage_path', return_value='mock storage'):
            with self.assertRaisesRegex(RuntimeError, 'pyobjc-framework-WebKit'):
                desktop._load_webview()
            platforms.cocoa = ModuleType('cocoa')
            sys.modules['webview.platforms.cocoa'] = platforms.cocoa
            self.assertIs(desktop._load_webview(), view)
            desktop._run_window(view, 'http://127.0.0.1:8765', ROOT, ROOT, False, False, '')
            view.start.assert_called_once_with(
                gui='cocoa', private_mode=False, storage_path='mock storage', debug=False
            )

    def test_window_creation_failure_stops_server(self):
        server, thread, view = MagicMock(), MagicMock(), MagicMock()
        view.create_window.side_effect = RuntimeError('window failed')
        with patch.object(desktop, '_augment_macos_path'), patch.object(
            desktop, 'resolve_runtime_paths', return_value=(ROOT, ROOT)
        ), patch.object(desktop, 'start_embedded_server', return_value=(server, 'mock', thread)), patch.object(
            desktop, '_load_webview', return_value=view
        ), patch.object(desktop, '_install_windows_webview_permissions'):
            with self.assertRaisesRegex(RuntimeError, 'window failed'):
                desktop.run_desktop()
        server.shutdown.assert_called_once()
        server.server_close.assert_called_once()
        thread.join.assert_called_once()

    def test_finder_error_is_visible_but_probe_is_noninteractive(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(sys, 'platform', 'darwin'), patch.object(
            sys, 'frozen', True, create=True
        ), patch.object(desktop, 'run_desktop', side_effect=RuntimeError('模拟 "故障"')), patch.object(
            desktop, '_write_crash_log', return_value=Path(tmp) / '启动 日志'
        ), patch.object(desktop.subprocess, 'run') as alert:
            with patch.object(sys, 'argv', ['WeaveDesk', '-psn_0_123']), self.assertRaises(RuntimeError):
                desktop.main()
            command = alert.call_args.args[0]
            self.assertEqual(command[0], '/usr/bin/osascript')
            self.assertNotIn('模拟', command[2])
            self.assertIn('启动 日志', command[3])
            report = Path(tmp) / 'check.json'
            with patch.object(sys, 'argv', ['WeaveDesk', '--check-file', str(report)]), self.assertRaises(RuntimeError):
                desktop.main()
            self.assertFalse(json.loads(report.read_text(encoding='utf-8'))['ok'])
            alert.assert_called_once()

    @patch('builtins.print')
    def test_macos_build_options_and_bundle_validation(self, _print):
        with tempfile.TemporaryDirectory() as tmp, patch.object(sys, 'platform', 'darwin'), patch.object(
            build_desktop, 'generate_macos_icns', return_value=Path(tmp) / 'icon.icns'
        ), patch.object(build_desktop.subprocess, 'run') as run, patch.object(
            importlib.util, 'find_spec', return_value=None
        ) as find:
            dist = (Path(tmp) / '织台 测试').resolve()
            bundle = dist / 'WeaveDesk.app'
            with self.assertRaisesRegex(SystemExit, 'onefile'):
                build_desktop.build(onefile=True, distpath=dist)
            with self.assertRaisesRegex(SystemExit, 'pyobjc-framework-WebKit'):
                build_desktop.build(distpath=dist)
            run.assert_not_called()
            find.return_value = object()
            with self.assertRaisesRegex(RuntimeError, '缺少文件'):
                build_desktop.build(distpath=dist)
            for name in ('Contents/MacOS/WeaveDesk', 'Contents/Resources/app/web/index.html', 'Contents/Info.plist'):
                path = bundle / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
            self.assertEqual(build_desktop.build(distpath=dist, target_arch='arm64'), bundle)
            args = run.call_args.args[0]
            self.assertIn('--onedir', args)
            self.assertIn('webview.platforms.cocoa', args)
            self.assertIn('com.weavedesk.desktop', args)
            self.assertEqual(args[args.index('--target-arch') + 1], 'arm64')
            self.assertIn(f'{ROOT / "app" / "web"}:app/web', args)


if __name__ == '__main__':
    unittest.main()
