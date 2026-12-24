"""V1 sync tests with two fictional peers and loopback HTTP."""
import contextlib
import io
import json
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
import tempfile
from threading import Thread
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import sync

TOKEN = 'fictional-sync-token'


def put(base, name, contents):
    path = base / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(contents, ensure_ascii=False), encoding='utf-8')


@contextlib.contextmanager
def serving(base):
    with sync.make_server(base, '127.0.0.1', 0, TOKEN) as server:
        thread = Thread(target=server.serve_forever, kwargs={'poll_interval': 0.01})
        thread.start()
        try:
            yield f'http://127.0.0.1:{server.server_port}'
        finally:
            server.shutdown()
            thread.join()


class SyncTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name).resolve()
        self.mac = self.base / 'mac'
        self.win = self.base / 'win'
        self.mac.mkdir()
        self.win.mkdir()

    def test_full_incremental_and_handoff(self):
        put(self.mac, 'raw/虚构.json', 'first')
        put(self.mac, 'links/虚构.json', {'fictional': True})
        put(self.mac, 'decisions_ledger.md', 'fictional')
        for name in ('.bridge.lock', 'CodexStop.live', '.pending-secret.json',
                     'raw/.pending-foo.json', 'raw/sub/secret.json', '.sync-backup/raw/a.json'):
            put(self.mac, name, 'excluded')
        with serving(self.mac) as mac_url, serving(self.win) as win_url:
            mac_peer = sync.Peer(mac_url, TOKEN)
            self.assertEqual(sync.pull(self.win, mac_peer)['added'], 3)
            self.assertEqual(sorted(path.name for path in (self.win / 'raw').iterdir()), ['虚构.json'])
            self.assertFalse((self.win / 'CodexStop.live').exists())
            self.assertFalse((self.win / '.sync-backup').exists())
            put(self.mac, 'raw/虚构.json', 'updated')
            put(self.mac, 'raw/new.json', 'new')
            with patch.object(mac_peer, 'download', wraps=mac_peer.download) as download:
                result = sync.pull(self.win, mac_peer)
                self.assertEqual((result['added'], result['updated'], result['skipped']), (1, 1, 2))
                self.assertEqual({call.args[0] for call in download.call_args_list},
                                 {'raw/new.json', 'raw/虚构.json'})
            # Mac has never pulled. Windows' acknowledgement enables the reverse handoff.
            put(self.win, 'raw/new.json', 'written on Windows')
            (self.win / 'raw/虚构.json').unlink()
            self.assertEqual(sync.pull(self.win, mac_peer)['status'], 'local-only')
            reverse = sync.pull(self.mac, sync.Peer(win_url, TOKEN))
            self.assertEqual((reverse['status'], reverse['updated'], reverse['removed']), ('synced', 1, 1))
            self.assertFalse((self.mac / 'raw/虚构.json').exists())

    def test_sqlite_online_wal_snapshot(self):
        with contextlib.closing(sqlite3.connect(self.mac / sync.DB)) as writer:
            writer.execute('PRAGMA journal_mode=WAL')
            writer.execute('PRAGMA wal_autocheckpoint=0')
            writer.execute('CREATE TABLE notes (body TEXT)')
            writer.execute('INSERT INTO notes VALUES (?)', ('虚构 WAL 记录',))
            writer.commit()
            self.assertTrue((self.mac / (sync.DB + '-wal')).exists())
            with serving(self.mac) as url:
                peer = sync.Peer(url, TOKEN)
                self.assertEqual(set(peer.manifest()['files']), {sync.DB})
                self.assertEqual(sync.pull(self.win, peer)['added'], 1)
                self.assertEqual(sync.pull(self.win, peer)['status'], 'up-to-date')
                writer.execute('INSERT INTO notes VALUES (?)', ('increment',))
                writer.commit()
                self.assertEqual(sync.pull(self.win, peer)['updated'], 1)
            with contextlib.closing(sqlite3.connect(self.win / sync.DB)) as reader:
                self.assertEqual(reader.execute('PRAGMA quick_check').fetchall(), [('ok',)])
                self.assertEqual(reader.execute('SELECT body FROM notes ORDER BY rowid').fetchall(),
                                 [('虚构 WAL 记录',), ('increment',)])
            self.assertFalse((self.win / (sync.DB + '-wal')).exists())

    def test_auth_and_path_validation(self):
        with serving(self.mac) as url:
            for endpoint in ('/manifest', '/file?path=raw/a.json', '/sqlite-snapshot'):
                with self.assertRaises(HTTPError) as denied:
                    sync.Peer(url, 'wrong').request(endpoint)
                self.assertEqual(denied.exception.code, 401)
                denied.exception.close()
            peer = sync.Peer(url, TOKEN)
            for name in ('../secret.json', '/raw/a.json', 'raw/../a.json', 'raw/a.json:stream',
                         'C:/raw/a.json', 'raw\\a.json', 'raw/CON.json', 'sync_meta.json',
                         'memory.sqlite', 'raw/.pending-test.json'):
                with self.assertRaises(HTTPError) as rejected:
                    peer.request('/file?' + sync.urlencode({'path': name}))
                self.assertIn(rejected.exception.code, (400, 403))
                rejected.exception.close()

    def test_divergence_backup_and_explicit_force(self):
        put(self.mac, 'raw/shared.json', 'original')
        with serving(self.mac) as url:
            peer = sync.Peer(url, TOKEN)
            self.assertEqual(sync.pull(self.win, peer)['status'], 'synced')
            put(self.mac, 'raw/shared.json', 'Mac update')
            put(self.win, 'raw/shared.json', 'Windows update')
            put(self.win, 'raw/win-only.json', 'Windows only')
            result = sync.pull(self.win, peer)
            self.assertEqual(result['status'], 'conflict')
            backup = Path(result['backup'])
            self.assertEqual(backup.parent, self.win / '.sync-backup')
            self.assertEqual(sync.pull(self.win, peer)['backup'], str(backup))
            for name in ('shared.json', 'win-only.json'):
                self.assertEqual((backup / 'raw' / name).read_bytes(),
                                 (self.win / 'raw' / name).read_bytes())
            cli = subprocess.run([
                sys.executable, '-B', sync.__file__, '--root', str(self.base),
                '--data-dir', str(self.win), 'pull', '--peer', url, '--token', TOKEN,
                '--force-remote',
            ], capture_output=True, encoding='utf-8', check=True)
            self.assertEqual(json.loads(cli.stdout)['status'], 'synced')
            self.assertFalse((self.win / 'raw/win-only.json').exists())
            self.assertEqual((self.win / 'raw/shared.json').read_bytes(),
                             (self.mac / 'raw/shared.json').read_bytes())

    def test_peer_change_and_checksum_leave_local_intact(self):
        put(self.mac, 'raw/a.json', 'original')
        with serving(self.mac) as url:
            peer = sync.Peer(url, TOKEN)
            sync.pull(self.win, peer)
            put(self.mac, 'raw/a.json', 'changed')
            original = peer.download

            def corrupt_download(name, entry, target):
                put(self.mac, name, 'replaced')
                original(name, entry, target)

            with patch.object(peer, 'download', side_effect=corrupt_download):
                with self.assertRaisesRegex(sync.SyncError, 'mismatch'):
                    sync.pull(self.win, peer)
            self.assertEqual(json.loads((self.win / 'raw/a.json').read_text('utf-8')), 'original')

    def test_metadata_failure_rolls_back_file_changes(self):
        put(self.mac, 'raw/original.json', 'initial')
        with serving(self.mac) as url:
            peer = sync.Peer(url, TOKEN)
            sync.pull(self.win, peer)
            original_meta = (self.win / sync.META).read_bytes()
            put(self.mac, 'raw/original.json', 'modified')
            put(self.mac, 'raw/new.json', 'new')
            with patch.object(sync, 'write_meta', side_effect=OSError('disk error')):
                with self.assertRaisesRegex(OSError, 'disk error'):
                    sync.pull(self.win, peer)
            self.assertEqual((self.win / sync.META).read_bytes(), original_meta)
            self.assertFalse((self.win / 'raw/new.json').exists())
            self.assertEqual(json.loads((self.win / 'raw/original.json').read_text('utf-8')), 'initial')
            self.assertEqual(sync.pull(self.win, peer)['status'], 'synced')

    def test_busy_or_offline_peer_can_be_retried(self):
        with socket.socket() as no_server:
            no_server.bind(('127.0.0.1', 0))
            peer = sync.Peer(f'http://127.0.0.1:{no_server.getsockname()[1]}', TOKEN)
            with contextlib.redirect_stderr(io.StringIO()) as errors:
                self.assertEqual(sync.run_pull(self.win, peer), 1)
                with patch.object(peer, 'manifest', side_effect=TimeoutError('test timeout')):
                    self.assertEqual(sync.run_pull(self.win, peer), 1)
            self.assertIn('test timeout', errors.getvalue())
        with serving(self.mac) as url:
            self.assertEqual(sync.pull(self.win, sync.Peer(url, TOKEN))['status'], 'up-to-date')

    def test_combined_run_and_service_manifests(self):
        import plistlib
        from threading import Event
        import xml.etree.ElementTree as ET

        put(self.mac, 'raw/combined.json', 'from-mac')
        sync.write_config(self.win, {
            'host': '127.0.0.1', 'port': 8765, 'peer': 'http://127.0.0.1:8766',
            'token': TOKEN, 'interval': 1,
        })
        self.assertNotIn(sync.CONFIG, set(sync.inventory(self.win)))
        log_path = self.win / sync.SERVICE_LOG
        with serving(self.mac) as mac_url:
            with socket.socket() as sock:
                sock.bind(('127.0.0.1', 0))
                free_port = sock.getsockname()[1]
            stop = Event()
            worker = Thread(
                target=sync.run_combined,
                args=(self.win, '127.0.0.1', free_port, mac_url, TOKEN, 1),
                kwargs={'log_path': log_path, 'stop_event': stop},
            )
            worker.start()
            try:
                deadline = sync.time.monotonic() + 5
                while sync.time.monotonic() < deadline and not (self.win / 'raw/combined.json').is_file():
                    sync.time.sleep(0.05)
                self.assertTrue((self.win / 'raw/combined.json').is_file())
                manifest = sync.Peer(f'http://127.0.0.1:{free_port}', TOKEN).manifest()
                self.assertIn('raw/combined.json', manifest['files'])
                self.assertNotIn(sync.CONFIG, manifest['files'])
                self.assertNotIn(sync.SERVICE_LOG, manifest['files'])
            finally:
                stop.set()
                worker.join(timeout=5)
        self.assertTrue(log_path.is_file())
        xml_text = sync.windows_task_xml('D:/python/pythonw.exe', Path('/tmp/sync.py'), self.win, log_path)
        root = ET.fromstring(xml_text)
        self.assertIn('run --log-file', xml_text)
        self.assertNotIn(TOKEN, xml_text)
        self.assertTrue(root.tag.endswith('Task'))
        plist_data = plistlib.loads(sync.macos_launch_agent_plist(
            '/usr/bin/python3', Path('/tmp/sync.py'), self.mac, self.mac / sync.SERVICE_LOG,
        ))
        self.assertEqual(plist_data['Label'], sync.MAC_LABEL)
        self.assertTrue(plist_data['RunAtLoad'])
        self.assertTrue(plist_data['KeepAlive'])
        self.assertNotIn(TOKEN, ' '.join(plist_data['ProgramArguments']))


if __name__ == '__main__':
    unittest.main(verbosity=2)
