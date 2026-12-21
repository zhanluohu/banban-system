# -*- coding: utf-8 -*-
"""price_plan: 把百分比档位落成「这只票的具体价位」(千股千面)。

口径 (必须清楚, 不许含糊):
  - 参考价 ref = 今日收盘 (涨停池 '最新价'); 拿不到 → 所有价位 None, 绝不按 0 或猜一个价
  - 目标价 = ref × (1 + 该票连板档位的历史目标%)
  - 止损价 = ref × (1 + stop_loss_pct)  (-7% → ×0.93)
  - 持有天数来自 sell_plan.sell_day (按连板数分段: lb>=3 → D+5, lb==2 → D+3, lb==1 → D+3)
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import run_all  # noqa: E402


def _cand(code='600000', lb=1):
    return {'code': code, 'name': '测试股', 'lb': lb, 'reasons': ['测试']}


def _meta(code='600000', price=10.0, lb=1, seal=2e8, mv=40.0):
    return {code: {'行业': '软件开发', '今日封单': seal, '连板数': lb,
                   '炸板次数': 0, '换手率': 8.5, '最新价': price}}


def _enrich(c, meta, short='s3_eod_buy'):
    return run_all._enrich_candidate(c, short, '震荡期', zt_meta=meta, sector_counts={'软件开发': 3})


def test_目标价与止损价按参考价换算():
    c = _enrich(_cand(lb=2), _meta(price=10.0, lb=2))
    pp = c['price_plan']
    assert pp['ref_price'] == 10.0
    tg = c['sell_plan']['target_gain_pct']
    assert pp['target_price']['d1'] == round(10.0 * (1 + tg['d1'] / 100.0), 2)
    assert pp['target_price']['d3'] == round(10.0 * (1 + tg['d3'] / 100.0), 2)
    assert pp['stop_price'] == round(10.0 * (1 - 0.07), 2) == 9.3


def test_没有参考价时全部为空_不猜():
    c = _cand(lb=1)
    c2 = run_all._enrich_candidate(c, 's3_eod_buy', '震荡期', zt_meta={}, sector_counts={})
    pp = c2['price_plan']
    assert pp['ref_price'] is None
    assert pp['stop_price'] is None
    assert all(v is None for v in pp['target_price'].values())


def test_持有天数与自然日来自sell_plan():
    c3 = _enrich(_cand(lb=3), _meta(price=12.0, lb=3))
    assert c3['sell_plan']['sell_day'] == 'D+5'
    assert c3['price_plan']['hold_days'] == 5
    assert c3['price_plan']['hold_natural_days'] >= 5

    c1 = _enrich(_cand(lb=1), _meta(price=12.0, lb=1))
    assert c1['sell_plan']['sell_day'] == 'D+3'
    assert c1['price_plan']['hold_days'] == 3


def test_verdict含连板_共振_资金_持有_目标():
    c = _enrich(_cand(lb=2), _meta(price=8.0, lb=2))
    v = c['price_plan']['verdict']
    assert '2板' in v and '持 D+3' in v and '止损 -7%' in v
    assert '共振' in v


def test_原有五件套不被破坏():
    c = _enrich(_cand(lb=2), _meta(price=9.0, lb=2))
    for k in ('buy_reason', 'sell_plan', 'sector_resonance', 'capital_flow',
              'entry_plan', 'trade_viability', 'price_plan'):
        assert k in c, k
    assert c['entry_plan']['entry_price_est'] > 9.0   # 连板溢价 → 估算入场价高于收盘


def test_止损价低于参考价_目标价高于参考价():
    c = _enrich(_cand(lb=1), _meta(price=20.0, lb=1))
    pp = c['price_plan']
    assert pp['stop_price'] < pp['ref_price']
    assert all(v > pp['ref_price'] for v in pp['target_price'].values())

def test_不在涨停池时用实时价兜底():
    c = _cand(code='600658', lb=2)
    c2 = run_all._enrich_candidate(c, 's2_intraday_predict', '震荡期',
                                   zt_meta={}, sector_counts={}, px_map={'600658': 4.42})
    pp = c2['price_plan']
    assert pp['ref_price'] == 4.42
    assert pp['ref_source'] == 'realtime'
    assert '腾讯实时' in pp['ref_basis']
    assert pp['stop_price'] == round(4.42 * 0.93, 2)


def test_涨停池价优先于实时价():
    c = run_all._enrich_candidate(_cand(code='600001', lb=1), 's3_eod_buy', '震荡期',
                                  zt_meta=_meta(code='600001', price=20.0),
                                  sector_counts={}, px_map={'600001': 99.0})
    assert c['price_plan']['ref_price'] == 20.0
    assert c['price_plan']['ref_source'] == 'zt_pool'


def test_换手率字段绝不当作价格():
    # 回归: 旧代码 float(zt['最新价'] or c['to'] or 0) 会把换手率当股价
    c = _cand(code='600002', lb=1)
    c['to'] = 8.5
    c2 = run_all._enrich_candidate(c, 's6_dragon_pullback', '震荡期',
                                   zt_meta={}, sector_counts={}, px_map=None)
    pp = c2['price_plan']
    assert pp['ref_price'] is None
    assert pp['ref_source'] == 'none'
    assert pp['stop_price'] is None
    assert '缺失' in pp['ref_basis']


def test_run函数给enrich传了px_map():
    import inspect
    src = inspect.getsource(run_all.run)
    assert 'px_map=_px_map' in src
    assert 'fetch_realtime' in src
