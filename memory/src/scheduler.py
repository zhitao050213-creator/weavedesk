"""Plan a single injection without persisting user queries or derived views."""
import json
import re
import os
from dataclasses import dataclass, field

import associations
import config as cfg
import granularity
import question_model
import store


def task_type(query):
    return store.detect_task_intent(query)


@dataclass
class ContextPlan:
    task: str
    entries: list = field(default_factory=list)
    used_chars: int = 0
    reasons: dict = field(default_factory=dict)
    detected_task: str = ''
    skipped_seen_count: int = 0
    entry_meta: dict = field(default_factory=dict)

    def __post_init__(self):
        if not self.detected_task:
            self.detected_task = self.task


@dataclass
class Choice:
    uid: str
    priority: float
    views: list
    row: object = None
    files: list = field(default_factory=list)
    selected: int = 0
    locked: bool = False
    min_index: int = 0
    auto_recent: bool = False

    @property
    def current(self):
        return self.views[self.selected]


def _normalize_view_overrides(view_overrides):
    overrides = {}
    if not isinstance(view_overrides, dict):
        return overrides
    max_level = len(cfg.VIEW_LIMITS) - 1
    for raw_uid, raw_level in view_overrides.items():
        uid = str(raw_uid or '').strip()
        if not uid:
            continue
        try:
            level = int(raw_level)
        except (TypeError, ValueError):
            continue
        overrides[uid] = max(0, min(max_level, level))
    return overrides


def _normalize_seen_levels(seen_turn_levels):
    seen = {}
    if not isinstance(seen_turn_levels, dict):
        return seen
    for raw_uid, raw_level in seen_turn_levels.items():
        uid = str(raw_uid or '').strip()
        if not uid:
            continue
        try:
            seen[uid] = int(raw_level)
        except (TypeError, ValueError):
            continue
    return seen


def _view_index_for_level(views, target_level):
    chosen = 0
    for idx, view in enumerate(views):
        if view.level <= target_level:
            chosen = idx
        else:
            break
    return chosen


def _choices(conn, candidates, query, plan, view_overrides=None):
    keys = list(store.extract_terms(query, drop_stop=True))
    primary, supporting = cfg.TASK_VIEWS[plan.task]
    seen = set()
    choices = []
    regular = [(r, o, s) for r, o, s in candidates if o != cfg.AUTO_RECENT_ORIGIN][:cfg.SCHEDULER_CANDIDATES]
    auto_recent_cands = [
        (r, o, s) for r, o, s in candidates if o == cfg.AUTO_RECENT_ORIGIN
    ][:cfg.AUTO_RECENT_COUNT]
    peak = max((score or 0 for _, _, score in regular), default=0)
    for rank, (row, origin, score) in enumerate(regular + auto_recent_cands):
        uid = row['turn_uid']
        identity = (row['prompt_clean'], row['answer_clean'], row['next_user_clean'])
        if identity in seen:
            plan.reasons[uid] = '重复'
            continue
        seen.add(identity)
        is_auto = origin == cfg.AUTO_RECENT_ORIGIN
        previous = None
        if not is_auto and row['prev_turn_uid'] and store.REVERSE_CUE_RE.search(row['prompt_clean']):
            previous = conn.execute(
                "SELECT * FROM turns WHERE turn_uid=? AND category='normal'",
                (row['prev_turn_uid'],)
            ).fetchone()
            if previous and (store.is_opt_out(previous['prompt_raw'])
                             or store.MARK in previous['prompt_raw'] + previous['answer_raw']):
                previous = None
        files = [] if is_auto else [store.redact(path) for path in associations.files(conn, uid)[:cfg.EDGE_LIMIT]]
        if is_auto:
            target = cfg.AUTO_RECENT_MAX_VIEW
            if view_overrides and uid in view_overrides:
                target = max(target, view_overrides[uid])
            views = granularity.build_views(row, origin, keys, target, files, None, query, True)
            choices.append(Choice(uid, cfg.AUTO_RECENT_PRIORITY, views, row=row, files=files, locked=True, auto_recent=True))
        else:
            target = primary if not any(not c.auto_recent for c in choices) else supporting
            if view_overrides and uid in view_overrides:
                target = max(target, view_overrides[uid])
            views = granularity.build_views(row, origin, keys, target, files, previous,
                                            query, plan.task in ('概览', '通用'))
            # Fused rank includes recency, explicit labels and optional semantic hits.
            priority = 1 / (rank + 1)
            if score:
                priority += score / peak
            choices.append(Choice(uid, priority, views, row=row, files=files))
    return choices


def plan_context(conn, candidates, query, budget, *, task_override=None, view_overrides=None, seen_turn_levels=None):
    detected = task_type(query)
    override_task = str(task_override or '').strip()
    effective_task = override_task if override_task in cfg.TASK_VIEWS else detected
    plan = ContextPlan(effective_task, detected_task=detected)

    overrides = _normalize_view_overrides(view_overrides)
    seen_levels = _normalize_seen_levels(seen_turn_levels)

    pool = _choices(conn, candidates, query, plan, view_overrides=overrides)
    primary = next((c for c in pool if not c.auto_recent), None)

    # Deduplicate turns already seen in this session unless they can upgrade or are explicitly overridden.
    filtered_pool = []
    for choice in pool:
        if choice.uid in seen_levels and choice.uid not in overrides:
            seen_lv = seen_levels[choice.uid]
            min_idx = next((idx for idx, view in enumerate(choice.views) if view.level > seen_lv), None)
            if min_idx is None:
                plan.skipped_seen_count += 1
                plan.reasons[choice.uid] = cfg.RECALL_SEEN_REASON
                continue
            choice.min_index = min_idx
            choice.selected = min_idx
        filtered_pool.append(choice)
    pool = filtered_pool

    selected = []
    covered = set()
    regular_pool = [c for c in pool if not c.auto_recent]
    auto_pool = [c for c in pool if c.auto_recent]

    # Honor explicit per-turn view overrides first while still respecting the total budget.
    if overrides:
        for src_pool in (regular_pool, auto_pool):
            override_choices = [choice for choice in src_pool if choice.uid in overrides]
            for choice in override_choices:
                if len(selected) >= cfg.SCHEDULER_MAX_ITEMS + cfg.AUTO_RECENT_COUNT:
                    break
                src_pool.remove(choice)
                available = budget - plan.used_chars
                want_idx = _view_index_for_level(choice.views, overrides[choice.uid])
                chosen_idx = next(
                    (idx for idx in range(want_idx, -1, -1) if choice.views[idx].cost <= available),
                    None,
                )
                if chosen_idx is None:
                    plan.reasons[choice.uid] = '预算不足'
                    continue
                choice.selected = chosen_idx
                choice.locked = True
                selected.append(choice)
                plan.used_chars += choice.current.cost
                covered.update(choice.current.coverage)

    # Reserve compact V0 space for fresh auto-recent catalog entries so lexical V1 packing
    # does not starve the 5 recent entries on standard (2500-char) budgets, while keeping
    # total usage strictly <= budget and guaranteeing lexical hits at least half the budget.
    auto_reserve = min(
        sum(c.views[0].cost for c in auto_pool),
        cfg.AUTO_RECENT_BUDGET_CHARS,
        budget // 2,
    ) if auto_pool else 0
    regular_budget = max(plan.used_chars, budget - auto_reserve)

    # Prefer a short answer over a bare index, and diversify query coverage for lexical/semantic hits first.
    while regular_pool and len(selected) < cfg.SCHEDULER_MAX_ITEMS:
        def merit(choice):
            novel = choice.views[-1].coverage - covered
            return choice.priority * (1 + len(novel))

        choice = max(regular_pool, key=merit) if selected else regular_pool[0]
        regular_pool.remove(choice)
        available = regular_budget - plan.used_chars
        base_idx = choice.min_index
        if choice.views[base_idx].cost > available:
            if base_idx > 0:
                plan.skipped_seen_count += 1
                plan.reasons[choice.uid] = cfg.RECALL_SEEN_REASON
            else:
                plan.reasons[choice.uid] = '预算不足'
            continue
        choice.selected = base_idx
        if base_idx == 0 and len(choice.views) > 1 and choice.views[1].cost <= available:
            choice.selected = 1
        selected.append(choice)
        plan.used_chars += choice.current.cost
        covered.update(choice.current.coverage)
    for choice in regular_pool:
        plan.reasons[choice.uid] = '条数上限'

    # Compare marginal gains per character for lexical/semantic hits BEFORE adding minimal recent catalog.
    while True:
        upgrades = []
        for choice in selected:
            if choice.locked:
                continue
            index = choice.selected + 1
            if index >= len(choice.views):
                continue
            view = choice.views[index]
            if (choice is not selected[0] and plan.task in ('设计', '开发', '核验')
                    and view.coverage <= choice.current.coverage):
                continue
            delta = view.cost - choice.current.cost
            if plan.used_chars + delta <= regular_budget:
                gain = 1 + len(view.coverage - choice.current.coverage)
                upgrades.append((choice.priority * gain / max(1, delta), delta, choice))
        if not upgrades:
            break
        _, delta, choice = max(upgrades, key=lambda item: item[0])
        choice.selected += 1
        plan.used_chars += delta

    # Append minimal-weight V0 recent catalog entries (up to AUTO_RECENT_COUNT) with remaining budget.
    for choice in auto_pool:
        available = budget - plan.used_chars
        if choice.views[0].cost > available:
            plan.reasons[choice.uid] = '预算不足'
            continue
        choice.selected = 0
        choice.locked = True
        selected.append(choice)
        plan.used_chars += choice.current.cost

    max_level = len(cfg.VIEW_LIMITS) - 1
    for rank_idx, choice in enumerate(selected):
        entry = choice.current.entry
        row = choice.row
        if not choice.auto_recent:
            if rank_idx < cfg.EVIDENCE_TOP_K and row is not None:
                entry, cost = granularity.supplement_path_value_evidence(
                    entry, row, query, budget - plan.used_chars,
                )
                plan.used_chars += cost
            if choice is primary and os.getenv(cfg.PASSAGE_MODEL_ENV) and row is not None:
                keys = list(store.extract_terms(query, drop_stop=True))
                entry, cost = granularity.add_passage_evidence(
                    entry, row, keys, query, budget - plan.used_chars,
                )
                plan.used_chars += cost
            if choice is primary and row is not None:
                entry, cost = question_model.add_evidence(
                    entry, row['answer_clean'], query, budget - plan.used_chars,
                )
                plan.used_chars += cost
        view_level = choice.current.level
        entry_cost = len(json.dumps(entry, ensure_ascii=False)) + 2
        badges = (
            granularity.extract_evidence_badges(row, entry[1], query, files=choice.files)
            if (not choice.auto_recent and rank_idx < cfg.EVIDENCE_TOP_K and row is not None)
            else []
        )
        can_expand = view_level < max_level and (view_level == 0 or not choice.current.complete)
        can_shrink = view_level > 0
        plan.entry_meta[choice.uid] = {
            'view_level': view_level,
            'view_label': cfg.VIEW_LEVEL_LABELS.get(view_level, f'V{view_level}'),
            'can_expand': can_expand,
            'can_shrink': can_shrink,
            'evidence_badges': badges,
            'cost': entry_cost,
        }
        plan.reasons[choice.uid] = (
            f'近期自动目录 · V{view_level} · {entry_cost} 字'
            if choice.auto_recent
            else f'V{view_level} · {entry_cost} 字'
        )
        plan.entries.append(entry)
    return plan
