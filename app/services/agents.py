from __future__ import annotations

import json
import os
import sys
import threading
import time
import urllib.request
from pathlib import Path
import paths
from harness import HarnessError, OPENAI_PRESETS
from app.services.shared import _dedupe_keep_order
from app.services.agent_defaults import (
    DEFAULT_AGENT_MODELS,
    CLI_ONBOARDING_SPECS,
    DEFAULT_ANTIGRAVITY_MODEL_EFFORTS,
    DEFAULT_ANTIGRAVITY_MODEL_LABELS,
    VALID_EFFORTS,
)


class AgentsMixin:
    def _catalog_cache_key(self, st: dict) -> str:
        cfg_file = self.data_dir / 'harness_config.json'
        try:
            cfg_mtime = cfg_file.stat().st_mtime_ns
        except OSError:
            cfg_mtime = 0
        custom = st.get('custom_models') if isinstance(st.get('custom_models'), dict) else {}
        return f'{cfg_mtime}:{json.dumps(custom, sort_keys=True, ensure_ascii=False)}'

    def _build_agent_catalog(self, state: dict | None = None, *, force: bool = False) -> list[dict]:
        st = state if state is not None else self._load_state()
        cache_key = self._catalog_cache_key(st)
        now = time.monotonic()
        if not force:
            with self._catalog_lock:
                hit = self._catalog_cache
                if hit and hit[0] == cache_key:
                    cached_at, cached_items = hit[1], hit[2]
                    if now - cached_at < 60.0:
                        return [dict(item) for item in cached_items]
                    if not self._catalog_refreshing:
                        self._catalog_refreshing = True

                        def _bg_refresh() -> None:
                            try:
                                self._build_agent_catalog(force=True)
                            except Exception:
                                pass
                            finally:
                                with self._catalog_lock:
                                    self._catalog_refreshing = False

                        threading.Thread(target=_bg_refresh, daemon=True).start()
                    return [dict(item) for item in cached_items]

        custom = st.get('custom_models') if isinstance(st.get('custom_models'), dict) else {}
        codex_model, codex_effort = self._probe_codex_model()
        h_pub = self.harness.get_public_config()
        ol_base = h_pub['ollama']['base_url']
        ol_default = h_pub['ollama']['default_model']
        ollama_online, ollama_models = self._probe_ollama_models(f'{ol_base}/api/generate')
        dsh_dir = paths.dsh_sessions_dir()
        cli_st = self.harness.cli_statuses()
        ag_cli = cli_st['Antigravity']
        cx_cli = cli_st['Codex']
        dsh_cli = cli_st['DSH']
        claude_cli = cli_st['Claude-Code']
        gemini_cli = cli_st['Gemini-CLI']
        opencode_cli = cli_st['OpenCode']
        aider_cli = cli_st['Aider']
        custom_cli = cli_st['Custom-CLI']

        oa_pub = h_pub['openai_compat']
        preset_models = list(OPENAI_PRESETS.get(oa_pub['preset'], OPENAI_PRESETS['custom'])['models'])
        oa_models = _dedupe_keep_order(
            [oa_pub['default_model']]
            + list(custom.get('OpenAI-API') or [])
            + preset_models
            + DEFAULT_AGENT_MODELS['OpenAI-API']
        )

        ag_details: dict = {}
        cx_details: dict = {}
        with self._catalog_lock:
            ag_details = dict(getattr(self, '_ag_live_details', None) or {})
            cx_details = dict(getattr(self, '_cx_live_details', None) or {})
            need_cli_probe = not getattr(self, '_cli_models_probing', False) and (
                (ag_cli.get('ok') and ag_cli.get('resolved_path') and not ag_details)
                or (cx_cli.get('ok') and cx_cli.get('resolved_path') and not cx_details)
            )
            if need_cli_probe:
                self._cli_models_probing = True

        if need_cli_probe:
            ag_path = str(ag_cli.get('resolved_path') or '')
            cx_path = str(cx_cli.get('resolved_path') or '')

            def _bg_probe_cli_models() -> None:
                from harness.adapters.cli import (
                    antigravity_catalog_details,
                    codex_catalog_details,
                    discover_antigravity_models,
                    discover_codex_models,
                )

                new_ag = None
                new_cx = None
                if ag_path:
                    try:
                        new_ag = antigravity_catalog_details(discover_antigravity_models(ag_path, timeout=12.0))
                    except Exception:
                        new_ag = None
                if cx_path:
                    try:
                        new_cx = codex_catalog_details(discover_codex_models(cx_path, timeout=12.0))
                    except Exception:
                        new_cx = None
                with self._catalog_lock:
                    if new_ag:
                        self._ag_live_details = new_ag
                    if new_cx:
                        self._cx_live_details = new_cx
                    if new_ag or new_cx:
                        self._catalog_cache = None
                    self._cli_models_probing = False

            threading.Thread(target=_bg_probe_cli_models, daemon=True).start()

        ag_models = _dedupe_keep_order(
            list(ag_details.get('models') or [])
            + list(custom.get('Antigravity') or [])
            + DEFAULT_AGENT_MODELS['Antigravity']
        )
        ag_efforts = list(ag_details.get('efforts') or ['low', 'medium', 'high', 'xhigh'])
        ag_model_efforts = {**DEFAULT_ANTIGRAVITY_MODEL_EFFORTS, **dict(ag_details.get('model_efforts') or {})}
        ag_model_labels = {**DEFAULT_ANTIGRAVITY_MODEL_LABELS, **dict(ag_details.get('model_labels') or {})}
        ag_default_efforts = {
            **{
                k: ('high' if 'high' in v else (v[0] if v else ''))
                for k, v in DEFAULT_ANTIGRAVITY_MODEL_EFFORTS.items()
            },
            **dict(ag_details.get('default_efforts') or {}),
        }

        cx_models = _dedupe_keep_order(
            ([codex_model] if codex_model else [])
            + list(cx_details.get('models') or [])
            + list(custom.get('Codex') or [])
            + DEFAULT_AGENT_MODELS['Codex']
        )
        cx_efforts = list(cx_details.get('efforts') or ['low', 'medium', 'high'])
        cx_model_efforts = dict(cx_details.get('model_efforts') or {})
        cx_model_labels = dict(cx_details.get('model_labels') or {})
        cx_default_efforts = dict(cx_details.get('default_efforts') or {})

        dsh_models = _dedupe_keep_order(list(custom.get('DSH') or []) + DEFAULT_AGENT_MODELS['DSH'])
        ol_models = _dedupe_keep_order(
            ollama_models + [ol_default] + list(custom.get('Ollama') or []) + DEFAULT_AGENT_MODELS['Ollama']
        )

        ag_hook = (self.repo_root / '.agents' / 'hooks.json').is_file()
        cx_hook = (self.repo_root / '.codex' / 'hooks.json').is_file()
        dsh_has_dir = bool(dsh_dir and dsh_dir.is_dir())

        def _cli_extra(cli_key: str, st_obj: dict) -> dict:
            spec = CLI_ONBOARDING_SPECS[cli_key]
            rpath = str(st_obj.get('resolved_path') or '')
            return {
                'category': 'cli',
                'cli_key': cli_key,
                'installed': bool(rpath),
                'resolved_path': rpath,
                'tagline': spec['tagline'],
                'can_install': spec['install_method'] in ('script', 'npm', 'pip'),
                'can_login': cli_key not in ('aider', 'custom'),
                'install_hint': spec['install_hint'],
                'login_hint': spec['login_hint'],
            }

        def _extra_cli_entry(agent_id: str, cli_key: str, st_obj: dict) -> dict:
            spec = CLI_ONBOARDING_SPECS[cli_key]
            models = _dedupe_keep_order(list(custom.get(agent_id) or []) + DEFAULT_AGENT_MODELS[agent_id])
            return {
                'id': agent_id,
                'name': spec['label'],
                'ready': bool(st_obj['ok']),
                'can_execute': bool(st_obj['ok']),
                'detail': str(st_obj.get('detail') or ''),
                'detected_model': models[0],
                'detected_effort': '',
                'supports_effort': False,
                'efforts': [],
                'models': models,
                **_cli_extra(cli_key, st_obj),
            }

        result = [
            {
                'id': 'Antigravity',
                'name': 'Antigravity',
                'ready': ag_hook or bool(ag_cli['ok']),
                'can_execute': bool(ag_cli['ok']),
                'detail': (
                    '已配置钩子 · ACP/CLI 可直接执行'
                    if (ag_hook and ag_cli['ok'])
                    else ('ACP/CLI 可直接执行' if ag_cli['ok'] else (str(ag_cli.get('detail') or '') or ('已配置 .agents/hooks.json（可在设置指定 CLI 路径）' if ag_hook else '未检测到项目钩子或 CLI')))
                ),
                'detected_model': ag_models[0],
                'detected_effort': ag_default_efforts.get(ag_models[0], 'high'),
                'supports_effort': True,
                'efforts': ag_efforts,
                'model_efforts': ag_model_efforts,
                'model_labels': ag_model_labels,
                'default_efforts': ag_default_efforts,
                'models': ag_models,
                **_cli_extra('antigravity', ag_cli),
            },
            {
                'id': 'DSH',
                'name': 'DeepSeek Harness (DSH)',
                'ready': dsh_has_dir or bool(dsh_cli['ok']),
                'can_execute': bool(dsh_cli['ok']),
                'detail': (
                    f'已发现会话目录 ({dsh_dir.name}) · CLI 可直接执行'
                    if (dsh_has_dir and dsh_cli['ok'])
                    else ('CLI 可直接执行' if dsh_cli['ok'] else (str(dsh_cli.get('detail') or '') or (f'已发现会话目录 ({dsh_dir.name})' if dsh_has_dir else '未检测到 ~/.dsh/sessions 或 CLI')))
                ),
                'detected_model': dsh_models[0],
                'detected_effort': 'high',
                'supports_effort': True,
                'efforts': ['off', 'low', 'high', 'max'],
                'models': dsh_models,
                **_cli_extra('dsh', dsh_cli),
            },
            {
                'id': 'Codex',
                'name': 'Codex',
                'ready': cx_hook or bool(cx_cli['ok']),
                'can_execute': bool(cx_cli['ok']),
                'detail': (
                    '已配置钩子 · CLI 可直接执行'
                    if (cx_hook and cx_cli['ok'])
                    else ('CLI 可直接执行' if cx_cli['ok'] else (str(cx_cli.get('detail') or '') or ('已配置 .codex/hooks.json（可在设置指定 CLI 路径）' if cx_hook else '未检测到项目钩子或 CLI')))
                ),
                'detected_model': codex_model or cx_models[0],
                'detected_effort': codex_effort if codex_effort in VALID_EFFORTS else cx_default_efforts.get(cx_models[0], 'medium'),
                'supports_effort': True,
                'efforts': cx_efforts,
                'model_efforts': cx_model_efforts,
                'model_labels': cx_model_labels,
                'default_efforts': cx_default_efforts,
                'models': cx_models,
                **_cli_extra('codex', cx_cli),
            },
            _extra_cli_entry('Claude-Code', 'claude', claude_cli),
            _extra_cli_entry('Gemini-CLI', 'gemini', gemini_cli),
            _extra_cli_entry('OpenCode', 'opencode', opencode_cli),
            _extra_cli_entry('Aider', 'aider', aider_cli),
            _extra_cli_entry('Custom-CLI', 'custom', custom_cli),
            {
                'id': 'Ollama',
                'name': 'Ollama 本地',
                'category': 'local',
                'cli_key': '',
                'installed': bool(ollama_online),
                'resolved_path': ol_base if ollama_online else '',
                'tagline': '零费用离线本地模型 · 自动扫描本机已拉取模型',
                'can_install': False,
                'can_login': False,
                'install_hint': '下载安装 Ollama 后运行 `ollama pull qwen2.5:7b` 即可零费用离线对话。',
                'login_hint': '本机服务无需账号登录，启动 Ollama 后点测通即可。',
                'ready': ollama_online,
                'can_execute': bool(ollama_online),
                'detail': f'本机在线 · 可直接对话（{len(ollama_models)} 个模型）' if ollama_online else '未启动（可在设置修改地址并测试）',
                'detected_model': ol_models[0],
                'detected_effort': '',
                'supports_effort': False,
                'efforts': [],
                'models': ol_models,
            },
            {
                'id': 'OpenAI-API',
                'name': '云端兼容 API',
                'category': 'api',
                'cli_key': '',
                'installed': bool(oa_pub['has_api_key']),
                'resolved_path': oa_pub['base_url'],
                'tagline': '零安装填 Key 即用 · 内置 DeepSeek / Kimi / 智谱 / 百炼 / OpenAI / OpenRouter 等 9 套预设',
                'can_install': False,
                'can_login': False,
                'install_hint': '无需装任何命令行工具，选一家服务商粘入 API Key 即可开聊。',
                'login_hint': '密钥仅保存在本机被 Git 忽略的 .local-memory/harness_config.json。',
                'ready': bool(oa_pub['has_api_key']),
                'can_execute': bool(oa_pub['has_api_key']),
                'detail': (
                    f"已配置 Key ({oa_pub['api_key_preview']}) · 可直接对话"
                    if oa_pub['has_api_key']
                    else '未配置 API Key（粘入 Key 后可直接对话）'
                ),
                'detected_model': oa_models[0],
                'detected_effort': '',
                'supports_effort': False,
                'efforts': [],
                'models': oa_models,
            },
        ]
        with self._catalog_lock:
            self._catalog_cache = (cache_key, time.monotonic(), [dict(item) for item in result])
        return result

    def add_custom_model(self, agent: str, model: str) -> list[dict]:
        ag = (agent or '').strip()
        mod = (model or '').strip()
        if ag not in DEFAULT_AGENT_MODELS:
            raise ValueError(f'未知 Agent：{ag}')
        if not mod:
            raise ValueError('模型名称不能为空')
        state = self._load_state()
        custom = state.setdefault('custom_models', {})
        lst = list(custom.get(ag) or [])
        if mod not in lst:
            lst.insert(0, mod)
        custom[ag] = lst
        self._save_state(state)
        return self._build_agent_catalog(state)


    # ==================== HARNESS EXECUTION & LOCAL CONFIG ====================

    def get_harness_config(self) -> dict:
        return {
            'harness': self.harness.get_public_config(),
            'agent_catalog': self._build_agent_catalog(),
        }

    def update_harness_config(self, payload: dict) -> dict:
        pub = self.harness.update_config(payload)
        return {
            'harness': pub,
            'agent_catalog': self._build_agent_catalog(force=True),
        }

    def test_harness_connection(self, provider: str, payload: dict | None = None) -> dict:
        from harness.adapters.cli import clear_cli_probe_cache

        body = payload if isinstance(payload, dict) else {}
        clear_cli_probe_cache()
        prov = (provider or '').strip()
        if prov.lower() in ('all', 'scan', 'cli'):
            catalog = self._build_agent_catalog(force=True)
            return {
                'ok': True,
                'provider': 'all',
                'agent_catalog': catalog,
                'harness': self.harness.get_public_config(),
                'detail': f'已完成全通道本机扫描（{sum(1 for a in catalog if a.get("can_execute"))}/{len(catalog)} 已就绪）',
            }
        res = self.harness.test_connection(
            prov,
            live=bool(body.get('live')),
            model=str(body.get('model') or ''),
            reasoning_effort=str(body.get('reasoning_effort') or ''),
            workspace_root=str(body.get('workspace_root') or ''),
            timeout=body.get('timeout'),
        )
        res['agent_catalog'] = self._build_agent_catalog(force=True)
        return res

    def _resolve_cli_onboarding_key(self, agent: str) -> str:
        cli_key = self.harness._cli_key(agent)
        if cli_key and cli_key in CLI_ONBOARDING_SPECS:
            return cli_key
        raise ValueError(f'暂不支持此 Harness 标识：{agent}')

    def install_cli_agent(self, agent: str = 'antigravity', *, open_login: bool = False) -> dict:
        """One-click install and auto-configure a supported local CLI Harness."""
        cli_key = self._resolve_cli_onboarding_key(agent)
        spec = CLI_ONBOARDING_SPECS[cli_key]
        label = spec['label']

        from harness.adapters.cli import clear_cli_probe_cache, discover_cli_binary  # noqa: E402

        pub_cfg = self.harness.get_public_config()
        cfg_cmd = str((pub_cfg.get('cli') or {}).get(cli_key, {}).get('command') or '').strip()
        existing = discover_cli_binary(spec['candidates'], cfg_cmd) if spec['candidates'] else cfg_cmd
        already_installed = bool(existing)
        install_output = ''

        if not existing:
            method = spec['install_method']
            if method == 'manual':
                raise HarnessError(
                    f'未在本机检测到 {label}。{spec["install_hint"]}',
                    code='cli_not_found',
                )

            import subprocess
            import tempfile

            if method == 'script':
                is_win = os.name == 'nt'
                url = (
                    'https://antigravity.google/cli/install.ps1'
                    if is_win
                    else 'https://antigravity.google/cli/install.sh'
                )
                suffix = '.ps1' if is_win else '.sh'
                try:
                    req = urllib.request.Request(url, headers={'User-Agent': 'WeaveDesk/0.2'})
                    with urllib.request.urlopen(req, timeout=30) as resp:
                        script_text = resp.read().decode('utf-8', errors='replace')
                except Exception as exc:
                    raise HarnessError(
                        f'下载 {label} 官方安装脚本失败（请检查网络连接）：{exc}',
                        code='cli_install_download_failed',
                    ) from exc

                with tempfile.TemporaryDirectory(prefix=f'wd-{cli_key}-install-') as tmp_dir:
                    script_path = Path(tmp_dir) / f'install{suffix}'
                    script_path.write_text(script_text, encoding='utf-8')
                    if is_win:
                        cmd = ['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', str(script_path)]
                    else:
                        cmd = ['sh', str(script_path)]
                    try:
                        proc = subprocess.run(
                            cmd,
                            capture_output=True,
                            text=True,
                            encoding='utf-8',
                            errors='replace',
                            timeout=180,
                            shell=False,
                        )
                    except subprocess.TimeoutExpired as exc:
                        raise HarnessError(f'{label} 安装超时（>180s），请检查网络后重试', code='timeout') from exc
                    except OSError as exc:
                        raise HarnessError(f'无法启动 {label} 安装脚本：{exc}', code='cli_install_failed') from exc
            elif method == 'npm':
                npm_exe = discover_cli_binary(('npm', 'npm.cmd', 'npm.exe'), '')
                if not npm_exe:
                    raise HarnessError(
                        f'一键安装 {label} 需要 Node.js / npm（命令：`npm install -g {spec["npm_package"]}`）。请先安装 Node.js 或手动安装后点「重新扫描」。',
                        code='cli_install_failed',
                    )
                pkg = spec['npm_package']
                try:
                    proc = subprocess.run(
                        [npm_exe, 'install', '-g', pkg],
                        capture_output=True,
                        text=True,
                        encoding='utf-8',
                        errors='replace',
                        timeout=240,
                        shell=False,
                    )
                except subprocess.TimeoutExpired as exc:
                    raise HarnessError(f'npm 安装 {pkg} 超时（>240s），请检查网络后重试', code='timeout') from exc
                except OSError as exc:
                    raise HarnessError(f'无法启动 npm 安装 {pkg}：{exc}', code='cli_install_failed') from exc
            elif method == 'pip':
                pkg = spec['pip_package']
                py_exe = sys.executable
                if getattr(sys, 'frozen', False):
                    py_exe = discover_cli_binary(('python', 'python3', 'py'), '')
                if not py_exe:
                    raise HarnessError(
                        f'一键安装 {label} 需要本机 Python / pip（命令：`pip install {pkg}`）。',
                        code='cli_install_failed',
                    )
                try:
                    proc = subprocess.run(
                        [py_exe, '-m', 'pip', 'install', '-U', pkg],
                        capture_output=True,
                        text=True,
                        encoding='utf-8',
                        errors='replace',
                        timeout=240,
                        shell=False,
                    )
                except subprocess.TimeoutExpired as exc:
                    raise HarnessError(f'pip 安装 {pkg} 超时（>240s），请检查网络后重试', code='timeout') from exc
                except OSError as exc:
                    raise HarnessError(f'无法启动 pip 安装 {pkg}：{exc}', code='cli_install_failed') from exc
            else:
                raise HarnessError(f'不支持的安装方式：{method}', code='cli_install_failed')

            install_output = ((proc.stdout or '') + '\n' + (proc.stderr or '')).strip()[-1200:]
            if proc.returncode != 0:
                raise HarnessError(
                    f'{label} 安装失败（退出码 {proc.returncode}）：{install_output or "请检查网络或权限"}',
                    code='cli_install_failed',
                )

            existing = discover_cli_binary(spec['candidates'], '')
            if not existing:
                raise HarnessError(
                    f'安装已完成，但暂未自动找到 {label} 可执行文件。请点「重新扫描」或手动填入路径。',
                    code='cli_not_found',
                )

        # Persist discovered executable into harness_config.json automatically
        clear_cli_probe_cache()
        updated_cfg = self.harness.update_config({'cli': {cli_key: {'command': existing}}})
        login_launched = False
        if open_login and cli_key not in ('aider', 'custom'):
            try:
                self._spawn_interactive_cli_terminal(existing, f'{label} 登录', args=spec.get('login_args') or [])
                login_launched = True
            except OSError:
                login_launched = False

        msg = (
            f'已检测到本机 {label} 并自动配置完成：{existing}'
            if already_installed
            else f'已一键安装并自动配置 {label}：{existing}（首次使用请点击「打开终端登录」完成账号授权）'
        )
        return {
            'ok': True,
            'agent': cli_key,
            'agent_id': spec['agent_id'],
            'executable': existing,
            'already_installed': already_installed,
            'needs_login': not already_installed and cli_key not in ('aider', 'custom'),
            'login_launched': login_launched,
            'message': msg,
            'output': install_output,
            'config': updated_cfg,
            'harness': self.harness.cli_statuses(),
            'agent_catalog': self._build_agent_catalog(force=True),
        }

    def _spawn_interactive_cli_terminal(self, executable: str, title: str, args: list[str] | None = None) -> None:
        import subprocess

        extra = [str(a) for a in (args or []) if str(a)]
        if os.name == 'nt':
            comspec = os.environ.get('COMSPEC') or 'cmd.exe'
            # Use `/k` so the user can read login output/URLs even if the CLI exits quickly.
            subprocess.Popen(
                [comspec, '/c', 'start', title, comspec, '/k', executable, *extra],
                shell=False,
            )
            return
        if sys.platform == 'darwin':
            if extra:
                import shlex

                cmdline = ' '.join(shlex.quote(x) for x in [executable, *extra])
                subprocess.Popen(
                    ['osascript', '-e', f'tell application "Terminal" to do script "{cmdline.replace(chr(34), chr(92) + chr(34))}"'],
                    shell=False,
                )
            else:
                subprocess.Popen(['open', '-a', 'Terminal', executable], shell=False)
            return
        raise OSError(f'当前系统暂不支持自动弹出终端窗口，请在终端手动运行 {Path(executable).name} 完成登录')

    def open_cli_login(self, agent: str = 'antigravity') -> dict:
        """Open a local interactive terminal running the installed CLI Harness so the user can sign in once."""
        cli_key = self._resolve_cli_onboarding_key(agent)
        spec = CLI_ONBOARDING_SPECS[cli_key]
        label = spec['label']

        from harness.adapters.cli import discover_cli_binary  # noqa: E402

        pub_cfg = self.harness.get_public_config()
        cfg_cmd = str((pub_cfg.get('cli') or {}).get(cli_key, {}).get('command') or '').strip()
        exe = discover_cli_binary(spec['candidates'], cfg_cmd) if spec['candidates'] else cfg_cmd
        if not exe:
            raise HarnessError(f'尚未在本机找到 {label}，请先安装或在向导中指定命令路径。', code='cli_not_found')
        try:
            self._spawn_interactive_cli_terminal(exe, f'{label} 登录', args=spec.get('login_args') or [])
        except OSError as exc:
            raise HarnessError(f'打开 {label} 登录终端失败：{exc}', code='cli_login_launch_failed') from exc
        return {
            'ok': True,
            'agent': cli_key,
            'executable': exe,
            'message': f'已弹出本机终端运行 {Path(exe).name}，完成登录后回到织台点击「测通」即可直接使用。',
        }
