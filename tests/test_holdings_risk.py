# -*- coding: utf-8 -*-
"""持仓下行风险计算 (tools/holdings_risk.py) 回归.

锁这些事:
  1. 口径单一来源: 6%/30%/18% 与 disposal_dashboard.SYSTEM_CALIBER 一致,
     -7% 铁律 / -10% 第二道线 / 打板账户分母 3,000,000 与 run_all.RULES 一致
  2. 文档 §5 三只真实持仓数字: 002104 / 300045 / 000536 的盈亏% / 止损价 / 距止损 / 状态
  3. 七只持仓: 成本 1,232,100 = 打板账户 41.07%, 超 30% 上限; 002811 单票 39 万超 6%
  4. 状态分级边界 (above_cost / normal / near_stop / breached_stop / breached_reduce / unknown)
  5. 涨跌停幅度: 300/301/688=20%, 8/4/920=30%, 其余=10%
  6. 流动性占比 >5% 提示; 单日新开按 entry_date 近似
  7. 缺文件 / 坏文件 → status='unknown' 不猜; CLI 退出码 0
"""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tools'))

import disposal_dashboard as dd  # noqa: E402
import holdings_risk as hr  # noqa: E402
import run_all  # noqa: E402


def _h(code, qty, cost, price, **kw):
    d = {'code': code, 'name': kw.pop('name', '测试'), 'qty': qty, 'cost': cost, 'price': price}
    d.update(kw)
    return d


def _pos(code, **kw):
    return hr.evaluate_position(_h(code, kw.pop('qty', 1000), kw.pop('cost', 10.0),
                                   kw.pop('price', 9.5), **kw), 3_000_000)


def test_口径与run_all和disposal_dashboard同源():
    assert hr.SYSTEM_CALIBER == dd.SYSTEM_CALIBER == {
        '单票上限': 0.06, '总仓上限': 0.30, '单日新开上限': 0.18}
    assert hr.DEFAULT_TRADE_CAPITAL == dd.TRADE_CAPITAL == 3_000_000
    assert dd.STYLE == 'spread'
    assert hr.STOP_LOSS_PCT == -7.0
    assert hr.REDUCE_LINE_PCT == -10.0
    assert run_all.MAX_NEW_POS_PCT == 18
    rules = {n: (rule, why) for n, rule, why in run_all.RULES['铁律']}
    assert '-7%' in rules[2][0]
    # 2027-01-01 用户操盘体系: 情绪定仓位 (上升100%/均衡50%/退潮0%), 单票 20% 一次最多 2 只;
    # holdings_risk / disposal_dashboard 的 SYSTEM_CALIBER (6%/30%) 是实盘台账自己的口径,
    # 不随系统建议仓变动 —— 两者分离, 这里只校验 铁律 与系统建议仓一致。
    assert '单票20%' in rules[3][0] and '一次≤2只' in rules[3][0]
    assert run_all.DAILY_POS_FIXED == 20.0
    assert run_all.DAILY_PICKS_TOP == 2
    assert run_all.RULES['情绪仓位']['主升期'] == 100
    assert run_all.RULES['情绪仓位']['回暖期'] == 50
    assert run_all.RULES['情绪仓位']['冰点/退潮'] == 0


def test_文档三只真实持仓_止损位与盈亏():
    # 002104 恒宝股份: 10,000 股 成本 11.00 现价 9.97
    p = _pos('002104', qty=10000, cost=11.00, price=9.97)
    assert p['pnl_pct'] == -9.36
    assert p['stop_price'] == 10.23
    assert p['reduce_price'] == 9.9
    assert p['dist_to_stop_pct'] == -2.54
    assert p['status'] == 'breached_stop'
    assert p['stop_breached'] is True and p['reduce_line_breached'] is False
    assert p['cost_amount'] == 110000.0 and p['market_value'] == 99700.0
    assert p['pnl_amount'] == -10300.0
    assert p['pct_of_trade_cost'] == 3.67
    assert p['limit_pct'] == 10.0

    # 300045 华力创通: 20,000 股 成本 12.20 现价 11.04 (创业板 20%)
    p = _pos('300045', qty=20000, cost=12.20, price=11.04)
    assert p['pnl_pct'] == -9.51
    assert p['stop_price'] == 11.35          # 12.20×0.93=11.346 → round 2 位
    assert p['dist_to_stop_pct'] == -2.7
    assert p['status'] == 'breached_stop'
    assert p['limit_pct'] == 20.0
    assert p['cost_amount'] == 244000.0
    assert p['single_cap_breached'] is True
    assert p['over_single_cap_cost'] == 64000.0   # 244,000 - 180,000

    # 000536 华映科技: 30,000 股 成本 3.64 现价 3.03
    p = _pos('000536', qty=30000, cost=3.64, price=3.03)
    assert p['pnl_pct'] == -16.76
    assert p['stop_price'] == 3.39
    assert p['reduce_price'] == 3.28
    assert p['dist_to_stop_pct'] == -10.49
    assert p['status'] == 'breached_reduce'
    assert p['reduce_line_breached'] is True


def test_七只持仓_总仓与单票超限():
    doc = {
        'updated_at': '2026-12-18', 'trade_capital': 3_000_000,
        'holdings': [
            _h('002104', 10000, 11.00, 9.97, industry='包装印刷'),
            _h('300045', 20000, 12.20, 11.04, industry='通信设备'),
            _h('000536', 30000, 3.64, 3.03, industry='光学光电子'),
            _h('002811', 30000, 13.00, 12.82, invested=390000, industry='装修装饰'),
            _h('603516', 2000, 48.00, 46.60, invested=96000, industry='通信设备'),
            _h('603662', 3000, 65.60, 62.48, invested=196800, industry='仪器仪表'),
            _h('001230', 5460, 15.50, 14.71, invested=86100, industry='环保'),
        ],
    }
    res = hr.evaluate_portfolio(doc)
    s = res['summary']
    assert s['count'] == 7
    assert s['total_cost'] == 1232100.0
    assert s['pct_of_trade_cost'] == 41.07
    assert s['total_cap_amount'] == 900000.0
    assert s['over_total_cap_cost'] == 332100.0        # 成本口径
    assert s['over_total_pp_cost'] == 11.07
    assert s['pct_of_trade_mv'] == 38.57               # 1,156,956.6 / 3,000,000
    assert round(s['over_total_cap_mv']) == 256957     # 市值口径 ≈ 文档 256,970
    # 002811 单票 39 万 = 13% 打板账户 > 6% (18 万)
    p2811 = next(p for p in res['positions'] if p['code'] == '002811')
    assert p2811['pct_of_trade_cost'] == 13.0
    assert p2811['single_cap_breached'] is True
    assert p2811['over_single_cap_cost'] == 210000.0
    assert s['single_over_count'] == 3
    assert s['top1_code'] == '002811'
    assert s['top1_pct_of_trade_capital'] == 13.0
    assert s['stop_breached_count'] == 3
    assert s['reduce_line_breached_count'] == 1
    # 状态计数: 3 破位(2 止损 + 1 减仓线) + 4 正常/接近
    assert res['status_counts'].get('breached_stop') == 2
    assert res['status_counts'].get('breached_reduce') == 1
    # 行业集中度: 通信设备 244,000+96,000=340,000 / 1,232,100 = 27.6% (未超 40 参考线)
    comm = next(x for x in res['industries'] if x['industry'] == '通信设备')
    assert comm['cost_amount'] == 340000.0
    assert comm['pct_of_holdings_cost'] == 27.6
    assert comm['over_ref_40'] is False


def test_状态分级边界():
    assert _pos('600000', cost=10.0, price=10.1)['status'] == 'above_cost'
    assert _pos('600000', cost=10.0, price=9.6)['status'] == 'normal'       # -4% > -5%
    # 精确边界: -7% 归 breached_stop; -5.5% 归 near_stop (-7% < pnl <= -5%)
    assert _pos('600000', cost=10.0, price=9.3)['status'] == 'breached_stop'
    assert _pos('600000', cost=10.0, price=9.45)['status'] == 'near_stop'  # -5.5%
    assert _pos('600000', cost=10.0, price=9.4)['status'] == 'near_stop'   # -6%
    assert _pos('600000', cost=10.0, price=9.0)['status'] == 'breached_reduce'  # -10%
    # 缺价 → unknown, 不把缺失当 0
    p = hr.evaluate_position({'code': '600000', 'qty': 1000, 'cost': 10.0}, 3_000_000)
    assert p['status'] == 'unknown'
    assert p['pnl_pct'] is None and p['stop_price'] == 9.3 and p['market_value'] is None
    # entry_price 兼容字段
    p2 = hr.evaluate_position({'code': '600000', 'qty': 100, 'entry_price': 10.0, 'price': 9.5}, 3_000_000)
    assert p2['pnl_pct'] == -5.0


def test_涨跌停幅度():
    assert hr.limit_pct_for('300045') == 20.0
    assert hr.limit_pct_for('301001') == 20.0
    assert hr.limit_pct_for('688001') == 20.0
    assert hr.limit_pct_for('830001') == 30.0
    assert hr.limit_pct_for('430001') == 30.0
    assert hr.limit_pct_for('920001') == 30.0
    assert hr.limit_pct_for('002104') == 10.0
    assert hr.limit_pct_for('603516') == 10.0
    p = _pos('300045', qty=20000, cost=12.20, price=11.04)
    assert p['limit_down_price'] == 8.83


def test_流动性占比与单日新开():
    # 市值 95,000: 对 100 万日均成交额 = 9.5% > 5% 提示; 对 500 万 = 1.9% 不提示
    p = _pos('600000', qty=10000, cost=10.0, price=9.5, avg_amount_20d=1_000_000)
    assert p['liquidity_ratio_pct'] == 9.5
    assert p['liquidity_flag'] is True
    p = _pos('600000', qty=10000, cost=10.0, price=9.5, avg_amount_20d=5_000_000)
    assert p['liquidity_ratio_pct'] == 1.9
    assert p['liquidity_flag'] is False
    p = _pos('600000', qty=10000, cost=10.0, price=9.5)
    assert p['liquidity_ratio_pct'] is None and p['liquidity_flag'] is None

    doc = {'updated_at': '2026-12-18', 'trade_capital': 3_000_000,
           'holdings': [
               _h('600001', 60000, 10.0, 10.0, entry_date='2026-12-18'),   # 60 万新开
               _h('600002', 10000, 10.0, 10.0, entry_date='2026-12-15'),
           ]}
    s = hr.evaluate_portfolio(doc)['summary']
    assert s['today_new_open_cost'] == 600000.0
    assert s['daily_new_cap_amount'] == 540000.0
    assert s['over_daily_new_amount'] == 60000.0


def test_缺失文件与坏文件_unknown不崩(tmp_path):
    res = hr.analyze(str(tmp_path / 'nope.json'))
    assert res['status'] == 'unknown' and res['reason'] == 'missing'
    assert res['positions'] == [] and res['summary']['count'] == 0
    bad = tmp_path / 'bad.json'
    bad.write_text('{not json', encoding='utf-8')
    res = hr.analyze(str(bad))
    assert res['status'] == 'unknown' and res['reason'] == 'invalid_json'
    empty = tmp_path / 'empty.json'
    empty.write_text(json.dumps({'holdings': []}), encoding='utf-8')
    res = hr.analyze(str(empty))
    assert res['status'] == 'empty'


def test_CLI_json与缺失文件退出码0(tmp_path):
    f = tmp_path / 'holdings.json'
    f.write_text(json.dumps({
        'updated_at': '2026-12-18', 'trade_capital': 3_000_000,
        'holdings': [_h('002104', 10000, 11.00, 9.97, name='恒宝股份')],
    }, ensure_ascii=False), encoding='utf-8')
    r = subprocess.run([sys.executable, str(ROOT / 'tools' / 'holdings_risk.py'),
                        '--path', str(f), '--json'],
                       capture_output=True, text=True, encoding='utf-8', timeout=30)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert out['status'] == 'ok'
    assert out['positions'][0]['code'] == '002104'
    assert out['positions'][0]['pnl_pct'] == -9.36
    assert out['summary']['total_cost'] == 110000.0

    r2 = subprocess.run([sys.executable, str(ROOT / 'tools' / 'holdings_risk.py'),
                         '--path', str(tmp_path / 'missing.json'), '--json'],
                        capture_output=True, text=True, encoding='utf-8', timeout=30)
    assert r2.returncode == 0, r2.stderr
    assert json.loads(r2.stdout)['status'] == 'unknown'


def test_示例配置可读且不含真实持仓():
    p = ROOT / 'config' / 'holdings.example.json'
    doc = json.loads(p.read_text(encoding='utf-8'))
    assert doc['trade_capital'] == 3_000_000
    assert doc['holdings'] and doc['holdings'][0]['code'] == '600000'
    codes = {h['code'] for h in doc['holdings']}
    assert not codes & {'002104', '300045', '000536', '002811'}
