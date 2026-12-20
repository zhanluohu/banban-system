"""entry_plan (持有与预期收益 v1) 回归: 入场分类 / 持有窗口 / 分布 / 结构闸门.

口径来源 docs/输出契约-持有与预期收益-v1.md:
  - 只读 lb/vol_ratio 分类, 不改任何策略门槛
  - 分布只用合法 T+1 校准样本; n<30 标「样本不足」; 算不出 null + 原因
"""
import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import run_all as R  # noqa: E402

TOOL = ROOT / 'tools' / 'validate_result.py'
MANIFEST = ROOT / 'strategy_manifest.json'
BUILDER = ROOT / 'tools' / 'build_entry_plan_calibration.py'

CAL = {
    'version': 'entry-plan-cal-v1',
    'built_at': '2026-12-20',
    'source_file': None,
    'source_report': 'backtest_out/hb_20251208_20261218.md',
    'range': '20251208-20261218',
    'caliber': {'entry': 'legal_t1', 'cost_pct': 0.3, 'fill_check': 'PASS',
                'no_fill_excluded': True,
                'exclusion_rule': 'entry_price >= limit_up(prev_close) - 0.005'},
    'cohorts': {
        '*:s3': {
            'entry_type': None, 'strategy': 's3', 'n': 2813,
            'sample_range': '20251208-20261218',
            'legal': {'n': 2813, 'p10': -8.16, 'median': -1.36, 'p90': 6.30,
                      'mean': -0.71, 'win_rate': 41.5, 'dd7': 14.3, 'limit_down': 2.8},
            'd3': {'n': 2807, 'p10': -9.85, 'median': -1.56, 'p90': 6.12,
                   'mean': -0.87, 'win_rate': 40.6, 'dd7': 20.6, 'limit_down': 2.9},
            'd5': {'n': 2795, 'p10': -13.36, 'median': -2.46, 'p90': 5.80,
                   'mean': -1.6, 'win_rate': 38.7, 'dd7': 28.4, 'limit_down': 3.0},
        },
        '*:s9': {
            'entry_type': None, 'strategy': 's9', 'n': 12,
            'sample_range': '20251208-20261218',
            'legal': {'n': 12, 'p10': -10.0, 'median': -2.0, 'p90': None,
                      'mean': -1.5, 'win_rate': 33.3, 'dd7': 16.7, 'limit_down': 0.0},
            'd3': {'n': 11, 'p10': -11.0, 'median': -2.5, 'p90': None,
                   'mean': -2.0, 'win_rate': 30.0, 'dd7': 20.0, 'limit_down': 0.0},
            'd5': {'n': 10, 'p10': -12.0, 'median': -3.0, 'p90': None,
                   'mean': -2.5, 'win_rate': 30.0, 'dd7': 30.0, 'limit_down': 0.0},
        },
    },
}
SECTOR = {'hybk_stats': [{'name': '专用设备', 'zt_count': 7, 'max_lb': 3, 'zb_rate': 28.6,
                          'board_mood': '⚠️有分歧', 'watch': True, 'declining': False,
                          'stocks': [{'code': '600376', 'lb': 2, 'pct': 10.0}]}]}


def _row(**kw):
    row = {'code': '600376', 'name': '首开股份', 'score': 70, 'reasons': ['封板坚决'],
           'lb': 2, 'zb': 1, 'seal_min': 600, 'to': 8.5, 'mv': 50, 'amt': 2.0,
           'ma20_dev': 5.0, 'r20': 10.0, 'r60': 20.0, 't1_status': 'ok',
           't1_danger': False, 'risk_flags': []}
    row.update(kw)
    return row


def _pool(price=10.0, amount=2e8):
    return [{'代码': '600376', '名称': '首开股份', '最新价': price, '成交额': amount,
             '连板数': 2, '行业': '专用设备', '涨幅': 10.0}]


class ClassifyTest(unittest.TestCase):
    def test_entry_types(self):
        cases = [(('s1', 1, None), 'first_board'),
                 (('s5', 2, 0.8), 'second_board_shrink'),
                 (('s5', 2, None), 'second_board_unverified'),
                 (('s5', 2, 1.5), 'second_board_expand'),
                 (('s1', 3, 0.5), 'high_board'),
                 (('s6', None, None), 'dip_buy'),
                 (('s9', 2, 1.5), 'dip_buy'),
                 (('s11', 4, None), 'dip_buy'),
                 (('s7', 3, None), 'out_of_scope'),
                 (('s10', None, None), 'out_of_scope')]
        for args, want in cases:
            self.assertEqual(R.classify_entry_type(*args), want, args)

    def test_s7_lb_is_vol_ratio(self):
        # s7 的 lb 是量比 (lessons #62), 不能当连板数
        self.assertIsNone(R.entry_board_lb('s7', {'code': '600376', 'lb': 2.5}, {}))

    def test_board_lb_backfill_from_zt_pool(self):
        zt = {'600376': {'连板数': 1}}
        self.assertEqual(R.entry_board_lb('s10', {'code': '600376'}, zt), 1)
        self.assertIsNone(R.entry_board_lb('s10', {'code': '000001'}, zt))

    def test_vol_ratio(self):
        zt = {'600376': {'成交额': 3e8}}
        d1 = {'600376': {'成交额': 2e8}}
        self.assertEqual(R.entry_vol_ratio('600376', zt, d1), 1.5)
        self.assertIsNone(R.entry_vol_ratio('600376', zt, {}))
        self.assertIsNone(R.entry_vol_ratio('600376', {'600376': {'成交额': 0}}, d1))


class HoldDaysTest(unittest.TestCase):
    def test_calibrated_uses_argmax_median(self):
        cohort = R.pick_entry_cohort(CAL, 'first_board', 's3')
        hold = R.build_entry_hold_days('first_board', cohort)
        self.assertTrue(hold['calibrated'])
        self.assertEqual((hold['min'], hold['best'], hold['max']), (1, 1, 2))
        self.assertIn('均为负', hold['note'])     # 三档中位全负 → 只作观察窗口

    def test_default_windows(self):
        for entry_type, want in (('first_board', (1, 1, 3)),
                                 ('second_board_shrink', (2, 2, 4)),
                                 ('dip_buy', (3, 3, 5))):
            hold = R.build_entry_hold_days(entry_type, None)
            self.assertFalse(hold['calibrated'])
            self.assertEqual((hold['min'], hold['best'], hold['max']), want)
            self.assertEqual(hold['basis'], 'entry_type_default')

    def test_out_of_scope_hold_is_null(self):
        for entry_type in ('high_board', 'out_of_scope'):
            hold = R.build_entry_hold_days(entry_type, None)
            self.assertIsNone(hold['min'])
            self.assertIsNone(hold['max'])
            self.assertIsNone(hold['best'])
            self.assertEqual(hold['basis'], 'out_of_scope')


class ExpectedReturnTest(unittest.TestCase):
    def test_insufficient_sample_marked(self):
        cohort = R.pick_entry_cohort(CAL, 'dip_buy', 's9')
        hold = R.build_entry_hold_days('dip_buy', cohort)
        warnings = []
        er = R.build_entry_expected_return('s9', 'dip_buy', cohort, hold, CAL, warnings)
        self.assertEqual(er['sample_status'], 'insufficient')
        self.assertIn('样本不足', er['label'])
        # n<30 不做持有期校准 → 用 dip_buy 默认窗口 (3~5), 取 d3 诊断值 n=11
        self.assertFalse(hold['calibrated'])
        self.assertEqual(er['n'], 11)
        self.assertIn('p90_unavailable', warnings)

    def test_no_backtest_and_out_of_scope(self):
        warnings = []
        er = R.build_entry_expected_return('s2', 'first_board', None, {'best': 1}, None, warnings)
        self.assertEqual(er['sample_status'], 'no_backtest')
        self.assertIsNone(er['p10'])
        er = R.build_entry_expected_return('s10', 'out_of_scope', None, {'best': 1}, None, warnings)
        self.assertEqual(er['sample_status'], 'out_of_scope')

    def test_no_calibration(self):
        warnings = []
        er = R.build_entry_expected_return('s3', 'first_board', None, {'best': 1}, None, warnings)
        self.assertEqual(er['sample_status'], 'no_calibration')
        self.assertIsNone(er['median'])


class BuildPlanTest(unittest.TestCase):
    def _build(self, rows, cal=CAL, session='final', zt=None, rt=None):
        sv = {'s3': rows}
        meta = R.build_entry_plans(
            sv, zt if zt is not None else _pool(), _pool(amount=1e8),
            {'600376': {'price': 10.0}} if rt is None else rt,
            SECTOR, '2026-12-20 18:00:00', session, cal)
        return sv['s3'][0], meta

    def test_plan_fields_and_price_source(self):
        row, meta = self._build([_row()])
        ep = row['entry_plan']
        self.assertEqual(row['price'], 10.0)
        self.assertEqual(ep['entry_price_source'], 'zt_pool.最新价')
        self.assertEqual(ep['entry_price_basis'], 'D0收盘')
        self.assertEqual(ep['entry_type'], 'second_board_expand')   # D0/D-1 成交额 2 倍
        self.assertEqual((ep['take_profit']['tp1'], ep['take_profit']['tp2'],
                          ep['stop_loss']['price']), (10.3, 10.5, 9.3))
        self.assertEqual(ep['risk_reward']['rr_tp1'], 0.43)
        self.assertEqual(ep['expected_return']['sample_status'], 'ok')
        self.assertEqual(ep['expected_return']['p10'], -8.16)
        self.assertEqual(ep['expected_return']['p90'], 6.3)
        self.assertEqual(len(ep['buy_reasons']), 9)
        self.assertIsInstance(ep['support_count'], int)
        self.assertEqual(ep['industry']['name'], '专用设备')
        self.assertIsInstance(ep['industry']['is_core'], bool)
        self.assertEqual(meta['calibration']['range'], '20251208-20261218')
        self.assertEqual(meta['rows'], 1)

    def test_missing_price_gives_null_and_warning(self):
        row, _ = self._build([_row()], zt=[], rt={})
        ep = row['entry_plan']
        self.assertIsNone(row['price'])
        self.assertIsNone(ep['entry_price_ref'])
        self.assertIsNone(ep['take_profit']['tp1'])
        self.assertIsNone(ep['stop_loss']['price'])
        self.assertIn('missing_price', ep['warnings'])

    def test_preview_caps_confidence(self):
        row, _ = self._build([_row()], session='preview')
        self.assertEqual(row['entry_plan']['entry_price_basis'], '盘中实时(非收盘)')
        self.assertLessEqual(row['entry_plan']['confidence']['score'], 0.5)

    def test_out_of_scope_row(self):
        row = _row(lb=None)
        row['code'] = '000001'
        ep = self._build([row], zt=[])[0]['entry_plan']
        self.assertEqual(ep['entry_type'], 'out_of_scope')
        self.assertEqual(ep['expected_return']['sample_status'], 'out_of_scope')
        self.assertIsNone(ep['expected_return']['median'])
        self.assertLessEqual(ep['confidence']['score'], 0.2)


class ValidatorTest(unittest.TestCase):
    def _doc(self, plan):
        keys = [s['key'] for s in json.loads(MANIFEST.read_text(encoding='utf-8'))['strategies']]
        doc = {'date': '20261220', 'time': '2026-12-20 18:00:00',
               'sentiment': {}, 'hot_boards': {}}
        for key in keys:
            doc[key] = []
        doc[keys[0]] = [{'code': '600376', 'name': '首开股份', 'reasons': ['封板坚决'],
                         'score': 70, 'price': 10.0, 'entry_plan': plan}]
        return doc

    def _run(self, doc):
        tmp = tempfile.NamedTemporaryFile('w', suffix='.json', delete=False, encoding='utf-8')
        with tmp as f:
            json.dump(doc, f, ensure_ascii=False)
        return subprocess.run([sys.executable, str(TOOL), '--file', tmp.name],
                              cwd=ROOT, capture_output=True, text=True)

    def test_valid_entry_plan_passes(self):
        row = R.build_entry_plans({'s3': [_row()]}, _pool(), _pool(amount=1e8), {},
                                  SECTOR, '2026-12-20 18:00:00', 'final', CAL)
        self.assertGreaterEqual(row['rows'], 1)
        plan = {"version": "entry-plan-v1", "entry_type": "first_board",
                "entry_type_label": "一板", "entry_action": "D+1开盘买入",
                "entry_price_ref": 10.0, "entry_price_basis": "D0收盘",
                "entry_price_source": "zt_pool.最新价",
                "hold_days": {"min": 1, "max": 2, "best": 1, "calibrated": True,
                              "basis": "calibrated", "early_exit": "", "note": ""},
                "take_profit": {"tp1": 10.3, "tp2": 10.5, "pct1": 3.0, "pct2": 5.0, "basis": ""},
                "stop_loss": {"price": 9.3, "pct": -7.0, "basis": ""},
                "expected_return": {"n": 2813, "sample_status": "ok", "label": "样本充足"},
                "confidence": {"score": 0.62, "level": "中"},
                "buy_reasons": [{"id": "strategy", "label": "策略", "text": "x",
                                 "strength": "support", "source": ["score"]}] * 9,
                "support_count": 9, "warnings": [],
                "industry": {"is_core": False, "position": "follower"}}
        res = self._run(self._doc(plan))
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

    def test_invalid_price_order_rejected(self):
        plan = {"entry_type": "first_board", "entry_price_ref": 10.0,
                "hold_days": {"min": 1, "max": 2, "best": 1},
                "take_profit": {"tp1": 9.5, "tp2": 10.5},
                "stop_loss": {"price": 9.3},
                "expected_return": {"n": 5, "sample_status": "insufficient", "label": "样本不足"},
                "confidence": {"score": 0.3, "level": "很低"},
                "buy_reasons": [{"id": "a", "label": "a", "text": "a", "strength": "support",
                                 "source": []}] * 6,
                "warnings": [], "industry": {"is_core": False, "position": "unknown"}}
        res = self._run(self._doc(plan))
        self.assertEqual(res.returncode, 1)
        self.assertIn('entry_plan', res.stdout)

    def test_n_under_30_requires_label(self):
        plan = {"entry_type": "first_board",
                "hold_days": {"min": 1, "max": 3, "best": 1},
                "take_profit": {"tp1": None, "tp2": None}, "stop_loss": {"price": None},
                "expected_return": {"n": 12, "sample_status": "insufficient", "label": "样本充足"},
                "confidence": {"score": 0.3, "level": "很低"},
                "buy_reasons": [{"id": "a", "label": "a", "text": "a", "strength": "support",
                                 "source": []}] * 6,
                "warnings": [], "industry": {"is_core": False, "position": "unknown"}}
        res = self._run(self._doc(plan))
        self.assertEqual(res.returncode, 1)
        self.assertIn('样本不足', res.stdout)


class CalibrationBuilderTest(unittest.TestCase):
    def test_json_per_trade_p90_and_entry_type_cohorts(self):
        """有 hb_*.json 逐笔时必须算 P90, 并按 lb/vol_ratio 分入场 cohort.

        口径参照 backtrader Trade.pnlcomm (扣费净收益) 与 qlib hold_thresh (最短持有),
        本工具只借用字段语义, 不复制任何代码.
        """
        sys.path.insert(0, str(ROOT / 'tools'))
        import build_entry_plan_calibration as B  # noqa: E402

        payload = {
            'meta': {'start': '20260101', 'end': '20260131', 'cost_pct': 0.3,
                     'fill_check': 'PASS', 'entry': {'s3': 'open'}},
            'signals': {'s3': [
                {'date': '2026-01-05', 'code': '600001', 'lb': 1, 'vol_ratio': 0.8},
                {'date': '2026-01-06', 'code': '600002', 'lb': 1, 'vol_ratio': 0.9},
                {'date': '2026-01-07', 'code': '600003', 'lb': 1, 'vol_ratio': 1.1},
            ]},
            'trades': {'s3': [
                {'status': 'ok', 'date': '2026-01-05', 'code': '600001',
                 'exits': {'legal': {'status': 'ok', 'ret': 10.0, 'ld': False},
                           'd3': {'status': 'ok', 'ret': 5.0, 'ld': False},
                           'd5': {'status': 'pending'}}},
                {'status': 'ok', 'date': '2026-01-06', 'code': '600002',
                 'exits': {'legal': {'status': 'ok', 'ret': -5.0, 'ld': False},
                           'd3': {'status': 'ok', 'ret': -7.0, 'ld': False},
                           'd5': {'status': 'ok', 'ret': -8.0, 'ld': True}}},
                {'status': 'ok', 'date': '2026-01-07', 'code': '600003',
                 'exits': {'legal': {'status': 'ok', 'ret': 2.0, 'ld': False},
                           'd3': {'status': 'ok', 'ret': 1.0, 'ld': False},
                           'd5': {'status': 'ok', 'ret': 0.0, 'ld': False}}},
                # 买不进: 不进分母
                {'status': 'no_fill', 'date': '2026-01-05', 'code': '600009', 'exits': {}},
            ]},
        }
        tmp = tempfile.NamedTemporaryFile('w', suffix='.json', delete=False, encoding='utf-8')
        with tmp as f:
            json.dump(payload, f)
        cohorts, caliber, rng = B.build_from_json(tmp.name)
        self.assertEqual(rng, '20260101-20260131')
        self.assertEqual(caliber['cost_pct'], 0.3)
        self.assertTrue(caliber['no_fill_excluded'])
        legal = cohorts['*:s3']['legal']
        self.assertEqual(legal['n'], 3)                    # no_fill 已排除
        self.assertEqual(legal['p10'], -3.9)               # 逐笔先扣 0.3%
        self.assertEqual(legal['median'], 1.7)
        self.assertEqual(legal['p90'], 8.1)
        # lb=1 → first_board cohort, 同时有跨策略汇总
        self.assertEqual(cohorts['first_board:s3']['legal']['n'], 3)
        self.assertEqual(cohorts['first_board:*']['legal']['n'], 3)

    def test_report_parse_matches_source(self):
        tmp = tempfile.NamedTemporaryFile('w', suffix='.json', delete=False)
        tmp.close()
        res = subprocess.run(
            [sys.executable, str(BUILDER), '--report',
             str(ROOT / 'backtest_out' / 'hb_20251208_20261218.md'), '--out', tmp.name],
            cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        doc = json.loads(Path(tmp.name).read_text(encoding='utf-8'))
        s3 = doc['cohorts']['*:s3']['legal']
        self.assertEqual(s3['n'], 2813)
        self.assertEqual(s3['median'], -1.36)
        self.assertEqual(s3['p10'], -8.16)
        self.assertIsNone(s3['p90'])              # 报告无 P90, 不估算
        self.assertEqual(doc['range'], '20251208-20261218')


if __name__ == '__main__':
    unittest.main()
