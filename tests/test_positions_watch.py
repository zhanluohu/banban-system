#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""持仓盯盘回归 (tools/positions_watch) —— 不联网, 用注入的行情/涨停池。"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'tools'))

import positions_watch as PW  # noqa: E402


def _write(tmp_path, holdings):
    p = tmp_path / 'holdings.json'
    p.write_text(json.dumps({'holdings': holdings}, ensure_ascii=False), encoding='utf-8')
    return str(p)


def _zt(pool):
    return lambda: {'pool': pool, 'count': len(pool), 'fresh': True}


def test_炸板未回封_清仓(tmp_path):
    path = _write(tmp_path, [{'code': '600001', 'name': 'A', 'cost': 10.0, 'industry': '电池'}])
    # 炸板未回封的票不在涨停池, 只在炸板池 (真实口径)
    r = PW.analyze(path,
                   quote_fn=lambda codes: {'600001': {'pct': 5.0, 'price': 10.5}},
                   zt_fn=_zt([]),
                   zb_fn=lambda: {'pool': [{'代码': '600001'}]})
    h = r['holdings'][0]
    assert h['status'] == 'open' and h['clear'] is True
    assert any('炸板未回封' in a for a in h['actions'])


def test_涨停封死_不动(tmp_path):
    path = _write(tmp_path, [{'code': '600002', 'name': 'B', 'industry': '电池'}])
    r = PW.analyze(path,
                   quote_fn=lambda codes: {'600002': {'pct': 10.0, 'price': 11.0}},
                   zt_fn=_zt([{'代码': '600002', '行业': '电池', '炸板次数': 0, '连板数': 2,
                               '流通市值': 5e9, '今日封单': 1.5e8}]))
    h = r['holdings'][0]
    assert h['is_limit_up'] and h['clear'] is False
    assert '涨停封死 → 不动' in h['actions']
    assert h['seal_pct'] and h['seal_pct'] > 0


def test_断板且板块无梯队_清仓(tmp_path):
    path = _write(tmp_path, [{'code': '600003', 'name': 'C', 'industry': '冷门',
                              'yesterday_zt': True}])
    r = PW.analyze(path,
                   quote_fn=lambda codes: {'600003': {'pct': 1.0, 'price': 10.1}},
                   zt_fn=_zt([]))
    h = r['holdings'][0]
    assert h['clear'] is True
    assert any('断板' in a for a in h['actions'])


def test_断板但板块有梯队_不清仓(tmp_path):
    pool = [{'代码': f'60010{i}', '行业': '机器人', '炸板次数': 0, '连板数': 3}
            for i in range(5)]
    path = _write(tmp_path, [{'code': '600004', 'name': 'D', 'industry': '机器人',
                              'yesterday_zt': True}])
    r = PW.analyze(path,
                   quote_fn=lambda codes: {'600004': {'pct': 2.0, 'price': 10.2}},
                   zt_fn=_zt(pool))
    h = r['holdings'][0]
    assert h['clear'] is False and h['tier']['zt_count'] == 5


def test_封单腰斩_提示减仓(tmp_path):
    path = _write(tmp_path, [{'code': '600005', 'name': 'E', 'industry': '电池',
                              'yesterday_seal': 2e8}])
    r = PW.analyze(path,
                   quote_fn=lambda codes: {'600005': {'pct': 10.0, 'price': 11.0}},
                   zt_fn=_zt([{'代码': '600005', '行业': '电池', '炸板次数': 0, '连板数': 1,
                               '流通市值': 5e9, '今日封单': 0.5e8}]))
    assert any('腰斩' in a for a in r['holdings'][0]['actions'])


def test_无行情_标unknown(tmp_path):
    path = _write(tmp_path, [{'code': '600006', 'name': 'F'}])
    r = PW.analyze(path, quote_fn=lambda codes: {}, zt_fn=_zt([]))
    h = r['holdings'][0]
    assert h['status'] == 'unknown' and r['summary']['unknown'] == 1


def test_持仓文件缺失_不抛异常(tmp_path):
    r = PW.analyze(str(tmp_path / 'nope.json'), quote_fn=lambda c: {}, zt_fn=_zt([]))
    assert r['summary']['n'] == 0 and r['errors']
