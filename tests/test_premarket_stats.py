#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""盘前速览 + 周度统计 (2027-01-01 用户体系) 的最小回归测试。

守住三件事:
  1) 盘前速览只读不改 (不碰门槛/仓位), 四个检查项都在
  2) 解禁/问询 是硬雷 (命中即剔), 减持/业绩预警 只标记不拦
  3) trade_stats 只对已回填行取分母, pending 不算 0 也不算亏
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'tools'))

import run_all as R            # noqa: E402
import trade_stats as TS       # noqa: E402


def test_盘前速览四项齐全():
    sent = {'phase': '震荡期', 'market_gate': {'metrics': {'loss_effect_avg_pct': 1.9,
                                                          'loss_effect_n': 25}}}
    pre = R.build_premarket_check({'decision': 'open', 'label': '✅ 放开'}, sent,
                                  {'blocked': [{'code': '000001', 'name': '甲',
                                                'level': '解禁/问询'}]})
    keys = [i['key'] for i in pre['items']]
    assert keys == ['隔夜外围', '昨日涨停今日溢价', '解禁/问询名单', '仓位上限']
    assert pre['pos_cap_pct'] == R.RULES['情绪仓位']['震荡期']
    assert pre['news_veto'] == [{'code': '000001', 'name': '甲'}]
    assert pre['loss_effect_n'] == 25


def test_盘前速览不写规则():
    before = json.dumps(R.RULES, ensure_ascii=False, sort_keys=True)
    R.build_premarket_check({'decision': 'open'}, {'phase': '主升期'}, {'blocked': []})
    assert before == json.dumps(R.RULES, ensure_ascii=False, sort_keys=True)


def test_解禁问询是硬雷():
    assert '解禁' in R.PREMARKET_VETO_TAGS
    assert '监管问询' in R.PREMARKET_VETO_TAGS
    assert '减持' not in R.PREMARKET_VETO_TAGS      # 太常见, 只标记


def test_统计只算已回填行():
    track = [
        {'date': '20261230', 'code': '000001', 'name': 'A', 'kind': 'pick',
         'level': '通过', 'next_pct': 6.0},
        {'date': '20261230', 'code': '000002', 'name': 'B', 'kind': 'pick',
         'level': '通过', 'next_pct': -3.0},
        {'date': '20261230', 'code': '000003', 'name': 'C', 'kind': 'pick',
         'level': '通过', 'next_pct': None},          # 待回填: 不进分母
        {'date': '20261230', 'code': '000004', 'name': 'D', 'kind': 'blocked',
         'level': '硬过滤', 'next_pct': 8.0},         # 误杀
    ]
    sig = [{'date': '20261230', 'code': '000001', 'strategies': ['s8']},
           {'date': '20261230', 'code': '000002', 'strategies': ['s8', 's9']}]
    s = TS.stats(track_rows=track, signal_rows=sig, weeks=None)
    assert s['picks']['n'] == 2 and s['picks']['pending'] == 1
    assert s['picks']['win_rate'] == 50.0
    assert s['picks']['avg_pct'] == 1.5
    assert s['by_strategy']['s8']['n'] == 2
    assert s['by_block_level']['硬过滤']['mis_kill_rate'] == 100.0
    assert s['mis_kill'] and s['mis_kill'][0]['code'] == '000004'


def test_统计容忍空文件():
    s = TS.stats(track_rows=[], signal_rows=[])
    assert s['picks']['n'] == 0 and s['blocked']['n'] == 0
