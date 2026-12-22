# -*- coding: utf-8 -*-
"""千股千面: 每票用自己的 ATR14 定 目标 / 止损 / 持有周期 (lessons #84)。

守这些事:
  1. ATR% 算法 (真实波幅均值 ÷ 最新价), 数据不足返回 None, 不猜
  2. per_stock_plan: ATR 越大 → 持有越短、止损越宽; ATR 越小 → 持有越长、止损越窄
  3. 同一批候选里两只票必须给出不同的目标/止损/周期 (这就是"千股千面")
  4. 接入 _enrich_candidate 后: sell_plan.target_basis='atr14', 原连板档位留在 hist_* 里可追溯
  5. ATR 缺失 → 退回连板档位并标 lb_bucket, 绝不假装是个股价位
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import run_all  # noqa: E402


def _bars(prices, start_day=1):
    """构造日K: 用给定收盘序列 + 固定 1% 振幅. day 从 2026-11-01 起顺延."""
    import datetime
    out = []
    d0 = datetime.date(2026, 10, 1)
    for i, p in enumerate(prices):
        day = (d0 + datetime.timedelta(days=i)).isoformat()
        out.append({'day': day, 'open': p, 'high': round(p * 1.005, 2),
                    'low': round(p * 0.995, 2), 'close': p})
    return out


def test_atr_算法_恒定波幅():
    # 每根 high/low 相对前收 ±5% → TR 恒为约 10% 的价位差; ATR 应为 ~该值
    prices = [10.0] * 20
    bars = []
    import datetime
    d0 = datetime.date(2026, 10, 1)
    for i, p in enumerate(prices):
        bars.append({'day': (d0 + datetime.timedelta(days=i)).isoformat(),
                     'open': p, 'high': p * 1.10, 'low': p * 0.90, 'close': p})
    atr = run_all.atr_pct_from_bars(bars, today='2026-12-21', price=10.0, window=14)
    assert atr is not None
    # 13 根 TR = high-low = 2.0; 今日补的那根 high=low=close=price → TR=0
    # → ATR = 13×2/14 = 1.857, /10 = 18.57%
    assert 18.0 <= atr <= 19.0


def test_atr_数据不足返回None():
    bars = _bars([10.0] * 5)
    assert run_all.atr_pct_from_bars(bars, today='2026-12-21', price=10.0) is None
    assert run_all.atr_pct_from_bars([], today='2026-12-21', price=10.0) is None
    assert run_all.atr_pct_from_bars(None) is None


def test_atr_丢掉今日未完成根():
    bars = _bars([10.0] * 20)
    # 最后一根 day == today → 应被丢弃, 用 price 补今日
    bars[-1]['day'] = '2026-12-21'
    atr = run_all.atr_pct_from_bars(bars, today='2026-12-21', price=11.0, window=14)
    assert atr is not None and atr > 0


def test_per_stock_plan_高波动短周期宽止损():
    hot = run_all.per_stock_plan(8.0, 1)
    cold = run_all.per_stock_plan(2.0, 1)
    assert hot['hold_days'] < cold['hold_days']
    assert hot['stop_loss_pct'] < cold['stop_loss_pct']          # 更负 = 更宽
    assert hot['target_gain_pct']['d3'] > cold['target_gain_pct']['d3']


def test_per_stock_plan_止损被夹在4到10():
    for atr in (0.5, 1.0, 20.0):
        p = run_all.per_stock_plan(atr, 1)
        assert -10.0 <= p['stop_loss_pct'] <= -4.0


def test_per_stock_plan_持有周期被夹在1到5():
    for atr in (0.5, 2.0, 5.0, 12.0):
        p = run_all.per_stock_plan(atr, 3)
        assert 1 <= p['hold_days'] <= 5


def test_per_stock_plan_无效输入返回None():
    for bad in (None, 0, -3, 'abc'):
        assert run_all.per_stock_plan(bad, 1) is None


def test_两只票必须给出不同参数():
    a = run_all.per_stock_plan(3.2, 1)
    b = run_all.per_stock_plan(7.6, 1)
    assert (a['hold_days'], a['stop_loss_pct'], a['target_gain_pct']['d3']) != \
           (b['hold_days'], b['stop_loss_pct'], b['target_gain_pct']['d3'])


def _cand(code='600000', lb=1):
    return {'code': code, 'name': '测试股', 'lb': lb, 'reasons': ['测试']}


def test_enrich用ATR覆盖档位并保留历史():
    meta = {'600000': {'行业': '软件开发', '今日封单': 2e8, '连板数': 1,
                       '炸板次数': 0, '换手率': 8.5, '最新价': 10.0}}
    c = run_all._enrich_candidate(_cand(lb=1), 's3_eod_buy', '震荡期',
                                  zt_meta=meta, sector_counts={}, atr_pct=6.0)
    sp = c['sell_plan']
    expect = run_all.per_stock_plan(6.0, 1)
    assert sp['target_basis'] == 'atr14'
    assert sp['atr_pct'] == 6.0
    assert sp['stop_loss_pct'] == expect['stop_loss_pct']
    assert sp['target_gain_pct'] == expect['target_gain_pct']
    assert sp['sell_day'] == f"D+{expect['hold_days']}"
    # 原连板档位必须留档, 可追溯
    assert sp['hist_target_gain_pct'] and sp['hist_sell_day'] == 'D+3'
    # price_plan 跟着 ATR 走
    assert c['price_plan']['basis'] == 'atr14'
    assert c['price_plan']['hold_days'] == expect['hold_days']
    assert c['price_plan']['stop_price'] == round(10.0 * (1 + expect['stop_loss_pct'] / 100.0), 2)
    # 口径同步: trade_viability.stop_loss_pct 必须跟 sell_plan 一致, 不留固定 -7
    assert c['trade_viability']['stop_loss_pct'] == expect['stop_loss_pct']


def test_ATR缺失退回连板档位并标注():
    meta = {'600000': {'行业': '软件开发', '今日封单': 2e8, '连板数': 1,
                       '炸板次数': 0, '换手率': 8.5, '最新价': 10.0}}
    c = run_all._enrich_candidate(_cand(lb=1), 's3_eod_buy', '震荡期',
                                  zt_meta=meta, sector_counts={}, atr_pct=None)
    sp = c['sell_plan']
    assert sp['target_basis'] == 'lb_bucket'
    assert sp['atr_pct'] is None
    assert sp['stop_loss_pct'] == -7
    assert c['price_plan']['basis'] == 'lb_bucket'
    assert '连板历史档位' in c['price_plan']['note']
    assert c['trade_viability']['stop_loss_pct'] == -7


def test_run里算ATR并传给enrich():
    import inspect
    src = inspect.getsource(run_all.run)
    assert 'atr_pct_from_bars' in src
    assert 'atr_pct=_atr_map.get' in src


def test_ATR真实数据可用():
    """联网取一只票的日K算 ATR; 取不到就 skip, 不伪造."""
    try:
        bars = run_all.fetch_sina_kline('600519', 40)
    except Exception:
        pytest.skip('新浪日K不可达')
    if not bars:
        pytest.skip('新浪日K返回空')
    atr = run_all.atr_pct_from_bars(bars, price=float(bars[-1]['close']))
    assert atr is None or 0.3 <= atr <= 20.0
