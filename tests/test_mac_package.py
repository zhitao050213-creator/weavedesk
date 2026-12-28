"""Offline acceptance tests for the macOS double-clickable WeaveDesk.app package."""
from __future__ import annotations

import json
from pathlib import Path
import plistlib
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.build_mac_package import (  # noqa: E402
    APP_BUNDLE_NAME,
    APP_PAYLOAD_REL,
    COMMAND_FILENAME,
    PACKAGE_NAME,
    README_FILENAME,
    build_mac_package,
)

FORBIDDEN_PATH_PARTS = (
    '.local-memory',
    '.archify',
    '.git',
    '.worktrees',
    '__pycache__',
)
FORBIDDEN_SUFFIXES = (
    '.pyc',
    '.pyo',
    '.sqlite',
    '.sqlite3',
    '.db',
    '.log',
    '.pem',
    '.key',
    '.secret',
)


class MacPackageTests(unittest.TestCase):
    def test_build_app_bundle_privacy_permissions_and_single_instance(self) -> None:
        with tempfile.TemporaryDirectory(prefix='weavedesk_mac_pkg_') as tmp_dir:
            tmp_path = Path(tmp_dir)
            zip_path = tmp_path / f'{PACKAGE_NAME}.zip'
            built = build_mac_package(output_path=zip_path, repo_root=REPO_ROOT)

            self.assertEqual(built, zip_path.resolve())
            self.assertTrue(built.is_file(), '应成功生成 macOS 便携试用压缩包')
            self.assertGreater(built.stat().st_size, 0)

            with zipfile.ZipFile(built, 'r') as zf:
                names = zf.namelist()
                self.assertTrue(names, '压缩包不应为空')

                required_entries = (
                    f'{PACKAGE_NAME}/{APP_BUNDLE_NAME}/Contents/Info.plist',
                    f'{PACKAGE_NAME}/{APP_BUNDLE_NAME}/Contents/MacOS/WeaveDesk',
                    f'{PACKAGE_NAME}/{APP_PAYLOAD_REL}/app/server.py',
                    f'{PACKAGE_NAME}/{APP_PAYLOAD_REL}/app/desktop.py',
                    f'{PACKAGE_NAME}/{APP_PAYLOAD_REL}/app/web/index.html',
                    f'{PACKAGE_NAME}/{APP_PAYLOAD_REL}/harness/registry.py',
                    f'{PACKAGE_NAME}/{APP_PAYLOAD_REL}/memory/src/store.py',
                    f'{PACKAGE_NAME}/{APP_PAYLOAD_REL}/scripts/mac_local.py',
                    f'{PACKAGE_NAME}/{APP_PAYLOAD_REL}/AGENTS.md',
                    f'{PACKAGE_NAME}/{COMMAND_FILENAME}',
                    f'{PACKAGE_NAME}/{README_FILENAME}',
                )
                for expected in required_entries:
                    self.assertIn(expected, names, f'缺少必要文件：{expected}')

                for name in names:
                    parts = Path(name).parts
                    for forbidden in FORBIDDEN_PATH_PARTS:
                        self.assertNotIn(forbidden, parts, f'压缩包包含禁止目录 {forbidden}: {name}')
                    self.assertFalse(
                        name.startswith(f'{PACKAGE_NAME}/{APP_PAYLOAD_REL}/memory/data/'),
                        f'压缩包不应包含本地数据目录：{name}',
                    )
                    lower_name = name.lower()
                    for suffix in FORBIDDEN_SUFFIXES:
                        self.assertFalse(
                            lower_name.endswith(suffix),
                            f'压缩包包含禁止文件类型 {suffix}: {name}',
                        )
                    self.assertNotEqual(Path(name).name, '.env', f'压缩包包含敏感配置文件：{name}')
                    self.assertFalse(
                        Path(name).name.startswith('.env.'),
                        f'压缩包包含敏感配置文件：{name}',
                    )

                plist_data = plistlib.loads(zf.read(f'{PACKAGE_NAME}/{APP_BUNDLE_NAME}/Contents/Info.plist'))
                self.assertEqual(plist_data['CFBundleExecutable'], 'WeaveDesk')
                self.assertEqual(plist_data['CFBundlePackageType'], 'APPL')
                self.assertTrue(plist_data['LSUIElement'])

                for exec_rel in (
                    f'{PACKAGE_NAME}/{APP_BUNDLE_NAME}/Contents/MacOS/WeaveDesk',
                    f'{PACKAGE_NAME}/{COMMAND_FILENAME}',
                ):
                    info = zf.getinfo(exec_rel)
                    raw_bytes = zf.read(exec_rel)
                    self.assertNotIn(b'\r', raw_bytes, f'{exec_rel} 必须使用 Unix LF 换行')
                    self.assertEqual(info.create_system, 3, f'{exec_rel} 必须标记 Unix zip 属性')
                    unix_mode = (info.external_attr >> 16) & 0o777
                    self.assertEqual(unix_mode, 0o755, f'{exec_rel} 必须具备 0o755 权限')

                readme_bytes = zf.read(f'{PACKAGE_NAME}/{README_FILENAME}')
                self.assertNotIn(b'\r', readme_bytes)
                readme_text = readme_bytes.decode('utf-8')
                self.assertIn('WeaveDesk.app', readme_text)
                self.assertIn('xattr -dr com.apple.quarantine', readme_text)
                self.assertIn('仍要打开', readme_text)

                extract_dir = tmp_path / 'unpacked'
                zf.extractall(extract_dir)

            unpacked_root = extract_dir / PACKAGE_NAME
            mac_local_script = unpacked_root / APP_PAYLOAD_REL / 'scripts' / 'mac_local.py'
            self.assertTrue(mac_local_script.is_file())

            isolated_base = tmp_path / 'isolated_base'
            # 1. Headless --check
            result = subprocess.run(
                [
                    sys.executable,
                    '-B',
                    '-X',
                    'utf8',
                    str(mac_local_script),
                    '--check',
                    '--base',
                    str(isolated_base),
                    '--port',
                    '0',
                ],
                cwd=str(unpacked_root),
                capture_output=True,
                text=True,
                encoding='utf-8',
                timeout=45,
                check=False,
            )
            self.assertEqual(
                result.returncode,
                0,
                f'解压后独立运行 mac_local.py --check 失败：\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}',
            )
            self.assertIn('/api/home', result.stdout)
            self.assertTrue((isolated_base / 'workspace').is_dir())
            self.assertTrue((isolated_base / 'local-memory').is_dir())

            # 2. Single-instance reuse verification (--reuse-only returns 1 before start, 0 while live)
            reuse_before = subprocess.run(
                [sys.executable, '-B', '-X', 'utf8', str(mac_local_script), '--reuse-only', '--no-browser', '--base', str(isolated_base)],
                capture_output=True,
                text=True,
                encoding='utf-8',
                timeout=15,
                check=False,
            )
            self.assertEqual(reuse_before.returncode, 1)

            bg_proc = subprocess.Popen(
                [sys.executable, '-B', '-X', 'utf8', str(mac_local_script), '--no-browser', '--base', str(isolated_base)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            try:
                inst_file = isolated_base / 'server_instance.json'
                deadline = time.monotonic() + 15.0
                while time.monotonic() < deadline and not inst_file.is_file():
                    time.sleep(0.1)
                self.assertTrue(inst_file.is_file(), '运行中的实例应写入 server_instance.json')
                inst_data = json.loads(inst_file.read_text(encoding='utf-8'))
                self.assertTrue(str(inst_data.get('url', '')).startswith('http://127.0.0.1:'))

                reuse_live = subprocess.run(
                    [sys.executable, '-B', '-X', 'utf8', str(mac_local_script), '--reuse-only', '--no-browser', '--base', str(isolated_base)],
                    capture_output=True,
                    text=True,
                    encoding='utf-8',
                    timeout=15,
                    check=False,
                )
                self.assertEqual(reuse_live.returncode, 0, reuse_live.stderr)
                self.assertIn(inst_data['url'], reuse_live.stdout)
            finally:
                bg_proc.terminate()
                try:
                    bg_proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    bg_proc.kill()
                    bg_proc.wait(timeout=5)


if __name__ == '__main__':
    unittest.main()
