"""Exercise Ollama's tool loop over fictional archived turns."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_app_v01 import links, store
from app.workspace import AppWorkspace
from harness.adapters.ollama import OllamaAdapter
import config as cfg
from readback import MemoryReader


class MemoryReadbackTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.data = self.root / '.local-memory'
        self.raw = self.data / 'raw'
        self.raw.mkdir(parents=True)
        path = self.raw / 'sample.json'
        rows = {'u1': ['2025-02-01T00:00:00Z', '用户', '琉璃雷达校准需多少轮？'],
                'a1': ['2025-02-01T00:00:01Z', '助手',
                       '共执行十七轮。<private>不可读的合成标记</private>']}
        links.write(path, rows)
        links.build(path, rows, {'u1': 't1', 'a1': 't1'})
        store.sync_index(self.raw)
        self.uid = store.search_index('琉璃雷达', self.raw)[0]['turn_uid']
        self.ws = AppWorkspace(repo_root=self.root, data_dir=self.data)

    @staticmethod
    def reply(content='', *, name=None, args=None):
        message = {'role': 'assistant', 'content': content}
        if name:
            message['content'] = json.dumps({'action': name, **args})
        return {'message': message, 'prompt_eval_count': 53, 'eval_count': 7, 'done_reason': 'stop'}

    def test_model_selects_search_timeline_and_original_then_stops(self):
        commands = [('search', {'query': '琉璃雷达'}), ('timeline', {'turn_uid': self.uid}),
                    ('get', {'turn_uid': self.uid})]
        seen = []

        def exchange(adapter, payload, timeout, model):
            messages = payload['messages']
            if len(seen):
                self.assertEqual(messages[-1]['role'], 'user')
                self.assertNotIn('不可读的合成标记', messages[-1]['content'])
                self.assertIn(self.uid, messages[-1]['content'])
            seen.append(messages[-1]['content'])
            if len(seen) <= len(commands):
                name, args = commands[len(seen) - 1]
                return self.reply(name=name, args=args)
            self.assertIn('共执行十七轮', messages[-1]['content'])
            return self.reply(name='finish', args={'answer': '共执行十七轮。'})

        with patch.object(OllamaAdapter, '_exchange', exchange):
            result = self.ws.run_chat_turn({'agent': 'Ollama', 'prompt': '琉璃雷达的原文结论是什么？',
                                            'memory_readback': True, 'persist': False})
        self.assertEqual(result['turn']['answer'], '共执行十七轮。')
        self.assertEqual(result['result']['raw_meta']['memory_readback'],
                         {'calls': 3, 'attempts': 3, 'by_tool': {'search': 1, 'timeline': 1, 'get': 1}})
        self.assertEqual(result['token_counter']['turn_tokens'], 240)
        self.assertTrue(result['token_counter']['exact'])

    def test_tool_allowlist_call_limit_and_opt_out(self):
        reader = MemoryReader(self.raw, [])
        self.assertEqual(reader.call('get', {'turn_uid': 'raw/sample.json'})['error'],
                         'turn_uid_not_in_directory')
        calls = []

        def exchange(adapter, payload, timeout, model):
            calls.append('format' in payload)
            if 'format' in payload:
                return self.reply(name='search', args={'query': f'琉璃雷达 {len(calls)}'})
            return self.reply('共执行十七轮。')

        with patch.object(OllamaAdapter, '_exchange', exchange):
            result = self.ws.run_chat_turn({'agent': 'Ollama', 'prompt': '查琉璃雷达结论',
                                            'memory_readback': True, 'persist': False})
            self.assertEqual(calls, [True] * cfg.READBACK_MAX_CALLS + [False])
            self.assertEqual(result['result']['raw_meta']['memory_readback']['calls'],
                             cfg.READBACK_MAX_CALLS)
            calls.clear()
            self.ws.run_chat_turn({'agent': 'Ollama', 'prompt': '不带记忆 查琉璃雷达结论',
                                   'memory_readback': True, 'persist': False})
            self.assertEqual(calls, [False])

    def test_stream_finishes_after_duplicate_without_reading_twice(self):
        def exchange(adapter, payload, timeout, model):
            if 'format' in payload:
                return self.reply(name='search', args={'query': '琉璃雷达'})
            return self.reply('共执行十七轮。')

        with patch.object(OllamaAdapter, '_exchange', exchange):
            events = list(self.ws.run_chat_turn_stream({
                'agent': 'Ollama', 'prompt': '查琉璃雷达结论',
                'memory_readback': True, 'persist': False,
            }))
        self.assertEqual([event['type'] for event in events], ['meta', 'status', 'delta', 'done'])
        result = events[-1]['result']
        self.assertEqual(result['answer'], '共执行十七轮。')
        self.assertEqual(result['raw_meta']['memory_readback'],
                         {'calls': 1, 'attempts': 2, 'by_tool': {'search': 1}})
        self.assertEqual(result['usage']['total_tokens'], 180)

    def test_focused_read_keeps_matching_table_rows_and_explicit_page(self):
        path = self.raw / 'archive.json'
        padding = '合成校准日志按日期存档。' * 400
        body = padding + '\n| 平均耗时 | 36.18 ms | 35.48 ms |\n'
        body += padding + '\n使用同一批 66 轮虚构历史。\n' + padding
        rows = {'u1': ['2025-02-01T00:00:00Z', '用户', '琉璃雷达性能记录'],
                'a1': ['2025-02-01T00:00:01Z', '助手', body]}
        links.write(path, rows)
        links.build(path, rows, {'u1': 't1', 'a1': 't1'})
        uid = 'archive#t1'
        reader = MemoryReader(self.raw, [uid], query='核对两处信息：| 平均耗时 |；使用同一批')
        focused = reader.call('get', {'turn_uid': uid})
        self.assertIn('| 平均耗时 | 36.18 ms | 35.48 ms |', focused['answer'])
        self.assertIn('66 轮', focused['answer'])
        self.assertTrue(focused['focused'])
        self.assertEqual(focused['next_offset'], 0)
        self.assertLess(len(focused['answer']), cfg.READBACK_PAGE_CHARS)
        page = reader.call('get', {'turn_uid': uid, 'offset': 0})
        self.assertEqual(page['answer'], body[:cfg.READBACK_PAGE_CHARS])
        self.assertEqual(page['next_offset'], cfg.READBACK_PAGE_CHARS)

    def test_first_get_with_zero_offset_still_focuses_and_covers_multiple_fact_lines(self):
        path = self.raw / 'multi.json'
        padding = '常规巡检说明与归档记录。' * 250
        body = (
            padding
            + '\n| 方案 B 同义词库 | 第一条准确率 93.75% | 前三条找回率 100% |\n'
            + padding
            + '\n本次实验模型体积为 23 MiB。\n'
            + padding
        )
        rows = {'u1': ['2025-02-01T00:00:00Z', '用户', '同义词库实测报告'],
                'a1': ['2025-02-01T00:00:01Z', '助手', body]}
        links.write(path, rows)
        links.build(path, rows, {'u1': 't1', 'a1': 't1'})
        uid = 'multi#t1'
        reader = MemoryReader(self.raw, [uid], query='方案 B 同义词库准确率和模型体积分别是多少？')
        first = reader.call('get', {'turn_uid': uid, 'offset': 0})
        self.assertTrue(first['focused'])
        self.assertIn('93.75%', first['answer'])
        self.assertIn('23 MiB', first['answer'])
        second = reader.call('get', {'turn_uid': uid, 'offset': 0})
        self.assertNotIn('focused', second)
        self.assertEqual(second['answer'], body[:cfg.READBACK_PAGE_CHARS])

    def test_readback_sets_num_ctx_and_avoids_invalid_missing_arg_roundtrip(self):
        seen_opts = []

        def exchange(adapter, payload, timeout, model):
            seen_opts.append(dict(payload.get('options') or {}))
            if 'format' in payload:
                # Model emits get without turn_uid but with an answer -> should stop without calling reader.
                return self.reply(name='get', args={'answer': '共执行十七轮。'})
            return self.reply('共执行十七轮。')

        with patch.object(OllamaAdapter, '_exchange', exchange):
            result = self.ws.run_chat_turn({
                'agent': 'Ollama', 'prompt': '查琉璃雷达结论',
                'memory_readback': True, 'persist': False,
            })
        self.assertEqual(result['turn']['answer'], '共执行十七轮。')
        self.assertEqual(result['result']['raw_meta']['memory_readback']['calls'], 0)
        self.assertEqual(seen_opts[0].get('num_ctx'), cfg.READBACK_NUM_CTX)


if __name__ == '__main__':
    unittest.main()
