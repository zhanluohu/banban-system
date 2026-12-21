"""历史回测修复的离线用例: 长假不截断日历 / 成交额补齐与剔除计数 / pf 与胜率自洽 /
s1 竞价 gap 口径 (过滤必须落在 D+1 入场日)."""
import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import backtest_history as H  # noqa: E402


class _FakeStore:
    """只回答 ZT 池: 20261008 之前一个长假区间全部为空."""

    def __init__(self, trading):
        self.trading = set(trading)
        self.asked = []

    def pool(self, kind, day):
        self.asked.append(H._ymd(day))
        if day in self.trading:
            return {'ok': True, 'pool': [{'c': '600000'}], 'reason': ''}
        return {'ok': False, 'pool': [], 'reason': 'ths_empty'}


class CalendarHolidayTest(unittest.TestCase):
    def test_long_holiday_does_not_stop_calendar(self):
        # 10-08 起向前 60 个自然日里有 10-01~10-07 国庆 + 周末 = 连续 11 天空池
        trading = {date(2026, 9, 28), date(2026, 9, 29), date(2026, 9, 30),
                   date(2026, 10, 8), date(2026, 10, 9), date(2026, 10, 12)}
        store = _FakeStore(trading)
        days, missing, scanned = H.build_calendar(store, date(2026, 10, 12), 5, 40)
        self.assertIn(date(2026, 9, 30), days, '国庆长假不应截断日历')
        self.assertEqual(len(days), 5)

    def test_gap_limit_still_guards_data_outage(self):
        store = _FakeStore({date(2026, 10, 12)})
        days, missing, scanned = H.build_calendar(store, date(2026, 10, 12), 5, 40)
        self.assertEqual(days, [date(2026, 10, 12)])
        self.assertEqual(scanned, 15, '连续 15 天空池后停止')


class AmountTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_parse_ths_line(self):
        body = ('quotebridge_v6_line_hs_603926_01_2026({"data":'
                '"20261215,10.0,11.0,9.9,10.5,1000,123450000.00,3.2,,,0;'
                '20261216,10.5,11.2,10.4,11.0,2000,223450000.00,3.4,,,0"})')
        with mock.patch.object(H.R, 'http_get', return_value=body):
            out = H.fetch_ths_amount_year('603926', 2026, self.tmp.name)
        self.assertEqual(out['20261216'], 223450000.0)
        self.assertEqual(len(out), 2)

    def test_missing_returns_none(self):
        with mock.patch.object(H.R, 'http_get', return_value=None):
            self.assertIsNone(H.fetch_ths_amount_year('603926', 2026, self.tmp.name))


class PfConsistencyTest(unittest.TestCase):
    def test_pf_matches_win_rate(self):
        trades = []
        for i, r in enumerate([5, 5, 5, 5, -3, -3, -3, -3, 4, -2] + [2, -1] * 0):
            trades.append({'exits': {'d1': {'status': 'ok', 'ret': r}}})
        st = H.stats_for(trades, 1)
        self.assertEqual(st['n'], 10)
        wr = st['win_rate'] / 100
        expect = round((wr * st['avg_win']) / ((1 - wr) * abs(st['avg_loss'])), 2)
        self.assertAlmostEqual(st['pf'], expect, delta=0.02,
                               msg='pf 必须与胜率/均盈/均亏自洽')

    def test_pf_none_below_ten(self):
        st = H.stats_for([{'exits': {'d1': {'status': 'ok', 'ret': 3}}}] * 9, 1)
        self.assertIsNone(st['pf'], '<10 笔只给胜率')


class _PoolStore:
    """只回答 ZT 池与日线成交额, 供 run_day_strategies 的 s1 回放用."""

    def __init__(self, rows, amounts):
        self.rows = rows
        self.amounts = amounts
        self.amount_missing = 0

    def pool(self, kind, day):
        if kind == 'ZT':
            return {'ok': True, 'pool': self.rows, 'reason': ''}
        return {'ok': True, 'pool': [], 'reason': ''}

    def amount(self, day, code):
        return self.amounts.get(code)


class S1EntryGapTest(unittest.TestCase):
    """s1 的竞价纪律 2~7% 是 D+1 入场日的门槛, 不能用 D 日 gap."""

    DAY = date(2026, 12, 16)
    CODES = ['600000', '600001', '600002']

    def _klines(self):
        return {
            # D 收盘 10.00 → D+1 开盘 10.50 = +5.0% (通过)
            '600000': [{'day': '2026-12-16', 'open': 9.80, 'close': 10.00},
                       {'day': '2026-12-17', 'open': 10.50, 'close': 10.60}],
            # D 收盘 20.00 → D+1 开盘 20.10 = +0.5% (低于 2%, 剔除)
            '600001': [{'day': '2026-12-16', 'open': 19.00, 'close': 20.00},
                       {'day': '2026-12-17', 'open': 20.10, 'close': 20.20}],
            # D+1 无 K 线 → gap 不可判定 (保留, 该笔不进胜率分母)
            '600002': [{'day': '2026-12-16', 'open': 29.00, 'close': 30.00}],
        }

    def test_gap_is_d_plus_1_open_over_d_close(self):
        klines = self._klines()
        kidx = {c: {b['day']: i for i, b in enumerate(bars)} for c, bars in klines.items()}
        gaps = H.make_entry_gap(self.DAY, klines, kidx)(self.CODES)
        self.assertEqual(gaps['600000'], 5.0)
        self.assertEqual(gaps['600001'], 0.5)
        self.assertIsNone(gaps['600002'])

    def test_filter_ignores_d_day_quotes(self):
        klines = self._klines()
        kidx = {c: {b['day']: i for i, b in enumerate(bars)} for c, bars in klines.items()}
        rows = [{'c': c, 'n': n, 'p': 10.0, 'zdp': 9.9, 'fbt': 100000, 'zbc': 0,
                 'lbc': 1, 'hs': 6.0, 'ltsz': 30e8, 'amount': 2e8, 'hybk': '测试'}
                for c, n in zip(self.CODES, ['甲股', '乙股', '丙股'])]
        store = _PoolStore(rows, {c: 2e8 for c in self.CODES})

        def d_day_quotes(_codes):
            raise AssertionError('s1 竞价过滤必须用 D+1 入场日 gap, 不能回落到 D 日行情')

        raw = [{'code': c, 'name': n} for c, n in zip(self.CODES, ['甲股', '乙股', '丙股'])]
        with mock.patch.object(H.R, 'strategy1_竞价追板', return_value=raw):
            got = H.run_day_strategies(self.DAY, store, d_day_quotes, None, None, ['s1'],
                                       H.make_entry_gap(self.DAY, klines, kidx))
        self.assertEqual([r['code'] for r in got['s1']], ['600000', '600002'],
                         'D+1 gap 0.5% 的 600001 必须剔除; 无 D+1 K 线的 600002 保留')


class LegalT1ExitTest(unittest.TestCase):
    """默认出场必须是合法 T+1: open 入场(D+1 开盘) → D+2 收盘, 不得当日回转."""

    DAY = date(2026, 12, 16)

    def _klines(self):
        return [
            {'day': '2026-12-16', 'open': 10.0, 'close': 10.5},   # D
            {'day': '2026-12-17', 'open': 10.4, 'close': 10.6},   # D+1 入场
            {'day': '2026-12-18', 'open': 10.6, 'close': 10.9},   # D+2
            {'day': '2026-12-21', 'open': 10.9, 'close': 11.0},
        ]

    def test_open_entry_exits_at_d2_close(self):
        tr = H.replay_one('s1', {'code': '600000'}, self.DAY, self._klines())
        self.assertEqual(tr['entry_date'], '2026-12-17', '入场仍为 D+1 开盘')
        self.assertEqual(tr['entry_price'], 10.4)
        legal = tr['exits']['legal']
        self.assertEqual(legal['date'], '2026-12-18', '默认出场必须是 D+2 收盘')
        self.assertEqual(legal['ret'], round((10.9 / 10.4 - 1) * 100, 2))

    def test_default_never_sells_on_entry_day(self):
        tr = H.replay_one('s1', {'code': '600000'}, self.DAY, self._klines())
        ok = [v for v in tr['exits'].values() if v.get('status') == 'ok']
        self.assertTrue(ok, '至少应有合法 T+1 出场')
        for row in ok:
            self.assertGreater(row['date'], tr['entry_date'],
                               '任何默认出场都不得落在入场日(D+1 收盘 = 当日回转)')

    def test_no_legacy_key_by_default(self):
        tr = H.replay_one('s1', {'code': '600000'}, self.DAY, self._klines())
        self.assertNotIn('legacy', tr['exits'], '旧口径只能由内部调试开关显式开启')

    def test_s6_close_entry_exits_next_day(self):
        tr = H.replay_one('s6', {'code': '600000'}, self.DAY, self._klines())
        self.assertEqual(tr['entry_date'], '2026-12-16', 's6 入场仍是 D 收盘')
        self.assertEqual(tr['exits']['legal']['date'], '2026-12-17',
                         'close 入场的最早合法卖点是 D+1 收盘')

    def test_legacy_flag_is_same_day_and_flagged(self):
        tr = H.replay_one('s1', {'code': '600000'}, self.DAY, self._klines(),
                          legacy_same_day=True)
        self.assertEqual(tr['exits']['legacy']['date'], tr['entry_date'],
                         'legacy 行就是「D+1 买 D+1 卖」的当日回转')


class StatsDistributionTest(unittest.TestCase):
    def test_stats_include_distribution_fields(self):
        rets = [-10, -7, -3, -1, 0, 2, 5, 8, 10, 12]
        trades = [{'exits': {'legal': {'status': 'ok', 'ret': r, 'ld': r <= -9.8}}}
                  for r in rets]
        st = H.stats_for(trades, 'legal')
        self.assertEqual(st['n'], 10)
        self.assertEqual(st['mean'], 1.6)
        self.assertEqual(st['median'], 1.0)
        self.assertEqual(st['dd7'], 20.0)
        self.assertEqual(st['limit_down'], 10.0)
        self.assertLess(st['p10'], st['median'])


class ReportCaliberMetaTest(unittest.TestCase):
    """P0-1: 报告必须写 exit_rule/fill_check/allow_limit_entry/cost_pct + no_fill 计数."""

    def _payload(self, allow_limit_entry=False, no_fill=1):
        trades = {'s1': [
            {'date': '2026-12-16', 'code': '600000', 'name': '甲股', 'status': 'ok',
             'entry_kind': 'open', 'entry_date': '2026-12-17', 'entry_price': 10.0,
             'exits': {'legal': {'status': 'ok', 'date': '2026-12-18', 'price': 10.2,
                                 'ret': 2.0, 'ld': False}}},
        ] + [{'date': '2026-12-16', 'code': f'60000{i}', 'name': '乙股',
              'status': H.NO_FILL, 'entry_kind': 'open', 'entry_date': None,
              'entry_price': None, 'exits': {}} for i in range(1, no_fill + 1)]}
        fill = {'s1': H.fill_stats(trades['s1'])}
        meta = {'generated_at': '2026-12-20 10:00:00', 'start': '20261216', 'end': '20261218',
                'trading_days': 1, 'strategies': ['s1'], 'holds': [1, 3, 5],
                'entry': {'s1': 'open'},
                'exit_rule': 'legal_t1', 'cost_pct': H.COST_PCT,
                'allow_limit_entry': allow_limit_entry,
                **H.fill_gate_meta(allow_limit_entry, fill, ['s1']),
                'legacy_d1_exit': False, 'qdate_policy': 'content',
                'data_source': 'ths', 'elapsed_sec': 1.0}
        return {'meta': meta,
                'days': [{'date': '20261216', 'zt': 1, 'zb': 0, 'qs': 0, 'lhb': 0,
                          'zt_stale': False, 'zb_stale': False, 'lhb_ok': True,
                          'lhb_reason': '', 'zt_dup_rows': 0, 'zt_qdate': '20261216',
                          'zb_qdate': '', 'quote_derived': 0}],
                'missing_days': [], 'signals': {'s1': []},
                'trades': trades,
                'stats': {'s1': {'legal': H.stats_for(trades['s1'], 'legal'),
                                 'd3': {}, 'd5': {}}},
                'fill': fill, 'online_check': {}, 'no_kline_codes': []}

    def _write(self, payload):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        md = Path(tmp.name) / 'hb.md'
        sc = Path(tmp.name) / 'selfcheck.md'
        H.write_markdown(str(md), payload)
        H.write_selfcheck(str(sc), payload)
        return md.read_text(encoding='utf-8'), sc.read_text(encoding='utf-8')

    def test_meta_carries_four_caliber_fields(self):
        m = self._payload()['meta']
        self.assertEqual(m['exit_rule'], 'legal_t1')
        self.assertEqual(m['fill_check'], 'PASS')
        self.assertIs(m['allow_limit_entry'], False)
        self.assertEqual(m['cost_pct'], H.COST_PCT)
        self.assertEqual(m['no_fill'], {'s1': 1})
        self.assertEqual(m['no_fill_total'], 1)

    def test_markdown_states_fill_check_and_no_fill(self):
        md, sc = self._write(self._payload(no_fill=3))
        self.assertIn('exit_rule=`legal_t1`', md)
        self.assertIn('fill_check=`PASS`', md)
        self.assertIn('allow_limit_entry=`False`', md)
        self.assertIn(f'cost_pct=`{H.COST_PCT}`', md)
        self.assertIn('`no_fill` 合计 3 笔', md)
        self.assertIn('fill_check=PASS', sc)

    def test_allow_limit_entry_marks_fill_check_off(self):
        md, sc = self._write(self._payload(allow_limit_entry=True))
        self.assertEqual(self._payload(True)['meta']['fill_check'], 'OFF')
        self.assertIn('fill_check=`OFF`', md)
        self.assertIn('⚠️ 已用 --allow-limit-entry 关闭', sc)


if __name__ == '__main__':
    unittest.main()
