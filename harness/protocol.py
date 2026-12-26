"""Unified request/result protocol and prompt assembly for WeaveDesk Harness."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

CJK_RE = re.compile(r'[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]')


def estimate_tokens(text: str) -> int:
    """Deterministic local token estimate (CJK ~0.72 tok/char, ASCII/other ~0.28 tok/char)."""
    if not text:
        return 0
    cjk = len(CJK_RE.findall(text))
    other = max(0, len(text) - cjk)
    return max(1, int(round(cjk * 0.72 + other * 0.28)))


class HarnessError(RuntimeError):
    """Structured error raised by Harness adapters without leaking secrets."""

    def __init__(self, message: str, *, code: str = 'harness_error', status_code: int = 0):
        super().__init__(message)
        self.code = code
        self.status_code = status_code

    def to_dict(self) -> dict[str, Any]:
        return {
            'code': self.code,
            'message': str(self),
            'status_code': self.status_code,
        }


@dataclass
class UsageStats:
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    exact: bool = False

    def to_dict(self) -> dict[str, Any]:
        total = self.total_tokens or (self.input_tokens + self.output_tokens)
        return {
            'input_tokens': int(self.input_tokens),
            'output_tokens': int(self.output_tokens),
            'total_tokens': int(total),
            'exact': bool(self.exact),
        }


@dataclass
class RunRequest:
    prompt: str
    agent: str
    model: str = ''
    project_id: str = 'weavedesk'
    session_id: str = ''
    workspace_root: str = ''
    reasoning_effort: str = ''
    system_prompt: str = ''
    history: list[dict[str, str]] = field(default_factory=list)
    global_rules: list[dict[str, Any]] = field(default_factory=list)
    pinned_decisions: list[dict[str, Any]] = field(default_factory=list)
    recalled_memories: list[dict[str, Any]] = field(default_factory=list)
    resources: list[dict[str, str]] = field(default_factory=list)
    temperature: float | None = None
    max_tokens: int | None = None
    timeout: float | None = None
    native_session_id: str = ''
    memory_reader: Any = None
    thinking: bool | None = None


@dataclass
class RunResult:
    answer: str
    agent: str
    model: str
    provider: str
    usage: UsageStats = field(default_factory=UsageStats)
    latency_ms: int = 0
    finish_reason: str = 'stop'
    reasoning: str = ''
    changed_files: list[str] = field(default_factory=list)
    raw_meta: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            'answer': self.answer,
            'agent': self.agent,
            'model': self.model,
            'provider': self.provider,
            'usage': self.usage.to_dict(),
            'latency_ms': int(self.latency_ms),
            'finish_reason': self.finish_reason,
            'reasoning': self.reasoning,
            'changed_files': list(self.changed_files),
            'raw_meta': self.raw_meta,
        }


def _format_recalled_memories(recalled_memories: list[dict[str, Any]]) -> str:
    mem_lines = []
    for m in recalled_memories or []:
        tier = str(m.get('tier') or '记忆').strip()
        source = str(m.get('source') or '').strip()
        created = str(m.get('created_at') or '')[:16]
        q_prev = str(m.get('prompt_preview') or m.get('prompt') or '').strip()
        a_prev = str(
            m.get('answer_excerpt')
            or m.get('answer_preview')
            or m.get('context_preview')
            or m.get('summary_preview')
            or m.get('answer')
            or m.get('summary')
            or ''
        ).strip()
        head = f'[{tier} · {created} · {source}]'.strip()
        mem_lines.append(f'{head}\n问：{q_prev}\n答：{a_prev}')
    if not mem_lines:
        return ''
    return (
        '## 历史记忆摘录（仅供参考，可能已过期，以当前用户要求为准）\n'
        + '\n\n'.join(mem_lines)
    )


def build_messages(req: RunRequest) -> list[dict[str, str]]:
    """Assemble system context (global rules, verified decisions, recalled memory, resources) + chat turns."""
    sections: list[str] = []

    base_sys = (req.system_prompt or '').strip()
    if base_sys:
        sections.append(base_sys)
    else:
        sections.append(
            '你是 WeaveDesk（织台）本地协作工作台中的助手。'
            '请严格遵守「全局规定」与「现行决定」；参考历史记忆与资料时区分已核验事实与过往草稿，不要编造未查证的细节。'
        )

    if req.global_rules:
        rule_lines = []
        for idx, r in enumerate(req.global_rules, 1):
            title = str(r.get('title') or f'规则 {idx}').strip()
            content = str(r.get('content') or '').strip()
            if content:
                rule_lines.append(f'{idx}. 【{title}】{content}')
        if rule_lines:
            sections.append('## 全局规定（所有项目与对话必须遵守）\n' + '\n'.join(rule_lines))

    if req.pinned_decisions:
        dec_lines = []
        for d in req.pinned_decisions:
            eid = str(d.get('event_id') or '').strip()
            topic = str(d.get('topic') or '').strip()
            status = str(d.get('status_label') or d.get('status') or '').strip()
            summary = str(d.get('summary') or '').strip()
            if summary:
                dec_lines.append(f'- [{eid}｜{topic}｜{status}] {summary}')
        if dec_lines:
            sections.append('## 项目正式决定（已核验原文）\n' + '\n'.join(dec_lines))

    mem_section = _format_recalled_memories(req.recalled_memories)
    if mem_section:
        sections.append(mem_section)

    if req.resources:
        res_lines = []
        for res in req.resources:
            path = str(res.get('path') or '').strip()
            content = str(res.get('content') or '').strip()
            if path and content:
                res_lines.append(f'### 资料：{path}\n{content}')
        if res_lines:
            sections.append('## 本轮勾选参考资料\n' + '\n\n'.join(res_lines))

    messages: list[dict[str, str]] = [{'role': 'system', 'content': '\n\n'.join(sections)}]

    for turn in req.history or []:
        role = str(turn.get('role') or '').strip().lower()
        content = str(turn.get('content') or '').strip()
        if role in ('user', 'assistant') and content:
            messages.append({'role': role, 'content': content})

    messages.append({'role': 'user', 'content': req.prompt.strip()})
    return messages


def build_cli_prompt(req: RunRequest) -> str:
    """Render a unified plain-text task brief suitable for local CLI Agents.

    When resuming an existing native CLI session whose scope (project, model,
    effort, global rules, pinned decisions, and checked resources) is unchanged,
    omit the already-loaded static preamble and session history so follow-up
    turns only transmit newly recalled cross-session memories (if any) and the
    current user prompt.
    """
    if (req.native_session_id or '').strip():
        mem_section = _format_recalled_memories(req.recalled_memories)
        clean_prompt = req.prompt.strip()
        if mem_section:
            return f'{mem_section}\n\n---\n\n## 当前任务\n{clean_prompt}'
        return clean_prompt

    msgs = build_messages(req)
    parts: list[str] = []
    if msgs and msgs[0]['role'] == 'system':
        parts.append(msgs[0]['content'])
    hist = msgs[1:-1]
    if hist:
        hist_lines = []
        for m in hist:
            tag = '用户' if m['role'] == 'user' else '助手'
            hist_lines.append(f'{tag}：{m["content"]}')
        parts.append('## 近期会话上下文\n' + '\n\n'.join(hist_lines))
    parts.append('## 当前任务\n' + req.prompt.strip())
    return '\n\n---\n\n'.join(parts)
