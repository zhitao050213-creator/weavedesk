"""Regression coverage for session ownership in a shared project directory."""
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / 'app'))
sys.path.insert(0, str(REPO_ROOT / 'memory' / 'src'))

from app.workspace import AppWorkspace
from harness import RunResult


class WindowIsolationTest(unittest.TestCase):
    session_id = 'wd-fictional-thesis'
    topic = '星砂灯照度标定'
    answer = '星砂灯照度标定的虚构结果为 240 lx。'

    def setUp(self):
        temporary = TemporaryDirectory(prefix='weavedesk-window-isolation-')
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.data = root / '.local-memory'
        options = patch.dict(os.environ, {
            'MEMORY_BGE_DIR': '', 'MEMORY_PASSAGE_MODEL': '', 'MEMORY_QWEN_DECOMPOSE': '',
        })
        options.start()
        self.addCleanup(options.stop)
        self.workspace = AppWorkspace(repo_root=root, data_dir=self.data)
        _, self.main = self.workspace._find_project('weavedesk')
        self.owner = self.workspace.create_project({
            'parent_id': self.main['id'], 'code': '01', 'name': '虚构论文方法',
        })
        self.sibling = self.workspace.create_project({
            'parent_id': self.main['id'], 'code': '02', 'name': '虚构论文审阅',
        })
        for project in (self.owner, self.sibling):
            self.assertEqual(project['data_dir'], self.main['data_dir'])
        _, self.turn_uid = self.archive(self.owner, self.answer)

    def archive(self, project, answer):
        return self.workspace._archive_chat_turn(
            project, session_id=self.session_id, prompt=self.topic,
            answer=answer, agent='Ollama', model='fictional',
        )

    def test_foreign_history_is_empty_but_project_recall_is_shared(self):
        for project in (self.sibling, self.main):
            with self.subTest(project=project['id']):
                self.assertEqual(
                    self.workspace._recent_session_history(project, self.session_id), [],
                )
        recall = self.workspace.explain_recall(self.main['id'], self.topic)
        self.assertIn(self.turn_uid, [item['turn_uid'] for item in recall['hot'] + recall['warm']])

    def test_foreign_archive_is_rejected_without_changing_original(self):
        original = self.data / 'raw' / f'{self.session_id}.json'
        before = original.read_bytes()
        for project in (self.sibling, self.main):
            with self.subTest(project=project['id']):
                with self.assertRaises(ValueError):
                    self.archive(project, '其他窗口尝试写入本会话。')
                self.assertEqual(original.read_bytes(), before)

    def test_owner_can_continue_and_persist_in_same_session(self):
        followup = '虚构复测仍为 240 lx。'
        with patch.object(self.workspace.harness, 'run', return_value=RunResult(
            answer=followup, agent='Ollama', model='fictional', provider='ollama',
        )) as run:
            result = self.workspace.run_chat_turn({
                'project_id': self.owner['id'], 'session_id': self.session_id,
                'agent': 'Ollama', 'model': 'fictional', 'prompt': '请复测。',
                'use_memory': False, 'persist': True,
            })
        run.assert_called_once()
        self.assertEqual(run.call_args.args[0].history[-1], {
            'role': 'assistant', 'content': self.answer,
        })
        self.assertEqual(result['session_id'], self.session_id)
        self.assertNotEqual(result['turn']['turn_uid'], self.turn_uid)
        self.assertEqual(
            self.workspace._recent_session_history(self.owner, self.session_id)[-1],
            {'role': 'assistant', 'content': followup},
        )


if __name__ == '__main__':
    unittest.main()
