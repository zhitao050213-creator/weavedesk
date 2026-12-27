"""Run the local WeaveDesk web UI without a desktop shell or third-party dependencies.

Supports single-instance reuse so double-clicking WeaveDesk.app repeatedly
reopens the running workspace tab instead of spawning duplicate servers.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
from urllib.error import URLError
from urllib.request import urlopen
import webbrowser

ROOT = Path(__file__).resolve().parents[1]
for _entry in (str(ROOT / 'memory' / 'src'), str(ROOT), str(ROOT / 'app')):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

from desktop import _augment_macos_path, start_embedded_server  # noqa: E402

DEFAULT_BASE_DIR = Path.home() / 'Library' / 'Application Support' / 'WeaveDesk' / 'Mac-Local'
INSTANCE_FILENAME = 'server_instance.json'


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description='启动 WeaveDesk（织台）本地 Web 工作台（零第三方依赖）',
    )
    parser.add_argument(
        '--check',
        action='store_true',
        help='无头自检：启动本地服务、请求 /api/home 校验初始化成功后优雅退出',
    )
    parser.add_argument(
        '--reuse-only',
        action='store_true',
        help='仅检测是否已有运行中的本地实例；若在线则打开浏览器并返回 0，否则返回 1',
    )
    parser.add_argument(
        '--base',
        type=Path,
        default=DEFAULT_BASE_DIR,
        help='本地工作区与记忆数据目录（默认 ~/Library/Application Support/WeaveDesk/Mac-Local）',
    )
    parser.add_argument(
        '--host',
        default='127.0.0.1',
        help='监听地址（默认 127.0.0.1）',
    )
    parser.add_argument(
        '--port',
        type=int,
        default=0,
        help='监听端口（默认 0，自动选择空闲端口）',
    )
    parser.add_argument(
        '--no-browser',
        action='store_true',
        help='仅启动本地服务，不自动打开浏览器',
    )
    return parser.parse_args(argv)


def _probe_live_url(url: str, timeout: float = 1.5) -> bool:
    if not url or not url.startswith(('http://127.0.0.1:', 'http://localhost:')):
        return False
    try:
        with urlopen(f'{url}/api/home', timeout=timeout) as response:
            if response.status != 200:
                return False
            payload = json.load(response)
            return isinstance(payload, dict) and 'projects' in payload
    except (OSError, URLError, ValueError):
        return False


def _try_reuse_running_instance(instance_file: Path, *, open_browser: bool) -> str:
    if not instance_file.is_file():
        return ''
    try:
        info = json.loads(instance_file.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return ''
    url = str(info.get('url') or '').strip() if isinstance(info, dict) else ''
    if not _probe_live_url(url):
        return ''
    if open_browser:
        webbrowser.open(url)
    return url


def _write_instance_file(instance_file: Path, url: str) -> None:
    tmp = instance_file.with_suffix('.tmp')
    payload = json.dumps({'pid': os.getpid(), 'url': url}, ensure_ascii=False)
    tmp.write_text(payload, encoding='utf-8')
    tmp.replace(instance_file)


def _remove_owned_instance_file(instance_file: Path) -> None:
    if not instance_file.is_file():
        return
    try:
        info = json.loads(instance_file.read_text(encoding='utf-8'))
        if isinstance(info, dict) and info.get('pid') == os.getpid():
            instance_file.unlink(missing_ok=True)
    except (OSError, ValueError):
        pass


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    _augment_macos_path()
    base_dir = args.base.expanduser().resolve()
    workspace = base_dir / 'workspace'
    data_dir = base_dir / 'local-memory'
    workspace.mkdir(parents=True, exist_ok=True)
    data_dir.mkdir(parents=True, exist_ok=True)
    instance_file = base_dir / INSTANCE_FILENAME

    if args.reuse_only:
        existing_url = _try_reuse_running_instance(instance_file, open_browser=not args.no_browser)
        if existing_url:
            print(f'已唤醒运行中的织台实例：{existing_url}', flush=True)
            return 0
        return 1

    if not args.check and args.port == 0:
        existing_url = _try_reuse_running_instance(instance_file, open_browser=not args.no_browser)
        if existing_url:
            print(f'织台已在运行，已在浏览器打开 {existing_url} 。', flush=True)
            return 0

    httpd, url, thread = start_embedded_server(args.host, args.port, workspace, data_dir)
    owns_instance = not args.check
    if owns_instance:
        _write_instance_file(instance_file, url)
    try:
        print(f'织台已启动，请在浏览器打开 {url} 。按 Control+C 退出。', flush=True)
        if args.check:
            if not _probe_live_url(url, timeout=30.0):
                raise RuntimeError('首页自检未通过（/api/home 返回异常）')
            print(f'自检通过：{url}/api/home 初始化正常。', flush=True)
            return 0
        if not args.no_browser:
            webbrowser.open(url)
        while thread.is_alive():
            thread.join(timeout=0.5)
        return 0
    except KeyboardInterrupt:
        print('\n正在停止织台本地服务...', flush=True)
        return 0
    finally:
        if owns_instance:
            _remove_owned_instance_file(instance_file)
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=2)


if __name__ == '__main__':
    raise SystemExit(main())
