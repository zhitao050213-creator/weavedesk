"""Offline fault injection for workbench chat archives."""
import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.workspace import AppWorkspace
from app.services import archive


class ArchiveRecoveryTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='织台 归档 ')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.ws = AppWorkspace(repo_root=self.root)
        self.project = self.ws._find_project('weavedesk')[1]
        self.session = 'wd-recovery'
        self.raw = self.ws.data_dir / 'raw' / f'{self.session}.json'
        self.raw.parent.mkdir(parents=True, exist_ok=True)
        self.message = dict(session_id=self.session, agent='Ollama', model='fictional',
                            prompt='请记录星图的观测周期。', answer='观测周期为七天。')
        self.usage = dict(input_tokens=31, output_tokens=11, total_tokens=42, exact=True)
        self.draft = '星图草稿.md'
        (self.root / self.draft).write_text('七天', encoding='utf-8')

    def assert_rejected_without_overwrite(self, original):
        with self.assertRaises((OSError, ValueError, RuntimeError)):
            self.ws._archive_chat_turn(self.project, **self.message)
        self.assertEqual(self.raw.read_bytes(), original)

    def test_transient_read_failure_preserves_existing_turn(self):
        self.ws._archive_chat_turn(self.project, **dict(self.message, prompt='原有观测记录'))
        original = self.raw.read_bytes()
        read_text = Path.read_text
        failed = False

        def fail_first_read(path, *args, **kwargs):
            nonlocal failed
            if path == self.raw and not failed:
                failed = True
                raise PermissionError('模拟原件暂时不可读')
            return read_text(path, *args, **kwargs)

        with patch.object(Path, 'read_text', fail_first_read):
            self.assert_rejected_without_overwrite(original)
        self.assertTrue(failed)

    def test_corrupt_original_is_never_replaced(self):
        for original in (b'{"0":', b'[]', b'{"0":["short"]}', b'\xff\xfe'):
            with self.subTest(original=original):
                self.raw.write_bytes(original)
                self.assert_rejected_without_overwrite(original)

    def save(self, run_id):
        session, uid = self.ws._archive_chat_turn(
            self.project, **self.message, run_id=run_id,
            changed_files=[self.draft], usage_dict=self.usage.copy(),
        )
        self.assertEqual(session, self.session)
        return uid

    def assert_complete(self, uids):
        # Inspect disk directly. Opening the project view can repair missing indexes.
        rows = json.loads(self.raw.read_text(encoding='utf-8'))
        chain = json.loads(archive.links.location(self.raw).read_text(encoding='utf-8'))
        self.assertEqual(len(rows), 2 * len(uids))
        self.assertEqual(len(chain), len(uids))
        for link, uid in zip(chain, uids):
            self.assertEqual(uid, f"{self.session}#{link['turn']}")
            question, = link['prompts']
            answer, = link['answers']
            self.assertEqual(rows[question][1:3], ['用户', self.message['prompt']])
            self.assertEqual(rows[answer][1:3], ['助手', self.message['answer']])

        db = archive.paths.db_path_for(self.raw.parent)
        with closing(sqlite3.connect(db.as_uri() + '?mode=ro', uri=True)) as conn:
            turns = conn.execute('SELECT turn_uid FROM turns ORDER BY turn_seq').fetchall()
            files = conn.execute('SELECT turn_uid, path FROM turn_files').fetchall()
        self.assertEqual(turns, [(uid,) for uid in uids])
        self.assertCountEqual(files, [(uid, self.draft) for uid in uids])
        usage = self.ws._measured_usage_map()
        self.assertCountEqual(usage.keys(), uids)
        for uid in uids:
            self.assertEqual({key: usage[uid][key] for key in self.usage}, self.usage)

    def check_retry(self, target, method):
        with patch.object(target, method, side_effect=OSError('模拟归档中断')) as fault:
            with self.assertRaises((OSError, RuntimeError, ValueError)):
                self.save('run-recovery-001')
            fault.assert_called()
        self.assertEqual(len(json.loads(self.raw.read_text(encoding='utf-8'))), 2)
        self.ws = AppWorkspace(repo_root=self.root)
        self.project = self.ws._find_project('weavedesk')[1]
        uid = self.save('run-recovery-001')
        self.assert_complete([uid])
        self.assertEqual(self.save('run-recovery-001'), uid)
        self.assert_complete([uid])

    def test_retry_after_link_failure(self):
        self.check_retry(archive.links, 'build')

    def test_retry_after_index_failure(self):
        self.check_retry(archive.store, 'sync_index')

    def test_retry_after_usage_failure(self):
        self.check_retry(self.ws, '_record_measured_usage')

    def test_identical_input_with_distinct_runs_keeps_both_turns(self):
        first = self.save('run-recovery-001')
        second = self.save('run-recovery-002')
        self.assertNotEqual(first, second)
        self.assertEqual(self.save('run-recovery-001'), first)
        self.assert_complete([first, second])


if __name__ == '__main__':
    unittest.main()
