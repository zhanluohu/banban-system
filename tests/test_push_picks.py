# -*- coding: utf-8 -*-
"""收盘后"明日清单"推送 tools/push_picks.py (lessons #87).

守这些事:
  1. 每只票必须出现: 名称/代码/参考价/持有/目标/止损/仓位 + A/B 两档买点
  2. 六维理由都在 (题材/交易/数据/资金/公司质地/估值与安全线)
  3. 没有清单时要说"空仓也是一种操作", 不许编票
  4. 买点为空的票 (跌破 MA20) 不许出现"买 X~Y"
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tools import push_picks as PP  # noqa: E402


def _row(**kw):
    r = {'rank': 1, 'code': '600001', 'name': '甲', 'industry': '软件开发',
         'ref_price': 10.0, 'quality': 'ok', 'shorts': ['s1', 's4'], 'hits': 2,
         'verdict': '可买 (按窗口价)',
         'entry': {'a': {'window': '09:30-10:20', 'low': 10.0, 'high': 10.3, 'cond': '不支持高开'},
                   'b': {'window': '14:35-14:53', 'low': 9.8, 'high': 10.5, 'cond': '涨>7% 不追'}},
         'plan': {'hold_days': 3, 'target_pct': 11.4, 'stop_pct': 4.9},
         'target_price': 11.14, 'stop_price': 9.51, 'risk_parity_pos_pct': 20.4,
         'reasons': {k: f'{k}理由' for k in PP.DIMS}}
    r.update(kw)
    return r


def test_整份清单包含七要素():
    text = PP.render({'daily_picks': {'date': '20261221', 'rows': [_row()]}})
    for must in ('甲', '600001', '10.00', '目标', '止损', '仓位', '09:30-10:20', '14:35-14:53'):
        assert must in text
    for k in PP.DIMS:
        assert f'{k}理由' in text
    assert '不是承诺' in text


def test_空清单说不买():
    text = PP.render({'daily_picks': {'rows': []}})
    assert '空仓也是一种操作' in text
    assert '##' not in text        # 不许出现票


def test_无买点的票不出现买区间():
    row = _row(verdict='不买 (已跌破 MA20)', entry={})
    text = PP.render({'daily_picks': {'rows': [row]}})
    assert '买 —~—' not in text
    assert '不买 (已跌破 MA20)' in text


def test_缺字段不炸():
    text = PP.render({'daily_picks': {'rows': [{'code': '600002', 'name': '乙'}]}})
    assert '乙' in text
