"""V1 peer-to-peer memory synchronization over a private Tailscale connection."""
import argparse
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import hmac
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler, HTTPServer
import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
import socket
import sqlite3
import sys
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import uuid4

import paths

DB = 'memory.sqlite'
LEDGER = 'decisions_ledger.md'
META = 'sync_meta.json'
LOCK = '.bridge.lock'
TIMEOUT = 10
DIGEST = re.compile(r'[0-9a-f]{64}')
DEVICE = re.compile(r'[0-9a-f]{32}')
WINDOWS_DEVICE = re.compile(r'(?:CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])', re.I)


class SyncError(Exception):
    pass


def now():
    return datetime.now(timezone.utc).isoformat()


def allowed(name):
    if name in (DB, LEDGER):
        return True
    parts = name.split('/')
    if len(parts) != 2 or parts[0] not in ('raw', 'links'):
        return False
    leaf = parts[1]
    return (
        leaf.endswith('.json') and not leaf.startswith('.pending-')
        and not any(c in '<>:"\\|?*' or ord(c) < 32 for c in leaf)
        and not WINDOWS_DEVICE.fullmatch(leaf.split('.')[0].rstrip())
    )


def local_file(base, name):
    target = base / name
    if target.resolve() != target or target.is_symlink() or target.parent.is_symlink():
        raise SyncError(f'Unsafe local path: {name}')
    return target


def inventory(base):
    for name in (DB, LEDGER):
        if local_file(base, name).is_file():
            yield name
    for folder in ('raw', 'links'):
        for entry in sorted(local_file(base, folder).glob('*.json')):
            name = f'{folder}/{entry.name}'
            if allowed(name) and local_file(base, name).is_file():
                yield name


def checksum(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def sqlite_fingerprint(path):
    # Ignore header fields that SQLite may rewrite when opening an identical snapshot
    # on another platform or changing its journal mode. Transport still hashes all bytes.
    with path.open('rb') as stream:
        header = bytearray(stream.read(100))
        header[18:20] = b'\0' * 2
        header[24:28] = b'\0' * 4
        header[92:100] = b'\0' * 8
        digest = hashlib.sha256(header)
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def sqlite_open(path, mode):
    return closing(sqlite3.connect(path.as_uri() + '?mode=' + mode, uri=True, timeout=2))


def snapshot(source, target):
    deadline = time.monotonic() + TIMEOUT

    def check_deadline(_status, _remaining, _total):
        if time.monotonic() >= deadline:
            raise SyncError('SQLite snapshot timed out')

    with sqlite_open(source, 'ro') as reader, sqlite_open(target, 'rwc') as writer:
        reader.backup(writer, pages=256, progress=check_deadline)
        # Transferred databases are self-contained and have no WAL sidecar.
        if writer.execute('PRAGMA journal_mode=DELETE').fetchone() != ('delete',):
            raise SyncError('Could not finalize SQLite snapshot')


def describe(path, name):
    digest = checksum(path)
    return {
        'size': path.stat().st_size,
        'sha256': digest,
        'fingerprint': sqlite_fingerprint(path) if name == DB else digest,
    }


def scan(base, temp):
    files = {}
    for name in inventory(base):
        source = local_file(base, name)
        if name == DB:
            target = temp / DB
            target.unlink(missing_ok=True)
            snapshot(source, target)
            source = target
        files[name] = describe(source, name)
    return files


def fingerprints(files):
    return {name: entry['fingerprint'] for name, entry in files.items()}


def state_digest(state):
    return hashlib.sha256(json.dumps(state, sort_keys=True).encode('utf-8')).hexdigest()


def write_meta(base, meta):
    with tempfile.TemporaryDirectory(prefix='.sync-', dir=base) as directory:
        target = Path(directory) / META
        target.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        target.replace(local_file(base, META))


def read_meta(base):
    path = local_file(base, META)
    if path.exists():
        meta = json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(meta, dict) or not DEVICE.fullmatch(str(meta.get('device_id', ''))):
            raise SyncError('Invalid sync_meta.json device ID')
        baselines = meta.get('baselines')
        if not isinstance(baselines, dict) or any(
            not DEVICE.fullmatch(peer) or not isinstance(state, dict) or any(
                not allowed(name) or not DIGEST.fullmatch(str(digest))
                for name, digest in state.items()
            ) for peer, state in baselines.items()
        ):
            raise SyncError('Invalid sync_meta.json baselines')
        return meta
    meta = {'device_id': uuid4().hex, 'baselines': {}}
    write_meta(base, meta)
    return meta


def make_server(base, host, port, token):
    expected = f'Bearer {token}'.encode('utf-8')

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def reply(self, contents, content_type, digest=None):
            self.send_response(200)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(contents)))
            if digest:
                self.send_header('X-Content-SHA256', digest)
            self.end_headers()
            self.wfile.write(contents)

        def parse_request(self):
            if not super().parse_request():
                return False
            actual = self.headers.get('Authorization', '').encode('latin-1')
            if not hmac.compare_digest(actual, expected):
                self.send_error(401)
                return False
            return True

        def do_GET(self):
            try:
                route = urlsplit(self.path)
                if route.path == '/file':
                    values = parse_qs(route.query, keep_blank_values=True).get('path', [])
                    if len(values) != 1 or not allowed(values[0]) or values[0] == DB:
                        self.send_error(400, 'Invalid sync path')
                        return
                    name = values[0]
                elif route.path not in ('/manifest', '/sqlite-snapshot'):
                    self.send_error(404)
                    return

                with tempfile.TemporaryDirectory() as directory:
                    temp = Path(directory).resolve()
                    with paths.file_lock(base / LOCK):
                        if route.path == '/manifest':
                            meta = read_meta(base)
                            manifest = {
                                'device_id': meta['device_id'],
                                'timestamp': now(),
                                'files': scan(base, temp),
                                'accepted': {
                                    peer: state_digest(state)
                                    for peer, state in meta['baselines'].items()
                                },
                            }
                            contents = json.dumps(manifest, ensure_ascii=False).encode('utf-8')
                        elif route.path == '/file':
                            contents = local_file(base, name).read_bytes()
                        else:
                            snapshot(local_file(base, DB), temp / DB)
                    if route.path == '/sqlite-snapshot':
                        with (temp / DB).open('rb') as stream:
                            self.send_response(200)
                            self.send_header('Content-Type', 'application/octet-stream')
                            self.send_header('Content-Length', str((temp / DB).stat().st_size))
                            self.send_header('X-Content-SHA256', checksum(temp / DB))
                            self.end_headers()
                            shutil.copyfileobj(stream, self.wfile)
                    elif route.path == '/file':
                        self.reply(contents, 'application/octet-stream')
                    else:
                        self.reply(contents, 'application/json; charset=utf-8')
            except (BrokenPipeError, ConnectionResetError):
                return
            except FileNotFoundError:
                self.send_error(404)
            except (OSError, sqlite3.Error, SyncError, ValueError):
                self.send_error(503, 'Memory data temporarily unavailable')

    class Server(HTTPServer):
        address_family = socket.AF_INET6 if ':' in host else socket.AF_INET

        def get_request(self):
            connection, address = super().get_request()
            connection.settimeout(TIMEOUT)
            return connection, address

    return Server((host, port), Handler)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Peer:
    def __init__(self, url, token):
        route = urlsplit(url)
        if (route.scheme not in ('http', 'https') or not route.hostname or route.username
                or route.password or route.path not in ('', '/') or route.query or route.fragment):
            raise SyncError('Peer must be an HTTP(S) origin without credentials or a path')
        self.origin = url.rstrip('/')
        self.token = token
        self.opener = build_opener(ProxyHandler({}), NoRedirect())

    def request(self, endpoint):
        request = Request(self.origin + endpoint, headers={'Authorization': f'Bearer {self.token}'})
        return self.opener.open(request, timeout=TIMEOUT)

    def manifest(self):
        with self.request('/manifest') as response:
            data = json.load(response)
        if not isinstance(data, dict) or not DEVICE.fullmatch(str(data.get('device_id', ''))):
            raise SyncError('Invalid peer device ID')
        files = data.get('files')
        accepted = data.get('accepted')
        if not isinstance(files, dict) or not isinstance(accepted, dict):
            raise SyncError('Invalid peer manifest')
        names = set()
        for name, entry in files.items():
            if (not allowed(name) or name.casefold() in names or not isinstance(entry, dict)
                    or type(entry.get('size')) is not int or entry['size'] < 0
                    or not DIGEST.fullmatch(str(entry.get('sha256', '')))
                    or not DIGEST.fullmatch(str(entry.get('fingerprint', '')))
                    or (name != DB and entry['fingerprint'] != entry['sha256'])):
                raise SyncError('Invalid peer file entry')
            names.add(name.casefold())
        return data

    def download(self, name, entry, target):
        endpoint = '/sqlite-snapshot' if name == DB else '/file?' + urlencode({'path': name})
        target.parent.mkdir(parents=True, exist_ok=True)
        with self.request(endpoint) as response, target.open('wb') as output:
            if name == DB and response.headers.get('X-Content-SHA256') != entry['sha256']:
                raise SyncError('Peer SQLite snapshot changed; retry the pull')
            remaining = entry['size']
            while remaining:
                block = response.read(min(remaining, 1024 * 1024))
                if not block:
                    break
                output.write(block)
                remaining -= len(block)
            if remaining or response.read(1):
                raise SyncError(f'Size mismatch: {name}')
        if describe(target, name) != entry:
            raise SyncError(f'Checksum mismatch: {name}')
        if name == DB:
            with sqlite_open(target, 'ro') as database:
                if database.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
                    raise SyncError('Downloaded SQLite database failed quick_check')


def backup_conflict(base, local, remote):
    folder = local_file(base, '.sync-backup')
    folder.mkdir(exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ')
    backup = Path(tempfile.mkdtemp(prefix=stamp + '-', dir=folder))
    for name in sorted(local.keys() | remote.keys()):
        if name not in local or local[name] == remote.get(name):
            continue
        target = backup / name
        target.parent.mkdir(parents=True, exist_ok=True)
        source = local_file(base, name)
        if name == DB:
            snapshot(source, target)
        else:
            shutil.copy2(source, target)
    return backup


def apply_files(base, stage, previous, updates, deletions, meta):
    rollback = stage / 'rollback'
    rollback.mkdir()
    affected = sorted((set(updates) | set(deletions)) - {DB})
    if DB in updates or DB in deletions:
        affected.append(DB)
    targets = {name: local_file(base, name) for name in affected}
    if DB in targets and DB in previous:
        # Obtain SQLite's exclusive journal-mode transition before replacing the file.
        # If a SQLite client still owns the WAL or a read transaction, fail and retry.
        with sqlite_open(targets[DB], 'rw') as database:
            if database.execute('PRAGMA journal_mode=DELETE').fetchone() != ('delete',):
                raise SyncError('Local SQLite database is busy')
    for name, target in targets.items():
        if name in previous:
            saved = rollback / name
            saved.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(target, saved)
        target.parent.mkdir(parents=True, exist_ok=True)

    applied = []
    try:
        for name, target in targets.items():
            if name in updates:
                (stage / 'incoming' / name).replace(target)
            else:
                target.unlink()
            applied.append(name)
        write_meta(base, meta)
    except OSError:
        for name in reversed(applied):
            if name in previous:
                (rollback / name).replace(targets[name])
            else:
                targets[name].unlink()
        raise


def pull(base, peer, force=False):
    manifest = peer.manifest()
    peer_id = manifest['device_id']
    remote = fingerprints(manifest['files'])
    with tempfile.TemporaryDirectory(prefix='.sync-', dir=base) as directory:
        stage = Path(directory).resolve()
        with paths.file_lock(base / LOCK):
            meta = read_meta(base)
            local = fingerprints(scan(base, stage))
            names = local.keys() | remote.keys()
            if len({name.casefold() for name in names}) != len(names):
                raise SyncError('Sync paths differ only in case; resolve the name collision first')
            if peer_id == meta['device_id']:
                raise SyncError('Peer has the same device ID as this device')
            baseline = meta['baselines'].get(peer_id)
            peer_received_local = manifest['accepted'].get(meta['device_id']) == state_digest(local)
            if local == remote:
                decision = 'up-to-date'
            elif force or peer_received_local or local == baseline or (baseline is None and not local):
                decision = 'pull'
            elif remote == baseline or (baseline is None and not remote):
                decision = 'local-only'
            else:
                conflict_id = state_digest([peer_id, local, remote])
                last = meta.get('last_sync') or {}
                backup = last.get('backup') if last.get('conflict_id') == conflict_id else None
                if not backup or not Path(backup).is_dir():
                    backup = backup_conflict(base, local, remote)
                result = {
                    'status': 'conflict', 'backup': str(backup), 'conflict_id': conflict_id,
                    'message': 'Both sides differ. Inspect the backup before using --force-remote.',
                }
                save_status(base, meta, result)
                return result
            if decision != 'pull':
                result = {'status': decision, 'skipped': len(set(local) | set(remote))}
                if decision == 'up-to-date':
                    meta['baselines'][peer_id] = remote
                save_status(base, meta, result)
                return result

        updates = {name for name in remote if remote[name] != local.get(name)}
        deletions = local.keys() - remote.keys()
        for name in sorted(updates):
            peer.download(name, manifest['files'][name], stage / 'incoming' / name)
        latest = peer.manifest()
        if latest['device_id'] != peer_id or fingerprints(latest['files']) != remote:
            raise SyncError('Peer changed during transfer; retry the pull')

        with paths.file_lock(base / LOCK):
            current_meta = read_meta(base)
            if fingerprints(scan(base, stage)) != local or current_meta['baselines'] != meta['baselines']:
                raise SyncError('Local memory changed during transfer; retry the pull')
            result = {
                'status': 'synced',
                'added': len(updates - local.keys()), 'updated': len(updates & local.keys()),
                'removed': len(deletions), 'skipped': len(remote) - len(updates),
            }
            current_meta['baselines'][peer_id] = remote
            current_meta['last_sync'] = dict(result, timestamp=now())
            apply_files(base, stage, local, updates, deletions, current_meta)
            return result


def save_status(base, meta, result):
    if {k: v for k, v in meta.get('last_sync', {}).items() if k != 'timestamp'} != result:
        meta['last_sync'] = dict(result, timestamp=now())
    write_meta(base, meta)


def run_pull(base, peer, force=False):
    try:
        result = pull(base, peer, force)
    except HTTPError as error:
        print(f'Sync failed: peer returned HTTP {error.code}', file=sys.stderr, flush=True)
        return 1
    except (URLError, HTTPException, OSError, SyncError, sqlite3.Error, ValueError) as error:
        print(f'Sync failed: {error}', file=sys.stderr, flush=True)
        return 1
    print(json.dumps(result, ensure_ascii=False), flush=True)
    return 2 if result['status'] == 'conflict' else 0


def main():
    paths.configure_cli()
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    serve = commands.add_parser('serve')
    serve.add_argument('--host', required=True, type=ipaddress.ip_address)
    serve.add_argument('--port', type=int, default=8765)
    pull_cmd = commands.add_parser('pull')
    pull_cmd.add_argument('--force-remote', action='store_true')
    watch = commands.add_parser('watch')
    watch.add_argument('--interval', type=int, default=20)
    for command in (pull_cmd, watch):
        command.add_argument('--peer', required=True)
    for command in (serve, pull_cmd, watch):
        command.add_argument('--token', default=os.environ.get('MEMORY_SYNC_TOKEN'))
    commands.add_parser('status')
    args = parser.parse_args()
    token = getattr(args, 'token', None)
    if args.command != 'status' and (not token or not re.fullmatch(r'[!-~]+', token)):
        parser.error('Supply a nonempty ASCII token via --token or MEMORY_SYNC_TOKEN')
    base = paths.data_dir() if os.environ.get('MEMORY_DATA_DIR', '').strip() else (
        paths.project_root() / '.local-memory' if os.environ.get('MEMORY_PROJECT_ROOT', '').strip()
        else paths.REPO_DIR.parent / '.local-memory'
    )
    base = base.resolve()
    try:
        base.mkdir(parents=True, exist_ok=True)
        if args.command == 'status':
            with tempfile.TemporaryDirectory() as directory, paths.file_lock(base / LOCK):
                meta = read_meta(base)
                state = fingerprints(scan(base, Path(directory).resolve()))
            print(json.dumps({
                'device_id': meta['device_id'], 'data_dir': str(base),
                'fingerprint': state_digest(state), 'last_sync': meta.get('last_sync'),
            }, ensure_ascii=False))
            return 0
        if args.command == 'serve':
            if args.host.is_unspecified or args.host.is_multicast or not 1 <= args.port <= 65535:
                parser.error('Bind a specific Tailscale IP or loopback IP and a valid port')
            with make_server(base, str(args.host), args.port, token) as server:
                print(f'Serving memory on {args.host} port {args.port}', flush=True)
                server.serve_forever()
        else:
            peer = Peer(args.peer, token)
            if args.command == 'pull':
                return run_pull(base, peer, args.force_remote)
            if args.interval <= 0:
                parser.error('--interval must be positive')
            while True:
                run_pull(base, peer)
                time.sleep(args.interval)
    except KeyboardInterrupt:
        return 0
    except (OSError, SyncError, sqlite3.Error, ValueError) as error:
        print(f'Sync failed: {error}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
