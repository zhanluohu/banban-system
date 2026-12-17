"""每策略输出上限 5 只回归 (用户要求: 卡片太多看不过来).

覆盖:
  - 命中 8 只 → 输出 5 只, 且是按各策略现有排序取的前 5 (只删尾部, 不重排)
  - 其他策略不受影响; 影子 s11 同样受 5 只上限约束
  - 与冰点清空/权重截断取更严者 (已清空成 0 只时不会再补到 5 只)
  - JSON 里 counts 与各策略列表长度一致, 截断元信息 before > after = limit
"""
import inspect
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import run_all  # noqa: E402


def _row(code, score):
    return {'code': code, 'name': f'测试{code[-2:]}', 'score': score, 'reasons': []}


def _mapping(overrides=None):
    """构造 11 策略的最小 mapping: 默认每策略 2 只, overrides 覆盖指定 short."""
    base = {short: [_row(f'6009{i:02d}', 60), _row(f'6008{i:02d}', 50)]
            for i, short in enumerate(run_all.CANON_SHORTS)}
    base.update(overrides or {})
    return [(short, base[short]) for short in run_all.CANON_SHORTS], base


class CapStrategyOutputTest(unittest.TestCase):
    def test_caps_eight_to_top5_keeping_existing_order(self):
        # s3 命中 8 只: 已按 score 降序排好 (各策略自己的排序规则)
        eight = [_row(f'60110{i}', 90 - i * 10) for i in range(8)]
        self.assertEqual([r['score'] for r in eight], [90, 80, 70, 60, 50, 40, 30, 20])
        mapping, _ = _mapping({'s3': eight})

        truncated = run_all.cap_strategy_output(mapping)

        lst = dict(mapping)['s3']
        self.assertEqual(len(lst), 5)
        self.assertEqual([r['code'] for r in lst],
                         [r['code'] for r in eight[:5]], '被截断的必须是尾部, 不能重排')
        self.assertEqual(truncated[run_all.BY_SHORT['s3']['key']],
                         {'limit': 5, 'before': 8, 'after': 5})

    def test_other_strategies_untouched(self):
        eight = [_row(f'60120{i}', 90 - i) for i in range(8)]
        mapping, _ = _mapping({'s1': eight})
        before = {short: list(lst) for short, lst in mapping}

        run_all.cap_strategy_output(mapping)

        for short, lst in mapping:
            if short == 's1':
                continue
            self.assertEqual(lst, before[short], f'{short} 不应被改动')
            self.assertEqual(len(lst), 2)

    def test_shadow_s11_also_capped(self):
        seven = [_row(f'60130{i}', 70 - i) for i in range(7)]
        mapping, _ = _mapping({'s11': seven})

        truncated = run_all.cap_strategy_output(mapping)

        self.assertEqual(len(dict(mapping)['s11']), 5)
        self.assertIn(run_all.BY_SHORT['s11']['key'], truncated)

    def test_stricter_of_ice_clear_and_cap_wins(self):
        # 冰点清空先发生 → 0 只; 上限只删尾部, 不能再变回 5 只
        mapping, _ = _mapping({'s9': []})
        truncated = run_all.cap_strategy_output(mapping)
        self.assertEqual(dict(mapping)['s9'], [])
        self.assertNotIn(run_all.BY_SHORT['s9']['key'], truncated)

        # 权重截断先发生 → 2 只; 上限不放大
        two = [_row('60140' + str(i), 60) for i in range(2)]
        mapping, _ = _mapping({'s5': two})
        self.assertEqual(run_all.cap_strategy_output(mapping), {})
        self.assertEqual(len(dict(mapping)['s5']), 2)

    def test_run_wires_cap_before_print_and_json_meta(self):
        src = inspect.getsource(run_all.run)
        self.assertIn('cap_strategy_output(mapping)', src)
        # 截断必须在冰点清空之后 (取更严者)
        self.assertLess(src.index('lst.clear()'), src.index('cap_strategy_output(mapping)'))
        self.assertIn("out['strategy_truncation']", src)
        self.assertIn("out['counts']", src)


class ResultJsonCapTest(unittest.TestCase):
    """已落地 JSON 的契约: counts 与列表长度一致, 截断条数不超过上限."""

    def setUp(self):
        with (ROOT / 'run_all_result.json').open(encoding='utf-8') as f:
            self.data = json.load(f)
        with (ROOT / 'strategy_manifest.json').open(encoding='utf-8') as f:
            self.keys = [s['key'] for s in json.load(f)['strategies']]

    def test_counts_match_list_lengths(self):
        counts = self.data.get('counts')
        self.assertIsInstance(counts, dict, 'JSON 必须输出 counts (与列表长度同源)')
        for key in self.keys:
            self.assertEqual(counts[key], len(self.data[key]), f'{key} counts 与列表长度不一致')

    def test_no_strategy_exceeds_limit(self):
        for key in self.keys:
            self.assertLessEqual(len(self.data[key]), run_all.MAX_PER_STRATEGY,
                                 f'{key} 超过每策略上限')

    def test_truncation_meta_is_consistent(self):
        trunc = self.data.get('strategy_truncation')
        self.assertIsInstance(trunc, dict, 'JSON 必须输出 strategy_truncation')
        for key, info in trunc.items():
            self.assertIn(key, self.keys)
            self.assertEqual(info['limit'], run_all.MAX_PER_STRATEGY)
            self.assertGreater(info['before'], info['after'], f'{key} 未截断却出现在元信息里')
            self.assertEqual(info['after'], len(self.data[key]))


if __name__ == '__main__':
    unittest.main()
