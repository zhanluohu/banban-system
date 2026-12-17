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


class ReplayEntryPriceTest(unittest.TestCase):
    """s3 回测必须用 D+1 开盘 (D 收盘=涨停价不可成交); s6 保持 D 收盘."""

    DAY = date(2026, 12, 15)
    KLINES = [
        {'day': '2026-12-15', 'open': 9.8, 'close': 10.0},
        {'day': '2026-12-16', 'open': 10.8, 'close': 11.0},
        {'day': '2026-12-17', 'open': 11.2, 'close': 11.5},
        {'day': '2026-12-18', 'open': 11.6, 'close': 11.8},
    ]

    def test_s3_enters_at_d1_open(self):
        tr = H.replay_one('s3', {'code': '600001'}, self.DAY, self.KLINES)
        self.assertEqual(H.ENTRY_KIND['s3'], 'open')
        self.assertEqual(tr['entry_kind'], 'open')
        self.assertEqual(tr['entry_date'], '2026-12-16')
        self.assertEqual(tr['entry_price'], 10.8, 's3 可执行版 = D+1 开盘, 不是 D 收盘涨停价 10.0')

    def test_s6_keeps_d0_close(self):
        tr = H.replay_one('s6', {'code': '600001'}, self.DAY, self.KLINES)
        self.assertEqual(H.ENTRY_KIND['s6'], 'close')
        self.assertEqual(tr['entry_date'], '2026-12-15')
        self.assertEqual(tr['entry_price'], 10.0, 's6 不要求封板, 收盘价可成交 → 保持 D 收盘')

    def test_report_marks_s3_executable_and_voids_old_win_rate(self):
        payload = {
            'meta': {'strategies': ['s3'], 'start': '2026-12-15', 'end': '2026-12-18',
                     'trading_days': 4, 'qdate_policy': 'content', 'entry': {'s3': 'open'},
                     'data_source': 'test', 'generated_at': 'now', 'elapsed_sec': 0},
            'missing_days': [], 'days': [], 'signals': {'s3': []},
            'stats': {'s3': {f'd{h}': {'n': 0} for h in H.HOLDS}},
            'online_check': {},
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'report.md'
            H.write_markdown(str(path), payload)
            text = path.read_text(encoding='utf-8')
        self.assertIn('s3 可执行版本 ≠ 原 s3', text)
        self.assertIn('56.5%', text)
        self.assertIn('作废', text)
        self.assertIn('D+1 开盘', text)


if __name__ == '__main__':
    unittest.main()
