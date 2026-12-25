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


if __name__ == '__main__':
    unittest.main()
