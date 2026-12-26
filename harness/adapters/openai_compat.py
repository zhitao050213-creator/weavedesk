"""OpenAI-compatible Chat Completions HTTP adapter (DeepSeek / OpenAI / Gemini / OpenRouter / Custom)."""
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


def _extract_content_text(content: Any) -> str:
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and item.get('type') in ('text', 'output_text'):
                parts.append(str(item.get('text') or ''))
        return ''.join(parts).strip()
    return ''


class OpenAICompatAdapter(BaseAdapter):
    provider_id = 'openai_compat'

    def __init__(
        self,
        base_url: str,
        api_key: str,
        default_model: str = 'deepseek-chat',
        timeout: float = 90.0,
    ):
        self.base_url = validate_http_url(base_url, field_name='OpenAI 兼容 API 地址')
        self.api_key = (api_key or '').strip()
        self.default_model = (default_model or 'deepseek-chat').strip()
        self.timeout = float(timeout or 90.0)

    def _endpoint(self, suffix: str) -> str:
        base = self.base_url.rstrip('/')
        if base.endswith('/chat/completions') and suffix == '/chat/completions':
            return base
        return f'{base}{suffix}'

    def _headers(self) -> dict[str, str]:
        headers = {
            'Content-Type': 'application/json',
            'Accept': 'application/json',
            'User-Agent': 'WeaveDesk-Harness/0.1',
        }
        if self.api_key:
            headers['Authorization'] = f'Bearer {self.api_key}'
        return headers

    def health_check(self) -> dict[str, Any]:
        if not self.api_key:
            return {
                'ok': False,
                'provider': self.provider_id,
                'base_url': self.base_url,
                'models': [],
                'detail': '尚未配置 API Key（可在设置中填写，或通过环境变量提供）',
            }

        models_url = self._endpoint('/models')
        t0 = time.perf_counter()
        try:
            http_req = urllib.request.Request(models_url, headers=self._headers(), method='GET')
            with urllib.request.urlopen(http_req, timeout=min(self.timeout, 12.0)) as resp:
                data = json.loads(resp.read().decode('utf-8'))
            raw_models = data.get('data') if isinstance(data, dict) else []
            names = [str(m.get('id') or '').strip() for m in (raw_models or []) if isinstance(m, dict) and m.get('id')]
            ms = int((time.perf_counter() - t0) * 1000)
            return {
                'ok': True,
                'provider': self.provider_id,
                'base_url': self.base_url,
                'models': names[:40],
                'latency_ms': ms,
                'detail': f'API 连通成功（检测到 {len(names)} 个模型）' if names else 'API 连通成功',
            }
        except urllib.error.HTTPError as exc:
            try:
                code = exc.code
            finally:
                exc.close()
            if code in (401, 403):
                detail = f'鉴权失败（HTTP {code}），请检查 API Key 是否有效'
            elif code == 404:
                detail = '服务端未开放 /models 列表接口，但若端点支持 /chat/completions 仍可直接发送对话'
            else:
                detail = f'服务端返回 HTTP {code}'
            return {
                'ok': False,
                'provider': self.provider_id,
                'base_url': self.base_url,
                'models': [],
                'detail': detail,
            }
        except Exception as exc:
            return {
                'ok': False,
                'provider': self.provider_id,
                'base_url': self.base_url,
                'models': [],
                'detail': f'无法连接端点（{type(exc).__name__}）',
            }

    def run(self, req: RunRequest) -> RunResult:
        if not self.api_key:
            raise HarnessError(
                '尚未配置 OpenAI 兼容 API Key，请点击左下角「⚙ 设置」填写 API Key 或设置环境变量',
                code='config_missing',
            )

        model = (req.model or self.default_model).strip()
        if not model:
            raise HarnessError('请先选择或填写要调用的模型名称', code='invalid_config')

        messages = build_messages(req)
        payload: dict[str, Any] = {
            'model': model,
            'messages': messages,
            'stream': False,
        }
        if req.temperature is not None:
            payload['temperature'] = float(req.temperature)
        if req.max_tokens is not None and req.max_tokens > 0:
            payload['max_tokens'] = int(req.max_tokens)

        url = self._endpoint('/chat/completions')
        body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        http_req = urllib.request.Request(url, data=body, headers=self._headers(), method='POST')
        timeout = float(req.timeout or self.timeout)
        t0 = time.perf_counter()
        try:
            with urllib.request.urlopen(http_req, timeout=timeout) as resp:
                raw_text = resp.read().decode('utf-8')
        except urllib.error.HTTPError as exc:
            err_msg = ''
            try:
                err_raw = exc.read().decode('utf-8', errors='ignore')
                err_json = json.loads(err_raw)
                if isinstance(err_json, dict) and isinstance(err_json.get('error'), dict):
                    err_msg = str(err_json['error'].get('message') or '')[:260]
                else:
                    err_msg = err_raw.strip()[:260]
            except Exception:
                err_msg = str(exc.reason or '')
            finally:
                exc.close()
            # Ensure api_key is never echoed back in error messages
            if self.api_key:
                err_msg = err_msg.replace(self.api_key, '[REDACTED]')
            if exc.code in (401, 403):
                raise HarnessError(
                    f'API 鉴权失败（HTTP {exc.code}），请核对设置中的 API Key：{err_msg}',
                    code='auth_error',
                    status_code=exc.code,
                ) from exc
            if exc.code == 429:
                raise HarnessError(
                    f'API 触发限流或配额不足（HTTP 429）：{err_msg}',
                    code='rate_limited',
                    status_code=429,
                ) from exc
            raise HarnessError(
                f'API 请求失败（HTTP {exc.code}）：{err_msg}',
                code='http_error',
                status_code=exc.code,
            ) from exc
        except TimeoutError as exc:
            raise HarnessError(f'请求 API 超时（>{int(timeout)}s）', code='timeout') from exc
        except urllib.error.URLError as exc:
            raise HarnessError(
                f'无法连接到 API 端点（{self.base_url}），请检查网络或地址配置',
                code='network_error',
            ) from exc

        latency_ms = int((time.perf_counter() - t0) * 1000)
        try:
            data = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            raise HarnessError('API 返回了无法解析的 JSON 响应', code='invalid_response') from exc

        choices = data.get('choices') if isinstance(data, dict) else None
        if not isinstance(choices, list) or not choices:
            raise HarnessError('API 响应缺少 choices 字段', code='invalid_response')

        first = choices[0] if isinstance(choices[0], dict) else {}
        message = first.get('message') if isinstance(first.get('message'), dict) else {}
        answer = _extract_content_text(message.get('content'))
        reasoning = str(message.get('reasoning_content') or '').strip()
        if not answer:
            raise HarnessError('模型返回内容为空', code='empty_response')

        usage_raw = data.get('usage') if isinstance(data.get('usage'), dict) else {}
        p_tok = usage_raw.get('prompt_tokens')
        c_tok = usage_raw.get('completion_tokens')
        t_tok = usage_raw.get('total_tokens')
        if isinstance(p_tok, int) and isinstance(c_tok, int):
            usage = UsageStats(
                input_tokens=p_tok,
                output_tokens=c_tok,
                total_tokens=t_tok if isinstance(t_tok, int) else (p_tok + c_tok),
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
            agent=req.agent or 'OpenAI-API',
            model=str(data.get('model') or model),
            provider=self.provider_id,
            usage=usage,
            latency_ms=latency_ms,
            finish_reason=str(first.get('finish_reason') or 'stop'),
            reasoning=reasoning,
            raw_meta={'base_url': self.base_url},
        )

    def run_stream(
        self,
        req: RunRequest,
        cancel_event: threading.Event | None = None,
    ) -> Iterator[dict[str, Any]]:
        if not self.api_key:
            raise HarnessError(
                '尚未配置 OpenAI 兼容 API Key，请点击左下角「⚙ 设置」填写 API Key 或设置环境变量',
                code='config_missing',
            )

        model = (req.model or self.default_model).strip()
        if not model:
            raise HarnessError('请先选择或填写要调用的模型名称', code='invalid_config')

        messages = build_messages(req)
        payload: dict[str, Any] = {
            'model': model,
            'messages': messages,
            'stream': True,
            'stream_options': {'include_usage': True},
        }
        if req.temperature is not None:
            payload['temperature'] = float(req.temperature)
        if req.max_tokens is not None and req.max_tokens > 0:
            payload['max_tokens'] = int(req.max_tokens)

        url = self._endpoint('/chat/completions')
        body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        headers = self._headers()
        headers['Accept'] = 'text/event-stream, application/json'
        http_req = urllib.request.Request(url, data=body, headers=headers, method='POST')
        timeout = float(req.timeout or self.timeout)
        t0 = time.perf_counter()

        chunks: list[str] = []
        reasoning_chunks: list[str] = []
        final_model = model
        finish_reason = ''
        usage_raw: dict[str, Any] = {}

        try:
            with urllib.request.urlopen(http_req, timeout=timeout) as resp:
                for raw_line in resp:
                    if cancel_event is not None and cancel_event.is_set():
                        yield {'type': 'cancelled', 'partial': ''.join(chunks)}
                        return
                    line = raw_line.decode('utf-8', errors='replace').strip()
                    if not line or line.startswith(':'):
                        continue
                    if not line.startswith('data:'):
                        continue
                    data_str = line[5:].strip()
                    if data_str == '[DONE]':
                        finish_reason = finish_reason or 'stop'
                        break
                    try:
                        chunk = json.loads(data_str)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(chunk, dict):
                        continue
                    if chunk.get('error'):
                        raise HarnessError('API 返回了流式错误', code='invalid_response')
                    if chunk.get('model'):
                        final_model = str(chunk['model'])
                    if isinstance(chunk.get('usage'), dict):
                        usage_raw = chunk['usage']
                    choices = chunk.get('choices')
                    if isinstance(choices, list) and choices:
                        first = choices[0] if isinstance(choices[0], dict) else {}
                        # Some compatible servers end at finish_reason. Keep reading
                        # for a trailing usage frame until [DONE] or EOF.
                        reason = first.get('finish_reason')
                        if isinstance(reason, str) and reason.strip():
                            finish_reason = reason.strip()
                        delta = first.get('delta') if isinstance(first.get('delta'), dict) else {}
                        r_delta = str(delta.get('reasoning_content') or '')
                        if r_delta:
                            reasoning_chunks.append(r_delta)
                            yield {'type': 'reasoning', 'text': r_delta}
                        c_delta = _extract_content_text(delta.get('content')) if not isinstance(delta.get('content'), str) else delta.get('content', '')
                        if c_delta:
                            chunks.append(c_delta)
                            yield {'type': 'delta', 'text': c_delta}
        except urllib.error.HTTPError as exc:
            err_msg = ''
            try:
                err_raw = exc.read().decode('utf-8', errors='ignore')
                err_json = json.loads(err_raw)
                if isinstance(err_json, dict) and isinstance(err_json.get('error'), dict):
                    err_msg = str(err_json['error'].get('message') or '')[:260]
                else:
                    err_msg = err_raw.strip()[:260]
            except Exception:
                err_msg = str(exc.reason or '')
            finally:
                exc.close()
            if self.api_key:
                err_msg = err_msg.replace(self.api_key, '[REDACTED]')
            if exc.code in (401, 403):
                raise HarnessError(
                    f'API 鉴权失败（HTTP {exc.code}），请核对设置中的 API Key：{err_msg}',
                    code='auth_error',
                    status_code=exc.code,
                ) from exc
            if exc.code == 429:
                raise HarnessError(
                    f'API 触发限流或配额不足（HTTP 429）：{err_msg}',
                    code='rate_limited',
                    status_code=429,
                ) from exc
            raise HarnessError(
                f'API 请求失败（HTTP {exc.code}）：{err_msg}',
                code='http_error',
                status_code=exc.code,
            ) from exc
        except TimeoutError as exc:
            raise HarnessError(f'请求 API 超时（>{int(timeout)}s）', code='timeout') from exc
        except urllib.error.URLError as exc:
            raise HarnessError(
                f'无法连接到 API 端点（{self.base_url}），请检查网络或地址配置',
                code='network_error',
            ) from exc

        if cancel_event is not None and cancel_event.is_set():
            yield {'type': 'cancelled', 'partial': ''.join(chunks)}
            return
        if not finish_reason:
            raise HarnessError('API 流提前结束，未收到完成标记', code='incomplete_stream')

        answer = ''.join(chunks).strip()
        reasoning = ''.join(reasoning_chunks).strip()
        if not answer:
            raise HarnessError('模型返回内容为空', code='empty_response')

        latency_ms = int((time.perf_counter() - t0) * 1000)
        p_tok = usage_raw.get('prompt_tokens')
        c_tok = usage_raw.get('completion_tokens')
        t_tok = usage_raw.get('total_tokens')
        if isinstance(p_tok, int) and isinstance(c_tok, int):
            usage = UsageStats(
                input_tokens=p_tok,
                output_tokens=c_tok,
                total_tokens=t_tok if isinstance(t_tok, int) else (p_tok + c_tok),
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
                agent=req.agent or 'OpenAI-API',
                model=final_model,
                provider=self.provider_id,
                usage=usage,
                latency_ms=latency_ms,
                finish_reason=finish_reason,
                reasoning=reasoning,
                raw_meta={'base_url': self.base_url, 'streamed': True},
            ),
        }
