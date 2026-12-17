"""T+1 个股级样本复算的纯函数回归 (tools/t1_danger_stats.py).

只测离线可复现的筛选/统计: 形态阈值 (严格 >15%)、去重口径、候选行跌停率。
网络取数不在这里跑, 实跑复算命令见 docs/SPEC-T1-risk-gate-v1.md §10.7。
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import t1_danger_stats as T  # noqa: E402


def _row(code, date, dev, turn=None, lhb=None, d1=None, d3=None, d5=None):
    return {'code': code, 'date': date, 'ma20_dev': dev, 'turnover': turn,
            'lhb_net': lhb, 'd1': d1, 'd3': d3, 'd5': d5}


class SelectDangerTest(unittest.TestCase):
    def test_strict_thresholds(self):
        rows = [
            _row('600001', '20260101', 15.0, 30.0),    # 等于 15% 不选
            _row('600002', '20260101', 20.0, 15.0),    # 等于 15% 换手不选
            _row('600003', '20260101', 20.0, 20.0),    # 选中
            _row('600004', '20260101', 20.0, None, -0.1),  # 龙虎榜净卖选中
            _row('600005', '20260101', 20.0, None, None),  # 两个 arm 都缺 → 不选
            _row('600006', '20260101', None, 30.0),    # 无 MA20 → 不选
        ]
        got = {r['code'] for r in T.select_danger(rows)}
        self.assertEqual(got, {'600003', '600004'})

    def test_rounds_dev_like_runtime_gate(self):
        """run_all.t1_stock_flags 先 round(dev,1) 再比 15%, 复算必须同口径."""
        rows = [
            _row('600001', '20260101', 15.04, 30.0),  # round=15.0 → 不选
            _row('600002', '20260101', 15.05, 30.0),  # round=15.1 → 选
        ]
        got = {r['code'] for r in T.select_danger(rows)}
        self.assertEqual(got, {'600002'})

    def test_summary_dedupes_median_but_keeps_rows_for_limitdown(self):
        rows = [
            _row('600001', '20260101', 20.0, 20.0, d1=-10.0, d3=-5.0, d5=-8.0),
            _row('600001', '20260101', 20.0, 20.0, d1=-2.0, d3=-5.0, d5=-8.0),  # 跨策略重复
            _row('600002', '20260102', 16.0, None, -0.5, d1=1.0, d3=-1.0, d5=-7.0),
        ]
        stats = T.summarize(T.select_danger(rows))
        self.assertEqual(stats['n_rows'], 3)
        self.assertEqual(stats['n_unique'], 2)
        self.assertEqual(stats['range'], '20260101-20260102')
        self.assertEqual(stats['unique']['d5']['median'], -7.5)   # (-8 + -7) / 2
        self.assertEqual(stats['unique']['d1']['loss_pct'], 50.0)  # -10 / +1
        # 候选行口径: 3 行里 1 行 D+1 跌停
        self.assertEqual(stats['d1_limitdown_rows'], 33.3)

    def test_missing_holds_are_not_counted_as_zero(self):
        rows = [_row('600001', '20260101', 20.0, 20.0, d1=-1.0, d3=None, d5=None)]
        stats = T.summarize(T.select_danger(rows))
        self.assertEqual(stats['unique']['d1']['n'], 1)
        self.assertEqual(stats['unique']['d3']['n'], 0)
        self.assertEqual(stats['unique']['d5']['n'], 0)


if __name__ == '__main__':
    unittest.main()
