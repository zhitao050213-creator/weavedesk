from __future__ import annotations

import json
import re
from pathlib import Path
import config as cfg
import paths
import readback
import scheduler
import store
from harness import estimate_tokens
from app.services.shared import _raw_dir_for_project, _safe_read_json, _write_json_atomic


class RecallMixin:
    @staticmethod
    def _estimate_budget_tokens(max_chars: int) -> int:
        return estimate_tokens('中' * max(0, int(max_chars)))

    @classmethod
    def _available_intents_payload(cls) -> list[dict]:
        return [
            {'id': key, 'label': cfg.TASK_INTENT_LABELS.get(key, key)}
            for key in cfg.TASK_VIEWS
        ]

    @classmethod
    def _budget_presets_payload(cls) -> list[dict]:
        return [
            {
                'id': preset_id,
                'label': cfg.BUDGET_PRESET_LABELS.get(preset_id, preset_id),
                'max_chars': int(max_chars),
                'max_tokens': cls._estimate_budget_tokens(max_chars),
            }
            for preset_id, max_chars in cfg.BUDGET_PRESETS.items()
        ]

    @staticmethod
    def _normalize_memory_mode(memory_mode: str = '') -> str:
        mode = str(memory_mode or '').strip().lower()
        if mode == 'classic':
            return 'classic'
        return cfg.DEFAULT_MEMORY_MODE

    @staticmethod
    def _normalize_budget_preset(budget_preset: str = '') -> tuple[str, int]:
        preset = str(budget_preset or '').strip().lower()
        if preset in cfg.BUDGET_PRESETS:
            return preset, int(cfg.BUDGET_PRESETS[preset])
        default_id = cfg.DEFAULT_BUDGET_PRESET
        return default_id, int(cfg.BUDGET_PRESETS[default_id])

    @staticmethod
    def _normalize_task_intent(task_intent: str = '') -> str:
        intent = str(task_intent or '').strip()
        return intent if intent in cfg.TASK_VIEWS else ''

    @staticmethod
    def _normalize_view_overrides(raw_overrides) -> dict[str, int]:
        if isinstance(raw_overrides, str):
            raw_text = raw_overrides.strip()
            if not raw_text:
                return {}
            try:
                raw_overrides = json.loads(raw_text)
            except Exception:
                return {}
        if not isinstance(raw_overrides, dict):
            return {}
        max_level = len(cfg.VIEW_LIMITS) - 1
        cleaned: dict[str, int] = {}
        for raw_uid, raw_level in raw_overrides.items():
            uid = str(raw_uid or '').strip()
            if not uid:
                continue
            try:
                level = int(raw_level)
            except (TypeError, ValueError):
                continue
            cleaned[uid] = max(0, min(max_level, level))
        return cleaned

    @staticmethod
    def _is_wd_session(session_id: str) -> bool:
        return bool(re.fullmatch(r'wd-[a-zA-Z0-9._-]{3,80}', (session_id or '').strip()))

    def _load_session_seen_levels(self, project: dict, session_id: str) -> dict[str, int]:
        sid = (session_id or '').strip()
        if not self._is_wd_session(sid):
            return {}
        raw_dir = _raw_dir_for_project(project)
        raw_file = raw_dir / f'{sid}.json'
        seen_file = raw_dir.parent / 'cli_sessions' / f'{sid}.seen.json'
        if not raw_file.is_file() or not seen_file.is_file():
            return {}
        saved = _safe_read_json(seen_file, {})
        if not isinstance(saved, dict):
            return {}
        try:
            current_mtime = raw_file.stat().st_mtime_ns
        except OSError:
            return {}
        if (
            saved.get('session_id') != sid
            or saved.get('project_id') != project.get('id')
            or saved.get('mtime') != current_mtime
        ):
            return {}
        raw_seen = saved.get('seen')
        if not isinstance(raw_seen, dict):
            return {}
        out: dict[str, int] = {}
        for uid, level in raw_seen.items():
            key = str(uid or '').strip()
            if not key:
                continue
            try:
                out[key] = int(level)
            except (TypeError, ValueError):
                continue
        return out

    def _record_session_seen_levels(self, project: dict, session_id: str, recall: dict) -> None:
        sid = (session_id or '').strip()
        if not self._is_wd_session(sid) or not isinstance(recall, dict):
            return
        raw_dir = _raw_dir_for_project(project)
        raw_file = raw_dir / f'{sid}.json'
        if not raw_file.is_file():
            return
        seen_file = raw_dir.parent / 'cli_sessions' / f'{sid}.seen.json'
        lock_file = raw_dir.parent / '.bridge.lock'
        with paths.file_lock(lock_file):
            existing: dict[str, int] = {}
            saved = _safe_read_json(seen_file, {})
            if (
                isinstance(saved, dict)
                and saved.get('session_id') == sid
                and saved.get('project_id') == project.get('id')
                and isinstance(saved.get('seen'), dict)
            ):
                for uid, level in saved['seen'].items():
                    key = str(uid or '').strip()
                    if not key:
                        continue
                    try:
                        existing[key] = int(level)
                    except (TypeError, ValueError):
                        continue
            for item in (recall.get('hot') or []) + (recall.get('warm') or []):
                uid = str(item.get('turn_uid') or '').strip()
                if not uid:
                    continue
                try:
                    level = int(item.get('view_level'))
                except (TypeError, ValueError):
                    continue
                if level > existing.get(uid, -1):
                    existing[uid] = level
            try:
                mtime = raw_file.stat().st_mtime_ns
            except OSError:
                return
            _write_json_atomic(
                seen_file,
                {
                    'session_id': sid,
                    'project_id': project.get('id'),
                    'mtime': mtime,
                    'seen': existing,
                },
            )

    def explain_recall(
        self,
        project_id: str,
        query: str,
        current_session_id: str = '',
        use_memory: bool = True,
        *,
        memory_mode: str = '',
        budget_preset: str = '',
        task_intent: str = '',
        view_overrides: dict | str | None = None,
    ) -> dict:
        """Adapt the engine's selected turns to the desktop preview contract."""
        state, project = self._find_project(project_id)
        if current_session_id:
            self._assert_session_owner(project, current_session_id)
        raw_dir = _raw_dir_for_project(project)
        q_stripped = (query or '').strip()
        active_global_rules = self._active_global_rules(state)

        mode = self._normalize_memory_mode(memory_mode)
        preset_id, max_chars = self._normalize_budget_preset(budget_preset)
        intent_override = self._normalize_task_intent(task_intent)
        overrides = self._normalize_view_overrides(view_overrides)
        detected_intent = scheduler.task_type(q_stripped) if q_stripped else '通用'
        effective_intent = intent_override or detected_intent

        base_rules = self._recall_rules(mode, max_chars)

        payload = {
            'query': q_stripped,
            'query_tokens': estimate_tokens(q_stripped),
            'use_memory': use_memory,
            'memory_mode': mode,
            'budget_preset': preset_id,
            'task_intent': effective_intent,
            'detected_task_intent': detected_intent,
            'available_intents': self._available_intents_payload(),
            'budget_presets': self._budget_presets_payload(),
            'skipped_seen_count': 0,
            'priority_legend': dict(cfg.PRIORITY_LABELS),
            'view_levels': [{'level': lv, 'label': name} for lv, name in sorted(cfg.VIEW_LEVEL_LABELS.items())],
            'pull_level': cfg.RECALL_PULL_LEVEL,
            'time_profile': self._time_profile_payload(0.0, 0.0),
            'extracted_terms': {'all_keys': [], 'specific_keys': [], 'is_recent': False},
            'budget': {
                'used_chars': 0,
                'max_chars': max_chars,
                'used_tokens': 0,
                'max_tokens': self._estimate_budget_tokens(max_chars),
            },
            'pinned_global_rules': active_global_rules,
            'pinned_decisions': [],
            'hot': [],
            'warm': [],
            'injected': [],
            'cold_archive': {
                'total_cold_count': 0,
                'scanned_candidates': 0,
                'rules': base_rules,
                'samples': [],
                'candidate_samples': [],
                'skipped_seen_samples': [],
            },
        }

        if not use_memory or not q_stripped or store.is_opt_out(q_stripped):
            if not use_memory:
                payload['cold_archive']['rules'] = ['当前已关闭「带记忆」开关，本轮跳过记忆召回（0 字注入）。']
            elif store.is_opt_out(q_stripped):
                payload['cold_archive']['rules'] = ['检测到「不带记忆」指令，本轮跳过记忆召回。']
            return payload

        decs = self._project_decisions(project)
        pinned_decs = [d for d in decs if d.get('status') in ('active', 'pending', 'conflict')]
        payload['pinned_decisions'] = pinned_decs

        if not raw_dir.is_dir() and not paths.db_path_for(raw_dir).is_file():
            return payload

        seen_levels = self._load_session_seen_levels(project, current_session_id) if mode == 'dynamic' else None
        trace = store.explain_recall(
            q_stripped,
            raw_dir,
            current_session_id,
            max_chars=max_chars,
            dynamic=(mode == 'dynamic'),
            task_override=intent_override or None,
            view_overrides=overrides or None,
            seen_turn_levels=seen_levels,
        )
        payload['task_intent'] = trace.task_intent or effective_intent
        payload['detected_task_intent'] = trace.detected_task_intent or detected_intent
        payload['skipped_seen_count'] = int(trace.skipped_seen_count or 0)
        payload['time_profile'] = self._time_profile_payload(
            float(trace.time_alpha or 0.0), float(trace.time_half_life_hours or 0.0)
        )
        payload['extracted_terms'] = {
            'all_keys': trace.keys[:20],
            'specific_keys': trace.specific_keys[:16],
            'is_recent': bool(store.RECENT_CUE_RE.search(q_stripped)),
        }
        selected = set()
        context = []
        for rank, (row, origin, (title, parts), size, view) in enumerate(trace.selected):
            uid = row['turn_uid']
            selected.add(uid)
            hot = origin == '热'
            tier = 'hot' if hot else 'warm'
            items = payload[tier]
            index = len(items)
            ordinal = '一二三四'[index] if index < 4 else str(index + 1)
            _, score, matched = trace.scores.get(uid, (row, 0, []))
            context.append(title)
            context.extend(text for pair in parts for text in pair)
            label = '热' if hot else '温'
            reason = (
                '同窗或最近对话续接'
                if uid == trace.recent_uid
                else ('自动近因目录（最小权重，供模型按需回读）' if origin == cfg.AUTO_RECENT_ORIGIN else origin)
            )
            if matched:
                reason += f' · 命中词：{"、".join(matched[:6])}'
            meta = trace.entry_meta.get(uid) if isinstance(trace.entry_meta, dict) else None
            if meta:
                view_level = int(meta.get('view_level', 0))
                view_label = str(meta.get('view_label') or cfg.VIEW_LEVEL_LABELS.get(view_level, f'V{view_level}'))
                can_expand = bool(meta.get('can_expand', False))
                can_shrink = bool(meta.get('can_shrink', False))
                raw_badges = list(meta.get('evidence_badges') or [])
            else:
                view_level = 0 if origin == cfg.AUTO_RECENT_ORIGIN else (3 if hot else 2)
                view_label = cfg.VIEW_LEVEL_LABELS.get(view_level, f'V{view_level}')
                can_expand = False
                can_shrink = False
                raw_badges = []
            proj_root_posix = Path(project['root']).resolve().as_posix().rstrip('/')
            evidence_badges = []
            seen_badge_keys = set()
            for badge in raw_badges:
                b_kind = str(badge.get('kind') or '').strip()
                b_text = str(badge.get('text') or '').strip()
                if b_kind == 'path' and b_text:
                    cleaned = re.sub(r'^file:///', '', b_text, flags=re.I).replace('\\', '/')
                    cleaned = re.sub(r'#L\d+(?:-L\d+)?$', '', cleaned)
                    cleaned = re.sub(r':\d+(?::\d+)?$', '', cleaned)
                    if cleaned.lower().startswith(proj_root_posix.lower() + '/'):
                        cleaned = cleaned[len(proj_root_posix) + 1:]
                    b_text = cleaned.lstrip('/') or b_text
                key_pair = (b_kind, b_text.lower())
                if b_text and key_pair not in seen_badge_keys:
                    seen_badge_keys.add(key_pair)
                    evidence_badges.append({'kind': b_kind, 'text': b_text})
            if view:
                friendly_view = re.sub(r'\bV([0-3])\b', lambda m: cfg.VIEW_LEVEL_LABELS.get(int(m.group(1)), m.group(0)), str(view))
                reason += f' · {friendly_view}'
            item = {
                'slot_label': (f'近期目录{index + 1}' if origin == cfg.AUTO_RECENT_ORIGIN else f'{label}记忆{ordinal}'),
                'tier': tier,
                'rank': rank,
                'priority': (
                    cfg.VIEW_LEVEL_PRIORITY.get(view_level, 'blue') if mode == 'dynamic'
                    else cfg.TIER_PRIORITY.get(tier, 'blue')
                ),
                'time_weight': round(float(trace.time_weights.get(uid, 1.0)), 2),
                'turn_uid': uid,
                'session_id': row['session_id'],
                'created_at': (row['created_at'] or '')[:19],
                'source': row['source'] or 'Unknown',
                'window_tag': row['window_tag'] or '通用',
                'prompt_preview': (row['prompt_clean'] or '').strip().replace('\n', ' ')[:140 if hot else 120],
                'answer_chars': len(row['answer_clean'] or ''),
                'score': round(score, 2),
                'matched_terms': matched[:6],
                'used_chars': size,
                'reason': reason,
                'view_level': view_level,
                'view_label': view_label,
                'can_expand': can_expand,
                'can_shrink': can_shrink,
                'evidence_badges': evidence_badges,
            }
            excerpt = '\n'.join(
                value for key, value in parts
                if key.startswith(('AI 回复', '温记忆', '索引', '派生摘要')) or key.endswith('摘录')
            )
            if hot:
                cap = cfg.PRIMARY_ANSWER if not index else cfg.HOT_ANSWER
                item.update(
                    answer_excerpt=excerpt,
                    context_preview=excerpt[:360],
                    char_budget=view or f'≤ {cap} 字上下文',
                    demote_rule=f'未进入前 {cfg.HOT_PERIODS} 个热时期时，可能以温记忆补位',
                )
            else:
                item.update(
                    answer_excerpt=excerpt,
                    summary_preview=excerpt,
                    char_budget=view or f'≤ {cfg.WARM_SUMMARY} 字精简摘要',
                    demote_type=origin if origin != '温' else '温记忆摘要',
                    archive_rule='超出本轮召回名额或字符预算时归档',
                )
            items.append(item)
            payload['injected'].append(item)

        payload['budget'].update(used_chars=trace.used_chars, used_tokens=estimate_tokens(''.join(context)))
        cold = payload['cold_archive']
        cold['total_cold_count'] = max(0, trace.total - len(selected))
        cold['scanned_candidates'] = sum(score > 0 for _, score, _ in trace.scores.values())
        for row, score, _ in sorted(trace.scores.values(), key=lambda hit: -hit[1]):
            uid = row['turn_uid']
            if uid in selected:
                continue
            reason = trace.rejected.get(uid, '未入选本轮召回')
            is_seen = reason == cfg.RECALL_SEEN_REASON
            bucket = cold['skipped_seen_samples'] if is_seen else cold['candidate_samples']
            if len(bucket) >= cfg.RECALL_CANDIDATE_SAMPLES:
                if (len(cold['skipped_seen_samples']) >= cfg.RECALL_CANDIDATE_SAMPLES
                        and len(cold['candidate_samples']) >= cfg.RECALL_CANDIDATE_SAMPLES):
                    break
                continue
            bucket.append({
                'turn_uid': uid,
                'created_at': (row['created_at'] or '')[:19],
                'source': row['source'] or 'Unknown',
                'window_tag': row['window_tag'] or '通用',
                'prompt_preview': (row['prompt_clean'] or '').strip().replace('\n', ' ')[:95],
                'score': round(score, 2),
                'time_weight': round(float(trace.time_weights.get(uid, 1.0)), 2),
                'reason': reason,
                'priority': cfg.TIER_PRIORITY['seen' if is_seen else 'cold'],
                # Only scheduler candidates honor view_overrides; classic mode has no pull-in.
                'can_pull': mode == 'dynamic' and reason in cfg.RECALL_PULLABLE_REASONS,
            })
        cold['samples'] = cold['candidate_samples'][:4]
        return payload

    @staticmethod
    def _time_profile_payload(alpha: float, half_life_hours: float) -> dict:
        label = next(
            (name for floor, name in cfg.TIME_PROFILE_LABELS if alpha >= floor),
            cfg.TIME_PROFILE_LABELS[-1][1],
        )
        return {
            'alpha': round(alpha, 2),
            'half_life_hours': round(half_life_hours, 1),
            'label': label,
            'enabled': bool(cfg.TIME_DECAY_ENABLED and alpha > 0),
        }

    @staticmethod
    def _recall_rules(mode: str, max_chars: int) -> list:
        """Plain-language rules for the active recall path, derived from memory config."""
        if mode == 'dynamic':
            labels = cfg.VIEW_LEVEL_LABELS
            limits = cfg.VIEW_LIMITS
            ladder = ' → '.join(f'{labels[i]}（约 {limits[i]} 字）' for i in range(len(limits)))
            return [
                f'每轮从最多 {cfg.SCHEDULER_CANDIDATES} 条相关候选中挑选，最多注入 {cfg.SCHEDULER_MAX_ITEMS} 条，总量不超过 {max_chars} 字',
                f'每条记忆按清晰度分 4 档：{ladder}，按每字收益逐档放大',
                '同一会话已经读过且无法提供更多细节的记忆会跳过，计入「已读跳过」',
                '时间权重随任务意图变化：开发与接续偏重近期，追溯与核验保护早期原话；准入门槛仍按原始相关度判定',
                '未注入不等于删除：所有原件保留在本地索引，可随时回读或一键拉入本轮',
            ]
        return [
            f'得分低于温阈值（< {cfg.WARM_MIN}）或未命中任何实义关键词 → 归档至冷层，不注入上下文',
            f'超出热时期上限（前 {cfg.HOT_PERIODS} 个时期）但得分达标 → 降级为温记忆摘要（≤ {cfg.WARM_SUMMARY} 字）',
            f'超出本轮召回名额（最多 {cfg.RANKED_LIMIT} 轮精排）或超出 {max_chars} 字总预算 → 归档至冷层',
            '归档不删除任何原件：所有冷记忆均保留在 SQLite 索引中，可随时按需点击展开原文与前后时间线',
        ]

    def _prepare_memory_reader(self, payload, agent, prompt, use_memory):
        enabled = payload.get('memory_readback') is True and use_memory and not store.is_opt_out(prompt)
        if enabled and agent != 'Ollama':
            raise ValueError('自主回读目前支持本机 Ollama')
        return enabled

    def _attach_memory_reader(self, req, project, enabled):
        if enabled:
            req.memory_reader = readback.MemoryReader(
                _raw_dir_for_project(project), [m['turn_uid'] for m in req.recalled_memories],
                query=req.prompt,
            )
            for item in req.recalled_memories:
                item['tier'] += ' · turn_uid=' + item['turn_uid']
