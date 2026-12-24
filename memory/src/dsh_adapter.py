"""Generic DSH workspace & session adapter for WeaveDesk memory.

Supports:
1. Importing DSH Markdown work archives (e.g. `<workspace>/对话工作档案/*.md` or custom folder).
2. Importing DSH JSON / JSONL conversation logs (`user`/`assistant` messages).
3. Background periodic sync (`watch`) and pre-answer memory recall (`recall`) for AGENTS.md workflows.

Zero hardcoded personal paths; never modifies source DSH archives or session logs.
"""
import argparse
import datetime as dt
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path

try:
    from compression import zstd as _zstd
except ImportError:
    _zstd = None

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bridge
import links
import paths
import store

DATE_PREFIX_RE = re.compile(r'^(\d{4}-\d{2}-\d{2})')
SKIP_MD_NAMES = {'README.md', 'AGENTS.md', 'CLAUDE.md', 'decisions_ledger.md'}


def _extract_text(content) -> str:
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                if item.get('type') in ('reasoning', 'thinking', 'tool-call', 'tool_use', 'tool_result', 'image'):
                    continue
                txt = item.get('text') or item.get('content') or ''
                if isinstance(txt, str):
                    parts.append(txt)
        return '\n'.join(p for p in parts if p).strip()
    if isinstance(content, dict):
        return str(content.get('text') or content.get('content') or '').strip()
    return ''


def _norm_role(raw_role: str) -> str:
    r = (raw_role or '').strip().lower()
    if r in ('user', 'human', '用户', 'usermessage'):
        return '用户'
    if r in ('assistant', 'model', 'ai', '助手', 'agentmessage'):
        return '助手'
    return ''


def _iso_from_mtime(path: Path) -> str:
    return dt.datetime.fromtimestamp(path.stat().st_mtime, tz=dt.timezone.utc).isoformat(timespec='seconds')


def _norm_ts(raw_ts, fallback_ts: str) -> str:
    if isinstance(raw_ts, (int, float)) and raw_ts > 0:
        sec = raw_ts / 1000.0 if raw_ts > 1e11 else float(raw_ts)
        return dt.datetime.fromtimestamp(sec, tz=dt.timezone.utc).isoformat(timespec='seconds')
    if isinstance(raw_ts, str) and raw_ts.strip():
        return raw_ts.strip()
    return fallback_ts


def _read_session_text(path: Path) -> str:
    if path.suffix.lower() in ('.zstd', '.zst'):
        if _zstd is None:
            return ''
        try:
            return _zstd.decompress(path.read_bytes()).decode('utf-8', errors='replace').strip()
        except Exception:
            return ''
    return path.read_text(encoding='utf-8', errors='replace').strip()


def _parse_json_session(path: Path) -> tuple:
    """Parse a generic JSON, JSONL, or DSH v4 .jsonl.zstd session file into (rows_dict, ids_dict)."""
    rows = {}
    ids = {}
    raw_text = _read_session_text(path)
    if not raw_text:
        return rows, ids

    records = []
    suffixes = [s.lower() for s in path.suffixes]
    is_jsonl = '.jsonl' in suffixes
    if is_jsonl:
        for line in raw_text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                records.append(json.loads(line))
            except ValueError:
                continue
    else:
        try:
            obj = json.loads(raw_text)
        except ValueError:
            return rows, ids
        if isinstance(obj, list):
            records = obj
        elif isinstance(obj, dict):
            for key in ('messages', 'history', 'turns', 'items', 'records'):
                if isinstance(obj.get(key), list):
                    records = obj[key]
                    break
            else:
                # Already in {msg_id: [ts, role, body]} format
                if all(isinstance(v, list) and len(v) >= 3 for v in obj.values()):
                    for k, v in obj.items():
                        role = _norm_role(v[1])
                        body = store.redact(str(v[2]).strip())
                        if role and body:
                            rows[str(k)] = [str(v[0]), role, body]
                    return rows, ids

    fallback_ts = _iso_from_mtime(path)
    turn_idx = 0
    active_turn = 't0'
    for seq, rec in enumerate(records):
        if not isinstance(rec, dict):
            continue
        rec_type = rec.get('type')
        if rec_type == 'turn/start' and isinstance(rec.get('data'), dict) and 'turn' in rec['data']:
            active_turn = f"t{rec['data']['turn']}"
            continue
        if rec_type == 'user/message' and isinstance(rec.get('data'), dict):
            d = rec['data']
            source = d.get('source')
            # DSH v4 also records prompts, AGENTS.md and runtime context as
            # user-role messages. Only the person's own input belongs in memory.
            if isinstance(source, dict) and source.get('kind') != 'user':
                continue
            role = '用户'
            body = _extract_text(d.get('content'))
            ts = _norm_ts(rec.get('time'), fallback_ts)
            mid = str(d.get('id') or f'm{seq:04d}')
            tid = active_turn if active_turn != 't0' else ''
        elif rec_type == 'assistant/message' and isinstance(rec.get('data'), dict):
            d = rec['data']
            msg = d.get('message') if isinstance(d.get('message'), dict) else d
            role = '助手'
            body = _extract_text(msg.get('content'))
            ts = _norm_ts(rec.get('time'), fallback_ts)
            mid = str(msg.get('id') or f'm{seq:04d}')
            tid = f"t{d['turn']}" if 'turn' in d else active_turn
        elif 'payload' in rec and isinstance(rec['payload'], dict):
            p = rec['payload']
            item = p.get('item') if isinstance(p.get('item'), dict) else p
            role = _norm_role(item.get('role') or item.get('type') or '')
            body = _extract_text(item.get('content') or item.get('text') or '')
            ts = _norm_ts(rec.get('timestamp') or item.get('created_at'), fallback_ts)
            mid = str(item.get('id') or f'm{seq:04d}')
            tid = str(p.get('turn_id') or '')
        else:
            role = _norm_role(rec.get('role') or rec.get('speaker') or rec.get('type') or '')
            body = _extract_text(rec.get('content') or rec.get('text') or rec.get('message') or '')
            ts = _norm_ts(rec.get('timestamp') or rec.get('created_at') or rec.get('time'), fallback_ts)
            mid = str(rec.get('id') or rec.get('message_id') or f'm{seq:04d}')
            tid = str(rec.get('turn_id') or '')

        if not role or not body or store.MARK in body:
            continue
        if not tid:
            if role == '用户':
                turn_idx += 1
                active_turn = f't{turn_idx:04d}'
            tid = active_turn
        rows[mid] = [ts, role, store.redact(body)]
        ids[mid] = tid

    return rows, ids


def _parse_markdown_archive(path: Path) -> tuple:
    """Import a DSH Markdown work archive into standardized rows/ids."""
    text = path.read_text(encoding='utf-8', errors='replace').strip()
    if not text or store.MARK in text:
        return {}, {}

    m_date = DATE_PREFIX_RE.match(path.stem)
    ts = f'{m_date.group(1)}T12:00:00Z' if m_date else _iso_from_mtime(path)

    # Extract title from first H1 heading or filename stem
    title = path.stem
    for line in text.splitlines()[:10]:
        s = line.strip()
        if s.startswith('# '):
            title = s[2:].strip()
            break

    # Check if Markdown has explicit multi-turn Q&A headings (`## 用户` / `## 助手`)
    turn_blocks = re.split(r'(?m)^##\s*(用户|助手|User|Assistant)\s*$', text)
    if len(turn_blocks) >= 5:
        rows = {}
        ids = {}
        turn_idx = 0
        active_turn = 't0'
        for idx in range(1, len(turn_blocks) - 1, 2):
            role = _norm_role(turn_blocks[idx])
            body = store.redact(turn_blocks[idx + 1].strip())
            if not role or not body:
                continue
            if role == '用户':
                turn_idx += 1
                active_turn = f't{turn_idx:04d}'
            mid = f'md{idx:04d}'
            rows[mid] = [ts, role, body]
            ids[mid] = active_turn
        if rows:
            return rows, ids

    # Standard single-document DSH work archive: treat title as topic prompt & archive text as body
    rows = {
        'u0': [ts, '用户', f'工作档案：{title}（来源文件：{path.name}）'],
        'a0': [ts, '助手', store.redact(text)],
    }
    ids = {'u0': 't0', 'a0': 't0'}
    return rows, ids


def _safe_slug(path: Path, rel_root: Path = None) -> str:
    key = path.name
    stem_src = path.stem
    if rel_root is not None and path.parent != rel_root:
        try:
            key = path.relative_to(rel_root).as_posix()
            stem_src = path.parent.name
        except ValueError:
            pass
    h = hashlib.sha1(key.encode('utf-8')).hexdigest()[:12]
    stem = re.sub(r'[^a-zA-Z0-9_-]+', '-', stem_src).strip('-')[:24]
    return f'{stem}-{h}' if stem else h


def import_session_file(raw_dir: Path, session_file: Path, sessions_dir: Path):
    """Import one DSH session file. True=written, False=unchanged, None=empty."""
    rows, ids = _parse_json_session(session_file)
    if not rows:
        return None
    dest = raw_dir / f'dsh-{_safe_slug(session_file, rel_root=sessions_dir)}.json'
    if dest.exists():
        old = json.loads(dest.read_text(encoding='utf-8'))
        if old == rows:
            links.build(dest, rows, ids)
            return False
        rows = {**old, **rows}
    links.write(dest, rows)
    links.build(dest, rows, ids)
    return True


def sync_dsh(
    raw_dir: Path,
    workspace: Path = None,
    archives_dir: Path = None,
    sessions_dir: Path = None,
) -> dict:
    """Incrementally import DSH Markdown archives and/or DSH JSON/JSONL sessions into raw_dir."""
    raw_dir.mkdir(parents=True, exist_ok=True)
    stats = {'archives_imported': 0, 'sessions_imported': 0, 'skipped': 0}

    # Resolve archives directory (defaults to `<workspace>/对话工作档案` if present)
    arch_dirs = []
    if archives_dir and archives_dir.is_dir():
        arch_dirs.append(archives_dir)
    elif workspace and workspace.is_dir():
        for cand in ('对话工作档案', 'archives', 'work_archives'):
            p = workspace / cand
            if p.is_dir():
                arch_dirs.append(p)

    for adir in arch_dirs:
        for md in sorted(adir.glob('*.md')):
            if md.is_symlink() or md.name in SKIP_MD_NAMES:
                continue
            rows, ids = _parse_markdown_archive(md)
            if not rows:
                stats['skipped'] += 1
                continue
            dest = raw_dir / f'dsh-md-{_safe_slug(md)}.json'
            if dest.exists() and json.loads(dest.read_text(encoding='utf-8')) == rows:
                links.build(dest, rows, ids)
                continue
            links.write(dest, rows)
            links.build(dest, rows, ids)
            stats['archives_imported'] += 1

    # Resolve DSH sessions directory (explicit `--sessions` or env `DSH_SESSIONS_DIR`)
    sdir = sessions_dir
    if not sdir:
        env_s = os.environ.get('DSH_SESSIONS_DIR', '').strip()
        if env_s:
            sdir = Path(env_s).expanduser().resolve()

    if sdir and sdir.is_dir():
        session_files = sorted(
            list(sdir.rglob('*.jsonl'))
            + list(sdir.rglob('*.json'))
            + list(sdir.rglob('*.jsonl.zstd'))
            + list(sdir.rglob('*.jsonl.zst'))
        )
        for sf in session_files:
            if sf.is_symlink() or sf.name.startswith('.'):
                continue
            imported = import_session_file(raw_dir, sf, sdir)
            if imported is None:
                stats['skipped'] += 1
            elif imported:
                stats['sessions_imported'] += 1

    idx_stats = store.sync_index(raw_dir)
    stats['sqlite'] = idx_stats
    return stats


def recall_cli(q: str, raw_dir: Path, session_id: str = '') -> str:
    picks = store.query_memory(q, raw_dir, current_session_id=session_id)
    return store.format_injection(picks)


def watch_loop(
    raw_dir: Path,
    workspace: Path = None,
    archives_dir: Path = None,
    sessions_dir: Path = None,
    interval: int = 20,
):
    pause = paths.data_dir() / 'PAUSE_AUTO_MEMORY'
    while True:
        if not pause.exists():
            with paths.file_lock(paths.data_dir() / '.bridge.lock'):
                bridge.sync_codex_sessions()
                sync_dsh(raw_dir, workspace=workspace, archives_dir=archives_dir, sessions_dir=sessions_dir)
        time.sleep(max(5, interval))


def main():
    paths.configure_cli()
    ap = argparse.ArgumentParser(description='DSH workspace & session adapter for WeaveDesk memory.')
    sub = ap.add_subparsers(dest='cmd')

    p_sync = sub.add_parser('sync', help='One-shot sync of DSH archives/sessions into SQLite')
    p_sync.add_argument('--workspace', default='', help='DSH workspace root directory')
    p_sync.add_argument('--archives', default='', help='Optional Markdown archives directory')
    p_sync.add_argument('--sessions', default='', help='Optional DSH JSON/JSONL sessions directory')

    p_watch = sub.add_parser('watch', help='Periodic background sync for DSH workspace')
    p_watch.add_argument('--workspace', default='', help='DSH workspace root directory')
    p_watch.add_argument('--archives', default='', help='Optional Markdown archives directory')
    p_watch.add_argument('--sessions', default='', help='Optional DSH JSON/JSONL sessions directory')
    p_watch.add_argument('--interval', type=int, default=20, help='Sync interval in seconds (default 20)')

    p_recall = sub.add_parser('recall', help='Query hot/warm/cold memory + pinned decisions for DSH AI')
    p_recall.add_argument('query', help='Current user prompt or keywords')
    p_recall.add_argument('--session', default='', help='Optional current session id')

    args = ap.parse_args()
    rdir = paths.raw_dir()
    if args.cmd == 'sync':
        ws = Path(args.workspace).expanduser().resolve() if args.workspace else paths.project_root()
        arch = Path(args.archives).expanduser().resolve() if args.archives else None
        sess = Path(args.sessions).expanduser().resolve() if args.sessions else None
        with paths.file_lock(paths.data_dir() / '.bridge.lock'):
            res = sync_dsh(rdir, workspace=ws, archives_dir=arch, sessions_dir=sess)
        print(json.dumps(res, ensure_ascii=False, indent=2))
    elif args.cmd == 'watch':
        ws = Path(args.workspace).expanduser().resolve() if args.workspace else paths.project_root()
        arch = Path(args.archives).expanduser().resolve() if args.archives else None
        sess = Path(args.sessions).expanduser().resolve() if args.sessions else None
        watch_loop(rdir, workspace=ws, archives_dir=arch, sessions_dir=sess, interval=args.interval)
    elif args.cmd == 'recall':
        out = recall_cli(args.query, rdir, session_id=args.session)
        print(out or '没有可用历史摘录')
    else:
        ap.print_help()


if __name__ == '__main__':
    main()
