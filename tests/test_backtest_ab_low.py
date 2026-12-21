"""backtest_ab_low 的轻量单测: 纪律卖出路径 / B 类限流 / 行业链路 / 报告生成.

不读通达信磁盘、不联网 (行业获取用 monkeypatch), 可在任意环境快速运行。
"""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import backtest_ab_low as B  # noqa: E402


def make_bars(rows):
    """rows: [(open, high, low, close), ...] → bars 列表 (day 递增, vol>0)."""
    out = []
    for i, row in enumerate(rows):
        o, h, l, c = row
        vol = 1000 if (o > 0 and h > 0 and l > 0) else 0
        out.append({'day': 20260101 + i, 'open': o, 'high': h, 'low': l,
                    'close': c, 'amount': 2e8, 'vol': vol})
    return out


FLAT = (10.0, 10.1, 9.9, 10.0)


class DisciplineExitTest(unittest.TestCase):
    def test_same_day_both_sl_priority(self):
        bars = make_bars([FLAT, (10.0, 10.6, 8.9, 9.5)])
        sim = B.simulate_discipline_exit(bars, 0, 10.0, 0.03)
        self.assertEqual(sim['status'], 'ok')
        self.assertEqual(sim['reason'], 'sl')          # 同日双触: 止损优先
        self.assertEqual(sim['exit_day'], 1)
        self.assertAlmostEqual(sim['gross'], -10.0)
        self.assertEqual(sim['first_tp3_day'], 1)
        self.assertEqual(sim['first_tp5_day'], 1)
        self.assertEqual(sim['first_sl10_day'], 1)
        self.assertTrue(sim['same_day_both'])

    def test_sl_gap_uses_open(self):
        bars = make_bars([FLAT, (8.8, 9.2, 8.7, 9.0)])
        sim = B.simulate_discipline_exit(bars, 0, 10.0, 0.03)
        self.assertEqual(sim['reason'], 'sl_gap')
        self.assertAlmostEqual(sim['gross'], -12.0)

    def test_tp_gap_and_tp_intraday(self):
        bars = make_bars([FLAT, (10.4, 10.5, 10.1, 10.2)])
        s3 = B.simulate_discipline_exit(bars, 0, 10.0, 0.03)
        self.assertEqual(s3['reason'], 'tp_gap')
        self.assertAlmostEqual(s3['gross'], 4.0)
        s5 = B.simulate_discipline_exit(bars, 0, 10.0, 0.05)
        self.assertEqual(s5['reason'], 'tp')           # 开 10.4 < 10.5, 盘中 high 10.5
        self.assertAlmostEqual(s5['gross'], 5.0)
        self.assertEqual(s5['exit_day'], 1)

    def test_time_exit_day10_close(self):
        bars = make_bars([FLAT] + [FLAT] * 10)         # index 0 = D, 1..10 = D+1..D+10
        sim = B.simulate_discipline_exit(bars, 0, 10.0, 0.03)
        self.assertEqual(sim['status'], 'ok')
        self.assertEqual(sim['reason'], 'time')
        self.assertEqual(sim['exit_day'], 10)
        self.assertAlmostEqual(sim['gross'], 0.0)
        self.assertAlmostEqual(sim['mfe10'], 1.0)
        self.assertAlmostEqual(sim['mae10'], -1.0)
        self.assertIsNone(sim['first_tp3_day'])

    def test_pending_when_window_incomplete(self):
        bars = make_bars([FLAT] * 6)                   # 只有 D+1..D+5
        sim = B.simulate_discipline_exit(bars, 0, 10.0, 0.03)
        self.assertEqual(sim['status'], 'pending')
        self.assertIsNone(sim['reason'])
        self.assertIsNone(sim['gross'])

    def test_suspended_bar_is_skipped(self):
        rows = [FLAT] + [FLAT] * 10
        rows[2] = (0.0, 0.0, 0.0, 10.0)                # D+2 停牌 (OHLC=0)
        bars = make_bars(rows)
        sim = B.simulate_discipline_exit(bars, 0, 10.0, 0.03)
        self.assertEqual(sim['status'], 'ok')
        self.assertEqual(sim['reason'], 'time')
        self.assertAlmostEqual(sim['gross'], 0.0)
        self.assertAlmostEqual(sim['mae10'], -1.0)     # 不把 0 价当 -100%

    def test_replay_keeps_legal_d5_and_adds_disc(self):
        rows = [
            (9.9, 10.0, 9.8, 10.0),      # D
            (10.0, 10.4, 9.9, 10.1),     # D+1 入场 10.0, 盘中止盈 +3%
            (10.1, 10.2, 10.0, 10.1),    # D+2
            (10.1, 10.3, 10.0, 10.2),    # D+3
            (10.2, 10.4, 10.1, 10.3),    # D+4
            (10.3, 10.6, 10.2, 10.5),    # D+5, 盘中止盈 +5%
        ]
        r = B.replay(make_bars(rows), 0)
        self.assertEqual(r['status'], 'ok')
        self.assertAlmostEqual(r['legal'], 0.7)        # (10.1/10-1)*100-0.3
        self.assertAlmostEqual(r['d5'], 4.7)           # (10.5/10-1)*100-0.3
        self.assertAlmostEqual(r['disc_tp3'], 2.7)     # 10.3/10-1=3.0, -0.3
        self.assertAlmostEqual(r['disc_tp5'], 4.7)
        self.assertEqual(r['disc_tp3_path']['reason'], 'tp')
        self.assertEqual(r['disc_tp3_path']['exit_day'], 1)
        self.assertEqual(r['disc_tp5_path']['exit_day'], 5)

    def test_replay_no_fill_unchanged(self):
        rows = [(9.0, 9.1, 8.9, 10.0), (11.0, 11.0, 11.0, 11.0)]
        r = B.replay(make_bars(rows), 0)
        self.assertEqual(r['status'], 'no_fill')
        self.assertEqual(r['reason'], 'limit_up_open')


def b_row(code, day, dev, amt=2e8, status='ok', legal=1.0, d5=2.0,
          tp3=1.0, tp5=2.0):
    return {'code': code, 'day': day, 'dev': dev, 'amt': amt,
            'status': status, 'reason': None, 'legal': legal, 'd5': d5,
            'disc_tp3': tp3, 'disc_tp5': tp5,
            'disc_reason_tp3': 'tp', 'disc_reason_tp5': 'tp',
            'mfe10': 5.0, 'mae10': -3.0, 'first_tp3_day': 1,
            'first_tp5_day': 2, 'first_sl10_day': None, 'same_day_both': False}


class ApplyBLimitsTest(unittest.TestCase):
    def test_all_off_returns_raw(self):
        raw = [b_row('600000', '20260101', -25.0)]
        sel, meta = B.apply_b_limits(raw, ['20260101'])
        self.assertEqual(sel, raw)
        self.assertEqual(meta['daily_selected'], {})
        self.assertFalse(meta['industry'])

    def test_quantile_pool_lowest_x_pct(self):
        cal = ['20260101']
        raw = [b_row(f'60000{i}', '20260101', -30.0 + i) for i in range(10)]
        sel20, _ = B.apply_b_limits(raw, cal, quantile=20, quantile_basis='pool')
        self.assertEqual(len(sel20), 2)
        self.assertEqual(sorted(r['dev'] for r in sel20), [-30.0, -29.0])
        sel10, _ = B.apply_b_limits(raw, cal, quantile=10, quantile_basis='pool')
        self.assertEqual([r['dev'] for r in sel10], [-30.0])

    def test_quantile_market_basis_uses_dev_hist(self):
        cal = ['20260101']
        raw = [b_row('600001', '20260101', -50.0),
               b_row('600002', '20260101', -45.0)]
        hist = {'20260101': [-50.0, -10.0, -5.0, 0.0, 5.0,
                             10.0, 15.0, 20.0, 25.0, 30.0]}
        pool, _ = B.apply_b_limits(raw, cal, quantile=10, quantile_basis='pool')
        mkt, _ = B.apply_b_limits(raw, cal, quantile=10, quantile_basis='market',
                                  dev_hist=hist)
        self.assertEqual(len(pool), 1)
        self.assertEqual(len(mkt), 2)
        nope, _ = B.apply_b_limits(raw, cal, quantile=10, quantile_basis='market',
                                   dev_hist={})
        self.assertEqual(len(nope), 2)                 # 无当日分布 → 不过滤

    def test_cooldown_first_trigger(self):
        days = [f'2026010{i}' for i in range(1, 7)]
        plan = {
            '20260101': [('A', -30), ('X', -25), ('D', -22)],
            '20260102': [('A', -32), ('X', -26), ('B', -24)],
            '20260103': [('A', -33), ('B', -27), ('D', -35)],
            '20260104': [('B', -28), ('C', -29)],
            '20260105': [('B', -29), ('C', -30)],
            '20260106': [('A', -35), ('B', -30), ('C', -31), ('D', -36)],
        }
        raw = [b_row(c, d, dev) for d in days for c, dev in plan[d]]
        sel, meta = B.apply_b_limits(raw, days, cooldown=2)
        by_day = {}
        for r in sel:
            by_day.setdefault(r['day'], set()).add(r['code'])
        self.assertEqual(by_day.get('20260101'), {'A', 'X', 'D'})
        self.assertEqual(by_day.get('20260102'), {'B'})     # A/X 非首次触发
        self.assertNotIn('20260103', by_day)                # D 冷却期内
        self.assertEqual(by_day.get('20260104'), {'C'})
        self.assertNotIn('20260105', by_day)
        self.assertEqual(by_day.get('20260106'), {'A', 'D'})  # 冷却已满
        self.assertEqual(meta['daily_selected'], {
            '20260101': 3, '20260102': 1, '20260103': 0,
            '20260104': 1, '20260105': 0, '20260106': 2})

    def test_industry_dedup_and_missing(self):
        raw = [b_row('600001', '20260101', -30.0),   # 银行
               b_row('600002', '20260101', -35.0),   # 银行 (更深)
               b_row('600003', '20260101', -25.0),   # 医药
               b_row('600004', '20260101', -40.0),   # 行业缺失
               b_row('600005', '20260101', -28.0)]   # 医药 (更深)
        imap = {'600001': '银行', '600002': '银行',
                '600003': '医药', '600005': '医药'}
        sel, meta = B.apply_b_limits(raw, ['20260101'], industry_map=imap)
        self.assertEqual({r['code'] for r in sel}, {'600002', '600005', '600004'})
        self.assertEqual(meta['industry_skipped'], 2)
        self.assertEqual(meta['industry_missing'], 1)

    def test_max_per_day_rank_deep(self):
        raw = [b_row('600001', '20260101', -20.0),
               b_row('600002', '20260101', -30.0),
               b_row('600003', '20260101', -25.0)]
        sel, meta = B.apply_b_limits(raw, ['20260101'], max_per_day=2, rank='deep')
        self.assertEqual({r['code'] for r in sel}, {'600002', '600003'})
        self.assertEqual(meta['daily_selected']['20260101'], 2)


class SummaryAndIndustryTest(unittest.TestCase):
    def test_discipline_path_summary(self):
        trades = [dict(b_row('600001', '20260101', -25.0),
                       disc_tp3=2.7, disc_tp5=4.7),
                  dict(b_row('600002', '20260101', -25.0, tp3=None, tp5=1.2),
                       disc_tp3=None, disc_reason_tp3=None,
                       disc_reason_tp5='time', mfe10=3.0, mae10=-4.0,
                       first_tp3_day=None, first_tp5_day=None)]
        out = B.discipline_path_summary(trades)
        self.assertEqual(out['tp3']['valid_n'], 1)
        self.assertEqual(out['tp3']['pending'], 1)
        self.assertEqual(out['tp3']['exit_reasons'], {'tp': 1})
        self.assertEqual(out['tp5']['valid_n'], 2)
        self.assertEqual(out['tp5']['exit_reasons'], {'tp': 1, 'time': 1})
        self.assertAlmostEqual(out['tp3']['mfe10']['mean'], 5.0)
        self.assertEqual(out['tp3']['same_day_both'], {'n': 0, 'pct': 0.0})

    def test_yearly_summary(self):
        rows = [b_row('600001', '20220106', -25.0, legal=1.0, d5=2.0),
                b_row('600002', '20220601', -25.0, legal=-0.5, d5=0.0),
                b_row('600003', '20230110', -25.0, legal=2.0, d5=None)]
        y = B.yearly_summary(rows)
        self.assertEqual(y['2022']['n'], 2)
        self.assertAlmostEqual(y['2022']['legal_mean'], 0.25)
        self.assertEqual(y['2022']['legal_win'], 50.0)
        self.assertEqual(y['2023']['legal_mean'], 2.0)
        self.assertEqual(y['2023']['d5_n'], 0)
        self.assertIsNone(y['2023']['d5_mean'])
        self.assertEqual(y['2024']['n'], 0)

    def test_merge_industry_from_em_ok(self):
        uni = {'600000': {'name': 'a', 'mcap': 1, 'industry': None},
               '000001': {'name': 'b', 'mcap': 1, 'industry': None},
               '000002': {'name': 'c', 'mcap': 1, 'industry': None}}
        em = {'600000': {'name': 'a', 'mcap': 1, 'industry': '银行'},
              '000001': {'name': 'b', 'mcap': 1, 'industry': '银行'},
              '999999': {'name': 'z', 'mcap': 1, 'industry': '其他'}}
        with tempfile.TemporaryDirectory() as tmp:
            cache = os.path.join(tmp, 'universe_clist.json')
            with mock.patch.object(B, '_fetch_universe_em', return_value=em):
                ok, note = B.merge_industry_from_em(uni, cache)
            self.assertTrue(ok)
            self.assertIn('2/3', note)
            self.assertEqual(uni['600000']['industry'], '银行')
            self.assertIsNone(uni['000002']['industry'])
            self.assertEqual(set(uni), {'600000', '000001', '000002'})
            with open(cache, encoding='utf-8') as f:
                cached = json.load(f)
            self.assertEqual(cached['data']['000001']['industry'], '银行')

    def test_merge_industry_from_em_degrade(self):
        uni = {'600000': {'name': 'a', 'mcap': 1, 'industry': None}}
        with mock.patch.object(B, '_fetch_universe_em', return_value=None), \
                mock.patch.object(B, '_fetch_industry_em_f10',
                                  return_value=(None, 'F10 不可用')):
            ok, note = B.merge_industry_from_em(uni, None)
        self.assertFalse(ok)
        self.assertIn('clist', note)
        self.assertIn('F10 不可用', note)
        em = {'600000': {'name': 'a', 'mcap': 1, 'industry': None}}
        with mock.patch.object(B, '_fetch_universe_em', return_value=em), \
                mock.patch.object(B, '_fetch_industry_em_f10',
                                  return_value=(None, 'F10 不可用')):
            ok2, note2 = B.merge_industry_from_em(uni, None)
        self.assertFalse(ok2)
        self.assertIn('f100', note2)

    def test_merge_industry_from_em_f10_fallback(self):
        uni = {'600000': {'name': 'a', 'mcap': 1, 'industry': None},
               '000001': {'name': 'b', 'mcap': 1, 'industry': None}}
        f10 = {'600000': '银行-银行', '000001': '银行-银行', '999999': '其他-其他'}
        with mock.patch.object(B, '_fetch_universe_em', return_value=None), \
                mock.patch.object(B, '_fetch_industry_em_f10',
                                  return_value=(f10, '东财 F10 EM2016 二级行业, 3 只')):
            ok, note = B.merge_industry_from_em(uni, None)
        self.assertTrue(ok)
        self.assertIn('EM2016', note)
        self.assertIn('2/2', note)
        self.assertEqual(uni['600000']['industry'], '银行-银行')
        self.assertEqual(uni['000001']['industry'], '银行-银行')


class ReportAndCliTest(unittest.TestCase):
    def _sample_out(self):
        legal = {'n': 10, 'win_rate': 50.0, 'mean': 0.5, 'median': 0.2,
                 'p10': -5.0, 'p5': -8.0, 'min': -10.0, 'max': 5.0,
                 'pf': 1.2, 'lose5': 10.0, 'lose10': 5.0}
        path = {'tp3': {'valid_n': 10, 'pending': 1, 'exit_reasons': {'tp': 6, 'sl': 3, 'time': 1},
                        'mfe10': {'n': 10, 'mean': 6.0, 'median': 5.0, 'p10': 1.0},
                        'mae10': {'n': 10, 'mean': -4.0, 'median': -3.0, 'p10': -9.0},
                        'first_tp3_day': {'n': 10, 'day1_pct': 50.0, 'le2_pct': 70.0,
                                          'le5_pct': 90.0, 'le10_pct': 100.0, 'mean_day': 1.5},
                        'first_tp5_day': {'n': 10, 'day1_pct': 30.0, 'le2_pct': 50.0,
                                          'le5_pct': 80.0, 'le10_pct': 100.0, 'mean_day': 2.5},
                        'first_sl10_day': {'n': 10, 'day1_pct': 0.0, 'le2_pct': 10.0,
                                           'le5_pct': 30.0, 'le10_pct': 30.0, 'mean_day': 3.0},
                        'same_day_both': {'n': 0, 'pct': 0.0}}}
        path['tp5'] = path['tp3']
        blk = {'signals': 10, 'per_day_mean': 1.0, 'per_day_median': 1,
               'legal': legal, 'd5': legal, 'disc_tp3': legal, 'disc_tp5': legal,
               'disc_path': path, 'fills': {'ok': 10}, 'monthly': {}}
        return {
            'meta': {'generated_at': '2026-12-20 00:00:00', 'start': '20260101',
                     'end': '20261218', 'trading_days': 10, 'ma': 60, 'dev': -20,
                     'min_amount_yi': 1.0, 'min_price': 3.0, 'cost_pct': 0.3,
                     'entry': 'D+1 开盘', 'exit': 'legal=D+2 收盘 / d5=D+5 收盘',
                     'disc_exit': 'disc_tp3(+3%/-10%/10日) / disc_tp5(+5%/-10%/10日), 跳空按开盘价',
                     'disc_rule_note': B.DISC_RULE_NOTE,
                     'data': '本地通达信日线 (不复权, 除权样本剔除)',
                     'universe': '主板', 'st_filter': 'eastmoney clist', 'st_skipped': 0,
                     'stocks_scanned': 10, 'ex_div_skipped': 0, 'state_filter': 'none',
                     'state_skipped': 0, 'state_days_on': 10, 'top_n': 0, 'rank': None,
                     'raw_signals': {'A': 10, 'B': 10}, 'elapsed_sec': 1.0},
            'A': blk, 'B': {k: (dict(v) if isinstance(v, dict) else v)
                            for k, v in blk.items()},
        }

    def test_write_md_has_disc_sections(self):
        out = self._sample_out()
        with tempfile.TemporaryDirectory() as tmp:
            mp = os.path.join(tmp, 'ab.md')
            B.write_md(mp, out)
            with open(mp, encoding='utf-8') as f:
                text = f.read()
        for sec in ('## 1.', '## 2.', '## 3.', '## 4.', '## 5.',
                    '## 6. 纪律卖出路径对照', '## 7. 纪律路径分布'):
            self.assertIn(sec, text)
        self.assertIn('disc_tp3', text)
        self.assertIn('disc_tp5', text)
        self.assertIn('不复权数据、0.3% 成本、同日双触止损优先', text)

    def test_write_limit_md_and_acceptance_text(self):
        base = self._sample_out()
        acc = {'pass': False, 'checks': [
            {'name': '日均买入 ≤3 只 (可成交)', 'target': '<= 3.0',
             'actual': '4.5 (9 笔 / 2 交易日)', 'pass': False},
            {'name': '均值 > +0.3%/笔 (legal 口径)', 'target': '> +0.30%',
             'actual': '1.45% (n=9)', 'pass': True}]}
        payload = {
            'meta': {'generated_at': '2026-12-20 00:00:00', 'start': '20260101',
                     'end': '20261218', 'trading_days': 2, 'elapsed_sec': 1.0,
                     'base_report': 'ab.md', 'rule_note': B.DISC_RULE_NOTE,
                     'entry': base['meta']['entry'],
                     'exit': base['meta']['exit'] + ' / disc_tp3 / disc_tp5',
                     'disc_exit': base['meta']['disc_exit'], 'cost_pct': 0.3,
                     'data': base['meta']['data'], 'state_filter': 'none',
                     'top_n': 0, 'raw_signals_B': 12,
                     'limit': {'quantile': 10, 'quantile_basis': 'pool',
                               'cooldown': 5, 'industry': True, 'max_per_day': 0,
                               'rank': 'deep', 'rules_text': ['相对超跌分位']},
                     'industry_filter': '行业去重未启用（无行业数据）: 东财 clist 不可用',
                     'industry_available': False,
                     'quantile_assumption': 'B 池内分位',
                     'cooldown_assumption': '首次触发 + 冷却',
                     'industry_assumption': '同行保留 1 只',
                     'max_per_day_assumption': '不限制'},
            'B_baseline': base['B'], 'B_limited': base['B'],
            'yearly': {'2022': {'n': 0, 'legal_n': 0, 'legal_mean': None,
                                'legal_win': None, 'd5_n': 0, 'd5_mean': None}},
            'acceptance': acc,
            'limit_meta': {'industry_skipped': 0, 'industry_missing': 0,
                           'days_with_selection': 1},
        }
        with tempfile.TemporaryDirectory() as tmp:
            mp = os.path.join(tmp, 'limit.md')
            B.write_limit_md(mp, payload)
            with open(mp, encoding='utf-8') as f:
                text = f.read()
        self.assertIn('## 1. T1 验收自动判定', text)
        self.assertIn('FAIL', text)
        self.assertIn('行业去重未启用（无行业数据）', text)
        self.assertIn('## 3. 逐年', text)

    def test_cli_help_lists_limit_options(self):
        import subprocess
        proc = subprocess.run([sys.executable, os.path.join(ROOT, 'backtest_ab_low.py'),
                               '--help'], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        for opt in ('--limit-quantile', '--limit-quantile-basis', '--limit-cooldown',
                    '--limit-industry', '--limit-max-per-day'):
            self.assertIn(opt, proc.stdout)


if __name__ == '__main__':
    unittest.main()
