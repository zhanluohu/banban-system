"""成交可行性闸门 (台账 #30) 回归: 入场价封涨停价 → no_fill, 不产生成交/不进分母.

覆盖: open 入场一字板 / open 入场差一分可成交 / close 入场封板 / 关闭闸门的旧口径 /
缺前一日 bar 时不因缺数据丢样本。
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import backtest_history as B  # noqa: E402


def bars(entry_open, d0_close=10.00, d0_open=9.80):
    """D=12-14, D+1=12-15, D+2=12-16, D+5=12-19 的合成 K 线."""
    return [
        {'day': '2026-12-14', 'open': d0_open, 'close': d0_close, 'high': 10.1, 'low': 9.7},
        {'day': '2026-12-15', 'open': entry_open, 'close': entry_open, 'high': entry_open,
         'low': entry_open},
        {'day': '2026-12-16', 'open': 11.5, 'close': 11.6, 'high': 11.7, 'low': 11.4},
        {'day': '2026-12-17', 'open': 11.6, 'close': 11.7, 'high': 11.8, 'low': 11.5},
        {'day': '2026-12-18', 'open': 11.7, 'close': 11.8, 'high': 11.9, 'low': 11.6},
        {'day': '2026-12-19', 'open': 11.8, 'close': 11.9, 'high': 12.0, 'low': 11.7},
    ]


def run_one(klines, strategy='s1', allow=False):
    return B.replay_one(strategy, {'code': '600000', 'name': '测试'},
                        B._norm_date('2026-12-14'), klines, allow_limit_entry=allow)


class FillGateTest(unittest.TestCase):
    def test_open_at_limit_up_is_no_fill(self):
        t = run_one(bars(11.00))          # 昨收 10.00 → 涨停价 11.00
        self.assertEqual(t['status'], B.NO_FILL)
        self.assertEqual(t['no_fill_reason'], 'limit_up_open')
        self.assertIsNone(t['entry_price'])
        self.assertEqual(t['exits'], {})

    def test_open_just_below_limit_up_is_filled(self):
        t = run_one(bars(10.99))
        self.assertEqual(t['status'], 'ok')
        self.assertAlmostEqual(t['entry_price'], 10.99)
        self.assertIn(B.LEGAL_EXIT_KEY, t['exits'])

    def test_close_entry_at_limit_up_is_no_fill(self):
        # s6 = D 收盘买; D 收盘 10.00 而 D-1 收盘 9.09 → 涨停价 10.00
        k = bars(10.99, d0_close=10.00)
        k.insert(0, {'day': '2026-12-11', 'open': 9.0, 'close': 9.09, 'high': 9.1, 'low': 8.9})
        t = run_one(k, strategy='s6')
        self.assertEqual(t['status'], B.NO_FILL)
        self.assertEqual(t['no_fill_reason'], 'limit_up_close')

    def test_allow_limit_entry_restores_legacy_behaviour(self):
        t = run_one(bars(11.00), allow=True)
        self.assertEqual(t['status'], 'ok')
        self.assertAlmostEqual(t['entry_price'], 11.00)

    def test_missing_previous_bar_keeps_sample(self):
        k = bars(11.00)
        k[0]['close'] = 0                  # 前一日收盘不可用 → 无法判定, 不丢样本
        t = run_one(k, allow=False)
        self.assertEqual(t['status'], 'ok')

    def test_limit_up_price_rounding(self):
        self.assertEqual(B.limit_up_price(3.33), 3.66)   # 3.663 → 3.66
        self.assertEqual(B.limit_up_price(10.00), 11.00)
        self.assertIsNone(B.limit_up_price(None))

    def test_fill_stats_counts_no_fill(self):
        trades = [run_one(bars(11.00)), run_one(bars(10.99))]
        st = B.fill_stats(trades)
        self.assertEqual(st['signals'], 2)
        self.assertEqual(st[B.NO_FILL], 1)
        self.assertEqual(st['filled'], 1)


if __name__ == '__main__':
    unittest.main()
