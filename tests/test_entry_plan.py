"""持有与预期收益 v1 回归 (docs/输出契约-持有与预期收益-v1.md).

锁死:
  - 入场分类判定顺序 (lb>=3 越界 / s6s8s9s11 低吸 / 一板 / 二板缩量·未验证·放量 /
    s7 与无板数一律 out_of_scope)
  - 持有区间 best = argmax(中位), 无样本用三类默认窗口
  - 分布 n<30 必须标「样本不足」, 无样本全 null + 原因
  - 置信度封顶 (insufficient 0.40 / no_* 与 out_of_scope 0.20 / t1_danger 0.30)
  - 9 条证据槽位 + support_count 自洽
  - 250 日位置 / 行业位置 缺数据写 null 与 unknown, 不猜
  - validate_result 对 entry_plan 的类型/枚举/价格序做闸门
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
TOOLS = ROOT / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import run_all  # noqa: E402
import validate_result  # noqa: E402


def _bars(n=250, base=10.0, step=0.02):
    """造 n 根日K: 收盘等差数列, 高 = 收盘 + 0.1."""
    out = []
    for i in range(n):
        c = base + i * step
        out.append({'day': f'2026-{(i % 12) + 1:02d}-{(i % 28) + 1:02d}',
                    'open': c, 'high': round(c + 0.1, 2), 'low': round(c - 0.1, 2),
                    'close': round(c, 2)})
    return out


ZB_POOL = [{'代码': '600001', '名称': '测试一', '连板数': 2, '炸板次数': 1,
            '首次封板时间': '09:35:00', '成交额': 2e8, '换手率': 12.3, '最新价': 10.5,
            '流通市值': 50e8, '涨幅': 10.0, '行业': '专用设备', '今日封单': 1e8}]
D1_POOL = [{'代码': '600001', '名称': '测试一', '连板数': 1, '炸板次数': 0,
            '首次封板时间': '09:40:00', '成交额': 4e8, '换手率': 9.0, '最新价': 9.5,
            '流通市值': 48e8, '涨幅': 10.0, '行业': '专用设备', '今日封单': 1e8}]
SECTOR = {'hybk_stats': [
    {'name': '专用设备', 'zt_count': 4, 'max_lb': 2, 'zb_rate': 25.0,
     'board_mood': '⚠️有分歧', 'watch': True, 'declining': False,
     'stocks': [{'code': '600001', 'name': '测试一', 'lb': 2, 'pct': 10.0, 'zbc': 1},
                {'code': '600009', 'name': '测试二', 'lb': 1, 'pct': 9.9, 'zbc': 0}]},
    {'name': '孤立行业B', 'zt_count': 1, 'max_lb': 1, 'zb_rate': 0.0,
     'board_mood': '✅一致', 'watch': False, 'declining': False,
     'stocks': [{'code': '600002', 'name': '测试三', 'lb': 1, 'pct': 10.0, 'zbc': 0}]},
]}


class ClassifyTest(unittest.TestCase):
    def test_s7_is_out_of_scope_because_lb_is_volume_ratio(self):
        self.assertEqual(run_all.classify_entry_type('s7', 1.6, None)[0], 'out_of_scope')

    def test_high_board_wins_over_dip_buy(self):
        self.assertEqual(run_all.classify_entry_type('s8', 3, 0.7)[0], 'high_board')

    def test_first_board(self):
        self.assertEqual(run_all.classify_entry_type('s1', 1, 0.7)[0], 'first_board')

    def test_second_board_three_branches(self):
        self.assertEqual(run_all.classify_entry_type('s5', 2, 0.8)[0],
                         'second_board_shrink')
        self.assertEqual(run_all.classify_entry_type('s5', 2, None)[0],
                         'second_board_unverified')
        self.assertEqual(run_all.classify_entry_type('s5', 2, 1.4)[0],
                         'second_board_expand')

    def test_missing_board_is_out_of_scope(self):
        self.assertEqual(run_all.classify_entry_type('s10', None, 1.2)[0], 'out_of_scope')

    def test_dip_buy_strategies(self):
        for short in ('s6', 's8', 's9', 's11'):
            self.assertEqual(run_all.classify_entry_type(short, None, None)[0], 'dip_buy')


class HoldDaysTest(unittest.TestCase):
    def test_calibrated_best_is_argmax_median(self):
        cohort = {'n': 200, 'legal': {'median': -2.2}, 'd3': {'median': -3.4},
                  'd5': {'median': -4.0}}
        h = run_all._entry_hold_days('second_board_shrink', cohort)
        self.assertEqual(h['best'], 1)
        self.assertTrue(h['calibrated'])
        self.assertEqual((h['min'], h['max']), (1, 2))
        self.assertTrue(h['note'])

    def test_calibrated_picks_longer_window_when_better(self):
        cohort = {'n': 200, 'legal': {'median': -3.0}, 'd3': {'median': -1.0},
                  'd5': {'median': -0.5}}
        h = run_all._entry_hold_days('first_board', cohort)
        self.assertEqual(h['best'], 5)
        self.assertEqual((h['min'], h['max']), (4, 5))   # min=best-1 起, 上限 5

    def test_small_sample_keeps_default_window(self):
        cohort = {'n': 12, 'legal': {'median': -2.0}, 'd3': {'median': -1.0},
                  'd5': {'median': -3.0}}
        h = run_all._entry_hold_days('dip_buy', cohort)
        self.assertFalse(h['calibrated'])
        self.assertIsNone(h['best'])
        self.assertEqual((h['min'], h['max']), (3, 5))
        self.assertIn('样本不足', h['note'])

    def test_no_cohort_uses_default_window(self):
        h = run_all._entry_hold_days('dip_buy', None)
        self.assertFalse(h['calibrated'])
        self.assertEqual((h['min'], h['max'], h['basis']), (3, 5, 'entry_type_default'))

    def test_out_of_scope_has_no_window(self):
        h = run_all._entry_hold_days('high_board', None)
        self.assertEqual((h['min'], h['max'], h['best']), (None, None, None))
        self.assertEqual(h['basis'], 'out_of_scope')


class ExpectedReturnTest(unittest.TestCase):
    def test_insufficient_labels_sample_lack(self):
        cohort = {'key': 'first_board:s1', 'n': 12,
                  'legal': {'n': 12, 'p10': -9.0, 'median': -1.2, 'p90': 6.0,
                            'mean': -0.9, 'win_rate': 41.0, 'dd7': 17.0,
                            'limit_down': 2.0},
                  'sample_range': '20251208-20261218'}
        exp = run_all._entry_expected_return(cohort, 'insufficient', 'first_board',
                                             {'best': 1}, 's1')
        self.assertEqual(exp['sample_status'], 'insufficient')
        self.assertIn('样本不足', exp['label'])
        self.assertEqual(exp['n'], 12)
        self.assertEqual(exp['legal_t1']['n'], 12)

    def test_no_backtest_strategy_reports_reason(self):
        exp = run_all._entry_expected_return(None, 'none', 'first_board', {}, 's2')
        self.assertEqual(exp['sample_status'], 'no_backtest')
        self.assertIsNone(exp['p10'])
        self.assertEqual(exp['n'], 0)

    def test_out_of_scope_has_null_distribution(self):
        exp = run_all._entry_expected_return(None, 'none', 'out_of_scope', {}, 's10')
        self.assertEqual(exp['sample_status'], 'out_of_scope')
        self.assertIsNone(exp['median'])

    def test_calibration_caliber_is_executable(self):
        cohort = {'key': 'first_board:s3', 'n': 2813,
                  'legal': {'n': 2813, 'p10': -8.1, 'median': -1.3, 'p90': 6.3,
                            'mean': -0.7, 'win_rate': 41.5, 'dd7': 14.3,
                            'limit_down': 2.8},
                  'd3': {'n': 2807, 'p10': -9.8, 'median': -1.5, 'p90': 6.1,
                         'mean': -0.8, 'win_rate': 40.6, 'dd7': 20.6, 'limit_down': 2.9},
                  'sample_range': '20251208-20261218'}
        exp = run_all._entry_expected_return(cohort, 'exact', 'first_board',
                                             {'best': 3}, 's3')
        self.assertEqual(exp['sample_status'], 'ok')
        self.assertEqual(exp['exit_rule'], 'hold_d3')
        self.assertEqual(exp['horizon_days'], 3)
        self.assertEqual(exp['cohort']['match'], 'exact')
        self.assertTrue(exp['caliber']['no_fill_excluded'])
        self.assertEqual(exp['caliber']['cost_pct'], 0.3)


class CohortLadderTest(unittest.TestCase):
    def test_ladder_prefers_exact_then_pooled(self):
        cohorts = {'first_board:s3': {'n': 100, 'key': 'first_board:s3'},
                   'first_board:*': {'n': 900, 'key': 'first_board:*'}}
        c, level = run_all._entry_pick_cohort(cohorts, 'first_board', 's3')
        self.assertEqual((c['key'], level), ('first_board:s3', 'exact'))

    def test_partial_subclass_never_marked_exact(self):
        cohorts = {'second_board_expand:s5': {'n': 500, 'key': 'second_board_expand:s5'},
                   'second_board:*': {'n': 80, 'key': 'second_board:*'}}
        c, level = run_all._entry_pick_cohort(cohorts, 'second_board_expand', 's5')
        self.assertEqual((c['key'], level), ('second_board:*', 'partial'))

    def test_all_small_falls_back_to_insufficient(self):
        cohorts = {'dip_buy:s9': {'n': 12, 'key': 'dip_buy:s9'},
                   'dip_buy:*': {'n': 20, 'key': 'dip_buy:*'}}
        c, level = run_all._entry_pick_cohort(cohorts, 'dip_buy', 's9')
        self.assertEqual(level, 'insufficient')
        self.assertEqual(c['n'], 20)


class ConfidenceTest(unittest.TestCase):
    def _exp(self, status, n, level='exact'):
        return {'n': n, 'sample_status': status,
                'cohort': {'level': level}}

    def test_insufficient_capped(self):
        c = run_all._entry_confidence(self._exp('insufficient', 20), 10.0, '行业', 3.0,
                                      0.8, False, [], 'D0收盘')
        self.assertLessEqual(c['score'], 0.40)

    def test_no_sample_capped_low(self):
        c = run_all._entry_confidence(self._exp('no_sample', 0, 'none'), 10.0, None,
                                      None, None, False, [], 'D0收盘')
        self.assertLessEqual(c['score'], 0.20)
        self.assertEqual(c['level'], '很低')

    def test_danger_capped(self):
        c = run_all._entry_confidence(self._exp('ok', 3000), 10.0, '行业', 3.0, 0.8,
                                      True, [], 'D0收盘')
        self.assertLessEqual(c['score'], 0.30)

    def test_intraday_capped(self):
        c = run_all._entry_confidence(self._exp('ok', 3000), 10.0, '行业', 3.0, 0.8,
                                      False, [], '盘中实时(非收盘)')
        self.assertLessEqual(c['score'], 0.50)


class BuyReasonsTest(unittest.TestCase):
    def _row(self, **kw):
        row = {'code': '600001', 'name': '测试一', 'score': 72, 'reasons': ['2板接力'],
               'lb': 2, 'zb': 1, 'seal_min': 575, 'to': 12.3, 'amt': 2.0, 'mv': 50,
               'ma20_dev': 4.2, 'r20': 8.0, 'r60': 30.0, 'lhb_net': None,
               't1_status': 'ok', 't1_danger': False, 'risk_flags': []}
        row.update(kw)
        return row

    def test_nine_slots_and_support_count(self):
        ind = {'name': '专用设备', 'rank': 1, 'total': 12, 'zt_count': 4, 'max_lb': 2,
               'mood': '⚠️有分歧', 'position': 'leader', 'is_leader': True,
               'is_core': False, 'declining': False}
        exp = {'n': 200, 'sample_status': 'ok'}
        items, support, status = run_all._entry_buy_reasons(
            's5', self._row(), {'lb': 2, 'vol_ratio': 0.8, 'industry': ind,
                                'expected_return': exp})
        self.assertEqual(len(items), 9)
        for it in items:
            self.assertIn(it['strength'], ('support', 'neutral', 'risk'))
            self.assertTrue(it['text'])
            self.assertIsInstance(it['source'], list)
        self.assertEqual(support, sum(1 for x in items if x['strength'] == 'support'))
        self.assertEqual(status, 'complete' if support >= 6 else 'insufficient')

    def test_missing_data_is_neutral_not_zero(self):
        items, _, _ = run_all._entry_buy_reasons(
            's10', self._row(lb=None, zb=None, seal_min=None, to=None, amt=None,
                             mv=None, ma20_dev=None, r20=None, r60=None, lhb_net=None),
            {'lb': None, 'vol_ratio': None, 'industry': {},
             'expected_return': {'n': 0, 'sample_status': 'no_backtest'}})
        volume = next(x for x in items if x['id'] == 'volume')
        self.assertEqual(volume['strength'], 'neutral')
        self.assertIn('缺失', volume['text'])


class IndustryTest(unittest.TestCase):
    def test_leader_and_core(self):
        row = {'code': '600001', 'lb': 2}
        ind = run_all._entry_industry('s5', row, {'600001': ZB_POOL[0]}, {}, SECTOR['hybk_stats'])
        self.assertEqual(ind['name'], '专用设备')
        self.assertEqual(ind['rank'], 1)
        self.assertTrue(ind['is_leader'])
        self.assertTrue(ind['is_core'])               # 最高板 + watch + 涨停4只
        self.assertEqual(ind['position'], 'core')
        row2 = {'code': '600009'}
        ind2 = run_all._entry_industry('s4', row2, {}, {'600009': {'行业': '专用设备'}},
                                       SECTOR['hybk_stats'])
        self.assertEqual(ind2['position'], 'follower')

    def test_isolated_industry_is_not_core(self):
        ind = run_all._entry_industry('s1', {'code': '600002', 'lb': 1},
                                      {'600002': {'行业': '孤立行业B'}}, {},
                                      SECTOR['hybk_stats'])
        self.assertEqual(ind['position'], 'isolated')
        self.assertFalse(ind['is_core'])

    def test_missing_industry_is_unknown(self):
        ind = run_all._entry_industry('s10', {'code': '600003'}, {}, {}, SECTOR['hybk_stats'])
        self.assertEqual(ind['position'], 'unknown')
        self.assertIsNone(ind['name'])
        self.assertFalse(ind['is_core'])


class PositionTest(unittest.TestCase):
    def test_percentile_and_high(self):
        pos = run_all._entry_position_block(14.98, _bars(), '2026-12-18')
        self.assertIsNotNone(pos['pct250'])
        self.assertAlmostEqual(pos['pct250'], 100.0, places=1)
        self.assertGreaterEqual(pos['high250'], 14.9)
        self.assertGreaterEqual(pos['space_pct'], 0.0)
        self.assertLessEqual(pos['dist_high_pct'], 0.0)

    def test_missing_price_or_bars_is_null(self):
        self.assertIsNone(run_all._entry_position_block(None, _bars(), '2026-12-18')['pct250'])
        short = run_all._entry_position_block(10.0, _bars(5), '2026-12-18')
        self.assertIsNone(short['pct250'])
        self.assertTrue(short['note'])


class AttachEntryPlanTest(unittest.TestCase):
    def _run(self):
        strategies = {'s1': [], 's2': [], 's3': [], 's4': [], 's5': [],
                      's6': [], 's7': [], 's8': [], 's9': [], 's10': [], 's11': []}
        strategies['s5'] = [{'code': '600001', 'name': '测试一', 'score': None,
                             'reasons': ['2板接力'], 'lb': 2, 'zb': 1, 'seal_min': 575,
                             'to': 12.3, 'mv': 50, 'amt': 2.0, 'ma20_dev': 4.2,
                             'r20': 8.0, 'r60': 30.0, 'lhb_net': None,
                             't1_status': 'ok', 't1_danger': False, 'risk_flags': []}]
        rt = {'600001': {'price': 10.5, 'quote_at': '20261218150001', 'pe': 20.1,
                         'pb': 1.2}}
        cal = {'version': 'entry-plan-cal-v1', 'built_at': '2026-12-20',
               'source_file': 'x.json', 'range': '20251208-20261218',
               'caliber': {'entry': 'legal_t1', 'cost_pct': 0.3, 'fill_check': 'PASS',
                           'no_fill_excluded': True, 'exclusion_rule': 'x',
                           'horizons': ['legal', 'd3', 'd5'], 'min_sample': 30},
               'cohorts': {'second_board_shrink:s5': {
                   'key': 'second_board_shrink:s5', 'n': 200, 'sample_range': '20251208-20261218',
                   'legal': {'n': 200, 'p10': -10.4, 'median': -2.2, 'p90': 7.1,
                             'mean': -0.8, 'win_rate': 41.5, 'dd7': 22.5, 'limit_down': 10.0},
                   'd3': {'n': 200, 'p10': -11.0, 'median': -2.4, 'p90': 6.0,
                          'mean': -0.9, 'win_rate': 40.0, 'dd7': 23.0, 'limit_down': 10.0}}}}
        meta = run_all.attach_entry_plan(
            strategies, SECTOR, ZB_POOL, D1_POOL, rt, '20261218',
            calibration=cal, now='2026-12-20 11:00:00',
            kline_fetch=lambda code, days=250, use_cache=True: _bars())
        return strategies, meta

    def test_price_and_plan_are_attached(self):
        strategies, meta = self._run()
        row = strategies['s5'][0]
        self.assertEqual(row['price'], 10.5)
        self.assertEqual(row['price_source'], 'zt_pool.最新价')
        plan = row['entry_plan']
        self.assertEqual(plan['entry_type'], 'second_board_shrink')
        self.assertEqual(plan['take_profit']['tp1'], 10.82)
        self.assertEqual(plan['stop_loss']['price'], 9.77)
        self.assertEqual(plan['expected_return']['sample_status'], 'ok')
        self.assertIsNotNone(plan['position']['pct250'])
        self.assertEqual(plan['valuation']['pe'], 20.1)
        self.assertEqual(meta['with_price'], 1)
        self.assertEqual(meta['with_distribution'], 1)

    def test_no_price_keeps_null_and_warning(self):
        strategies = {s: [] for s in run_all.CANON_SHORTS}
        strategies['s3'] = [{'code': '600099', 'name': '测试无价', 'score': 60,
                             'reasons': ['尾盘'], 'lb': 1}]
        meta = run_all.attach_entry_plan(
            strategies, SECTOR, [], [], {}, '20261218', calibration=None,
            now='2026-12-20 11:00:00',
            kline_fetch=lambda code, days=250, use_cache=True: [])
        plan = strategies['s3'][0]['entry_plan']
        self.assertIsNone(plan['entry_price_ref'])
        self.assertIsNone(plan['take_profit']['tp1'])
        self.assertIn('missing_price', plan['warnings'])
        self.assertEqual(plan['expected_return']['sample_status'], 'no_sample')
        self.assertIsNone(meta['calibration'])

    def test_plan_passes_validator(self):
        strategies, meta = self._run()
        doc = {'date': '20261218', 'time': '2026-12-20 11:00:00',
               'sentiment': {}, 'hot_boards': {}, 'plan_meta': meta}
        for short in run_all.CANON_SHORTS:
            doc[run_all.BY_SHORT[short]['key']] = strategies[short]
        # score 必须是 int|null: s5 的 score 为 None, 满足契约
        validate_result.validate(doc, run_all.STRATEGY_JSON_KEYS)


class ValidatorGateTest(unittest.TestCase):
    def _doc(self):
        plan = {'version': 'entry-plan-v1', 'entry_type': 'first_board',
                'entry_type_label': '一板', 'entry_action': 'D+1开盘买入',
                'entry_price_ref': 10.0, 'entry_price_basis': 'D0收盘',
                'entry_price_source': 'zt_pool.最新价',
                'hold_days': {'min': 1, 'max': 3, 'best': 1, 'calibrated': True,
                              'basis': 'x', 'early_exit': '', 'note': ''},
                'take_profit': {'tp1': 10.3, 'tp2': 10.5, 'pct1': 3.0, 'pct2': 5.0,
                                'basis': 'x'},
                'stop_loss': {'price': 9.3, 'pct': -7.0, 'basis': 'x'},
                'risk_reward': {'rr_tp1': 0.43, 'rr_tp2': 0.71},
                'expected_return': {'n': 40, 'sample_status': 'ok', 'label': '样本充足 n=40'},
                'confidence': {'score': 0.62, 'level': '中'},
                'buy_reasons': [{'id': f'x{i}', 'text': 't', 'strength': 'support',
                                 'source': ['a']} for i in range(9)],
                'support_count': 9, 'buy_reasons_status': 'complete',
                'industry': {'is_core': False, 'position': 'follower'}, 'warnings': []}
        return {'date': '20261218', 'time': 'x', 'sentiment': {}, 'hot_boards': {},
                's1_chase_next_day': [{'code': '600001', 'reasons': [], 'score': 50,
                                       'entry_plan': plan}]}

    def _keys(self):
        return ['s1_chase_next_day']

    def test_valid_plan_passes(self):
        validate_result.validate(self._doc(), self._keys())

    def test_bad_enum_fails(self):
        doc = self._doc()
        doc['s1_chase_next_day'][0]['entry_plan']['entry_type'] = 'whatever'
        with self.assertRaises(validate_result.SchemaError):
            validate_result.validate(doc, self._keys())

    def test_price_order_fails(self):
        doc = self._doc()
        doc['s1_chase_next_day'][0]['entry_plan']['take_profit']['tp1'] = 9.0
        with self.assertRaises(validate_result.SchemaError):
            validate_result.validate(doc, self._keys())

    def test_insufficient_label_required(self):
        doc = self._doc()
        er = doc['s1_chase_next_day'][0]['entry_plan']['expected_return']
        er.update({'n': 10, 'sample_status': 'insufficient', 'label': '样本值'})
        with self.assertRaises(validate_result.SchemaError):
            validate_result.validate(doc, self._keys())

    def test_buy_reasons_must_have_six(self):
        doc = self._doc()
        doc['s1_chase_next_day'][0]['entry_plan']['buy_reasons'] = []
        with self.assertRaises(validate_result.SchemaError):
            validate_result.validate(doc, self._keys())


if __name__ == '__main__':
    unittest.main()
