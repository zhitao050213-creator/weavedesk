"""Alpha 0.2 handoff replay through real app routes and fictional CLI processes."""
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.parse import urlencode

from test_app_v01 import _http_json, server, store
import bridge
import config as memory_config
from harness import estimate_tokens


PLAN = '霜灯校准计划：先搭建光栅原型，再执行蓝标复验。'
IMPLEMENTED = '霜灯光栅原型已落盘，蓝标复验待执行。'
REVIEW = '霜灯校准审查通过，下一步执行蓝标复验。'
DECISION = '霜灯校准固定采用十六格基准。'
RESOURCE = '霜灯参考资料原文：灰标仅作控制对照。'
TODO = '执行蓝标复验并回填霜灯结果'
FILE = 'docs/frostlight-prototype.md'

MOCK_CLI = '''
import argparse
import json
from pathlib import Path
import sys

parser = argparse.ArgumentParser()
parser.add_argument('role', choices=('codex', 'dsh', 'antigravity'))
parser.add_argument('capture', type=Path)
parser.add_argument('answer')
parser.add_argument('--json', action='store_true')
parser.add_argument('--output-format', choices=('json',))
args = parser.parse_args()
if args.json != (args.role == 'dsh') or bool(args.output_format) != (args.role == 'antigravity'):
    parser.error('output flags must match the simulated CLI')

brief = sys.stdin.read()
args.capture.write_text(brief, encoding='utf-8')
if args.role == 'codex':
    print(args.answer)
elif args.role == 'dsh':
    artifact = Path('docs/frostlight-prototype.md')
    artifact.parent.mkdir(exist_ok=True)
    artifact.write_text(args.answer, encoding='utf-8')
    print(json.dumps({'type': 'status', 'phase': 'step_end',
                      'usage': {'inputTokens': 301, 'outputTokens': 19}}))
    print(json.dumps({'type': 'final', 'reason': {'kind': 'completed'}, 'text': args.answer}))
else:
    print(json.dumps({'status': 'SUCCESS', 'response': args.answer,
                      'usage': {'input_tokens': len(brief), 'output_tokens': 17}}))
'''


class AlphaHandoffTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='weavedesk-alpha-handoff-')
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.root = self.base / '虚构霜灯项目'
        self.root.mkdir()
        self.data = self.root / '.local-memory'
        self.fake = self.base / 'fictional_cli.py'
        self.fake.write_text(MOCK_CLI, encoding='utf-8')
        # Disable optional memory models and unrelated discovery of the host's model catalogue.
        for mock in (
            patch.dict(os.environ, {memory_config.BGE_DIR_ENV: '', 'MEMORY_PASSAGE_MODEL': '',
                                    'MEMORY_QWEN_DECOMPOSE': ''}),
            patch('app.workspace._list_ollama_models', return_value=(False, [])),
            patch('app.workspace._detect_codex_model', return_value=('', '')),
        ):
            mock.start()
            self.addCleanup(mock.stop)
        self.httpd = None
        self.addCleanup(self.stop_server)
        self.start_server()
        stages = [('codex', PLAN, ()), ('dsh', IMPLEMENTED, ('--json',)),
                  ('antigravity', REVIEW, ('--output-format', 'json'))]
        cli = {role: {'command': sys.executable, 'pass_prompt_via_stdin': True,
                      'args': [str(self.fake), role, str(self.capture(role)), answer, *output_args]}
               for role, answer, output_args in stages}
        self.api('/api/harness/config', 'POST', {'cli': cli})

    def start_server(self):
        self.httpd = server.create_server('127.0.0.1', 0, repo_root=self.root, data_dir=self.data)
        self.url = f'http://127.0.0.1:{self.httpd.server_address[1]}'
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def stop_server(self):
        if self.httpd is not None:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.thread.join(timeout=5)
            self.httpd = None

    def api(self, path, method='GET', payload=None):
        _, response = _http_json(self.url + path, method, payload)
        return response

    def capture(self, role):
        return self.base / f'{role}.txt'

    def run_stage(self, role, prompt, session_id, use_memory=True, persist=True):
        agent = {'codex': 'Codex', 'dsh': 'DSH', 'antigravity': 'Antigravity'}[role]
        selection = {'project_id': 'weavedesk', 'session_id': session_id, 'use_memory': use_memory}
        preview = self.api('/api/recall', 'POST', dict(selection, query=prompt))
        result = self.api('/api/chat/run', 'POST',
                          dict(selection, agent=agent, prompt=prompt, persist=persist))
        self.assertEqual(result['result']['agent'], agent)
        self.assertEqual(result['recall'], preview)
        brief = self.capture(role).read_text(encoding='utf-8')
        for item in preview['hot'] + preview['warm']:
            self.assertIn(item['answer_excerpt'], brief)
        self.assertEqual(result['token_counter']['injected_memory_tokens'],
                         preview['budget']['used_tokens'])
        return result, preview, brief

    def test_codex_dsh_antigravity_reopen(self):
        resource = self.api('/api/files/import', 'POST', {
            'project_id': 'weavedesk', 'filename': 'frostlight-reference.md', 'content': RESOURCE,
        })['path']
        plan, _, brief = self.run_stage('codex', '请制定霜灯校准与光栅原型的计划。', 'wd-alpha-plan')
        self.assertIn(RESOURCE, brief)
        self.assertIn(PLAN, plan['turn']['answer'])
        self.assertFalse(plan['token_counter']['exact'])
        self.assertEqual(plan['token_counter']['input_tokens'], estimate_tokens(brief))

        decision = self.api('/api/decisions', 'POST', {
            'project_id': 'weavedesk', 'topic': '霜灯校准', 'summary': DECISION, 'quote': DECISION,
        })['decision']
        self.assertEqual(decision['status'], 'active')

        impl_query = '继续霜灯校准计划，落实光栅原型。'
        impl, preview, brief = self.run_stage('dsh', impl_query, 'wd-alpha-implementation')
        self.assertIn(plan['turn']['turn_uid'], [m['turn_uid'] for m in preview['hot'] + preview['warm']])
        for expected in (PLAN, DECISION, RESOURCE):
            self.assertIn(expected, brief)
        self.assertIn(FILE, impl['changed_files'])
        self.assertEqual(impl['token_counter']['turn_tokens'], 320)
        self.assertTrue(impl['token_counter']['exact'])
        self.assertEqual((self.root / FILE).read_text(encoding='utf-8'), IMPLEMENTED)

        self.api('/api/projects/weavedesk', 'PATCH', {'next_todo': TODO})
        review_query = '请审查霜灯校准的光栅原型与蓝标复验进度。'
        review, preview, brief = self.run_stage('antigravity', review_query, 'wd-alpha-review')
        self.assertIn(impl['turn']['turn_uid'], [m['turn_uid'] for m in preview['hot'] + preview['warm']])
        for expected in (IMPLEMENTED, DECISION, RESOURCE):
            self.assertIn(expected, brief)
        self.assertEqual(review['resources_used'], [resource])
        self.assertIn(REVIEW, review['turn']['answer'])
        self.assertTrue(review['token_counter']['exact'])

        self.stop_server()
        self.start_server()
        query = urlencode({'session_id': review['session_id'], 'query': review_query})
        reopened = self.api('/api/projects/weavedesk?' + query)
        self.assertEqual(reopened['project']['next_todo'], TODO)
        self.assertIn(decision['event_id'], [d['event_id'] for d in reopened['decisions']
                                            if d['status'] == 'active'])
        self.assertTrue(any(r['path'] == resource and r['exists'] and r['checked']
                            for r in reopened['project']['resources']))
        self.assertTrue(any(d['path'] == FILE and d['linked_turn_uid'] == impl['turn']['turn_uid']
                            for d in reopened['deliverables']))
        restored = next(m for m in reopened['messages'] if m['turn_uid'] == review['turn']['turn_uid'])
        self.assertIn(REVIEW, restored['answer'])
        self.assertEqual(restored['est_tokens'], review['token_counter']['turn_tokens'])
        self.assertTrue(restored['token_exact'])

        resume = '继续霜灯校准，回看光栅原型审查与蓝标复验。'
        with patch.object(bridge, 'raw_dir', return_value=self.data / 'raw'):
            hook = bridge.recall(resume, 'wd-alpha-fresh')
        on, preview, on_brief = self.run_stage('antigravity', resume, 'wd-alpha-fresh', persist=False)
        self.assertIn(REVIEW, on_brief)
        self.assertIn(REVIEW, hook)
        self.assertIn(DECISION, hook)
        for item in preview['hot'] + preview['warm']:
            for line in item['answer_excerpt'].splitlines():
                self.assertIn(line, hook)
        off, off_preview, off_brief = self.run_stage(
            'antigravity', resume, 'wd-alpha-fresh', use_memory=False, persist=False)
        self.assertEqual(off_preview['hot'] + off_preview['warm'] + off_preview['pinned_decisions'], [])
        self.assertEqual(off_preview['budget']['used_tokens'], 0)
        self.assertIn(RESOURCE, off_brief)
        for removed in (PLAN, IMPLEMENTED, REVIEW, DECISION, '## 历史记忆摘录'):
            self.assertNotIn(removed, off_brief)
        self.assertGreater(on['token_counter']['injected_memory_tokens'], 0)
        self.assertEqual(off['token_counter']['injected_memory_tokens'], 0)
        self.assertGreater(estimate_tokens(on_brief), estimate_tokens(off_brief))
        self.assertEqual(on['token_counter']['input_tokens'], len(on_brief))
        self.assertEqual(off['token_counter']['input_tokens'], len(off_brief))
        self.assertFalse((self.data / 'raw' / 'wd-alpha-fresh.json').exists())
        print(f'Alpha handoff replay: estimated prompt tokens on/off '
              f'{estimate_tokens(on_brief)}/{estimate_tokens(off_brief)}; preview memory '
              f'{on["token_counter"]["injected_memory_tokens"]}/0; mock-reported input '
              f'{on["token_counter"]["input_tokens"]}/{off["token_counter"]["input_tokens"]}.',
              flush=True)


if __name__ == '__main__':
    unittest.main()
