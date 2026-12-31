"""情绪闸门 v2 (全市场口径 + 72/67/61/7) 回归用例.

数据: tests/fixtures/ths60_summary.json = 架构师共享的 59 日回放摘要 (已剔除 2026-11-02).
口径: rate=(A+B)/(C+B), A=涨停池炸过板, B=炸板池去重新增, C=涨停只数; 不做主板/ST 过滤.
"""
import json
import sys
import unittest
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import run_all  # noqa: E402

FIX = ROOT / "tests" / "fixtures"
DIST_KEYS = ['冰点/退潮', '分歧期', '震荡期', '回暖期', '主升期']


def _rows59():
    with (FIX / "ths60_summary.json").open(encoding="utf-8") as f:
        rows = json.load(f)
    return [r for r in rows if r['date'] != '20261102']


def _dist(ice_line):
    c = Counter()
    for r in _rows59():
        if r['rate_ours'] >= ice_line:
            c['冰点/退潮'] += 1
        elif r['rate_ours'] >= 67:
            c['分歧期'] += 1
        elif r['rate_ours'] >= 61:
            c['震荡期'] += 1
        elif (r['max_board'] or 0) < 7:
            c['回暖期'] += 1
        else:
            c['主升期'] += 1
    return [c[k] for k in DIST_KEYS]


class PhaseV2Test(unittest.TestCase):
    def test_thresholds_registered(self):
        p = run_all.RULES['参数']
        self.assertEqual((p['BLOW_UP_PAUSE'], p['BLOW_UP_REDUCE'], p['BLOW_UP_MID'],
                          p['MAIN_UP_BOARD']), (72, 67, 61, 7))
        # 2027-01-01 用户操盘体系: 情绪定仓位 (上升100 / 均衡50 / 退潮0)
        self.assertEqual(run_all.POS_BY_PHASE['回暖期'], 50, "均衡期 50%")
        self.assertEqual(run_all.POS_BY_PHASE['主升期'], 100, "上升期 100%")
        self.assertEqual(run_all.POS_BY_PHASE['冰点/退潮'], 0, "退潮期 0%")
        self.assertEqual(run_all.POS_SHADOW, {'回暖期': 80, '主升期': 100})
        self.assertEqual(run_all.RATE_FLOOR_DEGRADED, 72.0)

    def test_classify_phase_boundaries(self):
        cp = run_all.classify_phase
        self.assertEqual(cp(72.0, 5)[0], '冰点/退潮')
        self.assertEqual(cp(71.99, 5)[0], '分歧期')
        self.assertEqual(cp(67.0, 5)[0], '分歧期')
        self.assertEqual(cp(66.99, 5)[0], '震荡期')
        self.assertEqual(cp(61.0, 5)[0], '震荡期')
        self.assertEqual(cp(60.99, 6)[0], '回暖期')
        self.assertEqual(cp(60.99, 7)[0], '主升期')
        self.assertEqual(cp(10.0, 1)[0], '冰点/退潮', "最高板≤1 → 冰点")
        self.assertEqual(cp(10.0, 0, max_board_ok=False)[0], '回暖期',
                         "最高板字段缺失/0 不得触发≤1 冰点")

    def test_59day_distribution(self):
        """59 日回放: 72/67/61/≥7 下五档天数 (架构师口径 73 线时为 14/15/11/11/8)."""
        d72 = _dist(72)
        self.assertEqual(len(_rows59()), 59)
        self.assertEqual(d72, [16, 13, 11, 11, 8],
                         f"72 线分布实测 {d72}; 24/25/19/19/14 对应 73 线 (见下一条)")
        d73 = _dist(73)
        self.assertEqual(d73, [14, 15, 11, 11, 8], "73 线才是二十四/二十五口径")
        for a, b in zip(d72, [16, 13, 11, 11, 8]):
            self.assertLessEqual(abs(a - b), 1, "±1 天容差")

    def test_degraded_floor_72(self):
        zt = [{'c': f'6000{i:02d}', 'n': f'甲{i}', 'zbc': 0, 'lbc': 3} for i in range(10)]
        sent = run_all.analyze_sentiment(zt, zbd_count=0, degraded=True,
                                         rate_floor=run_all.RATE_FLOOR_DEGRADED)
        self.assertEqual(sent['blow_up_true_rate'], 72.0)
        self.assertEqual(sent['phase'], '冰点/退潮')
        self.assertFalse(sent['strategies_on'])
        self.assertTrue(sent['degraded'])

    def test_max_board_missing_degrades_not_ice(self):
        zt = [{'c': f'6000{i:02d}', 'n': f'甲{i}', 'zbc': 0} for i in range(10)]  # 无 lbc
        sent = run_all.analyze_sentiment(zt, zb_new_override=0)
        self.assertTrue(sent['degraded'])
        self.assertIn('max_board_missing', sent['degraded_reason'])
        self.assertIn('lbc_missing', sent['degraded_reason'])
        self.assertFalse(sent['max_board_ok'])
        self.assertNotEqual(sent['phase'], '冰点/退潮', "缺失不得当 ≤1 用")
        self.assertTrue(sent['strategies_on'])

    def test_pool_completeness(self):
        good = [{'open_num': 1}, {'open_num': 0}]
        ok, why = run_all.check_pool_completeness(good, 2)
        self.assertTrue(ok, why)
        ok, why = run_all.check_pool_completeness(good[:1], 2)
        self.assertFalse(ok)
        self.assertIn('page_truncated', why)
        half = [{'open_num': 1}, {'open_num': None}, {'open_num': None}]
        ok, why = run_all.check_pool_completeness(half, 3)
        self.assertFalse(ok)
        self.assertIn('open_num_coverage=33.3%', why)


if __name__ == '__main__':
    unittest.main()
