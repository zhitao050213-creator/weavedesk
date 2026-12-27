from __future__ import annotations

import json
import os
from pathlib import Path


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


def _safe_iso_date(ts_str: str) -> str:
    if not ts_str:
        return ''
    return str(ts_str)[:10]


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


def _dedupe_keep_order(items: list[str]) -> list[str]:
    seen = set()
    out = []
    for x in items:
        s = str(x or '').strip()
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out
