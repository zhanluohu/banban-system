"""主板边界单测: is_mainboard 只放行沪深主板, 920/900/200/8x/4x 全部拦下.

背景: 920xxx 是北交所新代码段, 旧实现只拦 8/4, 导致历史回测里 920092/920799
混进 s3 信号 (新浪无 K 线 → no_kline). 这是收紧, 不改策略阈值.
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import run_all  # noqa: E402
import backtest_history  # noqa: E402


class MainboardFilterTest(unittest.TestCase):
    def test_mainboard_pass(self):
        for code in ("600376", "601777", "603399", "605058",
                     "000001", "001259", "002045", "003040"):
            self.assertTrue(run_all.is_mainboard(code), code)

    def test_chinext_star_reject(self):
        for code in ("300750", "301029", "688981", "689009"):
            self.assertFalse(run_all.is_mainboard(code), code)

    def test_bse_reject(self):
        # 北交所: 老 8xx/4xx + 新 920 段
        for code in ("830799", "871981", "430047", "920092", "920799"):
            self.assertFalse(run_all.is_mainboard(code), code)

    def test_b_share_reject(self):
        for code in ("900901", "200002"):
            self.assertFalse(run_all.is_mainboard(code), code)

    def test_bond_fund_reject(self):
        # 可转债 11x/12x、基金 5xx 不是股票, 历史池里曾混入
        for code in ("113677", "118064", "123456", "510300"):
            self.assertFalse(run_all.is_mainboard(code), code)

    def test_empty_reject(self):
        for code in ("", None):
            self.assertFalse(run_all.is_mainboard(code), code)

    def test_history_rows_drop_bse(self):
        """历史回测的 s3/s5 入参也走 is_mainboard, 920 票不能再生成信号行."""
        pool = [{"c": "920092", "n": "汉鑫科技", "ltsz": 20e8, "amount": 2e8,
                 "hs": 10, "fbt": 100000, "zbc": 0, "lbc": 1},
                {"c": "600000", "n": "浦发银行", "ltsz": 20e8, "amount": 2e8,
                 "hs": 10, "fbt": 100000, "zbc": 0, "lbc": 1}]
        codes = [r["代码"] for r in backtest_history.to_strategy_rows(pool)]
        self.assertEqual(codes, ["600000"])


if __name__ == "__main__":
    unittest.main()
