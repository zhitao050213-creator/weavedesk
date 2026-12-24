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
import plistlib
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
from threading import Event, Thread
import time
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import uuid4
from xml.sax.saxutils import escape as xml_escape

import paths

DB = 'memory.sqlite'
LEDGER = 'decisions_ledger.md'
META = 'sync_meta.json'
CONFIG = 'sync_config.json'
SERVICE_LOG = 'sync_service.log'
DEFAULT_SERVICE_NAME = 'WeaveDeskMemorySync'
MAC_LABEL = 'com.weavedesk.memory-sync'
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


def log_line(message, log_path=None, error=False):
    line = f'[{now()}] {message}'
    if log_path is not None:
        try:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            if log_path.is_file() and log_path.stat().st_size > 2 * 1024 * 1024:
                backup = log_path.with_suffix('.log.1')
                log_path.replace(backup)
            with log_path.open('a', encoding='utf-8') as stream:
                stream.write(line + '\n')
        except OSError:
            pass
    stream = sys.stderr if error else sys.stdout
    if stream is not None:
        try:
            print(message, file=stream, flush=True)
        except OSError:
            pass


def read_config(base):
    path = local_file(base, CONFIG)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as error:
        raise SyncError(f'Corrupt sync config: {error}') from error
    if not isinstance(data, dict):
        raise SyncError('Corrupt sync config: expected JSON object')
    return data


def write_config(base, config):
    path = local_file(base, CONFIG)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        'w', encoding='utf-8', dir=base, prefix='.sync-cfg-', delete=False
    ) as stream:
        temp = Path(stream.name)
        json.dump(config, stream, ensure_ascii=False, indent=2, sort_keys=True)
    try:
        if os.name != 'nt':
            os.chmod(temp, 0o600)
        temp.replace(path)
    finally:
        if temp.exists():
            temp.unlink()
    return path


def validate_host_port(host_value, port):
    host = ipaddress.ip_address(str(host_value))
    if host.is_unspecified or host.is_multicast or not 1 <= int(port) <= 65535:
        raise SyncError('Bind a specific Tailscale IP or loopback IP and a valid port')
    return str(host), int(port)


def validate_token(token):
    if not token or not re.fullmatch(r'[!-~]+', str(token)):
        raise SyncError('Supply a nonempty ASCII token via --token, sync_config.json, or MEMORY_SYNC_TOKEN')
    return str(token)


def windows_pythonw(executable=None):
    exe = Path(executable or sys.executable).resolve()
    candidate = exe.with_name('pythonw.exe')
    return str(candidate if candidate.is_file() else exe)


def windows_task_xml(executable, script_path, data_dir, log_path):
    args = (
        f'"{script_path}" --data-dir "{data_dir}" '
        f'run --log-file "{log_path}"'
    )
    return (
        '<?xml version="1.0" encoding="UTF-16"?>\n'
        '<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">\n'
        '  <RegistrationInfo>\n'
        '    <Description>WeaveDesk Tailscale Memory Sync (serve + watch)</Description>\n'
        '  </RegistrationInfo>\n'
        '  <Triggers>\n'
        '    <LogonTrigger>\n'
        '      <Enabled>true</Enabled>\n'
        '      <Delay>PT10S</Delay>\n'
        '    </LogonTrigger>\n'
        '  </Triggers>\n'
        '  <Settings>\n'
        '    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>\n'
        '    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>\n'
        '    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>\n'
        '    <AllowHardTerminate>true</AllowHardTerminate>\n'
        '    <StartWhenAvailable>true</StartWhenAvailable>\n'
        '    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>\n'
        '    <AllowStartOnDemand>true</AllowStartOnDemand>\n'
        '    <Enabled>true</Enabled>\n'
        '    <Hidden>true</Hidden>\n'
        '    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>\n'
        '    <RestartOnFailure>\n'
        '      <Interval>PT1M</Interval>\n'
        '      <Count>999</Count>\n'
        '    </RestartOnFailure>\n'
        '  </Settings>\n'
        '  <Actions Context="Author">\n'
        '    <Exec>\n'
        f'      <Command>{xml_escape(str(executable))}</Command>\n'
        f'      <Arguments>{xml_escape(args)}</Arguments>\n'
        f'      <WorkingDirectory>{xml_escape(str(Path(script_path).resolve().parent.parent))}</WorkingDirectory>\n'
        '    </Exec>\n'
        '  </Actions>\n'
        '</Task>\n'
    )


def macos_launch_agent_plist(executable, script_path, data_dir, log_path, label=MAC_LABEL):
    return plistlib.dumps({
        'Label': label,
        'ProgramArguments': [
            str(executable),
            str(script_path),
            '--data-dir',
            str(data_dir),
            'run',
            '--log-file',
            str(log_path),
        ],
        'WorkingDirectory': str(Path(script_path).resolve().parent.parent),
        'RunAtLoad': True,
        'KeepAlive': True,
        'StandardOutPath': str(log_path),
        'StandardErrorPath': str(log_path),
    })


def install_service(base, host, port, peer_url, token, interval, service_name=DEFAULT_SERVICE_NAME):
    host, port = validate_host_port(host, port)
    token = validate_token(token)
    if interval <= 0:
        raise SyncError('--interval must be positive')
    Peer(peer_url, token)  # Validate peer URL format early.
    cfg_path = write_config(base, {
        'host': host,
        'port': port,
        'peer': peer_url,
        'token': token,
        'interval': int(interval),
    })
    script_path = Path(__file__).resolve()
    log_path = (base / SERVICE_LOG).resolve()

    if os.name == 'nt':
        exe = windows_pythonw()
        xml_body = windows_task_xml(exe, script_path, base, log_path)
        with tempfile.NamedTemporaryFile(
            'w', encoding='utf-16', suffix='.xml', dir=base, prefix='.sync-task-', delete=False
        ) as stream:
            xml_file = Path(stream.name)
            stream.write(xml_body)
        try:
            subprocess.run(
                ['schtasks', '/End', '/TN', service_name],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
            )
            created = subprocess.run(
                ['schtasks', '/Create', '/F', '/TN', service_name, '/XML', str(xml_file)],
                capture_output=True, text=True, check=False,
            )
            if created.returncode != 0:
                detail = (created.stderr or created.stdout or '').strip()
                raise SyncError(f'schtasks /Create failed: {detail}')
            started = subprocess.run(
                ['schtasks', '/Run', '/TN', service_name],
                capture_output=True, text=True, check=False,
            )
            if started.returncode != 0:
                detail = (started.stderr or started.stdout or '').strip()
                raise SyncError(f'schtasks /Run failed: {detail}')
        finally:
            if xml_file.exists():
                xml_file.unlink()
        return {
            'status': 'installed', 'platform': 'windows', 'service': service_name,
            'config': str(cfg_path), 'log': str(log_path),
        }

    if sys.platform == 'darwin':
        agents_dir = Path.home() / 'Library' / 'LaunchAgents'
        agents_dir.mkdir(parents=True, exist_ok=True)
        plist_path = agents_dir / f'{MAC_LABEL}.plist'
        plist_path.write_bytes(macos_launch_agent_plist(
            Path(sys.executable).resolve(), script_path, base, log_path, label=MAC_LABEL,
        ))
        uid = os.getuid()
        domain = f'gui/{uid}'
        subprocess.run(
            ['launchctl', 'bootout', domain, str(plist_path)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
        )
        loaded = subprocess.run(
            ['launchctl', 'bootstrap', domain, str(plist_path)],
            capture_output=True, text=True, check=False,
        )
        if loaded.returncode != 0:
            fallback = subprocess.run(
                ['launchctl', 'load', '-w', str(plist_path)],
                capture_output=True, text=True, check=False,
            )
            if fallback.returncode != 0:
                detail = (fallback.stderr or loaded.stderr or '').strip()
                raise SyncError(f'launchctl load failed: {detail}')
        return {
            'status': 'installed', 'platform': 'macos', 'service': MAC_LABEL,
            'plist': str(plist_path), 'config': str(cfg_path), 'log': str(log_path),
        }

    raise SyncError(f'install-service is only supported on Windows and macOS (got {sys.platform})')


def uninstall_service(service_name=DEFAULT_SERVICE_NAME):
    if os.name == 'nt':
        subprocess.run(
            ['schtasks', '/End', '/TN', service_name],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
        )
        deleted = subprocess.run(
            ['schtasks', '/Delete', '/F', '/TN', service_name],
            capture_output=True, text=True, check=False,
        )
        if deleted.returncode != 0:
            detail = (deleted.stderr or deleted.stdout or '').strip()
            raise SyncError(f'schtasks /Delete failed: {detail}')
        return {'status': 'uninstalled', 'platform': 'windows', 'service': service_name}

    if sys.platform == 'darwin':
        plist_path = Path.home() / 'Library' / 'LaunchAgents' / f'{MAC_LABEL}.plist'
        uid = os.getuid()
        subprocess.run(
            ['launchctl', 'bootout', f'gui/{uid}', str(plist_path)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
        )
        subprocess.run(
            ['launchctl', 'unload', '-w', str(plist_path)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
        )
        if plist_path.exists():
            plist_path.unlink()
        return {'status': 'uninstalled', 'platform': 'macos', 'service': MAC_LABEL}

    raise SyncError(f'uninstall-service is only supported on Windows and macOS (got {sys.platform})')


def run_pull(base, peer, force=False, log_path=None):
    try:
        result = pull(base, peer, force)
    except HTTPError as error:
        log_line(f'Sync failed: peer returned HTTP {error.code}', log_path=log_path, error=True)
        return 1
    except (URLError, HTTPException, OSError, SyncError, sqlite3.Error, ValueError) as error:
        log_line(f'Sync failed: {error}', log_path=log_path, error=True)
        return 1
    log_line(json.dumps(result, ensure_ascii=False), log_path=log_path)
    return 2 if result['status'] == 'conflict' else 0


def run_combined(base, host, port, peer_url, token, interval, log_path=None, stop_event=None):
    host, port = validate_host_port(host, port)
    token = validate_token(token)
    if interval <= 0:
        raise SyncError('--interval must be positive')
    peer = Peer(peer_url, token)
    stop = stop_event or Event()
    active_server = [None]

    def serve_loop():
        while not stop.is_set():
            try:
                with make_server(base, host, port, token) as server:
                    active_server[0] = server
                    log_line(f'Serving memory on {host} port {port}', log_path=log_path)
                    server.serve_forever(poll_interval=0.5)
            except OSError as error:
                log_line(f'Serve bind retry in 5s ({host}:{port}): {error}', log_path=log_path, error=True)
                stop.wait(5)
            finally:
                active_server[0] = None

    thread = Thread(target=serve_loop, daemon=True)
    thread.start()
    try:
        while not stop.is_set():
            run_pull(base, peer, log_path=log_path)
            stop.wait(interval)
    finally:
        stop.set()
        server = active_server[0]
        if server is not None:
            server.shutdown()
        thread.join(timeout=3)


def main():
    paths.configure_cli()
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, 'reconfigure'):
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
    run_cmd = commands.add_parser('run')
    run_cmd.add_argument('--host', type=ipaddress.ip_address)
    run_cmd.add_argument('--port', type=int)
    run_cmd.add_argument('--peer')
    run_cmd.add_argument('--interval', type=int)
    run_cmd.add_argument('--log-file')
    install_cmd = commands.add_parser('install-service')
    install_cmd.add_argument('--host', required=True, type=ipaddress.ip_address)
    install_cmd.add_argument('--port', type=int, default=8765)
    install_cmd.add_argument('--peer', required=True)
    install_cmd.add_argument('--interval', type=int, default=20)
    install_cmd.add_argument('--name', default=DEFAULT_SERVICE_NAME)
    uninstall_cmd = commands.add_parser('uninstall-service')
    uninstall_cmd.add_argument('--name', default=DEFAULT_SERVICE_NAME)
    for command in (pull_cmd, watch):
        command.add_argument('--peer', required=True)
    for command in (serve, pull_cmd, watch, run_cmd, install_cmd):
        command.add_argument('--token', default=os.environ.get('MEMORY_SYNC_TOKEN'))
    commands.add_parser('status')
    args = parser.parse_args()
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
        if args.command == 'uninstall-service':
            print(json.dumps(uninstall_service(args.name), ensure_ascii=False))
            return 0
        if args.command == 'install-service':
            token = validate_token(args.token)
            result = install_service(
                base, str(args.host), args.port, args.peer, token, args.interval, args.name,
            )
            print(json.dumps(result, ensure_ascii=False))
            return 0
        if args.command == 'run':
            cfg = read_config(base)
            host = str(args.host) if args.host is not None else cfg.get('host')
            port = args.port if args.port is not None else cfg.get('port', 8765)
            peer_url = args.peer or cfg.get('peer')
            token = args.token or cfg.get('token')
            interval = args.interval if args.interval is not None else cfg.get('interval', 20)
            if not host or not peer_url:
                parser.error('Supply --host and --peer, or save them via install-service')
            log_path = Path(args.log_file).resolve() if args.log_file else None
            run_combined(base, host, port, peer_url, token, interval, log_path=log_path)
            return 0
        token = validate_token(args.token)
        if args.command == 'serve':
            host, port = validate_host_port(args.host, args.port)
            with make_server(base, host, port, token) as server:
                print(f'Serving memory on {host} port {port}', flush=True)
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
        log_line(f'Sync failed: {error}', error=True)
        return 1


if __name__ == '__main__':
    sys.exit(main())
