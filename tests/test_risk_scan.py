# -*- coding: utf-8 -*-
"""排雷 risk_scan (lessons #89: 百傲化学 2026-12-21 涨停进池当晚公告 ST).

守这些事:
  1. 立案 / 行政处罚 / 风险警示(ST) / 退市 / 虚假记载 / 资金占用 / 非标意见 → 高危
  2. 警示函 / 冻结 / 司法拍卖 / 减持 / 预亏 / 异常波动 → 注意 (保留但标明)
  3. "撤销退市风险警示" / "解除质押" 不能被当成雷
  4. 高危票不许进 daily_picks, 只能进 blocked
  5. 抓不到公告时标"未知", 不许假装正常
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import risk_scan as RS  # noqa: E402
import run_all as R  # noqa: E402

# 2027-01-01 改造后的最小放行上下文: 总开关 open + 主线达标 + 龙一 (否则投委会/主线会把票拦掉,
# 测不到"排雷"这件事本身)
_SENT = {'date': '20261221', 'blow_up_true_rate': 30.0, 'max_board': 5, 'phase': '回暖期'}
_GATE = {'decision': 'open', 'top_n': 3, 'hits': 0, 'sentiment_score': 70.0}
_DRAGON = {'role': '龙一', 'total': 90, 'capacity': 80, 'chip': 80, 'control': 80,
           'zt_count': 6, 'theme': '软件开发', 'level': 'L2', 'target_height': '5板'}


def _hit(title):
    return {lvl for lvl, _ in RS.classify_title(title)}


def test_其他风险警示是硬雷():
    assert 'hard' in _hit('百傲化学:大连百傲化学股份有限公司关于实施其他风险警示暨停牌的公告')


def test_行政处罚是硬雷():
    assert 'hard' in _hit('关于收到中国证券监督管理委员会大连监管局《行政处罚事先告知书》的公告')


def test_立案是硬雷():
    assert 'hard' in _hit('关于收到中国证券监督管理委员会立案告知书的公告')


def test_异常波动只是软提示():
    assert _hit('关于股票交易异常波动的公告') == {'soft'}


def test_撤销退市风险警示不算雷():
    assert 'hard' not in _hit('关于撤销退市风险警示暨停牌的公告')


def test_解除质押冻结不算硬雷():
    tags = _hit('关于持股5%以上股东股份解除质押、解除冻结及冻结的公告')
    assert 'hard' not in tags


def test_普通公告不出信号():
    assert _hit('2026年第三季度报告') == set()


def test_制度类文件不算占款():
    # 埃泰克 (603293) IPO 常规制度文件, 曾被误判成硬雷
    assert _hit('埃泰克:防范控股股东、实际控制人及其他关联方资金占用管理制度') == set()


def test_真占款公告仍是硬雷():
    assert 'hard' in _hit('某某:关于控股股东非经营性资金占用及违规担保的公告')


def test_面值退市风险是硬雷():
    flags = RS.financial_flags({'price': 1.8})
    assert any(lvl == 'hard' for lvl, _ in flags)


def test_亏损与次新是软雷():
    flags = RS.financial_flags({'pe': -12.0, 'roe': -41.9})
    assert {lvl for lvl, _ in flags} == {'soft'}


def test_取不到公告标未知不装正常():
    a = RS.assess('600001', '甲', [], None, None, ok=False)
    assert a['level'] == '未知'


def test_高危票被踢出买入清单且进blocked():
    zt = [{'代码': '603360', '名称': '百傲化学', '行业': '化学制品', '最新价': 13.13,
           '连板数': 2, '换手率': 12.0, '炸板次数': 0}]
    sv = {'s8': [{'code': '603360', 'name': '百傲化学', 'score': 90}]}
    risk = {'603360': {'level': '高危', 'hard': ['被实施风险警示 (ST)', '行政处罚'],
                       'soft': [], 'items': [{'date': '2026-12-22',
                                              'title': '关于实施其他风险警示暨停牌的公告',
                                              'level': 'hard'}]}}
    d = R.build_daily_picks(zt, strategy_vars=sv, sent=_SENT, gate=_GATE,
                            sector_counts_wide={'化学制品': 5},
                            atr_map={'603360': 5.0}, risk_map=risk)
    assert d['picked'] == 0 and d['blocked_n'] == 1
    assert d['blocked'][0]['code'] == '603360'
    assert '被实施风险警示 (ST)' in d['blocked'][0]['reasons']


def test_软雷保留但结论挂警告():
    zt = [{'代码': '600001', '名称': '甲', '行业': '软件开发', '最新价': 10.0,
           '连板数': 1, '换手率': 8.0, '炸板次数': 0}]
    sv = {'s8': [{'code': '600001', 'name': '甲', 'score': 80}]}
    risk = {'600001': {'level': '注意', 'hard': [], 'soft': ['警示函'], 'items': []}}
    d = R.build_daily_picks(zt, strategy_vars=sv, sent=_SENT, gate=_GATE,
                            sector_counts_wide={'软件开发': 6},
                            dragon_map={'600001': _DRAGON}, atr_map={'600001': 4.0},
                            fund_map={'600001': {'pe': 20, 'pb': 2, 'roe': 12,
                                                 'list_date': '20100101',
                                                 'net_inflow_yi': 0.5,
                                                 'net_inflow_pct': 3.2,
                                                 'total_mv_yi': 80}},
                            risk_map=risk)
    assert d['picked'] == 1
    assert d['rows'][0]['verdict'].startswith('⚠️')
    assert '警示函' in d['rows'][0]['verdict']


def test_真实百傲数据判高危():
    anns = [{'date': '2026-12-22', 'level': 'hard', 'label': '被实施风险警示 (ST)',
             'title': '关于实施其他风险警示暨停牌的公告'}]
    a = RS.assess('603360', '百傲化学', anns, {'pe': 45.0}, {'price': 13.13})
    assert a['level'] == '高危'
