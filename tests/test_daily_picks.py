# -*- coding: utf-8 -*-
"""每日买入清单 build_daily_picks (lessons #87 / 2027-01-01 五部分改造).

守这些事:
  1. 候选只来自用户保留的 S6/S8/S9, 合并去重; 最多 3 只, 同行业最多 2 只
  2. 总开关 (RULES['总开关']) 判 halt → 直接 0 只 (最高优先级)
  3. 打板硬过滤: 次新 / 流通市值 / 换手 / 成交额 / 炸板次数 → 剔除并留档
  4. 主线校验: 所属板块当日涨停 <4 只 → 剔除
  5. 每只票必须给六维理由 + 两档买入窗口 + 分级出场 (硬止损/时间止损/分批/竞价复核)
  6. ATR 缺失不许编目标; ST/退市 不进清单
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import run_all as R

SENT = {'date': '20261221', 'blow_up_true_rate': 30.0, 'max_board': 5,
        'phase': '回暖期', 'limit_up_count': 80}
GATE_OPEN = {'decision': 'open', 'top_n': 3, 'hits': 0, 'label': '✅ 放开',
             'sentiment_score': 70.0, 'checks': [], 'reasons': []}
GATE_HALT = {'decision': 'halt', 'top_n': 0, 'hits': 3, 'label': '⛔ 空仓',
             'sentiment_score': 5.0, 'checks': [], 'reasons': ['冰点']}
WIDE = {'软件开发': 6, '专用设备': 5, 'IT服务': 6}


class _DragonMap(dict):
    """任何代码都返回同一份龙一打分 (测试替身, 让投委会题材席有数据可投)."""

    def __bool__(self):
        return True          # 空 dict 会被 `dragon_map or {}` 判成假 → 必须显式 True

    def get(self, k, d=None):
        if not k:
            return d
        return {'role': '龙一', 'total': 90, 'capacity': 80, 'chip': 80, 'control': 80,
                'zt_count': 6, 'theme': '软件开发', 'level': 'L2', 'target_height': '5板'}


def _zt(code='600001', name='甲', ind='软件开发', lb=1, zbc=0, to=8.0,
        seal='10:00:00', mv_yi=40.0, seal_fund=2e8, price=10.0, amount=2e8):
    return {'代码': code, '名称': name, '行业': ind, '连板数': lb, '炸板次数': zbc,
            '换手率': to, '首次封板时间': seal, '流通市值': mv_yi * 1e8,
            '今日封单': seal_fund, '最新价': price, '成交额': amount}


def _fund(**kw):
    base = {'pe': 20, 'pb': 2, 'roe': 12, 'list_date': '20100101',
            'net_inflow_yi': 0.5, 'net_inflow_pct': 3.2, 'total_mv_yi': 80}
    base.update(kw)
    return base


def _pick(zt, codes, **kw):
    """跑一次 build_daily_picks, 默认给好 总开关/主线/龙一/基本面, 只测被验证的那一件事."""
    sv = kw.pop('sv', None) or {'s8': [{'code': c, 'name': '票', 'score': 60} for c in codes]}
    fund_map = kw.pop('fund_map', None)
    if fund_map is None:
        fund_map = {c: _fund() for c in codes}
    kw.setdefault('sent', SENT)
    kw.setdefault('gate', GATE_OPEN)
    kw.setdefault('sector_counts_wide', WIDE)
    kw.setdefault('dragon_map', _DragonMap())
    kw.setdefault('atr_map', {c: 4.0 for c in codes})
    return R.build_daily_picks(zt, strategy_vars=sv, fund_map=fund_map, **kw)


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


def test_一次最多2只且同行业最多2只():
    zt = [_zt(code=f'60000{i}', name=f'票{i}', ind='软件开发', price=10.0 + i) for i in range(6)]
    d = _pick(zt, [z['代码'] for z in zt],
              sv={'s8': [{'code': z['代码'], 'name': z['名称'], 'score': 90 - i}
                         for i, z in enumerate(zt)]})
    assert R.DAILY_PICKS_TOP == 2      # 用户: 一次最多 2 只
    assert d['picked'] <= 2
    assert [r['industry'] for r in d['rows']].count('软件开发') <= 2

def test_同题材只有1只涨停被剔除():
    zt = [_zt(code='600001', name='孤板', ind='珠宝首饰')]
    d = _pick(zt, ['600001'], sector_counts_wide={'珠宝首饰': 1})
    assert d['picked'] == 0
    assert any(b['level'] == '非主线' for b in d['blocked'])

def test_距52周低点涨幅超60被剔除():
    zt = [_zt(code='600001', name='高位', price=20.0, mv_yi=40.0)]
    # 现价 20, 近 250 日最低 10 → +100% (>60%) → 位置太高
    bars = [{'day': '20261201', 'low': 10.0, 'close': 12.0}] * 240
    d = _pick(zt, ['600001'], kline_fn=lambda c: bars)
    assert d['picked'] == 0
    assert any(b['level'] == '位置过高' for b in d['blocked'])

def test_跨策略合并去重():
    zt = [_zt(code='600001', name='甲')]
    sv = {'s8': [{'code': '600001', 'name': '甲', 'score': 80}],
          's9': [{'code': '600001', 'name': '甲', 'score': 70}]}
    d = _pick(zt, ['600001'], sv=sv)
    assert d['picked'] == 1
    assert d['rows'][0]['shorts'] == ['s8', 's9']
    assert d['rows'][0]['hits'] == 2

def test_总开关冰点直接空仓():
    zt = [_zt(code='600001', name='甲')]
    d = _pick(zt, ['600001'], gate=GATE_HALT)
    assert d['picked'] == 0
    assert d['top_n'] == 0
    assert '总开关' in d['note'] or '空仓' in d['note']

def test_硬过滤剔除次新爆量小市值():
    zt = [_zt(code='600001', name='次新', price=10.0),
          _zt(code='600002', name='爆量', price=10.0, to=40.0),
          _zt(code='600003', name='小盘', price=10.0, mv_yi=8.0)]
    d = _pick(zt, ['600001', '600002', '600003'],
              fund_map={'600001': _fund(list_date='20261201'), '600002': _fund(),
                        '600003': _fund(float_mv_yi=8.0)})
    kicked = {b['code']: b for b in d['blocked'] if b['level'] == '硬过滤'}
    assert '600001' in kicked and '次新' in ''.join(kicked['600001']['reasons'])
    assert '600002' in kicked and '爆量' in ''.join(kicked['600002']['reasons'])
    assert '600003' in kicked and '流通' in ''.join(kicked['600003']['reasons'])
    assert d['picked'] == 0

def test_非主线冷门股剔除():
    zt = [_zt(code='600001', name='冷门', ind='珠宝首饰')]
    d = _pick(zt, ['600001'], sector_counts_wide={'软件开发': 6})
    assert d['picked'] == 0
    assert any(b['level'] == '非主线' for b in d['blocked'])

def test_六维理由与出场计划齐全():
    zt = [_zt(code='600002', name='乙', price=10.0)]
    d = _pick(zt, ['600002'], ind_pe={'软件开发': {'pe': 40}})
    r = d['rows'][0]
    for k in ('题材', '交易', '数据', '资金', '公司质地', '估值与安全线'):
        assert k in r['reasons'], k
    assert '低估' in r['reasons']['估值与安全线']
    assert r['plan']['target_pct'] >= R.DAILY_TARGET_MIN
    # 龙一/龙二 走"趋势(移动止盈)"分支, 不再给固定持有天数 —— 两种形态都算合法
    hd = r['plan']['hold_days']
    assert hd == '趋势(移动止盈)' or 1 <= hd <= R.DAILY_HOLD_MAX
    assert r['target_price'] > r['ref_price'] > r['stop_price']
    # 分级出场: 硬止损 / 时间止损 / 两档止盈 / 竞价复核
    ep = r['exit_plan']
    assert ep['hard_stop_pct'] < 0 and ep['time_stop_days'] >= 1
    assert [b['branch'] for b in ep['take_profit']] == ['强势延续', '冲高乏力']
    assert {b['branch'] for b in ep['stop_loss']} == {'硬止损', '时间止损'}
    assert '低开' in ep['auction_check']['rule']
    # 仓位: 单票固定 20%, 一次最多 2 只 (单批 ≤40%)
    assert r['risk_parity_pos_pct'] == R.DAILY_POS_FIXED == 20.0
    assert d['position_limits']['max_single_pct'] == 20.0
    assert d['position_limits']['max_total_pct'] == 40.0
    # 盘中持仓管理: 涨停不动 / 炸板卖一半 / 回封不了清仓 / 龙头断板全走
    assert {x['state'] for x in ep['hold_manage']} == {'涨停封死', '炸板', '回封不了',
                                                       '龙头断板 且 板块没梯队'}
    # 信号日志字段: 策略 / 情绪分 / 主线分
    assert r['signal']['strategies'] == ['s8']
    assert r['signal']['sentiment_score'] is not None
    assert r['signal']['mainline_score'] is not None

def test_两档买入窗口带放弃条件():
    zt = [_zt(code='600003', name='丙', price=10.0)]
    r = _pick(zt, ['600003'])['rows'][0]
    assert r['entry']['a']['window'] == '09:30-10:20'
    assert r['entry']['b']['window'] == '14:35-14:53'
    assert r['entry']['a']['low'] <= r['ref_price'] <= r['entry']['a']['high']
    assert '放弃' in r['entry']['a']['cond']
    assert '不追' in r['entry']['b']['cond']

def test_ATR缺失标注不给目标():
    zt = [_zt(code='600004', name='丁', price=10.0)]
    r = _pick(zt, ['600004'], atr_map={})['rows'][0]
    assert r['plan'] is None and r['target_price'] is None
    assert '不给目标' in r['verdict']

def test_ST不进清单():
    zt = [_zt(code='600005', name='*ST某某')]
    d = _pick(zt, ['600005'],
              sv={'s8': [{'code': '600005', 'name': '*ST某某', 'score': 99}]})
    assert d['picked'] == 0

def test_无均线数据不下跌破结论():
    zt = [_zt(code='600006', name='庚', price=10.0)]
    r = _pick(zt, ['600006'])['rows'][0]
    assert '缺均线数据' in r['verdict']
    assert r['entry']['a']['window'] == '09:30-10:20'   # 还是给价格, 只是不判安全线

def test_跌破MA20被投委会一票否决():
    zt = [_zt(code='600007', name='辛', price=10.0)]
    d = _pick(zt, ['600007'],
              kline_fn=lambda c: [{'day': '20261218', 'close': 12.0}] * 20)
    assert d['picked'] == 0
    blk = [b for b in d['blocked'] if b['code'] == '600007'][0]
    assert '否决' in blk['level']
    assert any(s[0] == '技术分析师' for s in blk['seats'])

def test_打分排序与融合共识():
    zt = [_zt(code='600011', name='戊', price=10.0),
          _zt(code='600012', name='己', price=11.0, ind='专用设备')]
    sv = {'s8': [{'code': '600012', 'name': '己', 'score': 50}],
          's9': [{'code': '600011', 'name': '戊', 'score': 50},
                 {'code': '600012', 'name': '己', 'score': 50}]}
    fusion = {'rows': [{'code': '600012', 'name': '己', 'score': 1.2, 'hits': 2, 'sources': []},
                       {'code': '600011', 'name': '戊', 'score': 0.6, 'hits': 1, 'sources': []}]}
    d = _pick(zt, ['600011', '600012'], sv=sv, fusion=fusion)
    assert d['rows'][0]['code'] == '600012'      # 融合分高 + 命中多

def test_换手与流通缺失时用实时兜底():
    # 不在涨停池的票 (无 zt_meta) 也要有换手/流通, 不能写 0.0% / None
    sv = {'s8': [{'code': '600071', 'name': '辛', 'score': 60}]}
    rt = {'600071': {'price': 10.0, 'turnover': 6.5, 'float_mv': 88.0,
                     'total_mv': 120.0, 'vol_yi': 5.0}}
    d = _pick([], ['600071'], sv=sv, rt_map=rt,
              fund_map={'600071': _fund(pe=25, pb=2, roe=10, float_mv_yi=66.0)})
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
    assert 'market_gate' in src


def test_页面渲染冒烟_node():
    """用真实 JSON 跑 renderPicks (总开关/六维/两档窗口/出场/免责都在)."""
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
