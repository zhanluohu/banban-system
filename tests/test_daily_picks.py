# -*- coding: utf-8 -*-
"""每日买入清单 build_daily_picks (lessons #87).

守这些事:
  1. 全部策略候选合并去重, 最多 5 只, 同行业最多 2 只
  2. 每只票必须给六维理由: 题材 / 交易 / 数据 / 资金 / 公司质地 / 估值与安全线
  3. 目标按个股 ATR14 推 (5%~40%), 持有 1~15 个交易日; ATR 缺失不许编目标
  4. 两档买入窗口: 09:30-10:20 与 14:35-14:53, 都给区间 + 放弃条件
  5. 止损 = clamp(1.5×ATR, 4%, 7%), 并按单笔风险预算给仓位 (单票 ≤6% 硬截断)
  6. ST/退市 不进清单
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import run_all as R


def _zt(code='600001', name='甲', ind='软件开发', lb=1, zbc=0, to=8.0,
        seal='10:00:00', mv_yi=40.0, seal_fund=2e8, price=10.0):
    return {'代码': code, '名称': name, '行业': ind, '连板数': lb, '炸板次数': zbc,
            '换手率': to, '首次封板时间': seal, '流通市值': mv_yi * 1e8,
            '今日封单': seal_fund, '最新价': price, '成交额': 2e8}


def _sv(**kw):
    """构造 strategy_vars: 默认只放 s1."""
    sv = {}
    for k, v in kw.items():
        sv[k] = v
    return sv


def test_目标与止损按ATR推():
    p = R._horizon_plan(5.0, 10.0)
    assert p['hold_days'] == 2                     # ceil((5/4.5)^2)=2
    assert p['target_pct'] == round(0.9 * 5.0 * (2 ** 0.5), 1)   # 目标与 hold_days 自洽 ≈6.4
    assert 5.0 <= p['target_pct'] <= 10.0
    assert p['stop_pct'] == 7.0                    # 1.5*5=7.5 → 铁律上限 7%
    assert abs(p['stop_price'] - 9.30) < 0.01
    assert len(p['steps']) == 5

def test_低ATR持有拉长且目标不低于5():
    p = R._horizon_plan(1.5, 10.0)
    assert p['hold_days'] == 14                    # ceil((5/1.35)^2)=14
    assert p['target_pct'] >= R.DAILY_TARGET_MIN
    assert p['stop_pct'] == 4.0                    # clamp 下限

def test_高ATR目标与止损封顶():
    p = R._horizon_plan(12.0, 10.0)
    assert p['hold_days'] == 1
    assert p['target_pct'] == round(0.9 * 12.0, 1)  # hold_days=1 → 10.8
    assert p['stop_pct'] == R.DAILY_STOP_MAX == 7.0  # 铁律 -7% 上限
    p2 = R._horizon_plan(60.0, 10.0)
    assert p2['target_pct'] == R.DAILY_TARGET_MAX
    assert p2['stop_pct'] == 7.0

def test_目标持有止损口径自洽且止损不超7():
    import math
    for atr in (0.5, 0.8, 1.5, 2.0, 3.0, 4.0, 5.0, 6.0, 8.0, 10.0, 12.0, 20.0, 60.0):
        p = R._horizon_plan(atr, 10.0)
        assert p is not None, atr
        assert 1 <= p['hold_days'] <= R.DAILY_HOLD_MAX, atr
        expect = max(R.DAILY_TARGET_MIN,
                     min(R.DAILY_TARGET_MAX, 0.9 * atr * math.sqrt(p['hold_days'])))
        assert p['target_pct'] == round(expect, 1), atr
        assert R.DAILY_STOP_MIN <= p['stop_pct'] <= R.DAILY_STOP_MAX == 7.0, atr

def test_ATR缺失不给目标():
    assert R._horizon_plan(None, 10.0) is None
    assert R._horizon_plan(0, 10.0) is None


def test_估值相对行业():
    low = R._valuation({'pe': 20, 'pb': 2, 'roe': 12}, {'pe': 40})
    assert low['low'] is True and '低估' in low['level']
    high = R._valuation({'pe': 60, 'pb': 5, 'roe': 12}, {'pe': 40})
    assert high['low'] is False and '偏高' in high['level']
    loss = R._valuation({'pe': -8, 'pb': 3, 'roe': -2}, None)
    assert loss['level'] == '亏损' and loss['low'] is False
    nodata = R._valuation({}, None)
    assert nodata['level'] == '无数据'

def test_行业名对齐():
    ind = {'IT服务': {'pe': 55.0}, '软件开发': {'pe': 80.0}}
    row, name = R._match_industry_pe('IT服务Ⅱ', ind)
    assert name == 'IT服务' and row['pe'] == 55.0
    assert R._match_industry_pe('不存在行业', ind) == (None, '')


def test_安全线():
    s = R._safe_line(10.0, [9.5] * 20, 3.0)
    assert s['above'] is True and s['ma20'] == 9.5
    assert '安全区' in s['verdict']
    bad = R._safe_line(10.0, [11.0] * 20, 3.0)
    assert bad['above'] is False and '跌破' in bad['verdict']
    far = R._safe_line(12.0, [9.5] * 20, 3.0)
    assert '追高' in far['verdict']
    assert R._safe_line(10.0, [], 3.0)['verdict'] == '无均线数据'


def test_清单最多5只且同行业最多2只():
    zt = [_zt(code=f'60000{i}', name=f'票{i}', ind='软件开发', price=10.0 + i) for i in range(6)]
    sv = _sv(s1=[{'code': z['代码'], 'name': z['名称'], 'score': 90 - i}
                 for i, z in enumerate(zt)])
    d = R.build_daily_picks(zt, strategy_vars=sv, sent={'date': '20261221'})
    assert d['picked'] <= 5
    inds = [r['industry'] for r in d['rows']]
    assert inds.count('软件开发') <= 2

def test_跨策略合并去重():
    zt = [_zt(code='600001', name='甲')]
    sv = _sv(s1=[{'code': '600001', 'name': '甲', 'score': 80}],
             s3=[{'code': '600001', 'name': '甲', 'score': 70}])
    d = R.build_daily_picks(zt, strategy_vars=sv, sent={'date': '20261221'})
    assert d['picked'] == 1
    assert d['rows'][0]['shorts'] == ['s1', 's3']
    assert d['rows'][0]['hits'] >= 1

def test_六维理由齐全():
    zt = [_zt(code='600002', name='乙', price=10.0)]
    sv = _sv(s1=[{'code': '600002', 'name': '乙', 'score': 60}])
    d = R.build_daily_picks(zt, strategy_vars=sv, sent={'date': '20261221'},
                            atr_map={'600002': 5.0},
                            fund_map={'600002': {'pe': 20, 'pb': 2, 'roe': 12,
                                                'list_date': '20100101',
                                                'net_inflow_yi': 0.5,
                                                'net_inflow_pct': 3.2,
                                                'total_mv_yi': 80}},
                            ind_pe={'软件开发': {'pe': 40}})
    r = d['rows'][0]
    for k in ('题材', '交易', '数据', '资金', '公司质地', '估值与安全线'):
        assert k in r['reasons'], k
    assert '低估' in r['reasons']['估值与安全线']
    assert r['plan']['target_pct'] >= R.DAILY_TARGET_MIN
    assert 1 <= r['plan']['hold_days'] <= R.DAILY_HOLD_MAX
    assert r['target_price'] > r['ref_price'] > r['stop_price']
    assert r['risk_parity_pos_pct'] and r['risk_parity_pos_pct'] <= R.DAILY_POS_MAX == 6.0
    assert d['position_limits']['max_single_pct'] == 6.0
    assert d['position_limits']['max_total_pct'] == 30.0
    assert d['position_limits']['max_single_pct'] * d['top_n'] <= d['position_limits']['max_total_pct']

def test_两档买入窗口带放弃条件():
    zt = [_zt(code='600003', name='丙', price=10.0)]
    sv = _sv(s1=[{'code': '600003', 'name': '丙', 'score': 60}])
    r = R.build_daily_picks(zt, strategy_vars=sv, sent={'date': '20261221'},
                            atr_map={'600003': 4.0})['rows'][0]
    assert r['entry']['a']['window'] == '09:30-10:20'
    assert r['entry']['b']['window'] == '14:35-14:53'
    assert r['entry']['a']['low'] <= r['ref_price'] <= r['entry']['a']['high']
    assert '放弃' in r['entry']['a']['cond']
    assert '不追' in r['entry']['b']['cond']

def test_ATR缺失标注不给目标():
    zt = [_zt(code='600004', name='丁', price=10.0)]
    sv = _sv(s1=[{'code': '600004', 'name': '丁', 'score': 60}])
    r = R.build_daily_picks(zt, strategy_vars=sv, sent={'date': '20261221'})['rows'][0]
    assert r['plan'] is None and r['target_price'] is None
    assert '不给目标' in r['verdict']

def test_ST不进清单():
    zt = [_zt(code='600005', name='*ST某某')]
    sv = _sv(s1=[{'code': '600005', 'name': '*ST某某', 'score': 99}])
    assert R.build_daily_picks(zt, strategy_vars=sv, sent={'date': '20261221'})['picked'] == 0

def test_无均线数据不下跌破结论():
    zt = [_zt(code='600006', name='庚', price=10.0)]
    sv = _sv(s1=[{'code': '600006', 'name': '庚', 'score': 60}])
    r = R.build_daily_picks(zt, strategy_vars=sv, sent={'date': '20261221'},
                            atr_map={'600006': 4.0})['rows'][0]
    assert '缺均线数据' in r['verdict']
    assert r['entry']['a']['window'] == '09:30-10:20'   # 还是给价格, 只是不判安全线

def test_跌破MA20不给买点区间():
    zt = [_zt(code='600007', name='辛', price=10.0)]
    sv = _sv(s1=[{'code': '600007', 'name': '辛', 'score': 60}])
    bars = [{'day': f'2026-12-{i:02d}', 'close': 20.0} for i in range(1, 21)]
    r = R.build_daily_picks(zt, strategy_vars=sv, sent={'date': '20261221'},
                            atr_map={'600007': 4.0}, kline_fn=lambda c: bars)['rows'][0]
    assert '不买' in r['verdict']
    assert not r['entry']          # 跌破 MA20 就不该给"买 X~Y"

def test_打分排序与融合共识():
    zt = [_zt(code='600011', name='戊', price=10.0), _zt(code='600012', name='己', price=11.0, ind='专用设备')]
    sv = _sv(s1=[{'code': '600011', 'name': '戊', 'score': 50}],
             s3=[{'code': '600012', 'name': '己', 'score': 50}],
             s8=[{'code': '600012', 'name': '己', 'score': 50}])
    fusion = {'rows': [{'code': '600012', 'name': '己', 'score': 1.2, 'hits': 2,
                        'sources': []},
                       {'code': '600011', 'name': '戊', 'score': 0.6, 'hits': 1,
                        'sources': []}]}
    d = R.build_daily_picks(zt, strategy_vars=sv, fusion=fusion, sent={'date': '20261221'})
    assert d['rows'][0]['code'] == '600012'      # 融合分高 + 命中多


def test_跌破MA20不给可买():
    zt = [_zt(code='600061', name='庚', price=10.0)]
    sv = _sv(s1=[{'code': '600061', 'name': '庚', 'score': 60}])
    closes = [12.0] * 20          # MA20 高于现价 → 跌破
    r = R.build_daily_picks(zt, strategy_vars=sv, sent={'date': '20261221'},
                            atr_map={'600061': 4.0},
                            kline_fn=lambda _c: [{'day': '20261218', 'close': 12.0}] * 20)['rows'][0]
    assert '跌破' in r['safe_line']['verdict']
    assert r['verdict'].startswith('不买')


def test_换手与流通缺失时用实时兜底():
    # 不在涨停池的票 (无 zt_meta) 也要有换手/流通, 不能写 0.0% / None
    zt = []
    sv = _sv(s1=[{'code': '600071', 'name': '辛', 'score': 60}])
    rt = {'600071': {'price': 10.0, 'turnover': 6.5, 'float_mv': 88.0, 'total_mv': 120.0}}
    d = R.build_daily_picks(zt, rt_map=rt, strategy_vars=sv, sent={'date': '20261221'},
                            atr_map={'600071': 4.0},
                            fund_map={'600071': {'pe': 25, 'pb': 2, 'roe': 10,
                                                'float_mv_yi': 66.0}})
    r = d['rows'][0]
    assert '6.5%' in r['reasons']['交易']
    assert '66.0 亿' in r['reasons']['数据']
    assert r['quality'] == 'good'


def test_run接线并写daily_picks():
    src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            'run_all.py'), encoding='utf-8').read()
    assert "out['daily_picks'] = daily" in src
    assert 'fetch_fundamentals(_pick_codes)' in src
    assert 'build_daily_picks(' in src


def test_页面渲染冒烟_node():
    """用真实 JSON 跑 renderPicks (面板/六维/两档窗口/免责都在)."""
    import json
    import shutil
    import subprocess
    node = shutil.which('node')
    if not node:
        return pytest.skip('无 node')
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    page = os.path.join(root, 'pages', 'index.html')
    data = os.path.join(root, 'run_all_result.json')
    if not os.path.exists(data):
        return pytest.skip('run_all_result.json 不存在')
    with open(data, encoding='utf-8') as f:
        if not (json.load(f).get('daily_picks') or {}).get('rows'):
            return pytest.skip('当前 JSON 没有 daily_picks')
    r = subprocess.run([node, os.path.join(root, 'tests', 'picks_smoke.js'), page, data],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
