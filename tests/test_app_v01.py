"""Automated tests for WeaveDesk app/ V0.1 Slice 1 API & explainable memory recall.

Uses temporary directories and fictional transcripts only.
"""
from __future__ import annotations

import json
import os
import sys
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / 'app'))
sys.path.insert(0, str(REPO_ROOT / 'memory' / 'src'))

import config as cfg  # noqa: E402
import decisions  # noqa: E402
import links  # noqa: E402
import server  # noqa: E402
import store  # noqa: E402

if __package__:
    from .test_memory import hook_temp_directory
else:
    from test_memory import hook_temp_directory


def _http_json(url: str, method: str = 'GET', payload=None) -> tuple[int, dict]:
    data = json.dumps(payload, ensure_ascii=False).encode('utf-8') if payload is not None else None
    headers = {'Content-Type': 'application/json'} if data is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=5) as resp:
        return resp.status, json.loads(resp.read().decode('utf-8'))


class AppV01Test(unittest.TestCase):
    def setUp(self):
        self.tmp = hook_temp_directory()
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

    def test_project_history_interleaves_sessions_without_changing_send_context(self):
        transcript = {
            '1': ['2026-12-21T08:00:00Z', '用户', '检查虚构项目的传感器'],
            '2': ['2026-12-21T08:00:05Z', '助手', '已经完成检查。'],
        }
        raw_file = self.raw_dir / 'agy-history.json'
        raw_file.write_text(json.dumps(transcript, ensure_ascii=False), encoding='utf8')
        links.build(raw_file, transcript)
        store.sync_index(self.raw_dir)

        endpoint = f'{self.base}/api/projects/weavedesk'
        _, detail = _http_json(f'{endpoint}?history=project&session_id=agy-demo')
        messages = detail['messages']
        self.assertEqual([turn['session_id'] for turn in messages], [
            'agy-demo', 'agy-history', 'agy-demo', 'agy-demo',
        ])
        self.assertEqual(detail['active_session_id'], 'agy-demo')
        _, scoped = _http_json(f'{endpoint}?session_id=agy-demo')
        self.assertEqual(detail['token_counter']['session_tokens'], scoped['token_counter']['session_tokens'])
        _, fresh = _http_json(f'{endpoint}?history=project&session_id=wd-fresh')
        self.assertEqual(fresh['active_session_id'], 'wd-fresh')
        self.assertEqual(fresh['messages'], messages)
        self.assertEqual(fresh['token_counter']['session_tokens'], 0)

    def test_home_separates_decisions_and_memories_and_shows_project_status(self):
        code, home = _http_json(f'{self.base}/api/home')
        self.assertEqual(code, 200)
        self.assertEqual(len(home['projects']), 1)
        proj = home['projects'][0]
        # Bound draft docs/method.md became stale -> project card surfaces 待裁定 status
        self.assertEqual(proj['effective_status'], 'attention')
        self.assertEqual(proj['status_label'], '待裁定')
        self.assertTrue(proj['recent_activity']['summary'])
        # Decisions and memories are strictly separated; memories expose hot/warm tier & reason
        self.assertGreaterEqual(len(home['decisions']), 2)
        self.assertGreaterEqual(len(home['memories']), 3)
        self.assertIn(home['memories'][0]['memory_tier'], ('hot', 'warm'))
        self.assertTrue(home['memories'][0].get('hot_reason'))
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
        self.assertEqual(recall['query_tokens'], 8)
        self.assertGreater(recall['budget']['used_tokens'], 0)
        self.assertTrue(recall['hot'][0]['reason'])
        self.assertTrue(recall['hot'][0]['demote_rule'])
        self.assertGreaterEqual(len(recall['cold_archive']['rules']), 3)

    def test_preview_matches_hook_turns(self):
        session_id = 'agy-demo'
        for query in ('实验方案B', '继续刚才', '实验方案 采样频率 200Hz', '不带记忆 实验'):
            with self.subTest(query=query):
                _, preview = _http_json(
                    f'{self.base}/api/recall', method='POST',
                    payload={'project_id': 'weavedesk', 'query': query, 'session_id': session_id},
                )
                picks = store.query_memory(query, self.raw_dir, current_session_id=session_id)
                # Each fictional turn has a unique short prompt. V0.5 omits IDs in titles.
                with closing(store.connect(self.raw_dir)) as conn:
                    by_prompt = dict(conn.execute('SELECT prompt_clean, turn_uid FROM turns'))
                expected = [
                    by_prompt[value] for _, parts in picks
                    for label, value in parts if label == '我的提问'
                ]
                actual = [item['turn_uid'] for item in preview['hot'] + preview['warm']]
                self.assertEqual(actual, expected)

        with patch.object(store.cfg, 'DYNAMIC_CONTEXT_ENABLED', True):
            query = '实验方案 采样频率 200Hz'
            _, preview = _http_json(
                f'{self.base}/api/recall', method='POST',
                payload={'project_id': 'weavedesk', 'query': query, 'session_id': session_id},
            )
            picks = store.query_memory(query, self.raw_dir, current_session_id=session_id)
            entries = [(title, parts) for title, parts in picks if parts[-1][0].startswith('原件定位')]
            self.assertTrue(entries)
            self.assertCountEqual(
                [item['turn_uid'] for item in preview['hot'] + preview['warm']],
                [parts[-1][1] for _, parts in entries],
            )
            self.assertEqual(preview['budget']['used_chars'], len(json.dumps(entries, ensure_ascii=False)))

    def test_create_project_and_read_turn_detail(self):
        code, created = _http_json(
            f'{self.base}/api/projects',
            method='POST',
            payload={'name': '毕业论文项目', 'template': '毕业论文', 'blocker': '开题待定', 'next_todo': '整理文献'},
        )
        self.assertEqual(code, 201)
        self.assertEqual(created['project']['name'], '毕业论文项目')

        # Left sidebar recent_conversations shows exactly 1 latest entry per project (no duplicates)
        code, home = _http_json(f'{self.base}/api/home')
        self.assertEqual(code, 200)
        recent_proj_ids = [r['project_id'] for r in home['recent_conversations']]
        self.assertEqual(len(recent_proj_ids), len(set(recent_proj_ids)))
        self.assertEqual(len(recent_proj_ids), 2)
        self.assertEqual(home['recent_conversations'][0]['project_id'], 'weavedesk')
        self.assertTrue(home['recent_conversations'][0]['has_conversation'])
        self.assertFalse(home['recent_conversations'][1]['has_conversation'])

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

    def test_user_decision_create_edit_and_retract_with_hard_audit(self):
        # 1. Create a brand-new user decision with bound draft
        code, created = _http_json(
            f'{self.base}/api/decisions',
            method='POST',
            payload={
                'project_id': 'weavedesk',
                'topic': '界面视觉规范',
                'summary': '默认采用明亮浅色纸张风格，设置内支持切深色',
                'dep_refs': 'README.md',
            },
        )
        self.assertEqual(code, 201)
        dec1 = created['decision']
        self.assertEqual(dec1['status'], 'active')
        self.assertEqual(dec1['kind'], 'confirmed')
        self.assertEqual(decisions.validate_ledger(self.raw_dir), [])

        # 2. Modify the active decision -> creates superseding version, marks old draft stale
        code, edited = _http_json(
            f"{self.base}/api/decisions/{dec1['event_id']}",
            method='PATCH',
            payload={
                'project_id': 'weavedesk',
                'action': 'edit',
                'summary': '默认明亮浅色纸张风格，并支持首页项目卡显示状态与待办',
            },
        )
        self.assertEqual(code, 200)
        dec2 = edited['decision']
        self.assertEqual(dec2['status'], 'active')
        self.assertEqual(dec2['replaces'], dec1['event_id'])
        self.assertEqual(decisions.validate_ledger(self.raw_dir), [])

        # 3. Retract the revised active decision
        code, retracted = _http_json(
            f"{self.base}/api/decisions/{dec2['event_id']}",
            method='PATCH',
            payload={
                'project_id': 'weavedesk',
                'action': 'retract',
                'summary': '暂撤回旧版视觉约定，待下轮定稿',
            },
        )
        self.assertEqual(code, 200)
        self.assertEqual(retracted['decision']['kind'], 'retracted')
        self.assertEqual(decisions.validate_ledger(self.raw_dir), [])

        # 4. UI decision evidence file must NOT pollute left-column recent conversations
        _, home = _http_json(f'{self.base}/api/home')
        self.assertTrue(all(r['session_id'] != 'ui-user-decisions' for r in home['recent_conversations']))

    def test_main_and_subproject_hierarchy_and_no_double_counting(self):
        _, home_before = _http_json(f'{self.base}/api/home')
        turns_before = home_before['overview']['total_turns']

        # Create a sub-project under main project 'weavedesk'
        code, created = _http_json(
            f'{self.base}/api/projects',
            method='POST',
            payload={
                'parent_id': 'weavedesk',
                'code': '01',
                'name': '产品研究',
                'blocker': '竞品矩阵待定',
                'next_todo': '整理首轮结论',
            },
        )
        self.assertEqual(code, 201)
        sub = created['project']
        self.assertEqual(sub['parent_id'], 'weavedesk')
        self.assertEqual(sub['code'], '01')
        self.assertEqual(sub['name'], '01 产品研究')

        # Home nests sub-project under main project & does NOT double count turns
        code, home_after = _http_json(f'{self.base}/api/home')
        self.assertEqual(code, 200)
        self.assertEqual(len(home_after['projects']), 1)
        self.assertEqual(len(home_after['projects'][0]['subprojects']), 1)
        self.assertEqual(home_after['projects'][0]['subprojects'][0]['id'], sub['id'])
        self.assertEqual(home_after['overview']['total_turns'], turns_before)
        self.assertEqual(home_after['overview']['total_subprojects'], 1)

        # Opening sub-project returns full hierarchy & shares main project decisions
        code, detail = _http_json(f"{self.base}/api/projects/{sub['id']}")
        self.assertEqual(code, 200)
        self.assertTrue(detail['hierarchy']['is_subproject'])
        self.assertEqual(detail['hierarchy']['main_project']['id'], 'weavedesk')
        self.assertGreaterEqual(len(detail['decisions']), 2)

    def test_inline_file_preview_api_and_path_safety(self):
        code, file_data = _http_json(
            f"{self.base}/api/file?project_id=weavedesk&path={urllib.parse.quote('docs/method.md', safe='')}"
        )
        self.assertEqual(code, 200)
        self.assertIn('# Method Draft', file_data['content'])
        self.assertFalse(file_data['binary'])

        # Path traversal must be rejected (HTTP 400)
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            _http_json(f"{self.base}/api/file?project_id=weavedesk&path=../secret.txt")
        self.assertEqual(ctx.exception.code, 400)
        ctx.exception.close()

    def test_create_project_from_conversational_idea(self):
        code, res = _http_json(
            f'{self.base}/api/projects/from-idea',
            method='POST',
            payload={'idea': '我想做一个自动整理每周科研文献并生成综述大纲的本地工具'},
        )
        self.assertEqual(code, 201)
        proj = res['project']
        self.assertTrue(2 <= len(proj['name']) <= 14)
        self.assertNotIn('我想做一个', proj['name'])
        self.assertIn(proj['template'], ('毕业论文', '软件开发'))
        self.assertTrue(res['distilled']['reply'])

        # Newly auto-created project immediately appears on Home with its first conversation turn
        code, home = _http_json(f'{self.base}/api/home')
        self.assertEqual(code, 200)
        found = next((p for p in home['projects'] if p['id'] == proj['id']), None)
        self.assertIsNotNone(found)
        self.assertEqual(found['stats']['turn_count'], 1)

    def test_new_projects_have_separate_workspaces_and_inherit_the_selected_engine(self):
        engine = {'active_agent': 'DSH', 'active_model': 'deepseek-flash', 'reasoning_effort': 'low'}
        _http_json(f'{self.base}/api/projects/weavedesk', method='PATCH', payload=engine)
        roots = set()
        for suffix in ('', '/from-idea', ''):
            _, created = _http_json(f'{self.base}/api/projects{suffix}', method='POST',
                                    payload={'name': '霜灯', 'title': '霜灯', 'idea': '验证霜灯计划'})
            project = created['project']
            root = Path(project['root'])
            self.assertTrue(root.is_dir())
            self.assertNotEqual(root, self.root)
            self.assertNotIn(root, roots)
            roots.add(root)
            self.assertEqual({key: project[key] for key in engine}, engine)

    def test_idea_draft_only_creates_project_after_confirmation(self):
        endpoint = f'{self.base}/api/projects/from-idea'
        idea = '我想整理本科论文的参考文献并写一份综述'
        _, before = _http_json(f'{self.base}/api/home')
        code, response = _http_json(f'{endpoint}/draft', method='POST', payload={'idea': idea})
        self.assertEqual(code, 200)
        draft = response['draft']
        self.assertEqual(draft['template'], '毕业论文')
        self.assertTrue(draft['title'])
        self.assertTrue(draft['blocker'])
        self.assertTrue(draft['next_todo'])
        self.assertFalse((self.data_dir / 'projects').exists())
        _, after = _http_json(f'{self.base}/api/home')
        self.assertEqual([p['id'] for p in before['projects']], [p['id'] for p in after['projects']])

        edits = {
            'title': '文献证据台账',
            'template': '深度调研',
            'blocker': '',
            'next_todo': '标注首批五篇参考文献',
        }
        code, result = _http_json(endpoint, method='POST', payload={'idea': idea, **edits})
        self.assertEqual(code, 201)
        project = result['project']
        self.assertEqual(project['name'], edits['title'])
        for field in ('template', 'blocker', 'next_todo'):
            self.assertEqual(project[field], edits[field])
        kickoff = Path(project['data_dir']) / 'raw' / 'agy-idea-kickoff.json'
        turns = json.loads(kickoff.read_text(encoding='utf-8'))
        self.assertEqual(turns['1'][2], idea)
        self.assertIn(edits['title'], turns['2'][2])
        self.assertIn(edits['next_todo'], turns['2'][2])

    def test_global_rules_crud_and_cross_project_enforcement(self):
        # Create a global rule
        code, created = _http_json(
            f'{self.base}/api/global-rules',
            method='POST',
            payload={'title': '结论先行', 'content': '所有项目的每次回复必须先给直接结论，再展开细节'},
        )
        self.assertEqual(code, 201)
        rule_id = created['rule']['id']

        # Edit the global rule
        code, edited = _http_json(
            f'{self.base}/api/global-rules/{rule_id}',
            method='PATCH',
            payload={'content': '所有项目与对话回复均须结论先行并标注出处'},
        )
        self.assertEqual(code, 200)
        self.assertIn('标注出处', edited['rule']['content'])

        # Create another separate project and verify the Global Rule is pinned in BOTH projects' recall!
        _, other = _http_json(
            f'{self.base}/api/projects',
            method='POST',
            payload={'name': '独立新项目'},
        )
        other_id = other['project']['id']
        for pid in ('weavedesk', other_id):
            code, recall = _http_json(
                f'{self.base}/api/recall',
                method='POST',
                payload={'project_id': pid, 'query': '测试问题', 'use_memory': True},
            )
            self.assertEqual(code, 200)
            self.assertTrue(any(r['id'] == rule_id for r in recall['pinned_global_rules']))

        # Delete the global rule
        code, deleted = _http_json(f'{self.base}/api/global-rules/{rule_id}', method='DELETE')
        self.assertEqual(code, 200)
        self.assertEqual(deleted['deleted'], rule_id)

    def test_file_list_import_and_one_click_install_hooks(self):
        # 1. List project files with query filter
        code, listed = _http_json(f'{self.base}/api/files/list?project_id=weavedesk&q=method')
        self.assertEqual(code, 200)
        paths = [f['path'] for f in listed['files']]
        self.assertIn('docs/method.md', paths)

        # 2. Import a valid text file into resources/ and auto-mount it
        code, imported = _http_json(
            f'{self.base}/api/files/import',
            method='POST',
            payload={
                'project_id': 'weavedesk',
                'filename': 'notes.md',
                'content': '# Fictional Notes\nSampling target is 200Hz.\n',
                'auto_mount': True,
            },
        )
        self.assertEqual(code, 201)
        self.assertEqual(imported['path'], 'resources/notes.md')
        self.assertTrue(any(r['path'] == 'resources/notes.md' and r['checked'] for r in imported['resources']))
        self.assertTrue((self.root / 'resources' / 'notes.md').exists())

        # 3. Reject path traversal and unsafe binary extensions with HTTP 400
        for bad_name in ('../escape.md', 'malware.exe'):
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                _http_json(
                    f'{self.base}/api/files/import',
                    method='POST',
                    payload={'project_id': 'weavedesk', 'filename': bad_name, 'content': 'bad'},
                )
            self.assertEqual(ctx.exception.code, 400)
            ctx.exception.close()

        # 4. One-click project memory hooks installer (dry_run then real write)
        old_count = os.environ.get('GIT_CONFIG_COUNT')
        if old_count is not None:
            self.addCleanup(os.environ.__setitem__, 'GIT_CONFIG_COUNT', old_count)
            os.environ['GIT_CONFIG_COUNT'] = '0'
        code, dry = _http_json(
            f'{self.base}/api/projects/weavedesk/install-hooks',
            method='POST',
            payload={'dry_run': True},
        )
        self.assertEqual(code, 200)
        self.assertTrue(dry['ok'])
        self.assertTrue(dry['dry_run'])
        self.assertFalse((self.root / '.agents' / 'hooks.json').exists())

        code, installed = _http_json(
            f'{self.base}/api/projects/weavedesk/install-hooks',
            method='POST',
            payload={'dry_run': False},
        )
        self.assertEqual(code, 200)
        self.assertTrue(installed['ok'])
        self.assertFalse(installed['dry_run'])
        self.assertTrue((self.root / '.agents' / 'hooks.json').exists())
        self.assertTrue((self.root / '.codex' / 'hooks.json').exists())

    def test_cli_session_reuse_and_invalidation_boundaries(self):
        from harness.protocol import RunResult, UsageStats
        from workspace import AppWorkspace

        seen_requests = []
        seq = {'n': 0}

        def fake_run(req):
            seen_requests.append(req)
            if req.native_session_id:
                native_id = req.native_session_id
            else:
                seq['n'] += 1
                native_id = f'native-thread-{seq["n"]}'
            resumed = bool(req.native_session_id)
            return RunResult(
                answer=f'答复-{len(seen_requests)}',
                agent=req.agent,
                model=req.model or 'gpt-6.2-sol',
                provider='codex_cli',
                usage=UsageStats(
                    input_tokens=420 if resumed else 16200,
                    output_tokens=30,
                    total_tokens=450 if resumed else 16230,
                    exact=True,
                ),
                raw_meta={
                    'native_session_id': native_id,
                    'resumed': resumed,
                    'cache_read_tokens': 15800 if resumed else 0,
                },
            )

        with patch('harness.registry.HarnessManager.run', side_effect=fake_run):
            # 1. Starting from an external non-wd session creates a new wd-* session & stores binding
            _, r1 = _http_json(
                f'{self.base}/api/chat/run',
                method='POST',
                payload={
                    'project_id': 'weavedesk',
                    'session_id': 'agy-demo',
                    'agent': 'Codex',
                    'model': 'gpt-6.2-sol',
                    'reasoning_effort': 'medium',
                    'prompt': '第一句：初始化架构说明',
                },
            )
            sid = r1['session_id']
            self.assertTrue(sid.startswith('wd-'))
            self.assertEqual(seen_requests[-1].native_session_id, '')
            self.assertFalse(r1['token_counter']['resumed'])

            # 2. Same session + same model/effort/rules reuses native-thread-1
            _, r2 = _http_json(
                f'{self.base}/api/chat/run',
                method='POST',
                payload={
                    'project_id': 'weavedesk',
                    'session_id': sid,
                    'agent': 'Codex',
                    'model': 'gpt-6.2-sol',
                    'reasoning_effort': 'medium',
                    'prompt': '第二句：继续细化接口',
                },
            )
            self.assertEqual(r2['session_id'], sid)
            self.assertEqual(seen_requests[-1].native_session_id, 'native-thread-1')
            self.assertTrue(r2['token_counter']['resumed'])
            self.assertEqual(r2['token_counter']['cache_read_tokens'], 15800)

            # 3. Changing reasoning_effort invalidates scope and starts native-thread-2
            _, r3 = _http_json(
                f'{self.base}/api/chat/run',
                method='POST',
                payload={
                    'project_id': 'weavedesk',
                    'session_id': sid,
                    'agent': 'Codex',
                    'model': 'gpt-6.2-sol',
                    'reasoning_effort': 'high',
                    'prompt': '第三句：切换高推理强度复核',
                },
            )
            self.assertEqual(seen_requests[-1].native_session_id, '')
            self.assertFalse(r3['token_counter']['resumed'])

            # Next turn with high effort reuses native-thread-2
            _, r4 = _http_json(
                f'{self.base}/api/chat/run',
                method='POST',
                payload={
                    'project_id': 'weavedesk',
                    'session_id': sid,
                    'agent': 'Codex',
                    'model': 'gpt-6.2-sol',
                    'reasoning_effort': 'high',
                    'prompt': '第四句：保持高推理继续',
                },
            )
            self.assertEqual(seen_requests[-1].native_session_id, 'native-thread-2')
            self.assertTrue(r4['token_counter']['resumed'])

            # 4. External transcript modification (e.g. synced turn from another device) invalidates mtime
            transcript = self.raw_dir / f'{sid}.json'
            os.utime(transcript, ns=(transcript.stat().st_atime_ns, transcript.stat().st_mtime_ns + 1_000_000))
            _, r5 = _http_json(
                f'{self.base}/api/chat/run',
                method='POST',
                payload={
                    'project_id': 'weavedesk',
                    'session_id': sid,
                    'agent': 'Codex',
                    'model': 'gpt-6.2-sol',
                    'reasoning_effort': 'high',
                    'prompt': '第五句：跨端同步后自动重开上下文',
                },
            )
            self.assertEqual(seen_requests[-1].native_session_id, '')
            self.assertFalse(r5['token_counter']['resumed'])

            # 5. Explicitly starting a new wd-* conversation isolates from the old native thread
            _, r6 = _http_json(
                f'{self.base}/api/chat/run',
                method='POST',
                payload={
                    'project_id': 'weavedesk',
                    'session_id': 'wd-explicit-new-chat',
                    'agent': 'Codex',
                    'model': 'gpt-6.2-sol',
                    'reasoning_effort': 'high',
                    'prompt': '新对话首句',
                },
            )
            self.assertEqual(r6['session_id'], 'wd-explicit-new-chat')
            self.assertEqual(seen_requests[-1].native_session_id, '')

        # 6. Streaming path (run_stream) also claims and republishes native session bindings
        stream_seen = []

        def fake_run_stream(req, cancel_event=None):
            stream_seen.append(req)
            resumed = bool(req.native_session_id)
            nid = req.native_session_id or 'native-stream-99'
            yield {'type': 'delta', 'text': '流式续聊OK'}
            yield {
                'type': 'done',
                'result': RunResult(
                    answer='流式续聊OK',
                    agent=req.agent,
                    model=req.model or 'deepseek-flash',
                    provider='dsh_cli',
                    usage=UsageStats(input_tokens=300, output_tokens=10, total_tokens=310, exact=True),
                    raw_meta={'native_session_id': nid, 'resumed': resumed, 'cache_read_tokens': 5000 if resumed else 0},
                ),
            }

        ws = AppWorkspace(repo_root=self.root, data_dir=self.data_dir, state_file=self.data_dir / 'app_state.json')
        with patch.object(ws.harness, 'run_stream', side_effect=fake_run_stream):
            ev1 = list(
                ws.run_chat_turn_stream(
                    {
                        'project_id': 'weavedesk',
                        'session_id': 'wd-stream-chat',
                        'agent': 'DSH',
                        'model': 'deepseek-flash',
                        'reasoning_effort': 'low',
                        'prompt': '流式第一轮',
                    }
                )
            )
            self.assertEqual(ev1[-1]['type'], 'done')
            self.assertEqual(stream_seen[-1].native_session_id, '')
            self.assertFalse(ev1[-1]['token_counter']['resumed'])

            ev2 = list(
                ws.run_chat_turn_stream(
                    {
                        'project_id': 'weavedesk',
                        'session_id': 'wd-stream-chat',
                        'agent': 'DSH',
                        'model': 'deepseek-flash',
                        'reasoning_effort': 'low',
                        'prompt': '流式第二轮',
                    }
                )
            )
            self.assertEqual(ev2[-1]['type'], 'done')
            self.assertEqual(stream_seen[-1].native_session_id, 'native-stream-99')
            self.assertTrue(ev2[-1]['token_counter']['resumed'])
            self.assertEqual(ev2[-1]['token_counter']['cache_read_tokens'], 5000)

    def test_v064_recall_controls_and_session_seen_dedup(self):
        from harness import RunResult, UsageStats

        # Add a longer fictional turn containing path & value evidence
        long_pad = '系统基线巡检说明。' * 140
        extra_session = {
            '1': ['2026-12-23T12:00:00Z', '用户', '请记录实验方案B的压测脚本路径与耗时。'],
            '2': [
                '2026-12-23T12:00:12Z',
                '助手',
                '实验方案B压测记录：' + long_pad + '\n脚本位于 scripts/bench_v064.py，P95 耗时 42.8 ms，版本 v0.6.4。',
            ],
        }
        extra_file = self.raw_dir / 'agy-bench.json'
        extra_file.write_text(json.dumps(extra_session, ensure_ascii=False), encoding='utf-8')
        links.build(extra_file, extra_session)
        store.sync_index(self.raw_dir)

        query = '概览实验方案B压测脚本的文件路径、耗时和版本'
        # 1. Default dynamic mode + standard preset exposes all V0.6.4 metadata
        code, dyn = _http_json(
            f'{self.base}/api/recall',
            method='POST',
            payload={'project_id': 'weavedesk', 'query': query},
        )
        self.assertEqual(code, 200)
        self.assertEqual(dyn['memory_mode'], 'dynamic')
        self.assertEqual(dyn['budget_preset'], 'standard')
        self.assertEqual(dyn['budget']['max_chars'], cfg.BUDGET_PRESETS['standard'])
        self.assertGreater(dyn['budget']['max_tokens'], 0)
        self.assertEqual(dyn['detected_task_intent'], '概览')
        self.assertEqual(dyn['task_intent'], '概览')
        self.assertEqual(dyn['skipped_seen_count'], 0)
        self.assertGreaterEqual(len(dyn['available_intents']), 8)
        self.assertEqual([p['id'] for p in dyn['budget_presets']], ['compact', 'standard', 'detailed'])
        all_items = dyn['hot'] + dyn['warm']
        bench_item = next(it for it in all_items if it['turn_uid'] == 'agy-bench#1')
        self.assertIn(bench_item['view_level'], (0, 1, 2, 3))
        self.assertTrue(bench_item['view_label'])
        self.assertIsInstance(bench_item['can_expand'], bool)
        self.assertIsInstance(bench_item['can_shrink'], bool)
        badge_texts = [b['text'] for b in bench_item['evidence_badges']]
        self.assertTrue(any('scripts/bench_v064.py' in t for t in badge_texts))
        self.assertLessEqual(len(bench_item['evidence_badges']), 4)

        # 2. Switching budget_preset & memory_mode='classic'
        code, compact = _http_json(
            f'{self.base}/api/recall',
            method='POST',
            payload={'project_id': 'weavedesk', 'query': query, 'budget_preset': 'compact'},
        )
        self.assertEqual(code, 200)
        self.assertEqual(compact['budget_preset'], 'compact')
        self.assertEqual(compact['budget']['max_chars'], cfg.BUDGET_PRESETS['compact'])
        self.assertLessEqual(compact['budget']['used_chars'], cfg.BUDGET_PRESETS['compact'])

        code, classic = _http_json(
            f'{self.base}/api/recall',
            method='POST',
            payload={'project_id': 'weavedesk', 'query': query, 'memory_mode': 'classic', 'budget_preset': 'detailed'},
        )
        self.assertEqual(code, 200)
        self.assertEqual(classic['memory_mode'], 'classic')
        self.assertEqual(classic['budget']['max_chars'], cfg.BUDGET_PRESETS['detailed'])
        self.assertFalse((classic['hot'] + classic['warm'])[0]['can_expand'])

        # 3. Intent override & per-turn view shrink/expand via POST /api/recall and GET /api/projects/<id>
        code, shrunk = _http_json(
            f'{self.base}/api/recall',
            method='POST',
            payload={
                'project_id': 'weavedesk',
                'query': query,
                'task_intent': '调试',
                'view_overrides': {'agy-bench#1': 0},
            },
        )
        self.assertEqual(code, 200)
        self.assertEqual(shrunk['detected_task_intent'], '概览')
        self.assertEqual(shrunk['task_intent'], '调试')
        shrunk_bench = next(it for it in shrunk['hot'] + shrunk['warm'] if it['turn_uid'] == 'agy-bench#1')
        self.assertEqual(shrunk_bench['view_level'], 0)
        self.assertEqual(shrunk_bench['view_label'], '仅目录')
        self.assertTrue(shrunk_bench['can_expand'])
        self.assertFalse(shrunk_bench['can_shrink'])

        qs = urllib.parse.urlencode({
            'query': query,
            'budget_preset': 'detailed',
            'task_intent': '调试',
            'view_overrides': json.dumps({'agy-bench#1': 3}),
        })
        code, detail = _http_json(f'{self.base}/api/projects/weavedesk?{qs}')
        self.assertEqual(code, 200)
        self.assertEqual(detail['recall']['task_intent'], '调试')
        self.assertEqual(detail['recall']['budget_preset'], 'detailed')
        exp_bench = next(it for it in detail['recall']['hot'] + detail['recall']['warm'] if it['turn_uid'] == 'agy-bench#1')
        self.assertEqual(exp_bench['view_level'], 3)
        self.assertEqual(exp_bench['view_label'], '详细证据')

        # 4. Same-session seen deduplication after a persisted chat turn, isolated across sessions
        def fake_run(req):
            return RunResult(
                answer='已核对压测脚本与耗时。',
                agent=req.agent,
                model=req.model or 'deepseek-flash',
                provider='ollama',
                usage=UsageStats(input_tokens=120, output_tokens=20, total_tokens=140, exact=True),
            )

        with patch('harness.registry.HarnessManager.run', side_effect=fake_run):
            code, turn1 = _http_json(
                f'{self.base}/api/chat/run',
                method='POST',
                payload={
                    'project_id': 'weavedesk',
                    'session_id': 'wd-v064-seen',
                    'agent': 'Ollama',
                    'prompt': query,
                    'budget_preset': 'standard',
                },
            )
            self.assertEqual(code, 200)
            self.assertEqual(turn1['session_id'], 'wd-v064-seen')

        # Next recall in the SAME session skips already-seen turns at <= seen view_level
        code, same_sess = _http_json(
            f'{self.base}/api/recall',
            method='POST',
            payload={
                'project_id': 'weavedesk',
                'session_id': 'wd-v064-seen',
                'query': query,
                'budget_preset': 'standard',
            },
        )
        self.assertEqual(code, 200)
        self.assertGreaterEqual(same_sess['skipped_seen_count'], 1)
        self.assertNotIn('agy-bench#1', [it['turn_uid'] for it in same_sess['hot'] + same_sess['warm']])

        # Explicit view_overrides in the same session re-expands it
        code, same_override = _http_json(
            f'{self.base}/api/recall',
            method='POST',
            payload={
                'project_id': 'weavedesk',
                'session_id': 'wd-v064-seen',
                'query': query,
                'budget_preset': 'standard',
                'view_overrides': {'agy-bench#1': 3},
            },
        )
        self.assertEqual(code, 200)
        self.assertIn('agy-bench#1', [it['turn_uid'] for it in same_override['hot'] + same_override['warm']])

        # A brand-new session is isolated and sees zero skipped turns
        code, new_sess = _http_json(
            f'{self.base}/api/recall',
            method='POST',
            payload={
                'project_id': 'weavedesk',
                'session_id': 'wd-v064-other',
                'query': query,
                'budget_preset': 'standard',
            },
        )
        self.assertEqual(code, 200)
        self.assertEqual(new_sess['skipped_seen_count'], 0)
        self.assertIn('agy-bench#1', [it['turn_uid'] for it in new_sess['hot'] + new_sess['warm']])

    def test_subproject_window_tag_recognition_and_main_isolation(self):
        # Verify explicit [window_tag] recognition works for both built-in and custom sub-projects,
        # and does not misclassify redaction tokens like [已脱敏].
        self.assertEqual(
            store.infer_window_tag({'0': ['2026-12-27T01:00:00Z', '用户', '[04调度] 调度测试']}, session_id='wd-sub-04-a'),
            '04调度',
        )
        self.assertEqual(
            store.infer_window_tag({'0': ['2026-12-27T01:00:00Z', '用户', '[08UI设计] 改一下配色']}, session_id='wd-sub-08-a'),
            '08UI设计',
        )
        self.assertEqual(
            store.infer_window_tag({'0': ['2026-12-27T01:00:00Z', '用户', '[已脱敏] 不是标签']}, session_id='wd-main-a'),
            '通用',
        )

        # Create a custom sub-project '08 UI设计' under main project 'weavedesk'
        code, created = _http_json(
            f'{self.base}/api/projects',
            method='POST',
            payload={'parent_id': 'weavedesk', 'code': '08', 'name': 'UI设计'},
        )
        self.assertEqual(code, 201)
        sub_id = created['project']['id']
        sub_tag = created['project']['window_tag']
        self.assertEqual(sub_tag, '08UI设计')

        # Archive a WeaveDesk chat turn inside the custom sub-project
        from workspace import AppWorkspace

        ws = AppWorkspace(repo_root=self.root, data_dir=self.data_dir, state_file=self.data_dir / 'app_state.json')
        _, sub_proj = ws._find_project(sub_id)
        sid, _ = ws._archive_chat_turn(
            sub_proj,
            session_id='',
            prompt='请把冷热记忆卡片间距微调',
            answer='已记录 08UI设计 卡片间距调整方案。',
            agent='Antigravity',
            model='gemini-4-neon',
        )

        # Sub-project detail sees its own newly archived session & turn
        code, sub_detail = _http_json(f'{self.base}/api/projects/{sub_id}')
        self.assertEqual(code, 200)
        self.assertIn(sid, [s['session_id'] for s in sub_detail['sessions']])
        self.assertTrue(any('冷热记忆卡片间距' in m['prompt'] for m in sub_detail['messages']))

        # Plan A: Main project excludes sub-project sessions from both session list & project_history
        code, main_detail = _http_json(f'{self.base}/api/projects/weavedesk')
        self.assertEqual(code, 200)
        self.assertNotIn(sid, [s['session_id'] for s in main_detail['sessions']])
        code, main_hist = _http_json(f'{self.base}/api/projects/weavedesk?project_history=1')
        self.assertEqual(code, 200)
        self.assertNotIn(sid, [m['session_id'] for m in main_hist['messages']])

        # Main project's Home latest conversation is NOT hijacked by the sub-project turn
        code, home = _http_json(f'{self.base}/api/home')
        self.assertEqual(code, 200)
        main_recent = [r for r in home['recent_conversations'] if r['project_id'] == 'weavedesk']
        self.assertTrue(main_recent)
        self.assertNotEqual(main_recent[0]['session_id'], sid)

        # Bridge guard: WEAVEDESK_HARNESS_CHILD=1 or wrapped Antigravity prompt must skip hook double-archiving
        import bridge as mem_bridge

        orig_env = os.environ.get('WEAVEDESK_HARNESS_CHILD')
        try:
            os.environ['WEAVEDESK_HARNESS_CHILD'] = '1'
            self.assertFalse(mem_bridge.eligible({'cwd': str(self.root)}))
        finally:
            if orig_env is None:
                os.environ.pop('WEAVEDESK_HARNESS_CHILD', None)
            else:
                os.environ['WEAVEDESK_HARNESS_CHILD'] = orig_env

    def test_universal_harness_onboarding_catalog_presets_and_rescan(self):
        code, home = _http_json(f'{self.base}/api/home')
        self.assertEqual(code, 200)
        catalog = home['system']['agent_catalog']
        ids = {a['id'] for a in catalog}
        for expected in (
            'Antigravity', 'DSH', 'Codex', 'Claude-Code', 'Gemini-CLI',
            'OpenCode', 'Aider', 'Custom-CLI', 'Ollama', 'OpenAI-API',
        ):
            self.assertIn(expected, ids)
        dsh_item = next(a for a in catalog if a['id'] == 'DSH')
        self.assertEqual(dsh_item['category'], 'cli')
        self.assertTrue(dsh_item['can_login'])
        self.assertIn('install_hint', dsh_item)

        # Expanded 9 cloud API presets are exposed dynamically via /api/harness/config
        code, cfg_res = _http_json(f'{self.base}/api/harness/config')
        self.assertEqual(code, 200)
        presets = cfg_res['harness']['presets']
        for key in ('deepseek', 'openai', 'gemini', 'openrouter', 'moonshot', 'zhipu', 'qwen', 'siliconflow', 'custom'):
            self.assertIn(key, presets)

        # Rescan endpoint refreshes all channels cleanly
        code, scan = _http_json(f'{self.base}/api/harness/test', method='POST', payload={'provider': 'all'})
        self.assertEqual(code, 200)
        self.assertTrue(scan['ok'])
        self.assertGreaterEqual(len(scan['agent_catalog']), 10)

        # Custom CLI command & args template can be persisted and selected on a project
        code, upd = _http_json(
            f'{self.base}/api/harness/config',
            method='POST',
            payload={'cli': {'custom': {'command': 'qwen', 'args': '-p {prompt}'}}},
        )
        self.assertEqual(code, 200)
        self.assertEqual(upd['harness']['cli']['custom']['command'], 'qwen')
        self.assertEqual(upd['harness']['cli']['custom']['args'], ['-p', '{prompt}'])

    def test_pick_local_directory_endpoint(self):
        from unittest import mock

        picked_dir = (self.root / 'picked-folder').resolve()
        picked_dir.mkdir(exist_ok=True)

        fake_ok = mock.Mock(returncode=0, stdout=f'{picked_dir}\n', stderr='')
        with mock.patch('app.services.resources.subprocess.run', return_value=fake_ok):
            code, res = _http_json(
                f'{self.base}/api/fs/pick-directory',
                method='POST',
                payload={'initial_dir': str(self.root)},
            )
            self.assertEqual(code, 200)
            self.assertFalse(res['cancelled'])
            self.assertEqual(Path(res['path']).resolve(), picked_dir)

        fake_cancel = mock.Mock(returncode=1, stdout='', stderr='execution error: User canceled. (-128)')
        with mock.patch('app.services.resources.subprocess.run', return_value=fake_cancel), mock.patch(
            'app.services.resources.sys.platform', 'darwin'
        ):
            code, res = _http_json(
                f'{self.base}/api/fs/pick-directory',
                method='POST',
                payload={},
            )
            self.assertEqual(code, 200)
            self.assertTrue(res['cancelled'])
            self.assertEqual(res['path'], '')


if __name__ == '__main__':
    unittest.main(verbosity=2)
