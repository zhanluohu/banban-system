# -*- coding: utf-8 -*-
"""明日作战计划 build_tomorrow_plan (lessons #85).

守这些事:
  1. 竞价池: 只收今日首板 + 炸≤1 + 换手≥5 + 600~880 分封板 + 流通≤100亿
  2. 触发价: D0 收盘 ×1.02 ~ ×1.07 (铁律5/6), 止损按该票 ATR; 没价格就 None, 不猜
  3. 冲二板池: 首板里 同题材≥3 只涨停 + 没炸 + 10:30 前封
  4. 低波动池: ATR≤4.5 + 同题材≥3 + 非 T+1 高危, 按 ATR 升序
  5. 情景: 炸板率≥60 或 冰点/退潮 → 防守 30%; 最高≥5板且炸板率<45 → 进攻 70%; 其余 均衡 50%
  6. run() 必须真的接线并写出 tomorrow_plan
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import run_all as R


def _zt(code='600001', name='甲', ind='软件开发', lb=1, zbc=0, to=8.0,
        seal='10:00:00', mv_yi=40.0, seal_fund=2e8, price=10.0):
    return {'代码': code, '名称': name, '行业': ind, '连板数': lb, '炸板次数': zbc,
            '换手率': to, '首次封板时间': seal, '流通市值': mv_yi * 1e8,
            '今日封单': seal_fund, '最新价': price, '成交额': 2e8}


def test_竞价池基本过滤与触发价():
    zt = [_zt(code='600001', price=10.0)]
    tp = R.build_tomorrow_plan(zt, sent={'phase': '震荡期', 'blow_up_true_rate': 48},
                               atr_map={'600001': 4.0})
    pool = tp['auction_pool']
    assert len(pool) == 1
    r = pool[0]
    assert r['trigger_low'] == 10.2 and r['trigger_high'] == 10.7
    assert r['stop_price'] == round(10.0 * (1 + R.per_stock_plan(4.0, 1)['stop_loss_pct'] / 100.0), 2)
    assert r['atr_pct'] == 4.0
    assert r['sector_zt'] == 1


def test_竞价池排除不合格():
    zt = [
        _zt(code='600001', lb=2),                 # 非首板
        _zt(code='600002', zbc=2),                # 炸板过多
        _zt(code='600003', to=3.0),               # 换手不够
        _zt(code='600004', seal='09:35:00'),      # 一早已封(600 分前)
        _zt(code='600005', seal='14:50:00'),      # 尾盘才封
        _zt(code='600006', mv_yi=200.0),          # 超 100 亿
        _zt(code='300001'),                       # 非主板
    ]
    tp = R.build_tomorrow_plan(zt, sent={'phase': '震荡期'})
    assert tp['auction_pool'] == []


def test_无价格时不给触发价():
    zt = [_zt(code='600001', price=0)]
    tp = R.build_tomorrow_plan(zt, sent={'phase': '震荡期'})
    r = tp['auction_pool'][0]
    assert r['trigger_low'] is None and r['trigger_high'] is None
    assert r['stop_price'] is None and r['stop_pct'] is None


def test_冲二板池需要题材共振且没炸():
    zt = [
        _zt(code='600011', ind='软件开发', seal='10:00:00', zbc=0),
        _zt(code='600012', ind='软件开发', seal='10:10:00', zbc=0),
        _zt(code='600013', ind='软件开发', seal='10:20:00', zbc=0),
        _zt(code='600014', ind='软件开发', seal='10:30:00', zbc=1),   # 炸过 → 不进
        _zt(code='600015', ind='专用设备', seal='10:00:00', zbc=0),   # 独苗题材 1 只
    ]
    tp = R.build_tomorrow_plan(zt, sent={'phase': '震荡期'})
    codes = [r['code'] for r in tp['second_board_pool']]
    assert '600011' in codes and '600015' not in codes and '600014' not in codes
    # 同题材 4 只涨停 (含炸板那只 — 行业家数统计全池, 但炸板的自己不入选)
    assert tp['second_board_pool'][0]['sector_zt'] == 4


def test_低波动池筛选与排序():
    zt = [_zt(code='600021', ind='软件开发'), _zt(code='600022', ind='软件开发'),
          _zt(code='600023', ind='软件开发')]
    strategy_vars = {'s3': [
        {'code': '600021', 'name': '低波A', 'price_plan': {'ref_price': 10.0, 'stop_price': 9.6, 'hold_days': 3,
                                                           'target_price': {'d3': 10.6}},
         'sell_plan': {'stop_loss_pct': -4.0}, 'trade_viability': {'exit_d3_prob': '86%'},
         'sector_resonance': {'industry': '软件开发', 'zt_in_same_sector': 3}},
        {'code': '600022', 'name': '高波B', 'price_plan': {'ref_price': 20.0, 'stop_price': 18.0,
                                                           'hold_days': 1, 'target_price': {'d3': 21.0}},
         'sell_plan': {'stop_loss_pct': -9.0},
         'sector_resonance': {'industry': '软件开发', 'zt_in_same_sector': 3}},
        {'code': '600023', 'name': '高危C', 't1_danger': True,
         'price_plan': {'ref_price': 5.0}, 'sector_resonance': {'industry': '软件开发', 'zt_in_same_sector': 3}},
    ]}
    tp = R.build_tomorrow_plan(zt, sent={'phase': '震荡期'}, strategy_vars=strategy_vars,
                               atr_map={'600021': 3.1, '600022': 7.9})
    codes = [r['code'] for r in tp['low_vol_pool']]
    assert codes == ['600021']          # 高波动(7.9)与高危都被排掉


def test_情景三档():
    # 总仓上限统一查「情绪仓位」表 (2027-01-01 用户第 1 条: 情绪定仓位),
    # stance 只描述进攻/防守语气, 不再自造 30/70 的绝对数
    assert R.build_tomorrow_plan([], sent={'blow_up_true_rate': 62})['stance'] == '防守'
    atk = R.build_tomorrow_plan([], sent={'blow_up_true_rate': 40, 'max_lianban': 6})
    assert atk['stance'] == '进攻'
    bal = R.build_tomorrow_plan([], sent={'blow_up_true_rate': 50, 'max_lianban': 3})
    assert bal['stance'] == '均衡'
    for tp in (atk, bal):
        assert tp['pos_cap_pct'] in R.RULES['情绪仓位'].values()
    # 主升期 → 100%, 震荡期 → 50%
    assert R.build_tomorrow_plan([], sent={'phase': '主升期',
                                           'blow_up_true_rate': 40,
                                           'max_lianban': 6})['pos_cap_pct'] == 100
    assert R.build_tomorrow_plan([], sent={'phase': '震荡期',
                                           'blow_up_true_rate': 50})['pos_cap_pct'] == 50


def test_必须带免责与检查清单():
    tp = R.build_tomorrow_plan([], sent={'phase': '震荡期'})
    assert '无法保证' in tp['note']
    assert len(tp['checklist']) >= 3
    assert '2~7%' in tp['basis']


def test_run接线明日作战():
    import inspect
    src = inspect.getsource(R.run)
    assert 'build_tomorrow_plan' in src
    assert "out['tomorrow_plan']" in src


def test_s1收盘不拿当日gap砍候选():
    """口径修正回归: 收盘跑 s1 不能因为"今天开盘涨幅"把结构候选砍成 0."""
    import inspect
    src = inspect.getsource(R.run)
    assert '_is_intraday' in src
    assert "elif s1_codes" in src

def test_node渲染冒烟():
    """前端 renderTomorrow 真跑一次 (node --check 只查语法, 这里查内容)."""
    import shutil, subprocess, pytest
    node = shutil.which('node')
    if not node:
        pytest.skip('node 不在 PATH')
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    page = os.path.join(root, 'pages', 'index.html')
    js = os.path.join(root, 'tests', 'tomorrow_smoke.js')
    # 用固定 fixture 而非每日快照: 快照三池全空时面板按契约隐藏, 冒烟会假红
    data = os.path.join(root, 'tests', 'fixtures', 'tomorrow_plan_sample.json')
    if not os.path.exists(data):
        data = os.path.join(root, 'run_all_result.json')
    if not os.path.exists(data):
        pytest.skip('无 fixture 且 run_all_result.json 不存在')
    import json
    with open(data, encoding='utf-8') as f:
        if not json.load(f).get('tomorrow_plan'):
            pytest.skip('数据源没有 tomorrow_plan')
    r = subprocess.run([node, js, page, data], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr

def test_s5漏斗说清死在哪():
    """二板接力为 0 时必须能说出死在哪一步 (不是只给 0)."""
    zt = [
        _zt(code='600031', lb=2, zbc=0, to=20.0, seal='09:40:00'),   # 没过炸板1~2
        _zt(code='600032', lb=2, zbc=1, to=5.0, seal='09:40:00'),    # 没过换手
        _zt(code='600033', lb=2, zbc=1, to=20.0, seal='09:40:00'),   # 全过, 但设成 r60 命中
    ]
    tp = R.build_tomorrow_plan(zt, sent={'phase': '震荡期'}, r60_map={'600033': 62.0})
    f = tp['s5_funnel']
    assert f['steps'][0]['n'] == 3
    assert f['steps'][5]['n'] == 0
    assert f['steps'][5]['r60']['600033'] == 62.0
    assert '死在「60日涨幅≤50%」' in f['verdict']


def test_s5漏斗_r60用真实数值而不是80名单():
    """lessons #86: r60=62% 也要被 ≤50% 门槛砍掉 (旧实现只看 >80% 名单 → 误放行)."""
    zt = [_zt(code='600051', name='乙', lb=2, zbc=1, to=20.0, seal='09:40:00')]
    blocked = R.build_tomorrow_plan(zt, sent={'phase': '震荡期'}, r60_map={'600051': 62.0})
    assert blocked['s5_funnel']['steps'][5]['n'] == 0
    passed = R.build_tomorrow_plan(zt, sent={'phase': '震荡期'}, r60_map={'600051': 18.0})
    assert passed['s5_funnel']['steps'][5]['n'] == 1
    unknown = R.build_tomorrow_plan(zt, sent={'phase': '震荡期'})
    assert unknown['s5_funnel']['steps'][5]['n'] == 1
    assert unknown['s5_funnel']['r60_unknown'] == ['600051']


def test_s5漏斗_今日无二板():
    tp = R.build_tomorrow_plan([_zt(code='600041', lb=1)], sent={'phase': '震荡期'})
    assert '没有 2 板' in tp['s5_funnel']['verdict']
