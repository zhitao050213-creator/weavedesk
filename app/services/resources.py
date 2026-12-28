from __future__ import annotations

import datetime as dt
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
import store

PICK_DIR_TIMEOUT_SECONDS = 120
MAC_PICK_FOLDER_SCRIPT = (
    'on run argv\n'
    '  set startPath to item 1 of argv\n'
    '  if startPath is not "" then\n'
    '    set chosen to choose folder with prompt "选择项目本地文件夹" default location (POSIX file startPath)\n'
    '  else\n'
    '    set chosen to choose folder with prompt "选择项目本地文件夹"\n'
    '  end if\n'
    '  return POSIX path of chosen\n'
    'end run'
)
WIN_PICK_FOLDER_SCRIPT = (
    'Add-Type -AssemblyName System.Windows.Forms; '
    '$dlg = New-Object System.Windows.Forms.FolderBrowserDialog; '
    '$dlg.Description = "选择项目本地文件夹"; '
    '$init = $env:WEAVEDESK_PICK_INIT_DIR; '
    'if ($init -and (Test-Path -LiteralPath $init -PathType Container)) { $dlg.SelectedPath = $init }; '
    'if ($dlg.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { Write-Output $dlg.SelectedPath }'
)


class ResourcesMixin:
    def read_project_file(self, project_id: str, rel_path: str, max_bytes: int = 120_000) -> dict:
        """Safely read a UTF-8 text file inside the project's root for inline sidebar preview."""
        _, project = self._find_project(project_id)
        clean = (rel_path or '').replace('\\', '/').strip().lstrip('/')
        if not clean or '..' in clean.split('/'):
            raise ValueError('非法文件路径')
        blocked_top = {'.git', '.local-memory', '.memory'}
        if clean.split('/')[0] in blocked_top:
            raise ValueError('禁止通过文件预览直接读取内部数据目录')

        root = Path(project['root']).resolve()
        target = (root / clean).resolve()
        if root not in target.parents and target != root:
            raise ValueError('文件路径超出当前项目根目录范围')
        if not target.is_file():
            raise KeyError(f'文件不存在：{clean}')

        st = target.stat()
        raw_bytes = target.read_bytes()
        truncated = len(raw_bytes) > max_bytes
        sample = raw_bytes[:max_bytes]
        if b'\x00' in sample[:4096]:
            return {
                'path': clean,
                'exists': True,
                'binary': True,
                'size': st.st_size,
                'updated_at': dt.datetime.fromtimestamp(st.st_mtime).isoformat(timespec='seconds'),
                'content': '（检测到二进制文件，暂不支持文本预览）',
                'truncated': False,
                'lines': 0,
            }
        text = store.redact(sample.decode('utf-8', errors='replace'))
        return {
            'path': clean,
            'exists': True,
            'binary': False,
            'size': st.st_size,
            'updated_at': dt.datetime.fromtimestamp(st.st_mtime).isoformat(timespec='seconds'),
            'content': text,
            'truncated': truncated,
            'lines': text.count('\n') + (1 if text else 0),
        }

    def _collect_checked_resources(self, project_id: str, project: dict, max_per_file: int = 2000, max_total: int = 6000) -> list[dict]:
        collected = []
        used = 0
        for res in project.get('resources') or []:
            if not res.get('checked', True):
                continue
            rel = (res.get('path') or '').strip()
            if not rel:
                continue
            try:
                info = self.read_project_file(project_id, rel, max_bytes=32_000)
            except Exception:
                continue
            if info.get('binary'):
                continue
            content = (info.get('content') or '').strip()
            if not content:
                continue
            remaining = max_total - used
            if remaining <= 0:
                break
            cap = min(max_per_file, remaining)
            if len(content) > cap:
                content = content[:cap].rstrip() + '\n…（已按上下文预算截断）'
            collected.append({'path': rel, 'content': content})
            used += len(content)
        return collected


    # ==================== VISUAL FILE PICKER, IMPORT & ONE-CLICK HOOKS ====================

    ALLOWED_IMPORT_EXTS = {
        '.md', '.markdown', '.txt', '.json', '.py', '.csv', '.yaml', '.yml',
        '.toml', '.html', '.css', '.js', '.ts', '.sql', '.log',
    }

    def list_project_files(self, project_id: str, q: str = '', limit: int = 200) -> dict:
        """List safe relative files inside project root for the visual resource picker."""
        _, project = self._find_project(project_id)
        root = Path(project['root']).resolve()
        mounted_set = {
            str(r.get('path') or '').replace('\\', '/').strip()
            for r in (project.get('resources') or [])
            if r.get('path')
        }
        q_low = (q or '').strip().lower()
        ignore_dirs = {'.git', '.local-memory', '.memory', '.worktrees', '__pycache__', '.venv', 'node_modules'}
        items = []
        if root.is_dir():
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = sorted(d for d in dirnames if d not in ignore_dirs and not d.startswith('.'))
                for fn in sorted(filenames):
                    if fn.startswith('.') or fn.endswith(('.pyc', '.sqlite', '.sqlite-wal', '.sqlite-shm')):
                        continue
                    fp = Path(dirpath) / fn
                    try:
                        st = fp.stat()
                    except OSError:
                        continue
                    rel = fp.relative_to(root).as_posix()
                    if q_low and q_low not in rel.lower():
                        continue
                    items.append(
                        {
                            'path': rel,
                            'name': fn,
                            'size': st.st_size,
                            'mounted': rel in mounted_set,
                        }
                    )
                    if len(items) >= limit:
                        break
                if len(items) >= limit:
                    break
        return {'project_id': project['id'], 'root': str(root), 'files': items}

    def import_project_file(self, payload: dict) -> dict:
        """Save an uploaded/dropped text file into <project_root>/resources/ and mount it."""
        project_id = (payload.get('project_id') or '').strip()
        state, project = self._find_project(project_id)
        raw_name = str(payload.get('filename') or '').strip()
        content = payload.get('content')
        if not raw_name or content is None:
            raise ValueError('文件名与文件内容不能为空')
        if not isinstance(content, str):
            raise ValueError('目前仅支持导入 UTF-8 文本类资料')
        if any(c in raw_name for c in ('/', '\\', '\x00')) or '..' in raw_name:
            raise ValueError('非法文件名，禁止包含路径分隔符或上级目录引用')
        safe_name = re.sub(r'[^a-zA-Z0-9\u4e00-\u9fff._ -]+', '_', raw_name).strip(' .')
        if not safe_name:
            raise ValueError('文件名无效')
        ext = Path(safe_name).suffix.lower()
        if ext not in self.ALLOWED_IMPORT_EXTS:
            raise ValueError(f'暂不支持导入 {ext or "无后缀"} 文件，请导入 Markdown / TXT / CSV / JSON / 代码等文本资料')
        encoded = content.encode('utf-8')
        if len(encoded) > 512 * 1024:
            raise ValueError('单份导入资料不能超过 512 KB')

        root = Path(project['root']).resolve()
        dest_dir = (root / 'resources').resolve()
        dest_dir.mkdir(parents=True, exist_ok=True)
        target = (dest_dir / safe_name).resolve()
        if dest_dir not in target.parents:
            raise ValueError('目标路径超出项目 resources 目录范围')
        target.write_bytes(encoded)
        rel_path = target.relative_to(root).as_posix()

        resources = list(project.get('resources') or [])
        existing = next((r for r in resources if str(r.get('path') or '').replace('\\', '/') == rel_path), None)
        if existing is not None:
            existing['checked'] = True
        else:
            resources.append({'path': rel_path, 'label': safe_name, 'checked': True})
        project['resources'] = resources
        project['updated_at'] = dt.datetime.now().isoformat(timespec='seconds')
        self._save_state(state)
        return {
            'path': rel_path,
            'label': safe_name,
            'size': len(encoded),
            'resources': resources,
        }

    def pick_local_directory(self, initial_dir: str = '') -> dict:
        """Open the OS native folder picker dialog (works in both browser and desktop modes)."""
        start_dir = ''
        raw_init = (initial_dir or '').strip()
        if raw_init:
            try:
                cand = Path(raw_init).expanduser().resolve()
                if cand.is_dir():
                    start_dir = str(cand)
            except OSError:
                start_dir = ''
        if not start_dir:
            for fallback in (self.repo_root, Path.home()):
                try:
                    if fallback.is_dir():
                        start_dir = str(fallback.resolve())
                        break
                except OSError:
                    continue

        if sys.platform == 'darwin':
            try:
                proc = subprocess.run(
                    ['/usr/bin/osascript', '-e', MAC_PICK_FOLDER_SCRIPT, '--', start_dir],
                    capture_output=True,
                    text=True,
                    timeout=PICK_DIR_TIMEOUT_SECONDS,
                    check=False,
                )
            except subprocess.TimeoutExpired as exc:
                raise ValueError('等待选择文件夹超时，请重试或手动粘贴路径') from exc
            except OSError as exc:
                raise ValueError(f'无法打开系统文件夹选择器：{exc}') from exc
            if proc.returncode != 0:
                stderr = (proc.stderr or '').strip()
                if '-128' in stderr or 'User canceled' in stderr or '用户已取消' in stderr:
                    return {'path': '', 'cancelled': True}
                raise ValueError(stderr or '打开系统文件夹选择器失败，请改用手动粘贴路径')
            chosen = (proc.stdout or '').strip()
        elif sys.platform == 'win32':
            env = dict(os.environ)
            if start_dir:
                env['WEAVEDESK_PICK_INIT_DIR'] = start_dir
            else:
                env.pop('WEAVEDESK_PICK_INIT_DIR', None)
            try:
                proc = subprocess.run(
                    ['powershell', '-NoProfile', '-STA', '-Command', WIN_PICK_FOLDER_SCRIPT],
                    capture_output=True,
                    text=True,
                    timeout=PICK_DIR_TIMEOUT_SECONDS,
                    env=env,
                    check=False,
                )
            except subprocess.TimeoutExpired as exc:
                raise ValueError('等待选择文件夹超时，请重试或手动粘贴路径') from exc
            except OSError as exc:
                raise ValueError(f'无法打开系统文件夹选择器：{exc}') from exc
            if proc.returncode != 0:
                raise ValueError((proc.stderr or '').strip() or '打开系统文件夹选择器失败')
            chosen = (proc.stdout or '').strip()
            if not chosen:
                return {'path': '', 'cancelled': True}
        else:
            zenity = shutil.which('zenity')
            kdialog = shutil.which('kdialog')
            if zenity:
                cmd = [zenity, '--file-selection', '--directory', '--title=选择项目本地文件夹']
                if start_dir:
                    cmd.append(f'--filename={start_dir.rstrip("/")}/')
            elif kdialog:
                cmd = [kdialog, '--getexistingdirectory', start_dir or str(Path.home())]
            else:
                raise ValueError('当前系统未安装图形目录选择器，请直接粘贴目录路径')
            try:
                proc = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    timeout=PICK_DIR_TIMEOUT_SECONDS,
                    check=False,
                )
            except subprocess.TimeoutExpired as exc:
                raise ValueError('等待选择文件夹超时，请重试或手动粘贴路径') from exc
            except OSError as exc:
                raise ValueError(f'无法打开系统文件夹选择器：{exc}') from exc
            if proc.returncode != 0:
                return {'path': '', 'cancelled': True}
            chosen = (proc.stdout or '').strip()

        if not chosen:
            return {'path': '', 'cancelled': True}
        resolved = Path(chosen).expanduser().resolve()
        if not resolved.is_dir():
            raise ValueError(f'所选路径不是有效目录：{chosen}')
        return {'path': str(resolved), 'cancelled': False}
