"""Local Ollama HTTP chat adapter (zero third-party dependencies)."""
from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from typing import Any

from ..config import validate_http_url
from ..protocol import (
    HarnessError,
    RunRequest,
    RunResult,
    UsageStats,
    build_messages,
    estimate_tokens,
)
from .base import BaseAdapter


class OllamaAdapter(BaseAdapter):
    provider_id = 'ollama'

    def __init__(self, base_url: str = 'http://127.0.0.1:11434', default_model: str = 'qwen2.5:1.5b', timeout: float = 120.0):
        self.base_url = validate_http_url(base_url, field_name='Ollama 地址')
        self.default_model = (default_model or 'qwen2.5:1.5b').strip()
        self.timeout = float(timeout or 120.0)

    def health_check(self) -> dict[str, Any]:
        tags_url = f'{self.base_url}/api/tags'
        t0 = time.perf_counter()
        try:
            req = urllib.request.Request(tags_url, method='GET')
            with urllib.request.urlopen(req, timeout=2.0) as resp:
                if resp.status != 200:
                    return {
                        'ok': False,
                        'provider': self.provider_id,
                        'base_url': self.base_url,
                        'models': [],
                        'detail': f'HTTP {resp.status}',
                    }
                data = json.loads(resp.read().decode('utf-8'))
            names = [str(m.get('name') or '').strip() for m in (data.get('models') or []) if m.get('name')]
            chat_models = [n for n in names if not n.lower().startswith(('bge-', 'nomic-embed', 'mxbai-embed'))]
            ms = int((time.perf_counter() - t0) * 1000)
            return {
                'ok': True,
                'provider': self.provider_id,
                'base_url': self.base_url,
                'models': chat_models or names,
                'all_models': names,
                'latency_ms': ms,
                'detail': f'Ollama 在线，检测到 {len(chat_models or names)} 个可用模型',
            }
        except Exception as exc:
            return {
                'ok': False,
                'provider': self.provider_id,
                'base_url': self.base_url,
                'models': [],
                'detail': f'未连接本机 Ollama（{exc}）',
            }

    def run(self, req: RunRequest) -> RunResult:
        model = (req.model or self.default_model).strip()
        if not model:
            raise HarnessError('请先选择或填写 Ollama 模型名称', code='invalid_config')

        messages = build_messages(req)
        payload: dict[str, Any] = {
            'model': model,
            'messages': messages,
            'stream': False,
        }
        options: dict[str, Any] = {}
        if req.temperature is not None:
            options['temperature'] = float(req.temperature)
        if req.max_tokens is not None and req.max_tokens > 0:
            options['num_predict'] = int(req.max_tokens)
        if options:
            payload['options'] = options

        chat_url = f'{self.base_url}/api/chat'
        body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        http_req = urllib.request.Request(
            chat_url,
            data=body,
            headers={'Content-Type': 'application/json'},
            method='POST',
        )
        timeout = float(req.timeout or self.timeout)
        t0 = time.perf_counter()
        try:
            with urllib.request.urlopen(http_req, timeout=timeout) as resp:
                raw_text = resp.read().decode('utf-8')
        except urllib.error.HTTPError as exc:
            err_body = ''
            try:
                err_body = exc.read().decode('utf-8', errors='ignore').strip()[:300]
            except Exception:
                pass
            finally:
                exc.close()
            if exc.code == 404:
                raise HarnessError(
                    f'Ollama 找不到模型「{model}」或接口（请先运行 ollama pull {model}）',
                    code='model_not_found',
                    status_code=404,
                ) from exc
            raise HarnessError(
                f'Ollama 返回错误 HTTP {exc.code}：{err_body or exc.reason}',
                code='http_error',
                status_code=exc.code,
            ) from exc
        except TimeoutError as exc:
            raise HarnessError(f'请求 Ollama 超时（>{int(timeout)}s）', code='timeout') from exc
        except urllib.error.URLError as exc:
            raise HarnessError(
                f'无法连接 Ollama（{self.base_url}），请确认本机 Ollama 服务已启动',
                code='network_error',
            ) from exc

        latency_ms = int((time.perf_counter() - t0) * 1000)
        try:
            data = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            raise HarnessError('Ollama 返回了无法解析的 JSON 响应', code='invalid_response') from exc

        msg = data.get('message') if isinstance(data.get('message'), dict) else {}
        answer = str(msg.get('content') or data.get('response') or '').strip()
        reasoning = str(msg.get('thinking') or '').strip()
        if not answer:
            raise HarnessError('Ollama 返回内容为空', code='empty_response')

        in_tok = data.get('prompt_eval_count')
        out_tok = data.get('eval_count')
        if isinstance(in_tok, int) and isinstance(out_tok, int):
            usage = UsageStats(
                input_tokens=in_tok,
                output_tokens=out_tok,
                total_tokens=in_tok + out_tok,
                exact=True,
            )
        else:
            est_in = sum(estimate_tokens(m['content']) for m in messages)
            est_out = estimate_tokens(answer)
            usage = UsageStats(
                input_tokens=est_in,
                output_tokens=est_out,
                total_tokens=est_in + est_out,
                exact=False,
            )

        return RunResult(
            answer=answer,
            agent=req.agent or 'Ollama',
            model=str(data.get('model') or model),
            provider=self.provider_id,
            usage=usage,
            latency_ms=latency_ms,
            finish_reason=str(data.get('done_reason') or 'stop'),
            reasoning=reasoning,
            raw_meta={'base_url': self.base_url},
        )

    def run_stream(
        self,
        req: RunRequest,
        cancel_event: threading.Event | None = None,
    ) -> Iterator[dict[str, Any]]:
        model = (req.model or self.default_model).strip()
        if not model:
            raise HarnessError('请先选择或填写 Ollama 模型名称', code='invalid_config')

        messages = build_messages(req)
        payload: dict[str, Any] = {
            'model': model,
            'messages': messages,
            'stream': True,
        }
        options: dict[str, Any] = {}
        if req.temperature is not None:
            options['temperature'] = float(req.temperature)
        if req.max_tokens is not None and req.max_tokens > 0:
            options['num_predict'] = int(req.max_tokens)
        if options:
            payload['options'] = options

        chat_url = f'{self.base_url}/api/chat'
        body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        http_req = urllib.request.Request(
            chat_url,
            data=body,
            headers={'Content-Type': 'application/json'},
            method='POST',
        )
        timeout = float(req.timeout or self.timeout)
        t0 = time.perf_counter()
        chunks: list[str] = []
        reasoning_chunks: list[str] = []
        final_model = model
        finish_reason = ''
        in_tok = None
        out_tok = None

        try:
            with urllib.request.urlopen(http_req, timeout=timeout) as resp:
                for raw_line in resp:
                    if cancel_event is not None and cancel_event.is_set():
                        yield {'type': 'cancelled', 'partial': ''.join(chunks)}
                        return
                    line = raw_line.decode('utf-8', errors='replace').strip()
                    if not line:
                        continue
                    try:
                        chunk = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(chunk, dict) or chunk.get('error'):
                        raise HarnessError('Ollama 返回了流式错误', code='invalid_response')
                    if chunk.get('model'):
                        final_model = str(chunk['model'])
                    msg = chunk.get('message') if isinstance(chunk.get('message'), dict) else {}
                    r_delta = str(msg.get('thinking') or '')
                    if r_delta:
                        reasoning_chunks.append(r_delta)
                        yield {'type': 'reasoning', 'text': r_delta}
                    delta = str(msg.get('content') or chunk.get('response') or '')
                    if delta:
                        chunks.append(delta)
                        yield {'type': 'delta', 'text': delta}
                    if chunk.get('done') is True:
                        finish_reason = str(chunk.get('done_reason') or 'stop')
                        if isinstance(chunk.get('prompt_eval_count'), int):
                            in_tok = chunk['prompt_eval_count']
                        if isinstance(chunk.get('eval_count'), int):
                            out_tok = chunk['eval_count']
                        break
        except urllib.error.HTTPError as exc:
            err_body = ''
            try:
                err_body = exc.read().decode('utf-8', errors='ignore').strip()[:300]
            except Exception:
                pass
            finally:
                exc.close()
            if exc.code == 404:
                raise HarnessError(
                    f'Ollama 找不到模型「{model}」或接口（请先运行 ollama pull {model}）',
                    code='model_not_found',
                    status_code=404,
                ) from exc
            raise HarnessError(
                f'Ollama 返回错误 HTTP {exc.code}：{err_body or exc.reason}',
                code='http_error',
                status_code=exc.code,
            ) from exc
        except TimeoutError as exc:
            raise HarnessError(f'请求 Ollama 超时（>{int(timeout)}s）', code='timeout') from exc
        except urllib.error.URLError as exc:
            raise HarnessError(
                f'无法连接 Ollama（{self.base_url}），请确认本机 Ollama 服务已启动',
                code='network_error',
            ) from exc

        if cancel_event is not None and cancel_event.is_set():
            yield {'type': 'cancelled', 'partial': ''.join(chunks)}
            return
        if not finish_reason:
            raise HarnessError('Ollama 流提前结束，未收到 done=true', code='incomplete_stream')

        answer = ''.join(chunks).strip()
        reasoning = ''.join(reasoning_chunks).strip()
        if not answer:
            raise HarnessError('Ollama 返回内容为空', code='empty_response')

        latency_ms = int((time.perf_counter() - t0) * 1000)
        if isinstance(in_tok, int) and isinstance(out_tok, int):
            usage = UsageStats(
                input_tokens=in_tok,
                output_tokens=out_tok,
                total_tokens=in_tok + out_tok,
                exact=True,
            )
        else:
            est_in = sum(estimate_tokens(m['content']) for m in messages)
            est_out = estimate_tokens(answer)
            usage = UsageStats(
                input_tokens=est_in,
                output_tokens=est_out,
                total_tokens=est_in + est_out,
                exact=False,
            )

        yield {
            'type': 'done',
            'result': RunResult(
                answer=answer,
                agent=req.agent or 'Ollama',
                model=final_model,
                provider=self.provider_id,
                usage=usage,
                latency_ms=latency_ms,
                finish_reason=finish_reason,
                reasoning=reasoning,
                raw_meta={'base_url': self.base_url, 'streamed': True},
            ),
        }
