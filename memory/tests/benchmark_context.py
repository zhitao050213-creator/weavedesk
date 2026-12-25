"""Paired end-to-end replay on synthetic turns, with no optional model."""
import json
import argparse
import math
import os
import statistics
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

from test_recall_v05 import cfg, store, write
import granularity


def fixture(raw):
    notes = '记录包含校准日志和传感器的日常巡检结果。'
    for i in range(40):
        write(raw, f'noise{i}', f'云杉园区第{i}号花圃的养护时间', '每周一修剪灌木。')
    for i, part in enumerate(('进水', '出水', '排气', '报警', '清洗', '供电')):
        write(raw, f'pump{i}', f'青岚泵站{part}装置', f'{part}编号为QP{i}。' + notes * 90)
    write(raw, 'copy', '青岚泵站供电装置', '供电编号为QP5。' + notes * 90)
    write(raw, 'alarm', '银桥控制器如何复位', notes * 80 + '银桥复位需按住紫键七秒。' + notes * 80)
    write(raw, 'delay', '松塔缓存间隔', '松塔缓存说明。' + notes * 48 + '刷新间隔为七十一秒。' + notes * 80)
    write(raw, 'short', '溪谷水位标尺颜色', '选用橙色。')
    write(raw, 'old', '白鹭仓库旧门锁', '旧锁使用木钥匙。')
    write(raw, 'new', '白鹭仓库新门锁', '新锁使用铜钥匙。')
    write(raw, 'code', '星河网关连接断开', '星河网关重试上限为十一次。' + notes * 170)
    write(raw, 'tail', '落雪档案保留策略', notes * 160 + '落雪档案保留九年。')
    write(raw, 'deep', '山茶照明设备', '山茶照明设备概述。' + notes * 104 + '备用灯为月白色。')
    write(raw, 'dock', '夜航码头通行时间', '夜航码头入口说明。' + notes * 83 + '十点半封闭。')
    write(raw, 'mill', '木棉风车防护', notes * 150 + '紧急断电按钮在东侧。')
    write(raw, 'lamp', '木棉风车维护', '润滑周期为六个月。' + notes * 110)
    write(raw, 'key', '松鼠邮局密码箱', '密码箱需要两人开启。')
    write(raw, 'van', '松鼠邮局运输车', '运输车使用靛蓝色。')
    write(raw, 'archive', '纸鸢图书室借阅规则', notes * 55 + '每人限取四册。' + notes * 55)
    write(raw, 'greenhouse', '雪松温室停运记录', notes * 70 + '由于玻璃顶破裂，暂停开放。' + notes * 70)
    write(raw, 'pier', '海棠栈桥物资安排', notes * 70 + '救生圈位于灰柜内。' + notes * 70)
    store.sync_index(raw)
    return [
        ('概览青岚泵站各装置', [f'QP{i}' for i in range(6)]),
        ('设计青岚泵站报警和供电装置', ['QP3', 'QP5']),
        ('核实青岚泵站进水编号', ['QP0']),
        ('排查银桥控制器复位故障', ['紫键七秒']),
        ('松塔缓存刷新间隔是多少', ['七十一秒']),
        ('溪谷水位标尺是什么颜色', ['橙色']),
        ('追溯白鹭仓库新旧门锁', ['木钥匙', '铜钥匙']),
        ('实现星河网关重试', ['十一次']),
        ('介绍落雪档案保留策略', ['九年']),
        ('山茶照明设备备用灯什么颜色', ['月白色']),
        ('夜航码头几点关门', ['十点半']),
        ('排查木棉风车紧急断电按钮位置', ['东侧']),
        ('木棉风车润滑周期', ['六个月']),
        ('概括松鼠邮局密码箱和运输车', ['两人开启', '靛蓝色']),
        ('核实松鼠邮局运输车颜色', ['靛蓝色']),
        ('纸鸢图书室能借多少本书', ['四册']),
        ('雪松温室为什么停止营业', ['玻璃顶破裂']),
        ('海棠栈桥装备放在哪儿', ['灰柜']),
    ]


def benchmark(compare_evidence=False, compare_model=False):
    model = os.getenv(cfg.PASSAGE_MODEL_ENV, '')
    if compare_model and not model:
        raise SystemExit(f'Set {cfg.PASSAGE_MODEL_ENV} to a local Ollama embedding model')
    with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {cfg.BGE_DIR_ENV: ''}):
        raw = Path(temp) / 'raw'
        cases = fixture(raw)
        if compare_model:
            padding = '巡检日志存放于值班室。' * 85
            for uid, title, question, evidence in (
                ('gallery', '紫藤展馆访客须知', '紫藤展馆对宠物友好吗', '未系牵引绳的犬只谢绝入内'),
                ('lab', '胡桃实验室参观要求', '胡桃实验室进去要换鞋吗', '来宾须套一次性足套'),
                ('garden', '山杏花园访客安排', '山杏花园能带便当吗', '自备餐食可在草坪享用'),
            ):
                write(raw, uid, title, padding + evidence + '。' + padding)
                cases.append((question, [evidence]))
            store.sync_index(raw)
        print('turns', len(list(raw.glob('*.json'))), 'questions', len(cases))
        for budget in (4500, 800):
            times = {False: [], True: []}
            results = {False: [], True: []}
            for repeat in range(6):
                for query, expected in cases:
                    for dynamic in ([False, True] if repeat % 2 == 0 else [True, False]):
                        start = time.perf_counter()
                        if compare_model:
                            with patch.dict(os.environ, {cfg.PASSAGE_MODEL_ENV: model if dynamic else ''}):
                                picks = store.query_memory(query, raw, max_chars=budget, dynamic=True)
                        elif compare_evidence and not dynamic:
                            # V0.6.3 used only the lexical anchor and head/tail fallback.
                            with patch.object(granularity, '_fallback_focus', return_value=None):
                                picks = store.query_memory(query, raw, max_chars=budget, dynamic=True)
                        else:
                            picks = store.query_memory(query, raw, max_chars=budget, dynamic=dynamic)
                        injection = store.format_injection(picks)
                        elapsed = (time.perf_counter() - start) * 1000
                        if repeat:
                            times[dynamic].append(elapsed)
                            continue
                        size = len(json.dumps(picks, ensure_ascii=False)) if picks else 0
                        hits = sum(key in injection for key in expected)
                        results[dynamic].append((size, len(injection), hits, len(expected)))
            for (query, _), old, new in zip(cases, *results.values()):
                print(query, 'chars/full/hits/total', old, new)
            for dynamic, rows in results.items():
                costs, full, hits, total = zip(*rows)
                samples = sorted(times[dynamic])
                if compare_model:
                    version = 'V0.6.3.1 + model' if dynamic else 'V0.6.3.1 rules'
                else:
                    version = 'V0.6.3.1' if dynamic else 'V0.6.3' if compare_evidence else 'V0.5'
                print(budget, version, 'chars', statistics.mean(costs),
                      'injected', statistics.mean(full), 'hits', sum(hits), '/', sum(total),
                      'complete', sum(h == t for h, t in zip(hits, total)),
                      'over', sum(size > budget for size in costs),
                      'mean/p95 ms', round(statistics.mean(samples), 2),
                      round(samples[math.ceil(.95 * len(samples)) - 1], 2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--compare-evidence', action='store_true')
    mode.add_argument('--compare-model', action='store_true')
    options = parser.parse_args()
    benchmark(options.compare_evidence, options.compare_model)
