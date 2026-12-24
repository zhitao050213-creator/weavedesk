"""WeaveDesk local workspace registry, explainable memory recall, and observability bridge.

Pure Python standard library; reuses memory/src/ directly without modifying its return contracts.
"""
from __future__ import annotations

import collections
import datetime as dt
import json
import math
import os
import re
import sqlite3
import sys
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
MEMORY_SRC = REPO_ROOT / 'memory' / 'src'
if str(MEMORY_SRC) not in sys.path:
    sys.path.insert(0, str(MEMORY_SRC))

import associations  # noqa: E402
import config as cfg  # noqa: E402
import decisions  # noqa: E402
import paths  # noqa: E402
import store  # noqa: E402

CJK_RE = re.compile(r'[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]')
STATUS_LABELS = {
    'active': '进行中',
    'paused': '已暂停',
    'attention': '待裁定',
}
DECISION_STATUS_LABELS = {
    'active': '现行',
    'pending': '待确认',
    'superseded': '已替代',
    'retracted': '已撤回',
    'conflict': '冲突待裁定',
    'unverified': '待核实',
}
DELIVERABLE_STATUS_LABELS = {
    'current': '最新',
    'stale': '前提已变更',
    'conflict': '冲突待裁定',
}


def estimate_tokens(text: str) -> int:
    """Deterministic local token estimate (CJK ~0.72 tok/char, ASCII/other ~0.28 tok/char)."""
    if not text:
        return 0
    cjk = len(CJK_RE.findall(text))
    other = max(0, len(text) - cjk)
    return max(1, int(round(cjk * 0.72 + other * 0.28)))


def _safe_iso_date(ts_str: str) -> str:
    if not ts_str:
        return ''
    return str(ts_str)[:10]


def _slugify(name: str) -> str:
    slug = re.sub(r'[^a-zA-Z0-9\u4e00-\u9fff]+', '-', (name or '').strip()).strip('-').lower()
    return slug or 'project'


def _default_resources_for(root: Path) -> list[dict]:
    candidates = [
        ('README.md', '项目总览 README'),
        ('AGENTS.md', '协作与记忆规则 AGENTS'),
        ('memory/README.md', '记忆引擎说明 V0.5'),
        ('harness/README.md', '多 Agent 调度层说明'),
        ('app/README.md', '图形界面层说明'),
    ]
    found = []
    for rel, label in candidates:
        p = root / rel
        if p.is_file():
            found.append({'path': rel, 'label': label, 'checked': True})
    if not found and root.is_dir():
        for child in sorted(root.iterdir()):
            if child.is_file() and not child.name.startswith('.') and child.suffix.lower() in {'.md', '.txt', '.json', '.py'}:
                found.append({'path': child.name, 'label': child.name, 'checked': True})
                if len(found) >= 4:
                    break
    return found


def _raw_dir_for_project(project: dict) -> Path:
    data_dir = Path(project['data_dir'])
    return data_dir / 'raw'


def _safe_read_json(path: Path, default):
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except Exception:
        return default


def _write_json_atomic(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
    os.replace(tmp, path)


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


def _dedupe_keep_order(items: list[str]) -> list[str]:
    seen = set()
    out = []
    for x in items:
        s = str(x or '').strip()
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out


DEFAULT_AGENT_MODELS = {
    'Antigravity': ['Gemini 3 Pro (High)', 'Gemini 3 Pro (Medium)', 'Gemini 3 Flash', 'Claude Sonnet 4.5'],
    'Codex': ['gpt-6.2-sol', 'gpt-5.4', 'o3', 'o4-mini'],
    'DSH': ['deepseek-chat', 'deepseek-reasoner'],
    'Ollama': [cfg.OLLAMA_MODEL],
}
VALID_EFFORTS = ('low', 'medium', 'high')
EFFORT_LABELS = {'low': '低', 'medium': '中', 'high': '高'}


class AppWorkspace:
    """Manages WeaveDesk projects, live memory reads, explainable recall, and local state."""

    def __init__(self, repo_root: Path = REPO_ROOT, data_dir: Path | None = None, state_file: Path | None = None):
        self.repo_root = Path(repo_root).resolve()
        self.data_dir = Path(data_dir).resolve() if data_dir else (self.repo_root / '.local-memory').resolve()
        self.state_file = Path(state_file).resolve() if state_file else (self.data_dir / 'app_state.json')
        self._ensure_state()

    def _ensure_state(self) -> None:
        if self.state_file.is_file():
            return
        initial = {
            'version': 1,
            'custom_models': {},
            'projects': [
                {
                    'id': 'weavedesk',
                    'name': 'WeaveDesk 织台',
                    'root': str(self.repo_root),
                    'data_dir': str(self.data_dir),
                    'template': '软件开发',
                    'status': 'active',
                    'active_agent': 'Antigravity',
                    'active_model': 'Gemini 3 Pro (High)',
                    'reasoning_effort': 'high',
                    'blocker': 'Slice 1 首页与项目页联调中；DSH 自动归档与手动批量导入的会话范围边界待对齐',
                    'next_todo': '验收首页状态卡/记忆决策分离搜索、项目卡点条与热温冷降级理由，随后接入 Harness 实时对话',
                    'resources': _default_resources_for(self.repo_root),
                    'created_at': dt.datetime.now().isoformat(timespec='seconds'),
                }
            ],
        }
        _write_json_atomic(self.state_file, initial)

    def _load_state(self) -> dict:
        self._ensure_state()
        data = _safe_read_json(self.state_file, {'version': 1, 'projects': []})
        if not isinstance(data, dict) or not isinstance(data.get('projects'), list):
            return {'version': 1, 'projects': []}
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

    def _project_decisions(self, project: dict) -> list[dict]:
        raw_dir = _raw_dir_for_project(project)
        if not raw_dir.is_dir() and not paths.db_path_for(raw_dir).is_file():
            return []
        try:
            items = decisions.compute_states(raw_dir)
        except Exception:
            return []
        out = []
        for item in items:
            row = dict(item)
            row['project_id'] = project['id']
            row['project_name'] = project['name']
            row['status_label'] = DECISION_STATUS_LABELS.get(row.get('status', ''), row.get('status', ''))
            out.append(row)
        return out

    def _project_deliverables(self, project: dict, conn: sqlite3.Connection | None, decs: list[dict]) -> list[dict]:
        root = Path(project['root'])
        by_path: dict[str, dict] = {}

        # 1. Decision dependencies (highest signal: carry stale/conflict alerts)
        for d in decs:
            for dep in d.get('dependencies') or []:
                ref = (dep.get('target_ref') or '').replace('\\', '/').strip()
                if not ref:
                    continue
                st = dep.get('status') or 'current'
                entry = by_path.setdefault(
                    ref,
                    {
                        'path': ref,
                        'source': 'decision_dep',
                        'source_label': '决策绑定稿件',
                        'status': st,
                        'status_label': DELIVERABLE_STATUS_LABELS.get(st, st),
                        'linked_decision': d.get('event_id', ''),
                        'linked_topic': d.get('topic', ''),
                        'linked_turn_uid': '',
                        'updated_at': d.get('occurred_at', '')[:19],
                    },
                )
                if st in ('conflict', 'stale'):
                    entry['status'] = st
                    entry['status_label'] = DELIVERABLE_STATUS_LABELS.get(st, st)
                    entry['linked_decision'] = d.get('event_id', '')
                    entry['linked_topic'] = d.get('topic', '')

        # 2. V0.5 turn_files (verified file edits captured by Stop hook)
        if conn is not None:
            try:
                rows = conn.execute(
                    """
                    SELECT tf.path, tf.turn_uid, t.created_at, t.source
                    FROM turn_files tf
                    LEFT JOIN turns t ON t.turn_uid = tf.turn_uid
                    ORDER BY COALESCE(t.ts, 0) DESC, tf.path ASC
                    LIMIT 30
                    """
                ).fetchall()
                for r in rows:
                    rel = (r['path'] or '').replace('\\', '/').strip()
                    if not rel:
                        continue
                    if rel in by_path:
                        if not by_path[rel]['linked_turn_uid']:
                            by_path[rel]['linked_turn_uid'] = r['turn_uid']
                        continue
                    by_path[rel] = {
                        'path': rel,
                        'source': 'turn_files',
                        'source_label': f"AI 交付 ({r['source'] or 'Hook'})",
                        'status': 'current',
                        'status_label': '已核实改动',
                        'linked_decision': '',
                        'linked_topic': '',
                        'linked_turn_uid': r['turn_uid'] or '',
                        'updated_at': (r['created_at'] or '')[:19],
                    }
            except sqlite3.OperationalError:
                pass

        # 3. Fallback: recently modified project deliverables so new/fresh workspaces aren't empty
        if len(by_path) < 4 and root.is_dir():
            ignore_dirs = {'.git', '.local-memory', '.worktrees', '__pycache__', '.venv', 'node_modules'}
            candidates = []
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = [d for d in dirnames if d not in ignore_dirs and not d.startswith('.')]
                for fn in filenames:
                    if fn.startswith('.') or fn.endswith(('.pyc', '.sqlite', '.sqlite-wal', '.sqlite-shm')):
                        continue
                    fp = Path(dirpath) / fn
                    try:
                        mtime = fp.stat().st_mtime
                    except OSError:
                        continue
                    rel = fp.relative_to(root).as_posix()
                    candidates.append((mtime, rel))
            candidates.sort(reverse=True)
            for mtime, rel in candidates[:6]:
                if rel in by_path:
                    continue
                by_path[rel] = {
                    'path': rel,
                    'source': 'workspace',
                    'source_label': '工作区文件',
                    'status': 'current',
                    'status_label': '工作区最新',
                    'linked_decision': '',
                    'linked_topic': '',
                    'linked_turn_uid': '',
                    'updated_at': dt.datetime.fromtimestamp(mtime).isoformat(timespec='seconds'),
                }
                if len(by_path) >= 8:
                    break

        out = []
        for rel, item in by_path.items():
            full = root / rel
            item['exists'] = full.is_file()
            if item['exists'] and not item['updated_at']:
                try:
                    item['updated_at'] = dt.datetime.fromtimestamp(full.stat().st_mtime).isoformat(timespec='seconds')
                except OSError:
                    pass
            out.append(item)

        priority = {'conflict': 0, 'stale': 1, 'current': 2}
        out.sort(key=lambda x: (priority.get(x['status'], 2), x['source'] != 'decision_dep', x['source'] != 'turn_files', -(len(x['updated_at']) > 0), x['updated_at']), reverse=False)
        # Keep urgent status first, otherwise most recently updated first
        urgent = [x for x in out if x['status'] in ('conflict', 'stale')]
        normal = sorted([x for x in out if x['status'] not in ('conflict', 'stale')], key=lambda x: x.get('updated_at') or '', reverse=True)
        return (urgent + normal)[:12]

    def _collect_project_card(self, project: dict) -> tuple[dict, list[dict], list[dict], list[dict]]:
        raw_dir, conn = self._open_memory(project)
        decs = self._project_decisions(project)
        deliverables = self._project_deliverables(project, conn, decs)

        turn_count = 0
        est_tokens = 0
        recent_turns = []
        daily_rows = []
        latest_turn = None

        if conn is not None:
            try:
                rows = conn.execute(
                    """
                    SELECT turn_uid, session_id, source, window_tag, created_at, ts,
                           prompt_clean, answer_clean, clue, summary
                    FROM turns
                    WHERE category = 'normal'
                    ORDER BY ts DESC, turn_seq DESC
                    """
                ).fetchall()
                turn_count = len(rows)
                for r in rows:
                    p_tok = estimate_tokens(r['prompt_clean'] or '')
                    a_tok = estimate_tokens(r['answer_clean'] or '')
                    t_tok = p_tok + a_tok
                    est_tokens += t_tok
                    daily_rows.append((_safe_iso_date(r['created_at']), t_tok, r['source'] or 'Unknown'))
                    if len(recent_turns) < 30:
                        recent_turns.append(
                            {
                                'turn_uid': r['turn_uid'],
                                'session_id': r['session_id'],
                                'project_id': project['id'],
                                'project_name': project['name'],
                                'source': r['source'] or 'Unknown',
                                'window_tag': r['window_tag'] or '通用',
                                'created_at': (r['created_at'] or '')[:19],
                                'date': _safe_iso_date(r['created_at']),
                                'prompt_preview': (r['prompt_clean'] or '').strip().replace('\n', ' ')[:110],
                                'clue': r['clue'] or '',
                                'summary': (r['summary'] or (r['answer_clean'] or '').strip().replace('\n', ' ')[:140]),
                                'answer_chars': len(r['answer_clean'] or ''),
                                'est_tokens': t_tok,
                            }
                        )
                if recent_turns:
                    latest_turn = recent_turns[0]
            finally:
                conn.close()

        stale_count = sum(1 for d in decs for dep in (d.get('dependencies') or []) if dep.get('status') == 'stale')
        conflict_count = sum(1 for d in decs if d.get('status') == 'conflict') + sum(
            1 for d in decs for dep in (d.get('dependencies') or []) if dep.get('status') == 'conflict'
        )
        active_dec_count = sum(1 for d in decs if d.get('status') == 'active')
        pending_dec_count = sum(1 for d in decs if d.get('status') == 'pending')

        base_status = project.get('status', 'active')
        if base_status not in ('active', 'paused'):
            base_status = 'active'
        effective_status = 'attention' if (conflict_count > 0 or stale_count > 0) else base_status

        recent_file = deliverables[0]['path'] if deliverables else ''
        recent_summary = ''
        recent_at = project.get('updated_at') or project.get('created_at') or ''
        recent_source = ''
        if latest_turn:
            recent_summary = latest_turn['prompt_preview'] or latest_turn['summary']
            recent_at = latest_turn['created_at']
            recent_source = latest_turn['source']
        elif recent_file:
            recent_summary = f'最近更新文件：{recent_file}'
            recent_at = deliverables[0].get('updated_at') or recent_at

        card = {
            'id': project['id'],
            'name': project['name'],
            'root': project['root'],
            'data_dir': project['data_dir'],
            'template': project.get('template', '通用研究'),
            'status': base_status,
            'effective_status': effective_status,
            'status_label': STATUS_LABELS.get(effective_status, '进行中'),
            'active_agent': project.get('active_agent') or 'Antigravity',
            'active_model': project.get('active_model') or DEFAULT_AGENT_MODELS['Antigravity'][0],
            'reasoning_effort': project.get('reasoning_effort') or 'medium',
            'blocker': project.get('blocker', ''),
            'next_todo': project.get('next_todo', ''),
            'stats': {
                'turn_count': turn_count,
                'decision_count': len(decs),
                'active_decision_count': active_dec_count,
                'pending_decision_count': pending_dec_count,
                'stale_count': stale_count,
                'conflict_count': conflict_count,
                'deliverable_count': len(deliverables),
                'estimated_tokens': est_tokens,
            },
            'recent_activity': {
                'summary': recent_summary or '尚无对话记录，点此进入开始第一轮协作',
                'updated_at': recent_at[:19],
                'source': recent_source,
                'recent_file': recent_file,
                'latest_turn_uid': latest_turn['turn_uid'] if latest_turn else '',
                'latest_session_id': latest_turn['session_id'] if latest_turn else '',
            },
        }
        return card, recent_turns, decs, daily_rows

    def _build_calendar(self, daily_rows: list[tuple[str, int, str]], days: int = 56) -> dict:
        today = dt.date.today()
        # Align to complete weeks ending on this Sunday (or today's week) so columns are clean 7-row weeks
        end_date = today
        start_date = end_date - dt.timedelta(days=days - 1)
        # Shift start back to Monday for clean vertical week columns
        start_date -= dt.timedelta(days=start_date.weekday())

        by_day = collections.defaultdict(lambda: {'tokens': 0, 'turns': 0, 'sources': collections.Counter()})
        for d_str, tok, src in daily_rows:
            if not d_str:
                continue
            by_day[d_str]['tokens'] += tok
            by_day[d_str]['turns'] += 1
            by_day[d_str]['sources'][src] += 1

        # Compute quantile thresholds on non-zero days inside window
        cells = []
        nonzero_tokens = []
        cur = start_date
        while cur <= end_date:
            key = cur.isoformat()
            info = by_day.get(key)
            tok = info['tokens'] if info else 0
            if tok > 0:
                nonzero_tokens.append(tok)
            cells.append((cur, key, tok, info['turns'] if info else 0, dict(info['sources']) if info else {}))
            cur += dt.timedelta(days=1)

        max_tok = max(nonzero_tokens) if nonzero_tokens else 0
        sorted_nz = sorted(nonzero_tokens)

        def level_for(tok: int) -> int:
            if tok <= 0 or max_tok <= 0:
                return 0
            if len(sorted_nz) >= 4:
                q1 = sorted_nz[len(sorted_nz) // 4]
                q2 = sorted_nz[len(sorted_nz) // 2]
                q3 = sorted_nz[(len(sorted_nz) * 3) // 4]
                if tok <= q1:
                    return 1
                if tok <= q2:
                    return 2
                if tok <= q3:
                    return 3
                return 4
            ratio = tok / max_tok
            if ratio <= 0.25:
                return 1
            if ratio <= 0.5:
                return 2
            if ratio <= 0.75:
                return 3
            return 4

        weeks = []
        week_buf = []
        total_window_tokens = 0
        peak_day = None
        for d_obj, key, tok, turns, srcs in cells:
            total_window_tokens += tok
            cell = {
                'date': key,
                'weekday': d_obj.weekday(),
                'tokens': tok,
                'turns': turns,
                'level': level_for(tok),
                'sources': srcs,
            }
            if tok > 0 and (peak_day is None or tok > peak_day['tokens']):
                peak_day = {'date': key, 'tokens': tok, 'turns': turns}
            week_buf.append(cell)
            if len(week_buf) == 7:
                weeks.append(week_buf)
                week_buf = []
        if week_buf:
            weeks.append(week_buf)

        return {
            'start_date': start_date.isoformat(),
            'end_date': end_date.isoformat(),
            'total_tokens': total_window_tokens,
            'peak_day': peak_day,
            'mode': '估算 Token（按原文字符折算，接入 Harness 后自动切精确统计）',
            'weeks': weeks,
        }

    def _build_agent_catalog(self, state: dict | None = None) -> list[dict]:
        st = state if state is not None else self._load_state()
        custom = st.get('custom_models') if isinstance(st.get('custom_models'), dict) else {}
        codex_model, codex_effort = _detect_codex_model()
        ollama_online, ollama_models = _list_ollama_models()
        dsh_dir = paths.dsh_sessions_dir()

        ag_models = _dedupe_keep_order(list(custom.get('Antigravity') or []) + DEFAULT_AGENT_MODELS['Antigravity'])
        cx_models = _dedupe_keep_order(
            ([codex_model] if codex_model else []) + list(custom.get('Codex') or []) + DEFAULT_AGENT_MODELS['Codex']
        )
        dsh_models = _dedupe_keep_order(list(custom.get('DSH') or []) + DEFAULT_AGENT_MODELS['DSH'])
        ol_models = _dedupe_keep_order(ollama_models + list(custom.get('Ollama') or []) + DEFAULT_AGENT_MODELS['Ollama'])

        return [
            {
                'id': 'Antigravity',
                'name': 'Antigravity',
                'ready': (self.repo_root / '.agents' / 'hooks.json').is_file(),
                'detail': '已配置 .agents/hooks.json' if (self.repo_root / '.agents' / 'hooks.json').is_file() else '未检测到项目钩子',
                'detected_model': ag_models[0],
                'detected_effort': 'high',
                'supports_effort': True,
                'models': ag_models,
            },
            {
                'id': 'Codex',
                'name': 'Codex',
                'ready': (self.repo_root / '.codex' / 'hooks.json').is_file(),
                'detail': '已配置 .codex/hooks.json' if (self.repo_root / '.codex' / 'hooks.json').is_file() else '未检测到项目钩子',
                'detected_model': codex_model or cx_models[0],
                'detected_effort': codex_effort if codex_effort in VALID_EFFORTS else 'medium',
                'supports_effort': True,
                'models': cx_models,
            },
            {
                'id': 'DSH',
                'name': 'DSH',
                'ready': bool(dsh_dir and dsh_dir.is_dir()),
                'detail': f'已发现会话目录 ({dsh_dir.name})' if (dsh_dir and dsh_dir.is_dir()) else '未检测到 ~/.dsh/sessions',
                'detected_model': dsh_models[0],
                'detected_effort': '',
                'supports_effort': False,
                'models': dsh_models,
            },
            {
                'id': 'Ollama',
                'name': 'Ollama 本地',
                'ready': ollama_online,
                'detail': f'本机在线（检测到 {len(ollama_models)} 个模型）' if ollama_online else '未启动（纯标准库照常运行）',
                'detected_model': ol_models[0],
                'detected_effort': '',
                'supports_effort': False,
                'models': ol_models,
            },
        ]

    def add_custom_model(self, agent: str, model: str) -> list[dict]:
        ag = (agent or '').strip()
        mod = (model or '').strip()
        if ag not in DEFAULT_AGENT_MODELS:
            raise ValueError(f'未知 Agent：{ag}')
        if not mod:
            raise ValueError('模型名称不能为空')
        state = self._load_state()
        custom = state.setdefault('custom_models', {})
        lst = list(custom.get(ag) or [])
        if mod not in lst:
            lst.insert(0, mod)
        custom[ag] = lst
        self._save_state(state)
        return self._build_agent_catalog(state)

    def _system_status(self, state: dict | None = None) -> dict:
        sync_meta = _safe_read_json(self.data_dir / 'sync_meta.json', {})
        last_sync = sync_meta.get('last_sync') or {}
        catalog = self._build_agent_catalog(state)
        ollama_entry = next((a for a in catalog if a['id'] == 'Ollama'), None)
        return {
            'repo_root': str(self.repo_root),
            'data_dir': str(self.data_dir),
            'sync': {
                'configured': (self.data_dir / 'sync_config.json').is_file() or bool(last_sync),
                'status': last_sync.get('status', 'not-configured'),
                'timestamp': (last_sync.get('timestamp') or '')[:19],
                'device_id': (sync_meta.get('device_id') or '')[:10],
            },
            'agents': catalog,
            'agent_catalog': catalog,
            'ollama_online': bool(ollama_entry and ollama_entry['ready']),
            'memory_rules': {
                'hot_min': cfg.HOT_MIN,
                'warm_min': cfg.WARM_MIN,
                'hot_hits': cfg.HOT_HITS,
                'single_hot_min': cfg.SINGLE_HOT_MIN,
                'second_hot_min': cfg.SECOND_HOT_MIN,
                'hot_periods': cfg.HOT_PERIODS,
                'warm_periods': cfg.WARM_PERIODS,
                'context_limit': cfg.CONTEXT_LIMIT,
                'primary_answer_cap': cfg.PRIMARY_ANSWER,
                'hot_answer_cap': cfg.HOT_ANSWER,
                'warm_summary_cap': cfg.WARM_SUMMARY,
            },
        }

    def get_home(self, q: str = '', date_filter: str = '', project_filter: str = '') -> dict:
        state = self._load_state()
        q_clean = (q or '').strip()
        date_clean = (date_filter or '').strip()
        proj_clean = (project_filter or '').strip()

        project_cards = []
        all_recent = []
        all_decisions = []
        all_daily = []
        searched_memories = []

        for proj in state['projects']:
            card, recent_turns, decs, daily_rows = self._collect_project_card(proj)
            project_cards.append(card)
            all_daily.extend(daily_rows)
            if not proj_clean or proj['id'] == proj_clean:
                all_recent.extend(recent_turns)
                all_decisions.extend(decs)
                if q_clean:
                    raw_dir = _raw_dir_for_project(proj)
                    if raw_dir.is_dir() or paths.db_path_for(raw_dir).is_file():
                        for hit in store.search_index(q_clean, raw_dir, limit=18):
                            hit['project_id'] = proj['id']
                            hit['project_name'] = proj['name']
                            hit['date'] = _safe_iso_date(hit.get('created_at', ''))
                            hit['est_tokens'] = estimate_tokens(hit.get('prompt_preview', '')) + max(
                                1, int(round((hit.get('answer_chars') or 0) * 0.55))
                            )
                            searched_memories.append(hit)

        all_recent.sort(key=lambda x: x.get('created_at') or '', reverse=True)

        if date_clean:
            recent_filtered = [r for r in all_recent if r.get('date') == date_clean]
        else:
            recent_filtered = all_recent[:12]

        # Decisions list (independent section in right column, searchable)
        if q_clean:
            q_low = q_clean.lower()
            decisions_out = [
                d
                for d in all_decisions
                if q_low in (d.get('topic', '') + ' ' + d.get('summary', '') + ' ' + d.get('quote', '') + ' ' + d.get('event_id', '')).lower()
            ]
        else:
            decisions_out = all_decisions

        # Memories list (independent section in right column, searchable & date-filterable)
        if q_clean:
            memories_out = searched_memories
            if date_clean:
                memories_out = [m for m in memories_out if m.get('date') == date_clean]
        else:
            memories_out = recent_filtered[:18]

        # Real per-Agent turn & token aggregation across all projects
        agent_usage = collections.defaultdict(lambda: {'turns': 0, 'tokens': 0})
        for _, tok, src in all_daily:
            key = src or 'Unknown'
            agent_usage[key]['turns'] += 1
            agent_usage[key]['tokens'] += tok

        total_turns_all = sum(p['stats']['turn_count'] for p in project_cards)
        total_decisions_all = len(all_decisions)
        total_deliverables_all = sum(p['stats']['deliverable_count'] for p in project_cards)
        active_projects_cnt = sum(1 for p in project_cards if p['status'] == 'active')
        attention_projects_cnt = sum(1 for p in project_cards if p['effective_status'] == 'attention')

        return {
            'projects': project_cards,
            'recent_conversations': recent_filtered[:12],
            'calendar': self._build_calendar(all_daily),
            'decisions': decisions_out,
            'memories': memories_out,
            'overview': {
                'active_projects': active_projects_cnt,
                'attention_projects': attention_projects_cnt,
                'total_projects': len(project_cards),
                'total_turns': total_turns_all,
                'total_decisions': total_decisions_all,
                'total_deliverables': total_deliverables_all,
                'agent_usage': dict(agent_usage),
            },
            'filters': {
                'q': q_clean,
                'date': date_clean,
                'project_id': proj_clean,
            },
            'system': self._system_status(state),
        }

    def explain_recall(
        self,
        project_id: str,
        query: str,
        current_session_id: str = '',
        use_memory: bool = True,
    ) -> dict:
        """Compute mathematically faithful Hot/Warm/Cold stratification with explicit reasons."""
        _, project = self._find_project(project_id)
        raw_dir, conn = self._open_memory(project)
        q_stripped = (query or '').strip()

        base_rules = [
            f'得分低于温阈值（< {cfg.WARM_MIN}）或未命中任何实义关键词 → 自动归档至冷层，不注入上下文',
            f'超出热时期上限（前 {cfg.HOT_PERIODS} 个时期）但得分达标 → 降级为温记忆摘要（≤ {cfg.WARM_SUMMARY} 字）',
            f'超出本轮召回名额（最多 {cfg.RANKED_LIMIT} 轮精排）或超出 {cfg.CONTEXT_LIMIT} 字总预算 → 归档至冷层',
            '归档不删除任何原件：所有冷记忆均保留在 SQLite 索引中，可随时按需点击展开原文与前后时间线',
        ]

        empty_payload = {
            'query': q_stripped,
            'use_memory': use_memory,
            'extracted_terms': {'all_keys': [], 'specific_keys': [], 'is_recent': False},
            'budget': {'used_chars': 0, 'max_chars': cfg.CONTEXT_LIMIT, 'used_tokens': 0},
            'pinned_decisions': [],
            'hot': [],
            'warm': [],
            'cold_archive': {
                'total_cold_count': 0,
                'scanned_candidates': 0,
                'rules': base_rules,
                'samples': [],
            },
        }

        if not use_memory or not q_stripped or store.is_opt_out(q_stripped):
            if conn is not None:
                conn.close()
            if not use_memory:
                empty_payload['cold_archive']['rules'] = ['当前已关闭「带记忆」开关，本轮跳过记忆召回（0 字注入）。']
            elif store.is_opt_out(q_stripped):
                empty_payload['cold_archive']['rules'] = ['检测到「不带记忆」指令，本轮跳过记忆召回。']
            return empty_payload

        decs = self._project_decisions(project)
        pinned_decs = [d for d in decs if d.get('status') in ('active', 'pending', 'conflict')]
        empty_payload['pinned_decisions'] = pinned_decs

        if conn is None:
            return empty_payload

        try:
            total_normal = conn.execute("SELECT COUNT(*) FROM turns WHERE category = 'normal'").fetchone()[0]
            rows = conn.execute(
                "SELECT * FROM turns WHERE category = 'normal' ORDER BY ts ASC, turn_seq ASC"
            ).fetchall()
            current_window = store._detect_current_window(conn, current_session_id)
        finally:
            conn.close()

        valid_rows = [
            r
            for r in rows
            if (r['prompt_raw'] or '').strip() != q_stripped
            and store.MARK not in (r['prompt_raw'] or '')
            and store.MARK not in (r['answer_raw'] or '')
            and (r['prompt_clean'] or r['answer_clean'])
        ]
        if not valid_rows:
            empty_payload['cold_archive']['total_cold_count'] = total_normal
            return empty_payload

        is_recent = bool(store.RECENT_CUE_RE.search(q_stripped))
        q_terms = store.extract_terms(q_stripped, drop_stop=True)
        keys = [k for k in q_terms.keys() if len(k) >= cfg.MIN_TERM]
        specific_keys = [k for k in keys if k not in store.WEAK_GENERIC_TERMS]
        empty_payload['extracted_terms'] = {
            'all_keys': keys[:20],
            'specific_keys': specific_keys[:16],
            'is_recent': is_recent,
        }

        documents = [store._document(r) for r in valid_rows]
        df = collections.Counter()
        for terms, _ in documents:
            df.update(terms.keys())
        n_docs = len(valid_rows)
        avg_len = sum(length for _, length in documents) / max(1, n_docs)
        idf_floor = cfg.IDF_FLOOR if n_docs < cfg.SMALL_CORPUS else 0.0
        idf = {t: max(idf_floor, store._idf(n_docs, c)) for t, c in df.items()}

        norm_q = store.normalize_text(q_stripped)
        turn_scores = []
        turn_hit_keys = []
        turn_specific_hits = []
        turn_flags = []

        for r, (tc, doc_len) in zip(valid_rows, documents):
            matched = [k for k in keys if k in tc]
            if not matched:
                turn_scores.append(0.0)
                turn_hit_keys.append([])
                turn_specific_hits.append([])
                turn_flags.append({})
                continue
            matched_specific = [k for k in matched if k not in store.WEAK_GENERIC_TERMS]
            score = 0.0
            for k in matched:
                tf = min(cfg.TF_CAP, tc[k])
                denom = tf + cfg.K1 * (cfg.LENGTH_BASE + cfg.LENGTH_WEIGHT * (doc_len / avg_len))
                weight = idf.get(k, 1.0) * (cfg.SPECIFIC_WEIGHT if k not in store.WEAK_GENERIC_TERMS else cfg.GENERIC_WEIGHT)
                score += weight * (tf * cfg.TF_SCALE) / denom
            clue_hits = 0
            if r['clue']:
                clue_terms = store.extract_terms(r['clue'], drop_stop=True)
                clue_hits = sum(1 for k in matched if k in clue_terms)
                if clue_hits:
                    score += cfg.CLUE_BONUS * clue_hits
            phrase_hit = False
            if len(norm_q) >= cfg.PHRASE_MIN and norm_q in store.normalize_text((r['prompt_clean'] or '') + ' ' + (r['answer_clean'] or '')):
                score += cfg.PHRASE_BONUS
                phrase_hit = True
            same_window = bool(current_window and r['window_tag'] == current_window)
            if same_window:
                score *= cfg.WINDOW_WEIGHT

            filtered_reason = ''
            min_specific_needed = 1 if specific_keys else 0
            if len(matched_specific) < min_specific_needed:
                score = 0.0
                filtered_reason = '仅命中宽泛词，未命中核心实义词'
            elif (
                len(specific_keys) >= cfg.MULTI_KEY_MIN
                and len(matched_specific) == 1
                and not any(len(k) >= cfg.LONG_KEY for k in matched_specific)
                and idf.get(matched_specific[0], 0.0) < cfg.SINGLE_IDF_MIN
            ):
                score = 0.0
                filtered_reason = f'仅命中单个低区分度词「{matched_specific[0]}」（IDF < {cfg.SINGLE_IDF_MIN}）'

            turn_scores.append(score)
            turn_hit_keys.append(matched)
            turn_specific_hits.append(matched_specific)
            turn_flags.append(
                {
                    'clue_hits': clue_hits,
                    'phrase_hit': phrase_hit,
                    'same_window': same_window,
                    'filtered_reason': filtered_reason,
                }
            )

        hot_items = []
        warm_items = []
        cold_samples = []
        used_uids = set()
        used_chars = 0

        def add_hot(row: sqlite3.Row, score: float, hits: list[str], reason: str, demote_rule: str):
            nonlocal used_chars
            uid = row['turn_uid']
            if uid in used_uids:
                return False
            is_primary = len(hot_items) == 0
            a_cap = cfg.PRIMARY_ANSWER if is_primary else cfg.HOT_ANSWER
            excerpt = store._best_excerpt(row['answer_clean'] or '', keys, max_len=a_cap)
            size = len(row['prompt_clean'][:cfg.PRIMARY_PROMPT if is_primary else cfg.HOT_PROMPT]) + len(excerpt)
            if hot_items and used_chars + size > cfg.CONTEXT_LIMIT:
                return False
            used_uids.add(uid)
            used_chars += size
            idx_zh = ['一', '二', '三'][len(hot_items)] if len(hot_items) < 3 else str(len(hot_items) + 1)
            hot_items.append(
                {
                    'slot_label': f'热记忆{idx_zh}',
                    'tier': 'hot',
                    'turn_uid': uid,
                    'session_id': row['session_id'],
                    'created_at': (row['created_at'] or '')[:19],
                    'source': row['source'] or 'Unknown',
                    'window_tag': row['window_tag'] or '通用',
                    'prompt_preview': (row['prompt_clean'] or '').strip().replace('\n', ' ')[:140],
                    'context_preview': excerpt[:360],
                    'answer_chars': len(row['answer_clean'] or ''),
                    'score': round(score, 2),
                    'matched_terms': hits[:6],
                    'char_budget': f'≤ {a_cap} 字上下文',
                    'used_chars': size,
                    'reason': reason,
                    'demote_rule': demote_rule,
                }
            )
            return True

        def add_warm(row: sqlite3.Row, score: float, hits: list[str], demote_type: str, reason: str):
            nonlocal used_chars
            uid = row['turn_uid']
            if uid in used_uids:
                return False
            summary = (row['summary'] or store._best_excerpt(row['answer_clean'] or '', keys, max_len=cfg.WARM_SUMMARY))[:cfg.WARM_SUMMARY]
            size = len((row['prompt_clean'] or '')[:cfg.WARM_PROMPT]) + len(summary)
            if hot_items and used_chars + size > cfg.CONTEXT_LIMIT:
                return False
            used_uids.add(uid)
            used_chars += size
            idx_zh = ['一', '二', '三', '四'][len(warm_items)] if len(warm_items) < 4 else str(len(warm_items) + 1)
            warm_items.append(
                {
                    'slot_label': f'温记忆{idx_zh}',
                    'tier': 'warm',
                    'turn_uid': uid,
                    'session_id': row['session_id'],
                    'created_at': (row['created_at'] or '')[:19],
                    'source': row['source'] or 'Unknown',
                    'window_tag': row['window_tag'] or '通用',
                    'prompt_preview': (row['prompt_clean'] or '').strip().replace('\n', ' ')[:120],
                    'summary_preview': summary,
                    'answer_chars': len(row['answer_clean'] or ''),
                    'score': round(score, 2),
                    'matched_terms': hits[:6],
                    'char_budget': f'≤ {cfg.WARM_SUMMARY} 字精简摘要',
                    'used_chars': size,
                    'demote_type': demote_type,
                    'reason': reason,
                    'archive_rule': f'若后续主题切换导致得分跌破 {cfg.WARM_MIN}，或被更相关时期挤出前 3 条温位，则自动归档至冷层',
                }
            )
            return True

        # 1. Recent continuation cue
        if is_recent:
            recent_sorted = sorted(valid_rows, key=lambda r: (r['ts'], r['turn_seq']), reverse=True)
            chosen = None
            if current_window:
                chosen = next((r for r in recent_sorted if r['window_tag'] == current_window and r['answer_clean']), None)
            if chosen is None:
                chosen = next((r for r in recent_sorted if r['answer_clean']), None)
            if chosen is not None:
                add_hot(
                    chosen,
                    score=cfg.HOT_MIN,
                    hits=['时间续接'],
                    reason='命中「刚才/之前/继续」等续接线索，优先保留最近一轮同窗完整上下文',
                    demote_rule='新问题切到其他主题且不再带续接词时，自动降级为温摘要或归档冷层',
                )

        # 2. Period stratification (exact match to store._score_and_stratify)
        period_turns = collections.defaultdict(list)
        for idx, r in enumerate(valid_rows):
            period_turns[r['period_id']].append(idx)

        hot_periods = []
        warm_periods = []
        cold_period_candidates = []

        for pid, idxs in period_turns.items():
            pos_idxs = [i for i in idxs if turn_scores[i] > 0]
            if not pos_idxs:
                continue
            best_i = max(pos_idxs, key=lambda i: turn_scores[i])
            best_score = turn_scores[best_i]
            p_len = max(1, len(idxs))
            p_score = sum(turn_scores[i] for i in pos_idxs) / math.sqrt(p_len)
            union_specific = []
            for i in pos_idxs:
                for k in turn_specific_hits[i]:
                    if k not in union_specific:
                        union_specific.append(k)

            if best_score < cfg.WARM_MIN:
                cold_period_candidates.append(
                    (
                        best_score,
                        best_i,
                        f'得分 {best_score:.2f} < 温记忆阈值 {cfg.WARM_MIN}，未达注入门槛，自动归档冷层',
                    )
                )
                continue

            hot_reasons = []
            if best_score >= cfg.HOT_MIN:
                hot_reasons.append(f'得分 {best_score:.2f} ≥ 热阈值 {cfg.HOT_MIN}')
            if len(union_specific) >= cfg.HOT_HITS:
                hot_reasons.append(f'同周期命中 {len(union_specific)} 个实义词（{"、".join(union_specific[:4])}）')
            if len(specific_keys) == 1 and len(union_specific) == 1 and best_score >= cfg.SINGLE_HOT_MIN:
                hot_reasons.append(f'单核心词精确命中且得分 {best_score:.2f} ≥ {cfg.SINGLE_HOT_MIN}')

            entry = (p_score, best_score, pid, pos_idxs, union_specific, hot_reasons)
            if hot_reasons:
                hot_periods.append(entry)
            else:
                warm_periods.append(entry)

        hot_periods.sort(key=lambda x: (x[0], x[1]), reverse=True)
        warm_periods.sort(key=lambda x: (x[0], x[1]), reverse=True)

        # Pick up to 2 hot memories (matching sketch: 热记忆一 / 热记忆二)
        for rank_idx, (_, best_score, pid, pos_idxs, union_specific, hot_reasons) in enumerate(hot_periods[: cfg.HOT_PERIODS]):
            ranked_turns = sorted(pos_idxs, key=lambda i: turn_scores[i], reverse=True)
            top_i = ranked_turns[0]
            flags = turn_flags[top_i]
            extra = []
            if flags.get('phrase_hit'):
                extra.append('命中原短语加分')
            if flags.get('clue_hits'):
                extra.append('命中检索线索')
            if flags.get('same_window'):
                extra.append('同分窗加权 ×1.12')
            full_reason = '；'.join(hot_reasons + extra) + f'；排在第 {rank_idx + 1} 活跃时期，保留上下文'
            added = add_hot(
                valid_rows[top_i],
                score=turn_scores[top_i],
                hits=turn_specific_hits[top_i] or turn_hit_keys[top_i],
                reason=full_reason,
                demote_rule=f'若新问题得分回落到 {cfg.WARM_MIN}~{cfg.HOT_MIN} 或被更热的前 {cfg.HOT_PERIODS} 时期挤出，将降级为温摘要',
            )
            if not added and valid_rows[top_i]['turn_uid'] not in used_uids:
                cold_period_candidates.append(
                    (
                        turn_scores[top_i],
                        top_i,
                        f'虽达热分（{turn_scores[top_i]:.2f}），但加入后超出本轮 {cfg.CONTEXT_LIMIT} 字总预算，暂归冷层',
                    )
                )
            if len(hot_items) == 1 and len(ranked_turns) > 1 and turn_scores[ranked_turns[1]] >= cfg.SECOND_HOT_MIN:
                sec_i = ranked_turns[1]
                add_hot(
                    valid_rows[sec_i],
                    score=turn_scores[sec_i],
                    hits=turn_specific_hits[sec_i] or turn_hit_keys[sec_i],
                    reason=f'与热记忆一同属高相关时期，且次高轮得分 {turn_scores[sec_i]:.2f} ≥ {cfg.SECOND_HOT_MIN}',
                    demote_rule='下一轮若不再连续讨论该时期，自动降级为温摘要',
                )
            if len(hot_items) >= 2:
                break

        # Pick up to 3 warm memories (matching sketch: 温记忆一 / 温记忆二 / 温记忆三)
        # First: demoted overflow hot periods (名额挤出降级), then genuine warm periods (相关性降级)
        overflow_hot = hot_periods[cfg.HOT_PERIODS :]
        warm_candidates_ordered = [
            ('名额挤出降级', item) for item in overflow_hot
        ] + [
            ('相关性降级', item) for item in warm_periods
        ]

        for demote_type, (_, best_score, pid, pos_idxs, union_specific, hot_reasons) in warm_candidates_ordered:
            best_i = max(pos_idxs, key=lambda i: turn_scores[i])
            if valid_rows[best_i]['turn_uid'] in used_uids:
                continue
            if len(warm_items) >= 3:
                cold_period_candidates.append(
                    (
                        best_score,
                        best_i,
                        f'得分 {best_score:.2f} 达温门槛，但已超出本轮 3 条温记忆名额上限，归档至冷层待查',
                    )
                )
                continue
            if demote_type == '名额挤出降级':
                reason = f'虽达热记忆分数（{best_score:.2f}），但排在前 {cfg.HOT_PERIODS} 个最热时期之后；为省 Token 降级为 ≤{cfg.WARM_SUMMARY} 字精简摘要'
            else:
                hits_txt = '、'.join((turn_specific_hits[best_i] or turn_hit_keys[best_i])[:4]) or '次要词'
                reason = f'得分 {best_score:.2f} 介于温({cfg.WARM_MIN})~热({cfg.HOT_MIN})之间（命中：{hits_txt}），仅需摘要提示，降级为温记忆'
            added = add_warm(
                valid_rows[best_i],
                score=best_score,
                hits=turn_specific_hits[best_i] or turn_hit_keys[best_i],
                demote_type=demote_type,
                reason=reason,
            )
            if not added:
                cold_period_candidates.append(
                    (
                        best_score,
                        best_i,
                        f'加入后超出本轮 {cfg.CONTEXT_LIMIT} 字上下文预算，自动归档至冷层',
                    )
                )

        # Cold archive samples (top 4 most informative cold candidates)
        cold_period_candidates.sort(key=lambda x: x[0], reverse=True)
        seen_cold = set(used_uids)
        for score, idx, reason in cold_period_candidates:
            r = valid_rows[idx]
            if r['turn_uid'] in seen_cold:
                continue
            seen_cold.add(r['turn_uid'])
            cold_samples.append(
                {
                    'turn_uid': r['turn_uid'],
                    'created_at': (r['created_at'] or '')[:19],
                    'source': r['source'] or 'Unknown',
                    'window_tag': r['window_tag'] or '通用',
                    'prompt_preview': (r['prompt_clean'] or '').strip().replace('\n', ' ')[:95],
                    'score': round(score, 2),
                    'reason': reason,
                }
            )
            if len(cold_samples) >= 4:
                break

        # If query had few partial matches, show filtered low-specificity examples as cold archive proof
        if len(cold_samples) < 3:
            for idx, flags in enumerate(turn_flags):
                if flags.get('filtered_reason') and valid_rows[idx]['turn_uid'] not in seen_cold:
                    r = valid_rows[idx]
                    seen_cold.add(r['turn_uid'])
                    cold_samples.append(
                        {
                            'turn_uid': r['turn_uid'],
                            'created_at': (r['created_at'] or '')[:19],
                            'source': r['source'] or 'Unknown',
                            'window_tag': r['window_tag'] or '通用',
                            'prompt_preview': (r['prompt_clean'] or '').strip().replace('\n', ' ')[:95],
                            'score': 0.0,
                            'reason': flags['filtered_reason'] + ' → 归档冷层',
                        }
                    )
                    if len(cold_samples) >= 4:
                        break

        injected_count = len(hot_items) + len(warm_items)
        empty_payload['budget'] = {
            'used_chars': used_chars,
            'max_chars': cfg.CONTEXT_LIMIT,
            'used_tokens': estimate_tokens('x' * used_chars) if used_chars else 0,
        }
        empty_payload['hot'] = hot_items
        empty_payload['warm'] = warm_items
        empty_payload['cold_archive'] = {
            'total_cold_count': max(0, total_normal - injected_count),
            'scanned_candidates': sum(1 for s in turn_scores if s > 0),
            'rules': base_rules,
            'samples': cold_samples,
        }
        return empty_payload

    def get_project_detail(
        self,
        project_id: str,
        session_id: str = '',
        turn_uid: str = '',
        query: str = '',
    ) -> dict:
        _, project = self._find_project(project_id)
        raw_dir, conn = self._open_memory(project)
        decs = self._project_decisions(project)
        deliverables = self._project_deliverables(project, conn, decs)

        sessions_out = []
        messages_out = []
        active_sid = (session_id or '').strip()
        project_total_tokens = 0
        focus_turn_uid = (turn_uid or '').strip()

        if conn is not None:
            try:
                if focus_turn_uid and not active_sid:
                    row = conn.execute('SELECT session_id FROM turns WHERE turn_uid = ?', (focus_turn_uid,)).fetchone()
                    if row:
                        active_sid = row['session_id']

                sess_rows = conn.execute(
                    """
                    SELECT session_id, source, window_tag,
                           COUNT(*) AS turn_count,
                           MAX(created_at) AS last_at,
                           MAX(ts) AS last_ts
                    FROM turns
                    WHERE category = 'normal'
                    GROUP BY session_id
                    ORDER BY last_ts DESC
                    LIMIT 24
                    """
                ).fetchall()

                for sr in sess_rows:
                    first_p = conn.execute(
                        "SELECT prompt_clean FROM turns WHERE session_id = ? AND category = 'normal' ORDER BY turn_seq DESC LIMIT 1",
                        (sr['session_id'],),
                    ).fetchone()
                    title = ((first_p['prompt_clean'] if first_p else '') or sr['session_id']).strip().replace('\n', ' ')[:48]
                    sessions_out.append(
                        {
                            'session_id': sr['session_id'],
                            'title': title or sr['session_id'][-8:],
                            'source': sr['source'] or 'Unknown',
                            'window_tag': sr['window_tag'] or '通用',
                            'turn_count': sr['turn_count'],
                            'updated_at': (sr['last_at'] or '')[:19],
                        }
                    )

                if not active_sid and sessions_out:
                    active_sid = sessions_out[0]['session_id']

                if active_sid:
                    t_rows = conn.execute(
                        """
                        SELECT turn_uid, turn_seq, created_at, source, window_tag,
                               prompt_clean, answer_clean, clue, summary
                        FROM turns
                        WHERE session_id = ? AND category = 'normal'
                        ORDER BY turn_seq ASC
                        """,
                        (active_sid,),
                    ).fetchall()
                    for tr in t_rows:
                        p_tok = estimate_tokens(tr['prompt_clean'] or '')
                        a_tok = estimate_tokens(tr['answer_clean'] or '')
                        files = associations.files(conn, tr['turn_uid'])
                        messages_out.append(
                            {
                                'turn_uid': tr['turn_uid'],
                                'turn_seq': tr['turn_seq'],
                                'created_at': (tr['created_at'] or '')[:19],
                                'source': tr['source'] or 'Unknown',
                                'window_tag': tr['window_tag'] or '通用',
                                'prompt': tr['prompt_clean'] or '',
                                'answer': tr['answer_clean'] or '',
                                'clue': tr['clue'] or '',
                                'summary': tr['summary'] or '',
                                'prompt_tokens': p_tok,
                                'answer_tokens': a_tok,
                                'est_tokens': p_tok + a_tok,
                                'files': files,
                            }
                        )

                all_len = conn.execute(
                    "SELECT SUM(LENGTH(prompt_clean) + LENGTH(answer_clean)) FROM turns WHERE category = 'normal'"
                ).fetchone()[0] or 0
                project_total_tokens = int(round(all_len * 0.55))
            finally:
                conn.close()

        # Resolve resources with live existence check
        root = Path(project['root'])
        resources_out = []
        for res in project.get('resources') or []:
            rel = (res.get('path') or '').replace('\\', '/').strip()
            if not rel:
                continue
            fp = root / rel
            resources_out.append(
                {
                    'path': rel,
                    'label': res.get('label') or Path(rel).name,
                    'checked': bool(res.get('checked', True)),
                    'exists': fp.is_file(),
                    'size': fp.stat().st_size if fp.is_file() else 0,
                }
            )

        # Determine initial query for right-column explainable recall
        eval_query = (query or '').strip()
        selected_turn = None
        if focus_turn_uid:
            selected_turn = next((m for m in messages_out if m['turn_uid'] == focus_turn_uid), None)
        if selected_turn is None and messages_out:
            selected_turn = messages_out[-1]
        if not eval_query and selected_turn:
            eval_query = selected_turn['prompt']

        recall = self.explain_recall(project['id'], eval_query, current_session_id=active_sid, use_memory=True)

        stale_alerts = []
        for d in decs:
            if d.get('status') == 'conflict':
                stale_alerts.append(f"决策冲突：{d.get('topic')}（{d.get('event_id')}）待裁定")
            for dep in d.get('dependencies') or []:
                if dep.get('status') in ('stale', 'conflict'):
                    stale_alerts.append(f"稿件「{dep.get('target_ref')}」前提已变更（关联 {d.get('event_id')}）")

        base_status = project.get('status', 'active')
        effective_status = 'attention' if stale_alerts else base_status
        session_tokens = sum(m['est_tokens'] for m in messages_out)
        turn_tokens = selected_turn['est_tokens'] if selected_turn else 0

        return {
            'project': {
                'id': project['id'],
                'name': project['name'],
                'root': project['root'],
                'data_dir': project['data_dir'],
                'template': project.get('template', '通用研究'),
                'status': base_status,
                'effective_status': effective_status,
                'status_label': STATUS_LABELS.get(effective_status, '进行中'),
                'active_agent': project.get('active_agent') or 'Antigravity',
                'active_model': project.get('active_model') or DEFAULT_AGENT_MODELS['Antigravity'][0],
                'reasoning_effort': project.get('reasoning_effort') or 'medium',
                'blocker': project.get('blocker', ''),
                'next_todo': project.get('next_todo', ''),
                'stale_alerts': stale_alerts,
                'resources': resources_out,
            },
            'agent_catalog': self._build_agent_catalog(),
            'sessions': sessions_out,
            'active_session_id': active_sid,
            'focus_turn_uid': selected_turn['turn_uid'] if selected_turn else '',
            'messages': messages_out,
            'token_counter': {
                'turn_tokens': turn_tokens,
                'session_tokens': session_tokens,
                'injected_memory_tokens': recall['budget']['used_tokens'],
                'project_total_tokens': project_total_tokens,
                'mode': '估算 Token',
            },
            'decisions': decs,
            'recall': recall,
            'deliverables': deliverables,
        }

    def create_project(self, payload: dict) -> dict:
        name = (payload.get('name') or '').strip()
        if not name:
            raise ValueError('项目名称不能为空')
        state = self._load_state()

        raw_root = (payload.get('root') or '').strip()
        if raw_root:
            proj_root = Path(raw_root).expanduser().resolve()
        else:
            proj_root = (self.repo_root.parent / _slugify(name)).resolve()

        raw_data = (payload.get('data_dir') or '').strip()
        proj_data = Path(raw_data).expanduser().resolve() if raw_data else (proj_root / '.local-memory')

        base_id = _slugify(name)
        existing_ids = {p['id'] for p in state['projects']}
        pid = base_id
        suffix = 2
        while pid in existing_ids:
            pid = f'{base_id}-{suffix}'
            suffix += 1

        status = payload.get('status', 'active')
        if status not in ('active', 'paused'):
            status = 'active'

        active_agent = (payload.get('active_agent') or 'Antigravity').strip()
        if active_agent not in DEFAULT_AGENT_MODELS:
            active_agent = 'Antigravity'
        active_model = (payload.get('active_model') or DEFAULT_AGENT_MODELS[active_agent][0]).strip()
        effort = (payload.get('reasoning_effort') or 'medium').strip().lower()
        if effort not in VALID_EFFORTS:
            effort = 'medium'

        proj = {
            'id': pid,
            'name': name,
            'root': str(proj_root),
            'data_dir': str(proj_data),
            'template': (payload.get('template') or '通用研究').strip(),
            'status': status,
            'active_agent': active_agent,
            'active_model': active_model,
            'reasoning_effort': effort,
            'blocker': (payload.get('blocker') or '').strip(),
            'next_todo': (payload.get('next_todo') or '').strip(),
            'resources': _default_resources_for(proj_root),
            'created_at': dt.datetime.now().isoformat(timespec='seconds'),
        }
        state['projects'].append(proj)
        self._save_state(state)
        return proj

    def update_project(self, project_id: str, payload: dict) -> dict:
        state, proj = self._find_project(project_id)
        if 'name' in payload and str(payload['name']).strip():
            proj['name'] = str(payload['name']).strip()
        if 'status' in payload and payload['status'] in ('active', 'paused'):
            proj['status'] = payload['status']
        if 'active_agent' in payload and str(payload['active_agent']).strip() in DEFAULT_AGENT_MODELS:
            proj['active_agent'] = str(payload['active_agent']).strip()
        if 'active_model' in payload and str(payload['active_model']).strip():
            proj['active_model'] = str(payload['active_model']).strip()
        if 'reasoning_effort' in payload and str(payload['reasoning_effort']).strip().lower() in VALID_EFFORTS:
            proj['reasoning_effort'] = str(payload['reasoning_effort']).strip().lower()
        if 'blocker' in payload:
            proj['blocker'] = str(payload['blocker'] or '').strip()
        if 'next_todo' in payload:
            proj['next_todo'] = str(payload['next_todo'] or '').strip()
        if 'resources' in payload and isinstance(payload['resources'], list):
            cleaned = []
            for item in payload['resources']:
                if not isinstance(item, dict):
                    continue
                p = str(item.get('path') or '').replace('\\', '/').strip()
                if not p:
                    continue
                cleaned.append(
                    {
                        'path': p,
                        'label': str(item.get('label') or Path(p).name).strip(),
                        'checked': bool(item.get('checked', True)),
                    }
                )
            proj['resources'] = cleaned
        proj['updated_at'] = dt.datetime.now().isoformat(timespec='seconds')
        self._save_state(state)
        return proj

    def get_turn_detail(self, project_id: str, turn_uid: str) -> dict:
        _, project = self._find_project(project_id)
        raw_dir = _raw_dir_for_project(project)
        entry = store.get_entry(turn_uid, raw_dir)
        timeline = store.get_timeline(turn_uid, raw_dir, before=2, after=2) if 'error' not in entry else []
        return {'entry': entry, 'timeline': timeline}
