"""tools/equity_stats.py 回归 —— 最大回撤 / 夏普 / 连亏 / 净值曲线口径.

锁死四件事:
  1. 日收益 = 当日等权平均（同日多笔不是相加）
  2. 净值 = 按日复利，最大回撤取「峰值→谷底」最大跌幅（峰值只看历史）
  3. 样本不足 / std=0 → 指标为 None，不返回 0 也不返回 inf
  4. 输入里的 None / bool / 空日期被跳过，不按 0 计入
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from equity_stats import (  # noqa: E402
    daily_returns, equity_series, equity_stats, loss_streak, max_drawdown, sharpe,
)


class DailyReturnsTest(unittest.TestCase):
    def test_same_day_is_equal_weight_mean(self):
        daily = daily_returns([("2026-01-05", 10.0), ("2026-01-05", -4.0),
                               ("2026-01-06", 2.0)])
        self.assertEqual(daily, [("2026-01-05", 3.0, 2), ("2026-01-06", 2.0, 1)])

    def test_bad_values_skipped_not_zero(self):
        daily = daily_returns([("2026-01-05", None), ("2026-01-05", True),
                               ("", 5.0), ("2026-01-05", "abc")])
        self.assertEqual(daily, [])


class EquitySeriesTest(unittest.TestCase):
    def test_compounding(self):
        series = equity_series([("d1", 10.0, 1), ("d2", -10.0, 1)])
        self.assertEqual(series[0][1], 1.1)
        self.assertAlmostEqual(series[1][1], 0.99, places=6)


class MaxDrawdownTest(unittest.TestCase):
    def test_peak_then_trough(self):
        series = [("d1", 1.0), ("d2", 1.2), ("d3", 0.9), ("d4", 1.25)]
        mdd = max_drawdown(series)
        self.assertAlmostEqual(mdd["mdd_pct"], -25.0, places=2)   # 1.2 → 0.9
        self.assertEqual(mdd["peak_date"], "d2")
        self.assertEqual(mdd["trough_date"], "d3")
        self.assertTrue(mdd["recovered"])                          # 1.25 > 1.2

    def test_monotonic_up_has_no_drawdown(self):
        mdd = max_drawdown([("d1", 1.0), ("d2", 1.1), ("d3", 1.2)])
        self.assertEqual(mdd["mdd_pct"], 0.0)

    def test_empty(self):
        self.assertIsNone(max_drawdown([])["mdd_pct"])


class SharpeTest(unittest.TestCase):
    def test_constant_returns_give_none(self):
        self.assertIsNone(sharpe([1.0, 1.0, 1.0]))       # std=0 → None（不是 inf）

    def test_single_sample_gives_none(self):
        self.assertIsNone(sharpe([1.0]))

    def test_sign_and_scale(self):
        # 全部正收益 → 正夏普；带一根大阴线 → 负夏普
        self.assertGreater(sharpe([1.0, 1.2, 0.8, 0.9]), 0)
        self.assertLess(sharpe([0.1, 0.1, 0.1, 0.2, -0.6]), 0)


class LossStreakTest(unittest.TestCase):
    def test_longest_run(self):
        self.assertEqual(loss_streak([1, -1, -2, 3, -1, -1, -1, 2]), 3)

    def test_all_positive(self):
        self.assertEqual(loss_streak([1, 2, 3]), 0)

    def test_skips_none(self):
        self.assertEqual(loss_streak([None, -1, None, -2]), 2)


class EquityStatsTest(unittest.TestCase):
    def test_summary_fields(self):
        pairs = [("2026-01-05", 10.0), ("2026-01-06", -20.0), ("2026-01-07", 5.0)]
        st = equity_stats(pairs)
        self.assertEqual(st["daily_days"], 3)
        self.assertEqual(st["daily_n"], 3)
        self.assertAlmostEqual(st["total_return_pct"], -7.6, places=1)
        self.assertLess(st["mdd_pct"], 0)
        self.assertEqual(st["worst_day_pct"], -20.0)
        self.assertEqual(st["best_day_pct"], 10.0)
        self.assertIsNotNone(st["sharpe"])

    def test_empty_input_all_none(self):
        st = equity_stats([])
        self.assertIsNone(st["mdd_pct"])
        self.assertIsNone(st["equity_end"])
        self.assertIsNone(st["sharpe"])
        self.assertEqual(st["loss_streak"], 0)


if __name__ == "__main__":
    unittest.main()
