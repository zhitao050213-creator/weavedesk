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


if __name__ == '__main__':
    unittest.main()
