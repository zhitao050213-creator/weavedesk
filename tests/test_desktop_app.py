"""Tests for WeaveDesk native desktop launcher and icon builder (no GUI display required)."""
import importlib.util
import json
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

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
        with tempfile.TemporaryDirectory() as tmp:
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

            fake_res = type('Proc', (), {'returncode': 0, 'stdout': '/usr/bin:/opt/homebrew/bin:/custom/cli'})()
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


if __name__ == '__main__':
    unittest.main()
