# -*- coding: utf-8 -*-
"""每日买入清单 build_daily_picks (lessons #87).

守这些事:
  1. 候选只取 PICK_ALLOWED_SHORTS (s8+s10) 合并去重, 最多 3 只, 同行业最多 2 只
  2. 每只票必须给六维理由: 题材 / 交易 / 数据 / 资金 / 公司质地 / 估值与安全线
  3. 目标按个股 ATR14 推 (5%~40%), 持有 1~15 个交易日; ATR 缺失不许编目标
  4. 两档买入窗口: 09:30-10:20 与 14:35-14:53, 都给区间 + 放弃条件
  5. 止损 = clamp(1.5×ATR, 4%, 7%), 并按单笔风险预算给仓位 (单票 ≤6% 硬截断)
  6. ST/退市 不进清单
  7. 止损必须低于买入区间下沿、目标必须高于买入区间上沿 (2026-12-31 盘中矛盾单)
  8. 被判「不买」/没有买入区间的票不占名额, 由后面的票顺位补位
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


def test_清单最多3只且同行业最多2只():
    zt = [_zt(code=f'60000{i}', name=f'票{i}', ind='软件开发', price=10.0 + i) for i in range(6)]
    sv = _sv(s8=[{'code': z['代码'], 'name': z['名称'], 'score': 90 - i}
                 for i, z in enumerate(zt)])
    d = R.build_daily_picks(zt, strategy_vars=sv, sent={'date': '20261221'},
                            atr_map={z['代码']: 4.0 for z in zt})
    assert d['picked'] <= R.DAILY_PICKS_TOP == 3
    inds = [r['industry'] for r in d['rows']]
    assert inds.count('软件开发') <= 2

def test_跨策略合并去重():
    zt = [_zt(code='600001', name='甲')]
    sv = _sv(s8=[{'code': '600001', 'name': '甲', 'score': 80}],
             s10=[{'code': '600001', 'name': '甲', 'score': 70}])
    d = R.build_daily_picks(zt, strategy_vars=sv, sent={'date': '20261221'},
                            atr_map={'600001': 4.0})
    assert d['picked'] == 1
    assert d['rows'][0]['shorts'] == ['s10', 's8']
    assert d['rows'][0]['hits'] >= 1

def test_六维理由齐全():
    zt = [_zt(code='600002', name='乙', price=10.0)]
    sv = _sv(s8=[{'code': '600002', 'name': '乙', 'score': 60}])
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
    sv = _sv(s8=[{'code': '600003', 'name': '丙', 'score': 60}])
    r = R.build_daily_picks(zt, strategy_vars=sv, sent={'date': '20261221'},
                            atr_map={'600003': 4.0})['rows'][0]
    assert r['entry']['a']['window'] == '09:30-10:20'
    assert r['entry']['b']['window'] == '14:35-14:53'
    assert r['entry']['a']['low'] <= r['ref_price'] <= r['entry']['a']['high']
    assert '放弃' in r['entry']['a']['cond']
    assert '不追' in r['entry']['b']['cond']

def test_ATR缺失不进清单也不给目标():
    zt = [_zt(code='600004', name='丁', price=10.0)]
    sv = _sv(s8=[{'code': '600004', 'name': '丁', 'score': 60}])
    d = R.build_daily_picks(zt, strategy_vars=sv, sent={'date': '20261221'})
    # 没 ATR 编不出目标/止损 → 只有买点没有失效价, 不许占名额
    assert d['picked'] == 0 and not d['rows']
    assert d['vetoed_n'] == 1
    assert d['vetoed'][0]['code'] == '600004'
    assert '不给目标' in d['vetoed'][0]['verdict']

def test_ST不进清单():
    zt = [_zt(code='600005', name='*ST某某')]
    sv = _sv(s8=[{'code': '600005', 'name': '*ST某某', 'score': 99}])
    d = R.build_daily_picks(zt, strategy_vars=sv, sent={'date': '20261221'})
    assert d['picked'] == 0 and d['blocked_n'] == 0 and d['vetoed_n'] == 0   # 连打分都不进

def test_无均线数据不下跌破结论():
    zt = [_zt(code='600006', name='庚', price=10.0)]
    sv = _sv(s8=[{'code': '600006', 'name': '庚', 'score': 60}])
    r = R.build_daily_picks(zt, strategy_vars=sv, sent={'date': '20261221'},
                            atr_map={'600006': 4.0})['rows'][0]
    assert '缺均线数据' in r['verdict']
    assert r['entry']['a']['window'] == '09:30-10:20'   # 还是给价格, 只是不判安全线

def test_跌破MA20不给买点区间且不占名额():
    zt = [_zt(code='600007', name='辛', price=10.0)]
    sv = _sv(s8=[{'code': '600007', 'name': '辛', 'score': 60}])
    bars = [{'day': f'2026-12-{i:02d}', 'close': 20.0} for i in range(1, 21)]
    d = R.build_daily_picks(zt, strategy_vars=sv, sent={'date': '20261221'},
                            atr_map={'600007': 4.0}, kline_fn=lambda c: bars)
    assert d['picked'] == 0 and not d['rows']      # 跌破 MA20 不给"买 X~Y", 也不占 top3
    assert d['vetoed_n'] == 1 and '不买' in d['vetoed'][0]['verdict']

def test_打分排序与融合共识():
    zt = [_zt(code='600011', name='戊', price=10.0), _zt(code='600012', name='己', price=11.0, ind='专用设备')]
    sv = _sv(s8=[{'code': '600011', 'name': '戊', 'score': 50},
                 {'code': '600012', 'name': '己', 'score': 50}],
             s10=[{'code': '600012', 'name': '己', 'score': 50}])
    fusion = {'rows': [{'code': '600012', 'name': '己', 'score': 1.2, 'hits': 2,
                        'sources': []},
                       {'code': '600011', 'name': '戊', 'score': 0.6, 'hits': 1,
                        'sources': []}]}
    d = R.build_daily_picks(zt, strategy_vars=sv, fusion=fusion, sent={'date': '20261221'},
                            atr_map={'600011': 4.0, '600012': 4.0})
    assert d['rows'][0]['code'] == '600012'      # 融合分高 + 命中多


def test_跌破MA20不给可买():
    zt = [_zt(code='600061', name='庚', price=10.0)]
    sv = _sv(s8=[{'code': '600061', 'name': '庚', 'score': 60}])
    d = R.build_daily_picks(zt, strategy_vars=sv, sent={'date': '20261221'},
                            atr_map={'600061': 4.0},
                            kline_fn=lambda _c: [{'day': '20261218', 'close': 12.0}] * 20)
    assert d['picked'] == 0 and not d['rows']
    assert d['vetoed'][0]['code'] == '600061'
    assert d['vetoed'][0]['verdict'].startswith('不买')


def test_换手与流通缺失时用实时兜底():
    # 不在涨停池的票 (无 zt_meta) 也要有换手/流通, 不能写 0.0% / None
    zt = []
    sv = _sv(s8=[{'code': '600071', 'name': '辛', 'score': 60}])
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


# ===== 2026-12-31: 条件单自相矛盾 (止损高于买点 / 「不买」占 top3) 的回归 =====

def _closes(v, n=20):
    return [{'day': f'2026-12-{i:02d}', 'close': v} for i in range(1, n + 1)]


def test_回踩票止损按入场价重算不高于买点():
    """002474 榕基软件原值: 现价 7.54 / MA20 5.98 → 买 5.98~6.16, 旧口径止损 7.01 (高于上沿)."""
    zt = [_zt(code='002474', name='榕基软件', price=7.54)]
    sv = _sv(s8=[{'code': '002474', 'name': '榕基软件', 'score': 90}])
    r = R.build_daily_picks(zt, strategy_vars=sv, sent={'date': '20261231'},
                            atr_map={'002474': 5.0},
                            kline_fn=lambda _c: _closes(5.98))['rows'][0]
    a = r['entry']['a']
    assert '等回踩' in r['verdict']
    assert r['stop_price'] < a['low'] < a['high'] < r['target_price']
    # 止损 = 区间下沿×(1−stop_pct); 目标 = 区间上沿×(1+target_pct) —— 与 stop_pct/target_pct 同口径
    assert r['stop_price'] == round(a['low'] * (1 - r['stop_pct'] / 100.0), 2)
    assert r['target_price'] == round(a['high'] * (1 + r['target_pct'] / 100.0), 2)
    assert r['plan']['stop_price'] == r['stop_price']
    assert r['plan']['target_price'] == r['target_price']
    assert r['plan']['steps'][-1]['price'] > a['high']


def test_不买的票不占top3名额后面顺位补位():
    zt = [_zt(code='600100', name='跌破', ind='软件开发', price=10.0),
          _zt(code='600101', name='甲', ind='专用设备', price=10.0),
          _zt(code='600102', name='乙', ind='汽车零部件', price=10.0),
          _zt(code='600103', name='丙', ind='计算机设备', price=10.0)]
    sv = _sv(s8=[{'code': z['代码'], 'name': z['名称'], 'score': s}
                 for z, s in zip(zt, (99, 90, 80, 70))])
    bad, ok = _closes(12.0), _closes(9.9)      # 12 > 现价 10 → 跌破; 9.9 < 10 → 可买
    d = R.build_daily_picks(zt, strategy_vars=sv, sent={'date': '20261231'},
                            atr_map={z['代码']: 4.0 for z in zt},
                            kline_fn=lambda c: bad if c == '600100' else ok)
    assert d['picked'] == R.DAILY_PICKS_TOP == 3       # 第 4 名补进 top3
    assert [r['rank'] for r in d['rows']] == [1, 2, 3]
    assert '600100' not in [r['code'] for r in d['rows']]
    assert d['vetoed_n'] == 1 and d['vetoed'][0]['code'] == '600100'
    assert '不买' in d['vetoed'][0]['verdict']


def test_属性_任意行止损低于买点目标高于买点():
    """属性测试: 任意 daily_picks 行, entry.a 存在 → stop < low 且 target > high; 不买的行不得出现."""
    import random
    rnd = random.Random(20261231)
    for _ in range(120):
        ref = round(rnd.uniform(2.0, 80.0), 2)
        ma = round(ref * rnd.uniform(0.55, 1.45), 2)
        atr = round(rnd.uniform(0.5, 12.0), 2)
        zt = [_zt(code='600200', name='属性票', price=ref)]
        sv = _sv(s8=[{'code': '600200', 'name': '属性票', 'score': 60}])
        d = R.build_daily_picks(zt, strategy_vars=sv, sent={'date': '20261231'},
                                atr_map={'600200': atr},
                                kline_fn=lambda _c, m=ma: _closes(m))
        case = (ref, ma, atr)
        assert d['picked'] == len(d['rows']), case
        for r in d['rows']:
            assert '不买' not in r['verdict'], case            # 不买的票不许出现在清单
            assert (r['entry'] or {}).get('a'), case           # 清单里的票必须给买点
            a = r['entry']['a']
            assert r['stop_price'] < a['low'], (case, r['stop_price'], a)
            assert r['target_price'] > a['high'], (case, r['target_price'], a)
        for v in d['vetoed']:
            assert ('不买' in v['verdict']) or v['verdict'] == '缺 ATR, 不给目标', case


def test_真实JSON的条件单不自相矛盾():
    """线上产物同样守: 止损 < 买点下沿, 目标 > 买点上沿, 且清单里没有「不买」的行."""
    import json
    data = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        'run_all_result.json')
    if not os.path.exists(data):
        return pytest.skip('run_all_result.json 不存在')
    with open(data, encoding='utf-8') as f:
        dp = json.load(f).get('daily_picks') or {}
    rows = dp.get('rows') or []
    if not rows:
        return pytest.skip('当前 JSON 没有 daily_picks.rows')
    for r in rows:
        assert '不买' not in (r.get('verdict') or ''), r.get('code')
        a = (r.get('entry') or {}).get('a')
        if not a:
            continue
        assert r['stop_price'] < a['low'], (r['code'], r['stop_price'], a['low'])
        assert r['target_price'] > a['high'], (r['code'], r['target_price'], a['high'])
