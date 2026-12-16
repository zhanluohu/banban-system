"""历史回测三处修复的离线用例: 长假不截断日历 / 成交额补齐与剔除计数 / pf 与胜率自洽."""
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


if __name__ == '__main__':
    unittest.main()
