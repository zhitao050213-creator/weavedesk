"""Automated tests for WeaveDesk app/ V0.1 Slice 1 API & explainable memory recall.

Uses temporary directories and fictional transcripts only.
"""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
import urllib.parse
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / 'app'))
sys.path.insert(0, str(REPO_ROOT / 'memory' / 'src'))

import decisions  # noqa: E402
import links  # noqa: E402
import server  # noqa: E402
import store  # noqa: E402


def _http_json(url: str, method: str = 'GET', payload=None) -> tuple[int, dict]:
    data = json.dumps(payload, ensure_ascii=False).encode('utf-8') if payload is not None else None
    headers = {'Content-Type': 'application/json'} if data is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=5) as resp:
        return resp.status, json.loads(resp.read().decode('utf-8'))


class AppV01Test(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / 'demo_proj'
        self.data_dir = self.root / '.local-memory'
        self.raw_dir = self.data_dir / 'raw'
        self.raw_dir.mkdir(parents=True)

        # Create fictional project deliverable files
        (self.root / 'README.md').write_text('# Demo Thesis\n', encoding='utf-8')
        (self.root / 'docs').mkdir()
        (self.root / 'docs' / 'method.md').write_text('# Method Draft\n', encoding='utf-8')

        # Create fictional sanitized conversation log (chronological keys)
        raw_session = {
            '1': ['2026-12-20T09:00:00Z', '用户', '请帮我设计实验方案A，采样频率设为 100Hz。'],
            '2': ['2026-12-20T09:00:10Z', '助手', '好的，实验方案A采用 100Hz 采样频率并写入 docs/method.md。'],
            '3': ['2026-12-21T10:00:00Z', '用户', '确认用实验方案B替代实验方案A，采样频率改成 200Hz。'],
            '4': ['2026-12-21T10:00:15Z', '助手', '已记录实验方案B替代方案A，200Hz 为现行标准。'],
            '5': ['2026-12-22T11:00:00Z', '用户', '顺便提醒我答辩 PPT 封面字体用黑体。'],
            '6': ['2026-12-22T11:00:08Z', '助手', '好的，答辩封面标题建议用黑体 36pt。'],
        }
        raw_file = self.raw_dir / 'agy-demo.json'
        raw_file.write_text(json.dumps(raw_session, ensure_ascii=False), encoding='utf-8')
        links.build(raw_file, raw_session)
        store.sync_index(self.raw_dir)

        # Register fictional decision A -> replaced by B with stale deliverable binding
        decisions.record_decision(
            self.raw_dir,
            event_id='D-A',
            topic='实验采样方案',
            actor='user',
            kind='confirmed',
            summary='采用实验方案A（100Hz）',
            source_file='raw/agy-demo.json',
            message_id='1',
            quote='设计实验方案A，采样频率设为 100Hz',
            recorded_by='MainModel',
        )
        decisions.add_dependency(
            self.raw_dir,
            'D-A',
            'draft',
            'docs/method.md',
            'MainModel',
        )
        decisions.record_decision(
            self.raw_dir,
            event_id='D-B',
            topic='实验采样方案',
            actor='user',
            kind='confirmed',
            replaces='D-A',
            summary='改用实验方案B（200Hz）',
            source_file='raw/agy-demo.json',
            message_id='3',
            quote='确认用实验方案B替代实验方案A，采样频率改成 200Hz',
            recorded_by='MainModel',
        )

        self.srv = server.create_server(
            '127.0.0.1',
            0,
            repo_root=self.root,
            data_dir=self.data_dir,
            state_file=self.data_dir / 'app_state.json',
        )
        self.port = self.srv.server_address[1]
        self.base = f'http://127.0.0.1:{self.port}'
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.tmp.cleanup()

    def test_home_separates_decisions_and_memories_and_shows_project_status(self):
        code, home = _http_json(f'{self.base}/api/home')
        self.assertEqual(code, 200)
        self.assertEqual(len(home['projects']), 1)
        proj = home['projects'][0]
        # Bound draft docs/method.md became stale -> project card surfaces 待裁定 status
        self.assertEqual(proj['effective_status'], 'attention')
        self.assertEqual(proj['status_label'], '待裁定')
        self.assertTrue(proj['recent_activity']['summary'])
        # Decisions and memories are strictly separated
        self.assertGreaterEqual(len(home['decisions']), 2)
        self.assertGreaterEqual(len(home['memories']), 3)
        # Calendar heatmap has 8+ week columns
        self.assertGreaterEqual(len(home['calendar']['weeks']), 8)

        # Search filters both decisions and memories independently
        code, searched = _http_json(f'{self.base}/api/home?q=%E5%AE%9E%E9%AA%8C%E6%96%B9%E6%A1%88')
        self.assertEqual(code, 200)
        self.assertTrue(all('实验' in (d['topic'] + d['summary']) for d in searched['decisions']))
        self.assertGreaterEqual(len(searched['memories']), 1)

    def test_project_workspace_blocker_todo_and_explainable_recall(self):
        # Update blocker, next_todo, and status
        code, patched = _http_json(
            f'{self.base}/api/projects/weavedesk',
            method='PATCH',
            payload={'status': 'paused', 'blocker': '方法稿尚未按 200Hz 修订', 'next_todo': '核对 docs/method.md'},
        )
        self.assertEqual(code, 200)
        self.assertEqual(patched['project']['status'], 'paused')

        code, detail = _http_json(f'{self.base}/api/projects/weavedesk')
        self.assertEqual(code, 200)
        self.assertEqual(detail['project']['blocker'], '方法稿尚未按 200Hz 修订')
        self.assertEqual(detail['project']['next_todo'], '核对 docs/method.md')
        # Deliverable docs/method.md must surface stale status
        method_deliv = next((d for d in detail['deliverables'] if d['path'] == 'docs/method.md'), None)
        self.assertIsNotNone(method_deliv)
        self.assertEqual(method_deliv['status'], 'stale')

        # Explainable recall returns explicit hot/warm/cold reasons
        code, recall = _http_json(
            f'{self.base}/api/recall',
            method='POST',
            payload={'project_id': 'weavedesk', 'query': '实验方案 采样频率 200Hz', 'use_memory': True},
        )
        self.assertEqual(code, 200)
        self.assertGreaterEqual(len(recall['hot']), 1)
        self.assertTrue(recall['hot'][0]['reason'])
        self.assertTrue(recall['hot'][0]['demote_rule'])
        self.assertGreaterEqual(len(recall['cold_archive']['rules']), 3)

    def test_create_project_and_read_turn_detail(self):
        code, created = _http_json(
            f'{self.base}/api/projects',
            method='POST',
            payload={'name': '毕业论文项目', 'template': '毕业论文', 'blocker': '开题待定', 'next_todo': '整理文献'},
        )
        self.assertEqual(code, 201)
        self.assertEqual(created['project']['name'], '毕业论文项目')

        _, detail = _http_json(f'{self.base}/api/projects/weavedesk')
        first_uid = detail['messages'][0]['turn_uid']
        code, turn = _http_json(
            f'{self.base}/api/turn?project_id=weavedesk&turn_uid={urllib.parse.quote(first_uid, safe="")}'
        )
        self.assertEqual(code, 200)
        self.assertIn('实验方案A', turn['entry']['prompt'])
        self.assertGreaterEqual(len(turn['timeline']), 1)

    def test_agent_and_model_selection_and_custom_model(self):
        code, added = _http_json(
            f'{self.base}/api/models',
            method='POST',
            payload={'agent': 'Codex', 'model': 'my-custom-codex-model'},
        )
        self.assertEqual(code, 201)
        codex_entry = next(a for a in added['agent_catalog'] if a['id'] == 'Codex')
        self.assertIn('my-custom-codex-model', codex_entry['models'])

        code, patched = _http_json(
            f'{self.base}/api/projects/weavedesk',
            method='PATCH',
            payload={'active_agent': 'Codex', 'active_model': 'my-custom-codex-model', 'reasoning_effort': 'high'},
        )
        self.assertEqual(code, 200)
        self.assertEqual(patched['project']['active_agent'], 'Codex')
        self.assertEqual(patched['project']['active_model'], 'my-custom-codex-model')
        self.assertEqual(patched['project']['reasoning_effort'], 'high')

        code, detail = _http_json(f'{self.base}/api/projects/weavedesk')
        self.assertEqual(code, 200)
        self.assertEqual(detail['project']['active_agent'], 'Codex')
        self.assertEqual(detail['project']['active_model'], 'my-custom-codex-model')
        self.assertTrue(any(a['id'] == 'Ollama' for a in detail['agent_catalog']))


if __name__ == '__main__':
    unittest.main(verbosity=2)
