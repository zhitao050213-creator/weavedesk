"""Plan a single injection without persisting user queries or derived views."""
import re
import os
from dataclasses import dataclass, field

import associations
import config as cfg
import granularity
import question_model
import store


def task_type(query):
    for name, pattern in (
        ('核验', '原话|核实|核验|是否同意|确认过|精确参数'),
        ('调试', '调试|报错|排查|故障|异常|失败'),
        ('追溯', '当时|追溯|为什么|来龙去脉|历史'),
        ('接续', store.RECENT_CUE_RE),
        ('概览', '概览|介绍|概括|总结|全貌'),
        ('开发', '实现|开发|修改|编写|修复'),
        ('设计', '设计|规划|架构'),
    ):
        if re.search(pattern, query):
            return name
    return '通用'


@dataclass
class ContextPlan:
    task: str
    entries: list = field(default_factory=list)
    used_chars: int = 0
    reasons: dict = field(default_factory=dict)


@dataclass
class Choice:
    uid: str
    priority: float
    views: list
    selected: int = 0

    @property
    def current(self):
        return self.views[self.selected]


def _choices(conn, candidates, query, plan):
    keys = list(store.extract_terms(query, drop_stop=True))
    primary, supporting = cfg.TASK_VIEWS[plan.task]
    seen = set()
    choices = []
    peak = max((score or 0 for _, _, score in candidates), default=0)
    for rank, (row, origin, score) in enumerate(candidates[:cfg.SCHEDULER_CANDIDATES]):
        uid = row['turn_uid']
        identity = (row['prompt_clean'], row['answer_clean'], row['next_user_clean'])
        if identity in seen:
            plan.reasons[uid] = '重复'
            continue
        seen.add(identity)
        previous = None
        if row['prev_turn_uid'] and store.REVERSE_CUE_RE.search(row['prompt_clean']):
            previous = conn.execute(
                "SELECT * FROM turns WHERE turn_uid=? AND category='normal'",
                (row['prev_turn_uid'],)
            ).fetchone()
            if previous and (store.is_opt_out(previous['prompt_raw'])
                             or store.MARK in previous['prompt_raw'] + previous['answer_raw']):
                previous = None
        files = [store.redact(path) for path in associations.files(conn, uid)[:cfg.EDGE_LIMIT]]
        target = primary if not choices else supporting
        views = granularity.build_views(row, origin, keys, target, files, previous,
                                        query, plan.task in ('概览', '通用'))
        # Fused rank includes recency, explicit labels and optional semantic hits.
        priority = 1 / (rank + 1)
        if score:
            priority += score / peak
        choices.append(Choice(uid, priority, views))
    return choices


def plan_context(conn, candidates, query, budget):
    plan = ContextPlan(task_type(query))
    pool = _choices(conn, candidates, query, plan)
    primary = pool[0] if pool else None
    selected = []
    covered = set()
    # Prefer a short answer over a bare index, and diversify query coverage.
    while pool and len(selected) < cfg.SCHEDULER_MAX_ITEMS:
        def merit(choice):
            novel = choice.views[-1].coverage - covered
            return choice.priority * (1 + len(novel))

        choice = max(pool, key=merit) if selected else pool[0]
        pool.remove(choice)
        available = budget - plan.used_chars
        if choice.current.cost > available:
            plan.reasons[choice.uid] = '预算不足'
            continue
        if len(choice.views) > 1 and choice.views[1].cost <= available:
            choice.selected = 1
        selected.append(choice)
        plan.used_chars += choice.current.cost
        covered.update(choice.current.coverage)
    for choice in pool:
        plan.reasons[choice.uid] = '条数上限'

    # Compare marginal gains per character, replacing each view in place.
    while True:
        upgrades = []
        for choice in selected:
            index = choice.selected + 1
            if index >= len(choice.views):
                continue
            view = choice.views[index]
            if (choice is not selected[0] and plan.task in ('设计', '开发', '核验')
                    and view.coverage <= choice.current.coverage):
                continue
            delta = view.cost - choice.current.cost
            if plan.used_chars + delta <= budget:
                gain = 1 + len(view.coverage - choice.current.coverage)
                upgrades.append((choice.priority * gain / max(1, delta), delta, choice))
        if not upgrades:
            break
        _, delta, choice = max(upgrades, key=lambda item: item[0])
        choice.selected += 1
        plan.used_chars += delta
    for choice in selected:
        entry = choice.current.entry
        if choice is primary and os.getenv(cfg.PASSAGE_MODEL_ENV):
            keys = list(store.extract_terms(query, drop_stop=True))
            entry, cost = granularity.add_passage_evidence(
                entry, candidates[0][0], keys, query, budget - plan.used_chars,
            )
            plan.used_chars += cost
        if choice is primary:
            entry, cost = question_model.add_evidence(
                entry, candidates[0][0]['answer_clean'], query, budget - plan.used_chars,
            )
            plan.used_chars += cost
        plan.reasons[choice.uid] = f'V{choice.current.level} · {choice.current.cost} 字'
        plan.entries.append(entry)
    return plan
