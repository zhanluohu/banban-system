#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""分时确认回归 (strategies/minute_confirm) —— 不联网, 用假 bar 覆盖三种结论。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import strategies.minute_confirm as MC  # noqa: E402


def _bars(seq, day='2026-12-31'):
    """seq: [(close, volume)] → 5 分钟 bar 列表 (high/low 由 close 派生)。"""
    out = []
    for i, (c, v) in enumerate(seq):
        hh = c * 1.002
        ll = c * 0.998
        out.append({'day': f'{day} {9 + (i * 5) // 60:02d}:{(30 + i * 5) % 60:02d}:00',
                    'open': c, 'high': hh, 'low': ll, 'close': c, 'volume': v})
    return out


def _patch(bars):
    def _fake(code, scale=5, datalen=96, use_cache=True):
        return bars
    return _fake


def test_放量拉升站上均价线_通过(monkeypatch):
    seq = [(10.0, 1000)] * 8 + [(10.1, 1000), (10.4, 4000), (10.5, 1500), (10.55, 1200)]
    monkeypatch.setattr(MC.mk, 'fetch_minute_kline', _patch(_bars(seq)))
    r = MC.confirm('600000')
    assert r['status'] == '通过', r
    assert [c['pass'] for c in r['checks']] == [True, True, True]


def test_跌破均价线_不合格(monkeypatch):
    seq = [(10.0, 1000)] * 8 + [(9.6, 1200), (9.5, 1000), (9.4, 900)]
    monkeypatch.setattr(MC.mk, 'fetch_minute_kline', _patch(_bars(seq)))
    r = MC.confirm('600000')
    assert r['status'] == '不合格'
    assert r['checks'][0]['pass'] is False


def test_站在均价线但没放量_观察(monkeypatch):
    seq = [(10.0, 1000)] * 10 + [(10.02, 1000), (10.03, 1000)]
    monkeypatch.setattr(MC.mk, 'fetch_minute_kline', _patch(_bars(seq)))
    r = MC.confirm('600000')
    assert r['status'] == '观察'
    assert r['checks'][1]['pass'] is False


def test_数据不足_未知(monkeypatch):
    monkeypatch.setattr(MC.mk, 'fetch_minute_kline', _patch([]))
    r = MC.confirm('600000')
    assert r['status'] == '未知' and not r['checks']


def test_不抛异常且不改配置():
    cfg = {'scale': 5}
    before = dict(MC.DEFAULT)
    MC.confirm('600000', cfg, use_cache=False)     # 真实网络失败也应优雅降级
    assert MC.DEFAULT == before
    assert cfg == {'scale': 5}
