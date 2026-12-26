"""Regression cases for the opt-in scheduler, using isolated fictional data."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import test_recall_v05 as baseline
from test_recall_v05 import cfg, store, write
import scheduler
import semantic
import question_model
import decisions


class TestSchedule(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.raw = Path(tmp.name) / 'raw'
        for context in (patch.object(cfg, 'DYNAMIC_CONTEXT_ENABLED', True),
                        patch.dict(os.environ, {cfg.BGE_DIR_ENV: ''})):
            context.start()
            self.addCleanup(context.stop)

    def test_budget_and_views(self):
        body = '金雀信标。' + '甲"乙\n' * 900 + '天线高度为三米。<private>隐私值</private>'
        write(self.raw, 'beacon', '金雀信标维护', body)
        query = '排查金雀信标天线高度异常'
        levels = set()
        for budget in (0, 50, 100, 125, 170, 350, 500, 900, 4500):
            picks = store.query_memory(query, self.raw, max_chars=budget)
            if not picks:
                self.assertLess(budget, 125)
                continue
            blob = json.dumps(picks, ensure_ascii=False)
            self.assertLessEqual(len(blob), budget)
            self.assertNotIn('隐私值', blob)
            title, parts = picks[0]
            levels.add(title[-2:])
            uid = parts[-1][1]
            self.assertEqual(uid, 'beacon#t')
            if not title.endswith('V0'):
                self.assertIn('三米', blob)
        self.assertEqual(levels, {'V0', 'V1', 'V2', 'V3'})
        original = store.get_entry(uid, self.raw)['answer']
        self.assertIn('三米', original)
        self.assertNotIn('隐私值', original)
        self.assertGreater(len(original), 3500)
        overview = store.query_memory('介绍金雀信标天线高度', self.raw)
        self.assertTrue(overview[0][0].endswith('V2'))
        self.assertFalse(store.query_memory('不带记忆 金雀信标', self.raw))

    def test_pool_and_duplicates(self):
        for i in range(20):
            write(self.raw, f'row{i}', '风铃工厂分区布局', f'展馆编号{i % 6}。')
            write(self.raw, f'other{i}', '松柏种植日志', '春季浇水。')
        query = '概览风铃工厂分区布局'
        for fallback in (False, True):
            with patch.object(store, '_has_fts5', return_value=not fallback):
                picks = store.query_memory(query, self.raw)
                self.assertEqual(len(picks), 6)
                self.assertEqual(len({dict(parts)['AI 回复摘录'] for _, parts in picks}), 6)
                self.assertLessEqual(len(store.query_memory(query, self.raw, dynamic=False)), 3)
                small = store.query_memory(query, self.raw, max_chars=250)
                self.assertLessEqual(len(json.dumps(small, ensure_ascii=False)), 250)

    def test_topic_only_keeps_conclusion(self):
        body = '白杨木桥实行分流。' + '保养日志。' * 500 + '仅限步行。'
        write(self.raw, 'bridge', '白杨木桥通行', body)
        picks = store.query_memory('白杨木桥能开车吗', self.raw, max_chars=600)
        self.assertIn('分流', str(picks))
        self.assertIn('仅限步行', str(picks))
        write(self.raw, 'valve', '鱼尾阀门复位', '甲段。' * 300 + '鱼尾阀门复位需拉绳。' + '乙段。' * 300)
        picks = store.query_memory('排查鱼尾阀门复位故障', self.raw, max_chars=600)
        self.assertIn('拉绳', str(picks))

    def test_middle_evidence_with_different_wording(self):
        padding = '值班日志每天归档。' * 170
        write(self.raw, 'gallery', '桦木展馆入场规定',
              padding + '单批限额为十二人。' + padding)
        picks = store.query_memory('桦木展馆能进去多少人', self.raw, max_chars=800)
        self.assertIn('十二人', str(picks))
        self.assertIn('gallery#t', str(picks))
        self.assertLessEqual(len(json.dumps(picks, ensure_ascii=False)), 800)

    def test_passage_model_only_when_rules_cannot_locate_evidence(self):
        padding = '日常巡检照常记录。' * 100
        answer = '入场前请登记。' + padding + '来宾须套一次性足套。' + padding + '晚上六点停止入场。'
        write(self.raw, 'lab', '胡桃实验室参观要求', answer)
        query = '胡桃实验室进去要换鞋吗'
        baseline = store.query_memory(query, self.raw, max_chars=800)
        with patch.dict(os.environ, {cfg.PASSAGE_MODEL_ENV: 'fixture'}), patch.object(
                semantic, 'passage_focus', return_value=len(padding) + 12) as locate:
            picks = store.query_memory(query, self.raw, max_chars=800)
            self.assertIn('一次性足套', str(picks))
            self.assertIn('晚上六点停止入场', str(baseline))
            self.assertEqual([part for part in picks[0][1] if part[0] != '语义证据摘录'],
                             baseline[0][1])
            self.assertLessEqual(len(json.dumps(picks, ensure_ascii=False)), 800)
            locate.assert_called_once()
            locate.reset_mock()
            size = len(json.dumps(baseline, ensure_ascii=False))
            self.assertEqual(store.query_memory(query, self.raw, max_chars=size), baseline)
            locate.assert_not_called()
            store.query_memory('胡桃实验室一次性足套要求', self.raw)
            locate.assert_not_called()

    def test_path_evidence_keeps_full_path_under_budget(self):
        padding = '例行巡查的记录按日归档。' * 160
        answer = ('星桥日志设有两个处理步骤。' + padding
                  + '\n轮转脚本路径为 [轮转脚本](file:///D:/tools/logs/rotate.py:12)。\n' + padding
                  + '\n巡查配置见 config/checks/status.json。')
        write(self.raw, 'paths', '星桥日志轮转规则', answer)
        for budget in (4500, 800):
            picks = store.query_memory('星桥日志轮转脚本的文件路径', self.raw, max_chars=budget)
            self.assertIn('file:///D:/tools/logs/rotate.py:12', str(picks))
            self.assertLessEqual(len(json.dumps(picks, ensure_ascii=False)), budget)

    def test_value_evidence_keeps_units_and_version(self):
        padding = '银杏任务的归档日志每天按时保存。' * 110
        body = (padding + '\n检索 P95 耗时为 82.5 ms。\n' + padding
                + '\n普通历史预算为 2,400 字。\n' + padding
                + '\n当前发布版本为 v2.3.1。\n' + padding)
        write(self.raw, 'values', '银杏任务运行记录', body)
        query = '核实银杏任务记录的耗时、预算和版本'
        picks = store.query_memory(query, self.raw, max_chars=4500)
        blob = json.dumps(picks, ensure_ascii=False)
        for expected in ('82.5 ms', '2,400 字', 'v2.3.1', 'values#t'):
            self.assertIn(expected, blob)
        self.assertLessEqual(len(blob), 4500)

    def test_qwen_supplements_only_unresolved_evidence(self):
        padding = '青泉检索说明与运行记录。' * 140
        write(self.raw, 'qwen', '青泉检索测试记录',
              padding + '\n| 平均耗时 | 36.18 ms |\n' + padding
              + '\n| 测试样本 | 66 轮 |\n' + padding)

        def choose(query, known, candidates):
            return [i for i, (_, text) in enumerate(candidates) if '66 轮' in text]

        query = '请核对青泉检索两处信息：耗时和测试规模'
        baseline = store.query_memory(query, self.raw, max_chars=4500)
        with patch.dict(os.environ, {cfg.QUESTION_MODEL_ENV: '1'}), patch.object(
                question_model, '_request', side_effect=choose) as request:
            picks = store.query_memory(query, self.raw, max_chars=4500)
            request.assert_called_once()
            parts = picks[0][1]
            self.assertIn('66 轮', dict(parts)['拆题证据摘录'])
            self.assertEqual([part for part in parts if part[0] != '拆题证据摘录'], baseline[0][1])
            self.assertLessEqual(len(json.dumps(picks, ensure_ascii=False)), 4500)
            request.reset_mock()
            store.query_memory('请核实青泉检索的平均耗时', self.raw)
            request.assert_not_called()
        explicit = '请核对青泉检索两处信息：| 平均耗时 |；| 测试样本 |'
        with patch.dict(os.environ, {cfg.QUESTION_MODEL_ENV: '1'}), patch.object(
                question_model, '_request', return_value=[]):
            picks = store.query_memory(explicit, self.raw, max_chars=4500)
            self.assertIn('66 轮', dict(picks[0][1])['拆题证据摘录'])

    def test_pinned(self):
        quote = '确认采用石竹接头'
        write(self.raw, 'choice', quote, '已记录')
        decisions.record_decision(self.raw, event_id='D1', topic='石竹接头', actor='user',
                                  kind='confirmed', summary=quote, quote=quote,
                                  source_file='choice.json', message_id='u', recorded_by='GPT')
        query = '核实石竹接头原话'
        pinned = decisions.relevant_decisions(self.raw, query)
        self.assertIn(quote, str(pinned))
        self.assertEqual(store.query_memory(query, self.raw, max_chars=0), pinned)

    def test_summary_and_source_refresh(self):
        write(self.raw, 'tower', '琉璃塔楼施工', '琉璃塔楼施工使用白砖。' * 90)
        store.sync_index(self.raw)
        conn = store.connect(self.raw)
        try:
            with conn:
                conn.execute("UPDATE turns SET summary='琉璃塔楼施工使用白砖。'")
        finally:
            conn.close()
        query = '概览琉璃塔楼施工过程'
        self.assertIn('派生摘要', str(store.query_memory(query, self.raw)))
        write(self.raw, 'tower', '琉璃塔楼施工', '改用红砖。')
        result = str(store.query_memory(query, self.raw))
        self.assertIn('红砖', result)
        self.assertNotIn('白砖', result)

    def test_routes(self):
        for query, task in [('接着上次', '接续'), ('当时为什么', '追溯'), ('设计架构', '设计'),
                            ('实现接口', '开发'), ('排查问题', '调试'), ('核验原话', '核验'),
                            ('概括模块', '概览'), ('北斗星', '通用')]:
            self.assertEqual(scheduler.task_type(query), task)

    def test_shared_filters(self):
        for scenario in (baseline.test_generic, baseline.test_entity, baseline.test_fallback):
            scenario(self.raw / scenario.__name__ / 'raw')

    def test_v064_task_override_and_view_overrides(self):
        body = '金雀信标架构记录。' + '详细说明段落。' * 220 + '天线高度为三米，路径在 src/beacon/core.py。'
        write(self.raw, 'beacon_v064', '金雀信标维护', body)
        query = '概览金雀信标天线高度'

        auto_trace = store.explain_recall(query, self.raw, max_chars=cfg.BUDGET_PRESETS['detailed'], dynamic=True)
        self.assertEqual(auto_trace.detected_task_intent, '概览')
        self.assertEqual(auto_trace.task_intent, '概览')
        self.assertEqual(auto_trace.entry_meta['beacon_v064#t']['view_level'], 2)
        self.assertEqual(auto_trace.entry_meta['beacon_v064#t']['view_label'], '核心摘要')

        debug_trace = store.explain_recall(
            query, self.raw, max_chars=cfg.BUDGET_PRESETS['detailed'], dynamic=True, task_override='调试'
        )
        self.assertEqual(debug_trace.detected_task_intent, '概览')
        self.assertEqual(debug_trace.task_intent, '调试')
        self.assertEqual(debug_trace.entry_meta['beacon_v064#t']['view_level'], 3)
        self.assertEqual(debug_trace.entry_meta['beacon_v064#t']['view_label'], '详细证据')
        self.assertTrue(debug_trace.entry_meta['beacon_v064#t']['can_shrink'])

        shrunk_trace = store.explain_recall(
            query, self.raw, max_chars=cfg.BUDGET_PRESETS['standard'], dynamic=True,
            view_overrides={'beacon_v064#t': 0},
        )
        self.assertEqual(shrunk_trace.entry_meta['beacon_v064#t']['view_level'], 0)
        self.assertEqual(shrunk_trace.entry_meta['beacon_v064#t']['view_label'], '仅目录')
        self.assertTrue(shrunk_trace.entry_meta['beacon_v064#t']['can_expand'])
        self.assertFalse(shrunk_trace.entry_meta['beacon_v064#t']['can_shrink'])
        shrunk_picks = store.query_memory(
            query, self.raw, max_chars=cfg.BUDGET_PRESETS['standard'], dynamic=True,
            view_overrides={'beacon_v064#t': 0},
        )
        self.assertEqual([e for _, _, e, _, _ in shrunk_trace.selected], shrunk_picks)

        expanded_trace = store.explain_recall(
            query, self.raw, max_chars=cfg.BUDGET_PRESETS['standard'], dynamic=True,
            view_overrides={'beacon_v064#t': 3},
        )
        self.assertEqual(expanded_trace.entry_meta['beacon_v064#t']['view_level'], 3)
        self.assertLessEqual(expanded_trace.used_chars, cfg.BUDGET_PRESETS['standard'])

    def test_v064_seen_turn_dedup_and_upgrade(self):
        body1 = '青铜水闸巡检日志。' + '水位巡查记录。' * 160 + '闸门开启高度为 45 cm。'
        body2 = '青铜水闸备用泵配置：默认开启二号泵。'
        write(self.raw, 'sluice1', '青铜水闸巡检', body1)
        write(self.raw, 'sluice2', '青铜水闸备用泵', body2)

        # In overview mode, sluice1#t caps at V2. Marking it seen at V2 skips it.
        skipped = store.explain_recall(
            '概览青铜水闸巡检与备用泵',
            self.raw,
            max_chars=cfg.BUDGET_PRESETS['standard'],
            dynamic=True,
            seen_turn_levels={'sluice1#t': 2},
        )
        self.assertEqual(skipped.skipped_seen_count, 1)
        self.assertEqual(skipped.rejected.get('sluice1#t'), '本会话已读，已跳过')
        selected_uids = [row['turn_uid'] for row, _, _, _, _ in skipped.selected]
        self.assertNotIn('sluice1#t', selected_uids)
        self.assertIn('sluice2#t', selected_uids)

        # If previously seen only at V1 and current task allows V3, it upgrades instead of skipping.
        upgraded = store.explain_recall(
            '排查青铜水闸巡检故障',
            self.raw,
            max_chars=cfg.BUDGET_PRESETS['detailed'],
            dynamic=True,
            seen_turn_levels={'sluice1#t': 1},
        )
        self.assertEqual(upgraded.skipped_seen_count, 0)
        self.assertGreater(upgraded.entry_meta['sluice1#t']['view_level'], 1)

        # Explicit view_overrides bypasses seen-skip so user can re-expand manually.
        forced = store.explain_recall(
            '概览青铜水闸巡检与备用泵',
            self.raw,
            max_chars=cfg.BUDGET_PRESETS['standard'],
            dynamic=True,
            seen_turn_levels={'sluice1#t': 2},
            view_overrides={'sluice1#t': 2},
        )
        self.assertEqual(forced.skipped_seen_count, 0)
        self.assertIn('sluice1#t', forced.entry_meta)

    def test_v064_top3_evidence_badges_and_budget(self):
        padding = '星轨调度器巡检常规记录。' * 70
        for idx in range(1, 5):
            body = (
                f'星轨调度器模块{idx}记录。' + padding
                + f'\n入口脚本在 src/orbit/mod_{idx}.py，重复引用 src/orbit/mod_{idx}.py。\n'
                + f'P95 耗时为 {idx}2.5 ms，当前发布版本为 v2.{idx}.0。\n'
            )
            write(self.raw, f'orbit{idx}', f'星轨调度器模块{idx}路径与耗时', body)

        query = '核实星轨调度器各模块的文件路径、耗时和版本'
        trace = store.explain_recall(query, self.raw, max_chars=cfg.BUDGET_PRESETS['detailed'], dynamic=True)
        self.assertLessEqual(trace.used_chars, cfg.BUDGET_PRESETS['detailed'])
        self.assertGreaterEqual(len(trace.selected), 3)
        for rank_idx, (row, _, _, _, _) in enumerate(trace.selected):
            uid = row['turn_uid']
            badges = trace.entry_meta[uid]['evidence_badges']
            if rank_idx < 3:
                self.assertGreaterEqual(len(badges), 1)
                self.assertLessEqual(len(badges), cfg.EVIDENCE_BADGE_LIMIT)
                texts = [b['text'] for b in badges]
                self.assertEqual(len(texts), len(set(texts)))
                self.assertTrue(all(b['kind'] in ('path', 'value') for b in badges))
            else:
                self.assertEqual(badges, [])

    def test_task_aware_time_decay_and_trace_preservation(self):
        def write_at(sid, ts_iso, prompt, answer):
            f = self.raw / (sid + '.json')
            rows = {'u': [ts_iso, '用户', prompt], 'a': [ts_iso, '助手', answer]}
            baseline.links.write(f, rows)
            baseline.links.build(f, rows, {'u': 't', 'a': 't'})

        # Old brainstorm repeats keywords more times; recent turn has the concise current design.
        write_at(
            'old_v1', '2026-03-01T10:00:00Z',
            '云雀网关架构早期设想',
            '云雀网关架构采用单线程轮询。云雀网关架构说明，云雀网关架构讨论。',
        )
        write_at(
            'new_v2', '2026-03-06T10:00:00Z',
            '云雀网关架构调整',
            '云雀网关架构改为异步双通道。',
        )
        write_at(
            'unique_old', '2026-02-15T08:00:00Z',
            '琥珀冷库除霜周期',
            '琥珀冷库每十四天自动除霜一次。',
        )

        # Present/design query prioritizes the recent architecture over verbose 5-day-old brainstorm.
        now_picks = store.query_memory('现在的云雀网关架构是怎么设计的', self.raw, max_chars=2500, dynamic=True)
        self.assertEqual(now_picks[0][1][-1][1], 'new_v2#t')
        self.assertIn('异步双通道', json.dumps(now_picks[0], ensure_ascii=False))

        # Historical lookback ('追溯') disables time decay so the denser origin turn ranks first.
        hist_picks = store.query_memory('追溯最早云雀网关架构是怎么设想的', self.raw, max_chars=2500, dynamic=True)
        self.assertEqual(hist_picks[0][1][-1][1], 'old_v1#t')

        # Manual task_override='追溯' in explain_recall and query_memory must agree and disable decay.
        override_trace = store.explain_recall(
            '云雀网关架构方案', self.raw, max_chars=2500, dynamic=True, task_override='追溯'
        )
        self.assertEqual(override_trace.time_alpha, 0.0)
        self.assertEqual(override_trace.selected[0][0]['turn_uid'], 'old_v1#t')

        # Unique old memory with no newer competitor still passes eligibility thresholds cleanly.
        unique_picks = store.query_memory('琥珀冷库除霜周期是多久', self.raw, max_chars=2500, dynamic=True)
        self.assertTrue(unique_picks and '十四天' in json.dumps(unique_picks, ensure_ascii=False))

    def test_auto_recent_five_minimal_catalog_and_exclusions(self):
        import calendar
        import datetime as dt

        def write_at(sid, ts_iso, prompt, answer):
            f = self.raw / (sid + '.json')
            rows = {'u': [ts_iso, '用户', prompt], 'a': [ts_iso, '助手', answer]}
            baseline.links.write(f, rows)
            baseline.links.build(f, rows, {'u': 't', 'a': 't'})

        # 6 recent turns within the last 2 hours + 1 stale turn from 48 hours earlier + 1 same-session turn.
        base = dt.datetime(2026, 6, 15, 12, 0, 0, tzinfo=dt.timezone.utc)
        now_ts = calendar.timegm(base.timetuple())
        for idx in range(1, 7):
            t_iso = (base - dt.timedelta(minutes=idx * 10)).strftime('%Y-%m-%dT%H:%M:%SZ')
            write_at(f'recent_{idx}', t_iso, f'近期工作记录第{idx}条主题', f'近期详细回复正文第{idx}条。' * 12)
        write_at(
            'cur_sess',
            (base - dt.timedelta(minutes=2)).strftime('%Y-%m-%dT%H:%M:%SZ'),
            '当前会话刚说过的话',
            '当前会话的回复内容。',
        )
        write_at(
            'stale_old',
            (base - dt.timedelta(hours=48)).strftime('%Y-%m-%dT%H:%M:%SZ'),
            '两天前的过期话题',
            '两天前的回复。',
        )

        # Dynamic mode: unrelated query still gets up to 5 fresh cross-session turns at minimal V0.
        picks_dyn = store.query_memory(
            '星云组件完全无关的新提问',
            self.raw,
            current_session_id='cur_sess',
            max_chars=4500,
            dynamic=True,
            now_ts=now_ts,
        )
        uids_dyn = [entry[1][-1][1] for entry in picks_dyn]
        self.assertEqual(uids_dyn, [f'recent_{i}#t' for i in range(1, 6)])
        for title, parts in picks_dyn:
            self.assertIn('近期目录', title)
            self.assertTrue(title.endswith('· V0'))
            self.assertNotIn('AI 回复摘录', dict(parts))

        # Classic mode (CLI hooks): also receives the same 5 minimal V0 recent catalog entries.
        picks_classic = store.query_memory(
            '星云组件完全无关的新提问',
            self.raw,
            current_session_id='cur_sess',
            max_chars=4500,
            dynamic=False,
            now_ts=now_ts,
        )
        uids_classic = [entry[1][-1][1] for entry in picks_classic]
        self.assertEqual(uids_classic, [f'recent_{i}#t' for i in range(1, 6)])

        # Lexical hit ranks FIRST at full detail; auto-recent entries stay at minimal V0 behind it.
        picks_mix = store.query_memory(
            '两天前的过期话题是什么',
            self.raw,
            current_session_id='cur_sess',
            max_chars=4500,
            dynamic=True,
            now_ts=now_ts,
        )
        self.assertEqual(picks_mix[0][1][-1][1], 'stale_old#t')
        self.assertIn('近期目录', picks_mix[1][0])
        self.assertEqual(len(picks_mix), 6)

        # Historical audit ('追溯') skips auto-recent catalog cleanly.
        picks_hist = store.query_memory(
            '追溯星云组件完全无关的早期记录',
            self.raw,
            current_session_id='cur_sess',
            max_chars=4500,
            dynamic=True,
            now_ts=now_ts,
        )
        self.assertEqual(picks_hist, [])


if __name__ == '__main__':
    unittest.main()
