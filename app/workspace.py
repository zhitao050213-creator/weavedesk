"""WeaveDesk local workspace registry, explainable memory recall, and observability bridge.

Pure Python standard library; reuses memory/src/ directly without modifying its return contracts.
"""
from __future__ import annotations

import sys
from pathlib import Path

BUNDLE_ROOT = (
    Path(sys._MEIPASS)
    if (getattr(sys, 'frozen', False) and hasattr(sys, '_MEIPASS'))
    else Path(__file__).resolve().parent.parent
)
REPO_ROOT = (
    Path(sys.executable).resolve().parent
    if getattr(sys, 'frozen', False)
    else Path(__file__).resolve().parent.parent
)
MEMORY_SRC = BUNDLE_ROOT / 'memory' / 'src'
if str(BUNDLE_ROOT) not in sys.path:
    sys.path.insert(0, str(BUNDLE_ROOT))
if str(MEMORY_SRC) not in sys.path:
    sys.path.insert(0, str(MEMORY_SRC))

import datetime as dt
import io
import json
import re
import sqlite3
import threading
import urllib.request
from contextlib import redirect_stdout
import config as cfg
import paths
import store
from harness import HarnessError, HarnessManager
from app.services.agent_defaults import DEFAULT_AGENT_MODELS
from app.services.shared import (
    _raw_dir_for_project,
    _safe_read_json,
    _write_json_atomic,
)
from app.services.projects import distill_idea_summary, _default_resources_for, ProjectsMixin
from app.services.overview import OverviewMixin
from app.services.agents import AgentsMixin
from app.services.recall import RecallMixin
from app.services.detail import DetailMixin
from app.services.decisions import DecisionsMixin
from app.services.resources import ResourcesMixin
from app.services.archive import ArchiveMixin
from app.services.conversations import ConversationsMixin


def _list_ollama_models(url: str = cfg.OLLAMA_URL) -> tuple[bool, list[str]]:
    tags_url = url.replace('/api/generate', '/api/tags')
    try:
        req = urllib.request.Request(tags_url, method='GET')
        with urllib.request.urlopen(req, timeout=0.6) as resp:
            if resp.status != 200:
                return False, []
            data = json.loads(resp.read().decode('utf-8'))
            names = [str(m.get('name') or '').strip() for m in (data.get('models') or []) if m.get('name')]
            chat_models = [n for n in names if not n.lower().startswith(('bge-', 'nomic-embed', 'mxbai-embed'))]
            return True, chat_models or names
    except Exception:
        return False, []


def _detect_codex_model() -> tuple[str, str]:
    """Read only non-secret model / reasoning_effort defaults from ~/.codex/config.toml."""
    cfg_file = Path.home() / '.codex' / 'config.toml'
    model = ''
    effort = ''
    if not cfg_file.is_file():
        return model, effort
    try:
        for raw_line in cfg_file.read_text(encoding='utf-8', errors='ignore').splitlines():
            line = raw_line.strip()
            if not line or line.startswith('#'):
                continue
            m = re.match(r'^model\s*=\s*["\']([^"\']+)["\']', line)
            if m and not model:
                model = m.group(1).strip()
            e = re.match(r'^model_reasoning_effort\s*=\s*["\']([^"\']+)["\']', line)
            if e and not effort:
                effort = e.group(1).strip().lower()
    except OSError:
        pass
    return model, effort


DEFAULT_GLOBAL_RULES = [
    {
        'id': 'GR-01',
        'title': '隐私与安全底线',
        'content': '所有项目均禁止将本地记忆库、私人日志、个人路径或真实密钥提交到公开仓库。',
        'enabled': True,
        'created_at': '2026-12-25T20:00:00',
        'updated_at': '2026-12-25T20:00:00',
    },
    {
        'id': 'GR-02',
        'title': '事实核验优先于猜测',
        'content': '所有对话中涉及精确参数、表格、代码实现或历史结论时，须先核对原件或代码，禁止编造与模糊猜测。',
        'enabled': True,
        'created_at': '2026-12-25T20:00:00',
        'updated_at': '2026-12-25T20:00:00',
    },
]


class AppWorkspace(
    ProjectsMixin,
    OverviewMixin,
    AgentsMixin,
    RecallMixin,
    DetailMixin,
    DecisionsMixin,
    ResourcesMixin,
    ArchiveMixin,
    ConversationsMixin,
):
    """Manages WeaveDesk projects, live memory reads, explainable recall, and local state."""

    def __init__(self, repo_root: Path = REPO_ROOT, data_dir: Path | None = None, state_file: Path | None = None):
        self.repo_root = Path(repo_root).resolve()
        self.data_dir = Path(data_dir).resolve() if data_dir else (self.repo_root / '.local-memory').resolve()
        self.state_file = Path(state_file).resolve() if state_file else (self.data_dir / 'app_state.json')
        self.harness = HarnessManager(self.data_dir)
        self._catalog_lock = threading.Lock()
        self._catalog_cache: tuple[str, float, list[dict]] | None = None
        self._catalog_refreshing = False
        self._project_tokens_cache: dict[str, tuple[int, int, int]] = {}
        self._ensure_state()

    def _ensure_state(self) -> None:
        if self.state_file.is_file():
            return
        main_proj = {
            'id': 'weavedesk',
            'parent_id': '',
            'code': '00',
            'window_tag': '',
            'name': 'WeaveDesk 织台',
            'root': str(self.repo_root),
            'data_dir': str(self.data_dir),
            'template': '软件开发',
            'status': 'active',
            'active_agent': 'Antigravity',
            'active_model': DEFAULT_AGENT_MODELS['Antigravity'][0],
            'reasoning_effort': 'high',
            'blocker': '',
            'next_todo': '',
            'resources': _default_resources_for(self.repo_root),
            'created_at': dt.datetime.now().isoformat(timespec='seconds'),
        }
        subs = self._discover_window_subprojects(main_proj)
        initial = {
            'version': 3,
            'custom_models': {},
            'global_rules': [dict(r) for r in DEFAULT_GLOBAL_RULES],
            'projects': [main_proj] + subs,
        }
        _write_json_atomic(self.state_file, initial)

    def _load_state(self) -> dict:
        self._ensure_state()
        data = _safe_read_json(self.state_file, {'version': 3, 'projects': [], 'global_rules': []})
        if not isinstance(data, dict) or not isinstance(data.get('projects'), list):
            return {'version': 3, 'projects': [], 'global_rules': [dict(r) for r in DEFAULT_GLOBAL_RULES]}
        dirty = False
        # Upgrade v1 -> v2 seamlessly: add parent_id/code fields & auto-discover 01~07 sub-projects once
        if int(data.get('version') or 1) < 2:
            for p in data['projects']:
                p.setdefault('parent_id', '')
                p.setdefault('code', '00' if p.get('id') == 'weavedesk' else '')
                p.setdefault('window_tag', '')
            main_wd = next((p for p in data['projects'] if p.get('id') == 'weavedesk' and not p.get('parent_id')), None)
            has_wd_subs = any(p.get('parent_id') == 'weavedesk' for p in data['projects'])
            if main_wd and not has_wd_subs:
                discovered = self._discover_window_subprojects(main_wd)
                existing_ids = {p['id'] for p in data['projects']}
                for s in discovered:
                    if s['id'] not in existing_ids:
                        data['projects'].append(s)
            data['version'] = 2
            dirty = True
        if int(data.get('version') or 2) < 3 or 'global_rules' not in data:
            if not isinstance(data.get('global_rules'), list):
                data['global_rules'] = [dict(r) for r in DEFAULT_GLOBAL_RULES]
            data['version'] = 3
            dirty = True
        if dirty:
            self._save_state(data)
        return data

    def _save_state(self, state: dict) -> None:
        _write_json_atomic(self.state_file, state)

    def _find_project(self, project_id: str) -> tuple[dict, dict]:
        state = self._load_state()
        for proj in state['projects']:
            if proj['id'] == project_id:
                return state, proj
        if state['projects'] and not project_id:
            return state, state['projects'][0]
        raise KeyError(f'Project not found: {project_id}')

    def _open_memory(self, project: dict) -> tuple[Path, sqlite3.Connection | None]:
        raw_dir = _raw_dir_for_project(project)
        db_file = paths.db_path_for(raw_dir)
        if raw_dir.is_dir():
            store.sync_index(raw_dir)
            return raw_dir, store.connect(raw_dir)
        if db_file.is_file():
            return raw_dir, store.connect(raw_dir)
        return raw_dir, None

    def install_project_hooks(self, project_id: str, *, dry_run: bool = False) -> dict:
        """Reuse memory/setup_hooks.py directly to install Antigravity & Codex hooks for a project."""
        _, project = self._find_project(project_id)
        root = Path(project['root']).resolve()
        data_dir = Path(project['data_dir']).resolve()
        if not root.is_dir():
            raise ValueError(f'项目目录不存在：{root}')

        mem_root = str(BUNDLE_ROOT / 'memory')
        if mem_root not in sys.path:
            sys.path.insert(0, mem_root)
        import setup_hooks  # noqa: E402

        py_exe = sys.executable
        if getattr(sys, 'frozen', False):
            import shutil

            import subprocess

            if not setup_hooks.BRIDGE_SCRIPT.is_file() or BUNDLE_ROOT.name.startswith('_MEI'):
                raise ValueError('跨端钩子需要固定的脚本目录，请使用完整解压的桌面文件夹版。')
            py_exe = shutil.which('python3') or shutil.which('python')
            if py_exe:
                try:
                    probe = subprocess.run(
                        [py_exe, '-I', '-c', 'import sys; sys.exit(sys.version_info < (3, 9))'],
                        capture_output=True, timeout=5,
                    )
                    if probe.returncode:
                        py_exe = None
                except (OSError, subprocess.TimeoutExpired):
                    py_exe = None
            if not py_exe:
                raise ValueError('跨端钩子需要 Python 3.9 或更高版本。可取消勾选，继续使用织台内置记忆。')

        buf = io.StringIO()
        with redirect_stdout(buf):
            setup_hooks.install_hooks(root, data_dir, py_exe, dry_run=bool(dry_run))

        return {
            'ok': True,
            'dry_run': bool(dry_run),
            'project_id': project['id'],
            'project_root': str(root),
            'data_dir': str(data_dir),
            'agents_hook': str(root / '.agents' / 'hooks.json'),
            'codex_hook': str(root / '.codex' / 'hooks.json'),
            'output': buf.getvalue().strip(),
            'agent_catalog': self._build_agent_catalog(),
        }

    @staticmethod
    def _probe_codex_model():
        return _detect_codex_model()

    @staticmethod
    def _probe_ollama_models(url):
        return _list_ollama_models(url)
