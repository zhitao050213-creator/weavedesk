import collections
import math
import config as cfg
from memory_text import WEAK_GENERIC_TERMS, is_opt_out, normalize_text, extract_terms
from memory_time import resolve_time_profile, compute_time_weight


def _idf(total, frequency):
    return math.log(1.0 + (total - frequency + 0.5) / (frequency + 0.5))


def _document(row):
    text = ' '.join(part for part in (
        row['clue'], row['summary'], row['prompt_clean'], row['answer_clean']
    ) if part)
    return extract_terms(text, drop_stop=True), max(cfg.MIN_DOC, len(text))


def _score_and_stratify(
    valid_rows, documents, *, q_stripped, current_window, keys, specific_keys,
    avg_len, idf, period_sizes, picks, try_add, defer=False, trace=None,
    anchor_ts=0.0, task_intent='', manual_task_override=False,
):
    """FTS uses corpus statistics and full period sizes, fallback uses eligible rows."""
    norm_q = normalize_text(q_stripped)
    alpha, half_life = resolve_time_profile(q_stripped, task_intent, manual_override=manual_task_override)
    if trace is not None:
        trace.time_alpha = alpha
        trace.time_half_life_hours = half_life

    raw_scores = []
    turn_scores = []
    time_weights = []
    turn_hit_keys = []
    for r, (tc, doc_len) in zip(valid_rows, documents):
        matched = [k for k in keys if k in tc]
        if not matched:
            raw_scores.append(0.0)
            turn_scores.append(0.0)
            time_weights.append(1.0)
            turn_hit_keys.append(set())
            continue
        matched_specific = [k for k in matched if k not in WEAK_GENERIC_TERMS]
        score = 0.0
        for k in matched:
            tf = min(cfg.TF_CAP, tc[k])
            denom = tf + cfg.K1 * (cfg.LENGTH_BASE + cfg.LENGTH_WEIGHT * (doc_len / avg_len))
            weight = idf.get(k, 1.0) * (cfg.SPECIFIC_WEIGHT if k not in WEAK_GENERIC_TERMS else cfg.GENERIC_WEIGHT)
            score += weight * (tf * cfg.TF_SCALE) / denom
        if r['clue']:
            clue_terms = extract_terms(r['clue'], drop_stop=True)
            clue_hits = sum(1 for k in matched if k in clue_terms)
            if clue_hits:
                score += cfg.CLUE_BONUS * clue_hits
        if len(norm_q) >= cfg.PHRASE_MIN and norm_q in normalize_text(r['prompt_clean'] + ' ' + r['answer_clean']):
            score += cfg.PHRASE_BONUS
        if current_window and r['window_tag'] == current_window:
            score *= cfg.WINDOW_WEIGHT

        min_specific_needed = 1 if specific_keys else 0
        if len(matched_specific) < min_specific_needed:
            score = 0.0
        elif (
            len(specific_keys) >= cfg.MULTI_KEY_MIN
            and len(matched_specific) == 1
            and not any(len(k) >= cfg.LONG_KEY for k in matched_specific)
        ):
            if idf.get(matched_specific[0], 0.0) < cfg.SINGLE_IDF_MIN:
                score = 0.0

        tw = compute_time_weight(float(r['ts'] or 0.0), anchor_ts, alpha, half_life) if score > 0 else 1.0
        raw_scores.append(score)
        time_weights.append(tw)
        turn_scores.append(score * tw)
        turn_hit_keys.append(set(matched))

    if trace is not None:
        for row, score, tw, matched in zip(valid_rows, turn_scores, time_weights, turn_hit_keys):
            if matched and not is_opt_out(row['prompt_raw']):
                uid = row['turn_uid']
                trace.scores[uid] = (row, score, sorted(matched))
                trace.time_weights[uid] = tw

    period_turns = collections.defaultdict(list)
    for idx, r in enumerate(valid_rows):
        period_turns[r['period_id']].append(idx)

    hot_periods = []
    warm_periods = []
    for pid, idxs in period_turns.items():
        pos_idxs = [i for i in idxs if raw_scores[i] > 0]
        if not pos_idxs:
            continue
        best_raw_score = max(raw_scores[i] for i in pos_idxs)
        best_turn_score = max(turn_scores[i] for i in pos_idxs)
        p_len = max(len(idxs), period_sizes.get(pid, len(idxs)))
        p_score = sum(turn_scores[i] for i in pos_idxs) / math.sqrt(p_len)
        union_hits = set().union(*(turn_hit_keys[i] for i in pos_idxs))
        specific_hits = [k for k in union_hits if k not in WEAK_GENERIC_TERMS]
        if best_raw_score < cfg.WARM_MIN:
            if trace is not None:
                for i in pos_idxs:
                    trace.rejected[valid_rows[i]['turn_uid']] = f'时期最高分低于温记忆阈值 {cfg.WARM_MIN}'
            continue
        is_hot = (
            best_raw_score >= cfg.HOT_MIN
            or len(specific_hits) >= cfg.HOT_HITS
            or (len(specific_keys) == 1 and len(specific_hits) == 1 and best_raw_score >= cfg.SINGLE_HOT_MIN)
        )
        entry = (p_score, best_turn_score, pid, pos_idxs)
        if is_hot:
            hot_periods.append(entry)
        else:
            warm_periods.append(entry)

    hot_periods.sort(reverse=True)
    warm_periods.sort(reverse=True)

    if defer:
        for level, periods in [('热', hot_periods), ('温', warm_periods)]:
            ranked_pool = []
            for _, _, _, indices in periods:
                eligible = [i for i in indices if raw_scores[i] >= cfg.WARM_MIN]
                coherence = 1.0 + cfg.PERIOD_COHERENCE_BONUS * min(3, max(0, len(eligible) - 1))
                for i in eligible:
                    eff_score = turn_scores[i] * coherence
                    ranked_pool.append((-eff_score, -turn_scores[i], valid_rows[i]['turn_uid'], i, eff_score))
            ranked_pool.sort()
            for _, _, _, i, eff_score in ranked_pool:
                if len(picks) >= cfg.SCHEDULER_CANDIDATES:
                    return picks
                try_add(valid_rows[i], level, keys, eff_score)
        return picks

    base_count = len(picks)
    hot_added = 0
    for _, _, pid, pos_idxs in hot_periods[:cfg.HOT_PERIODS]:
        ranked_turns = sorted(pos_idxs, key=lambda i: turn_scores[i], reverse=True)
        if try_add(valid_rows[ranked_turns[0]], '热', keys):
            hot_added += 1
        if (
            hot_added == 1
            and len(ranked_turns) > 1
            and raw_scores[ranked_turns[1]] >= cfg.SECOND_HOT_MIN
            and (len(picks) - base_count) < cfg.RANKED_LIMIT
        ):
            try_add(valid_rows[ranked_turns[1]], '热', keys)
        if (len(picks) - base_count) >= cfg.RANKED_LIMIT:
            break

    if (len(picks) - base_count) < cfg.RANKED_LIMIT:
        warm_pool = warm_periods if warm_periods else hot_periods[cfg.HOT_PERIODS:]
        for _, _, pid, pos_idxs in warm_pool[:cfg.WARM_PERIODS]:
            best_i = max(pos_idxs, key=lambda i: turn_scores[i])
            try_add(valid_rows[best_i], '温', keys)
            if (len(picks) - base_count) >= cfg.RANKED_LIMIT:
                break

    return picks
