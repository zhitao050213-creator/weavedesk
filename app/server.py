"""WeaveDesk local web server (zero third-party dependencies).

Run from repository root:
    python3 app/server.py
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import select
import socket
import sys
import threading
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

def _bundle_root() -> Path:
    if getattr(sys, 'frozen', False) and hasattr(sys, '_MEIPASS'):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent.parent


APP_DIR = _bundle_root() / 'app'
WEB_DIR = APP_DIR / 'web'
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))
if str(_bundle_root()) not in sys.path:
    sys.path.insert(0, str(_bundle_root()))

from workspace import AppWorkspace, HarnessError, REPO_ROOT  # noqa: E402


def _harness_error_status(exc: HarnessError) -> HTTPStatus:
    code = getattr(exc, 'code', '')
    if code in ('config_missing', 'invalid_config', 'empty_prompt', 'unsupported_agent', 'invalid_provider', 'cli_not_found'):
        return HTTPStatus.BAD_REQUEST
    if code == 'auth_error':
        return HTTPStatus.UNAUTHORIZED
    if code == 'rate_limited':
        return HTTPStatus.TOO_MANY_REQUESTS
    if code == 'timeout':
        return HTTPStatus.GATEWAY_TIMEOUT
    return HTTPStatus.BAD_GATEWAY


def make_handler(ws: AppWorkspace):
    class WeaveDeskHandler(BaseHTTPRequestHandler):
        def parse_request(self):
            if not super().parse_request():
                return False
            origin = self.headers.get('Origin')
            host = self.headers.get('Host')
            if origin and origin != f'http://{host}':
                self._send_json({'error': '请从织台本机页面发起请求'}, HTTPStatus.FORBIDDEN)
                return False
            return True

        def log_message(self, fmt, *args):
            # Keep server stdout concise during interactive usage
            return

        def _send_json(self, payload, status=HTTPStatus.OK):
            body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
            self.send_response(status)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(body)

        def _send_static(self, rel_path: str):
            clean = rel_path.lstrip('/') or 'index.html'
            target = (WEB_DIR / clean).resolve()
            if WEB_DIR.resolve() not in target.parents and target != WEB_DIR.resolve():
                self._send_json({'error': 'forbidden'}, HTTPStatus.FORBIDDEN)
                return
            if not target.is_file():
                target = WEB_DIR / 'index.html'
            mime, _ = mimetypes.guess_type(str(target))
            data = target.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header('Content-Type', f"{mime or 'application/octet-stream'}; charset=utf-8")
            self.send_header('Content-Length', str(len(data)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(data)

        def _read_json_body(self) -> dict:
            length = int(self.headers.get('Content-Length') or '0')
            if length <= 0:
                return {}
            raw = self.rfile.read(min(length, 2 * 1024 * 1024))
            return json.loads(raw.decode('utf-8'))

        def do_GET(self):
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)

            try:
                if path == '/api/home':
                    data = ws.get_home(
                        q=(qs.get('q') or [''])[0],
                        date_filter=(qs.get('date') or [''])[0],
                        project_filter=(qs.get('project_id') or [''])[0],
                    )
                    self._send_json(data)
                    return

                if path.startswith('/api/projects/') and path.count('/') == 3:
                    project_id = urllib.parse.unquote(path.split('/')[3])
                    data = ws.get_project_detail(
                        project_id=project_id,
                        session_id=(qs.get('session_id') or [''])[0],
                        turn_uid=(qs.get('turn_uid') or [''])[0],
                        query=(qs.get('query') or [''])[0],
                        memory_mode=(qs.get('memory_mode') or [''])[0],
                        budget_preset=(qs.get('budget_preset') or [''])[0],
                        task_intent=(qs.get('task_intent') or [''])[0],
                        view_overrides=(qs.get('view_overrides') or [''])[0],
                        project_history=qs.get('history') == ['project'],
                    )
                    self._send_json(data)
                    return

                if path == '/api/turn':
                    project_id = (qs.get('project_id') or ['weavedesk'])[0]
                    turn_uid = (qs.get('turn_uid') or [''])[0]
                    if not turn_uid:
                        self._send_json({'error': 'missing turn_uid'}, HTTPStatus.BAD_REQUEST)
                        return
                    self._send_json(ws.get_turn_detail(project_id, turn_uid))
                    return

                if path == '/api/file':
                    project_id = (qs.get('project_id') or ['weavedesk'])[0]
                    rel_path = (qs.get('path') or [''])[0]
                    if not rel_path:
                        self._send_json({'error': 'missing path'}, HTTPStatus.BAD_REQUEST)
                        return
                    self._send_json(ws.read_project_file(project_id, rel_path))
                    return

                if path == '/api/files/list':
                    project_id = (qs.get('project_id') or ['weavedesk'])[0]
                    q = (qs.get('q') or [''])[0]
                    self._send_json(ws.list_project_files(project_id, q=q))
                    return

                if path == '/api/harness/config':
                    self._send_json(ws.get_harness_config())
                    return

                if path == '/api/health':
                    self._send_json({'ok': True})
                    return

                self._send_static(path)
            except HarnessError as exc:
                self._send_json({'error': str(exc), 'code': exc.code}, _harness_error_status(exc))
            except ValueError as exc:
                self._send_json({'error': str(exc)}, HTTPStatus.BAD_REQUEST)
            except KeyError as exc:
                self._send_json({'error': str(exc)}, HTTPStatus.NOT_FOUND)
            except Exception as exc:
                self._send_json({'error': str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)

        def do_POST(self):
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            try:
                body = self._read_json_body()
                if path == '/api/projects':
                    proj = ws.create_project(body)
                    self._send_json({'project': proj}, HTTPStatus.CREATED)
                    return

                if path == '/api/projects/from-idea/draft':
                    self._send_json({'draft': ws.draft_project_from_idea(body)})
                    return

                if path == '/api/projects/from-idea':
                    res = ws.create_project_from_idea(body)
                    self._send_json(res, HTTPStatus.CREATED)
                    return

                if path == '/api/models':
                    catalog = ws.add_custom_model(body.get('agent') or '', body.get('model') or '')
                    self._send_json({'agent_catalog': catalog}, HTTPStatus.CREATED)
                    return

                if path == '/api/decisions':
                    dec = ws.create_user_decision(body)
                    self._send_json({'decision': dec}, HTTPStatus.CREATED)
                    return

                if path == '/api/global-rules':
                    rule = ws.create_global_rule(body)
                    self._send_json({'rule': rule}, HTTPStatus.CREATED)
                    return

                if path == '/api/recall':
                    project_id = body.get('project_id') or 'weavedesk'
                    query = body.get('query') or ''
                    session_id = body.get('session_id') or ''
                    use_memory = bool(body.get('use_memory', True))
                    result = ws.explain_recall(
                        project_id,
                        query,
                        current_session_id=session_id,
                        use_memory=use_memory,
                        memory_mode=body.get('memory_mode') or '',
                        budget_preset=body.get('budget_preset') or '',
                        task_intent=body.get('task_intent') or '',
                        view_overrides=body.get('view_overrides'),
                    )
                    self._send_json(result)
                    return

                if path == '/api/harness/config':
                    self._send_json(ws.update_harness_config(body))
                    return

                if path == '/api/harness/test':
                    provider = body.get('provider') or ''
                    self._send_json(ws.test_harness_connection(provider, body))
                    return

                if path == '/api/harness/install-cli':
                    agent = body.get('agent') or 'antigravity'
                    open_login = bool(body.get('open_login', False))
                    self._send_json(ws.install_cli_agent(agent, open_login=open_login))
                    return

                if path == '/api/harness/open-cli-login':
                    agent = body.get('agent') or 'antigravity'
                    self._send_json(ws.open_cli_login(agent))
                    return

                if path == '/api/chat/run':
                    self._send_json(ws.run_chat_turn(body))
                    return

                if path == '/api/chat/stream':
                    self._handle_chat_stream(body)
                    return

                if path == '/api/chat/permission':
                    res = ws.resolve_chat_permission(
                        str(body.get('request_id') or ''),
                        str(body.get('option_id') or ''),
                    )
                    self._send_json(res)
                    return

                if path == '/api/files/import':
                    self._send_json(ws.import_project_file(body), HTTPStatus.CREATED)
                    return

                if path == '/api/fs/pick-directory':
                    self._send_json(ws.pick_local_directory(str(body.get('initial_dir') or '')))
                    return

                if path.startswith('/api/projects/') and path.endswith('/install-hooks') and path.count('/') == 4:
                    project_id = urllib.parse.unquote(path.split('/')[3])
                    dry_run = bool(body.get('dry_run', False))
                    self._send_json(ws.install_project_hooks(project_id, dry_run=dry_run))
                    return

                self._send_json({'error': 'not found'}, HTTPStatus.NOT_FOUND)
            except HarnessError as exc:
                self._send_json({'error': str(exc), 'code': exc.code}, _harness_error_status(exc))
            except ValueError as exc:
                self._send_json({'error': str(exc)}, HTTPStatus.BAD_REQUEST)
            except KeyError as exc:
                self._send_json({'error': str(exc)}, HTTPStatus.NOT_FOUND)
            except Exception as exc:
                self._send_json({'error': str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)

        def _send_sse_event(self, event_name: str, payload: dict) -> None:
            raw = f"event: {event_name}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n".encode('utf-8')
            self.wfile.write(raw)
            self.wfile.flush()

        def _watch_disconnect(self, cancel_event: threading.Event, finished: threading.Event) -> None:
            # A provider may be silent for a long time between SSE writes.
            while not finished.is_set():
                try:
                    readable, _, _ = select.select([self.connection], [], [], 0.1)
                    if not readable:
                        continue
                    if self.connection.recv(1, socket.MSG_PEEK):
                        # Leave any pending request bytes to the HTTP handler.
                        finished.wait(0.1)
                        continue
                except OSError:
                    pass
                cancel_event.set()
                return

        def _handle_chat_stream(self, body: dict) -> None:
            cancel_event = threading.Event()
            finished = threading.Event()
            self.send_response(HTTPStatus.OK)
            self.send_header('Content-Type', 'text/event-stream; charset=utf-8')
            self.send_header('Cache-Control', 'no-cache')
            self.send_header('X-Accel-Buffering', 'no')
            try:
                self.end_headers()
            except OSError:
                cancel_event.set()
                return
            watcher = threading.Thread(target=self._watch_disconnect, args=(cancel_event, finished), daemon=True)
            watcher.start()

            def send_error_event(exc, code):
                try:
                    self._send_sse_event('error', {'error': str(exc), 'code': code})
                except OSError:
                    cancel_event.set()

            try:
                for ev in ws.run_chat_turn_stream(body, cancel_event=cancel_event):
                    ev_type = str(ev.get('type') or 'message')
                    try:
                        self._send_sse_event(ev_type, ev)
                    except OSError:
                        cancel_event.set()
                        return
            except HarnessError as exc:
                send_error_event(exc, exc.code)
            except (ValueError, KeyError) as exc:
                send_error_event(exc, 'bad_request')
            except Exception as exc:
                send_error_event(exc, 'internal_error')
            finally:
                finished.set()
                watcher.join()

        def do_PATCH(self):
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            try:
                if path.startswith('/api/projects/') and path.count('/') == 3:
                    project_id = urllib.parse.unquote(path.split('/')[3])
                    body = self._read_json_body()
                    proj = ws.update_project(project_id, body)
                    self._send_json({'project': proj})
                    return
                if path.startswith('/api/decisions/') and path.count('/') == 3:
                    event_id = urllib.parse.unquote(path.split('/')[3])
                    body = self._read_json_body()
                    dec = ws.modify_user_decision(event_id, body)
                    self._send_json({'decision': dec})
                    return
                if path.startswith('/api/global-rules/') and path.count('/') == 3:
                    rule_id = urllib.parse.unquote(path.split('/')[3])
                    body = self._read_json_body()
                    rule = ws.update_global_rule(rule_id, body)
                    self._send_json({'rule': rule})
                    return
                self._send_json({'error': 'not found'}, HTTPStatus.NOT_FOUND)
            except ValueError as exc:
                self._send_json({'error': str(exc)}, HTTPStatus.BAD_REQUEST)
            except KeyError as exc:
                self._send_json({'error': str(exc)}, HTTPStatus.NOT_FOUND)
            except Exception as exc:
                self._send_json({'error': str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)

        def do_DELETE(self):
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            try:
                if path.startswith('/api/global-rules/') and path.count('/') == 3:
                    rule_id = urllib.parse.unquote(path.split('/')[3])
                    res = ws.delete_global_rule(rule_id)
                    self._send_json(res)
                    return
                self._send_json({'error': 'not found'}, HTTPStatus.NOT_FOUND)
            except KeyError as exc:
                self._send_json({'error': str(exc)}, HTTPStatus.NOT_FOUND)
            except Exception as exc:
                self._send_json({'error': str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)

    return WeaveDeskHandler


def create_server(
    host: str = '127.0.0.1',
    port: int = 8787,
    *,
    repo_root: Path = REPO_ROOT,
    data_dir: Path | None = None,
    state_file: Path | None = None,
) -> ThreadingHTTPServer:
    ws = AppWorkspace(repo_root=repo_root, data_dir=data_dir, state_file=state_file)
    return ThreadingHTTPServer((host, port), make_handler(ws))


def main():
    parser = argparse.ArgumentParser(description='WeaveDesk local app server')
    parser.add_argument('--host', default='127.0.0.1', help='Bind address (default: 127.0.0.1)')
    parser.add_argument('--port', type=int, default=8787, help='Bind port (default: 8787)')
    parser.add_argument('--root', default=str(REPO_ROOT), help='Default project root')
    parser.add_argument('--data-dir', default='', help='Default .local-memory directory')
    args = parser.parse_args()

    data_dir = Path(args.data_dir) if args.data_dir else None
    server = create_server(args.host, args.port, repo_root=Path(args.root), data_dir=data_dir)
    url = f'http://{args.host}:{server.server_port}'
    print(f'WeaveDesk Alpha 0.2 running at {url}', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == '__main__':
    main()
