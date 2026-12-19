"""同花顺题材榜: 采集失败/空数据/同一票多题材/状态边界 (纯展示层, 离线用例)."""
import contextlib
import io
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import run_all  # noqa: E402

DAY = '20261218'
TS = int(time.mktime((2026, 12, 18, 9, 40, 57, 0, 0, -1)))


def _row(name, days, zt, cont, high, codes, ts=TS, change=0.0):
    return {'code': '885000', 'name': name, 'change': change, 'days': days,
            'limit_up_num': zt, 'continuous_plate_num': cont, 'high': high,
            'high_num': 0,
            'stock_list': [{'code': c, 'first_limit_up_time': str(ts),
                            'last_limit_up_time': str(ts)} for c in codes]}


def _payload(rows, status=0):
    return json.dumps({'status_code': status, 'data': rows}, ensure_ascii=False)


class ConceptFetchTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def _fetch(self, raw, date=DAY):
        with mock.patch.object(run_all, 'http_get', return_value=raw), \
                contextlib.redirect_stdout(io.StringIO()):
            return run_all.fetch_ths_concepts(date, snapshot_dir=self.tmp.name)

    def _snapshot(self, date=DAY):
        with open(Path(self.tmp.name) / f'{date}.json', encoding='utf-8') as f:
            return json.load(f)

    def test_timeout_empties_fields_and_alerts(self):
        with self.assertLogs('banban', level='WARNING') as logs:
            tb = self._fetch(None)
        self.assertFalse(tb['available'])
        self.assertEqual(tb['reason'], 'fetch_failed')
        self.assertEqual(tb['items'], [])
        self.assertEqual(tb['states'], {'启动': 0, '加速': 0, '分歧': 0, '退潮': 0})
        self.assertTrue(any('不可用' in line for line in logs.output), logs.output)
        snap = self._snapshot()
        self.assertFalse(snap['available'], '失败也要落快照, 便于事后对账')
        self.assertEqual(snap['items'], [])

    def test_empty_data_marks_unavailable(self):
        tb = self._fetch(_payload([]))
        self.assertFalse(tb['available'])
        self.assertEqual(tb['reason'], 'empty')
        self.assertEqual(tb['items'], [])

    def test_api_status_error(self):
        tb = self._fetch(_payload([], status=1))
        self.assertFalse(tb['available'])
        self.assertEqual(tb['reason'], 'api_status_1')

    def test_stale_previous_day_rejected(self):
        """接口回上一交易日数据时置空: 不许用昨天的题材冒充今天."""
        rows = [_row('芯片概念', 4, 9, 3, '9天5板', ['600001'])]
        tb = self._fetch(_payload(rows), date='20261219')
        self.assertFalse(tb['available'])
        self.assertTrue(tb['reason'].startswith('stale(20261218'), tb['reason'])
        self.assertEqual(tb['items'], [])

    def test_snapshot_contract(self):
        rows = [_row('芯片概念', 4, 9, 3, '9天5板', ['600001', '600002'])]
        tb = self._fetch(_payload(rows))
        self.assertTrue(tb['available'])
        self.assertEqual(tb['data_date'], DAY)
        snap = self._snapshot()
        self.assertEqual(snap['asof'], DAY)
        self.assertIsInstance(snap['fields'], dict)
        item = snap['items'][0]
        for key in ('name', 'state', 'days', 'limit_up_num', 'continuous_plate_num',
                    'high', 'high_board', 'stocks'):
            self.assertIn(key, item)
        self.assertIsInstance(item['stocks'], list)
        self.assertTrue(all(isinstance(c, str) and len(c) == 6 for c in item['stocks']))
        self.assertEqual(snap['states'][item['state']], 1)


class ConceptStateTest(unittest.TestCase):
    def test_boundaries(self):
        cases = [
            ((2, 3, 0, 1), '启动', '启动边界: 连续活跃=2天, 涨停=3家'),
            ((3, 3, 2, 3), '加速', '加速边界: 3天/连板2家/最高3板'),
            ((4, 2, 5, 5), '退潮', '退潮边界: 涨停=2家'),
            ((5, 4, 0, 2), '退潮', '退潮边界: 弱势 涨停4家+最高2板'),
            ((5, 6, 1, 4), '分歧', '分歧边界: 有4板高度但连板仅1家'),
            ((5, 6, 2, 2), '分歧', '其余落默认档 (默认=分歧)'),
        ]
        for args, want, msg in cases:
            with self.subTest(args=args):
                self.assertEqual(run_all.classify_concept_state(*args), want, msg)

    def test_thresholds_read_from_config(self):
        """阈值改动必须来自 RULES['题材'], 不许在函数里写死."""
        self.assertEqual(run_all.classify_concept_state(2, 5, 0, 1), '启动')
        with mock.patch.dict(run_all.CONCEPT_THRESH['启动'], {'涨停数下限': 9}):
            self.assertNotEqual(run_all.classify_concept_state(2, 5, 0, 1), '启动')
        self.assertEqual(run_all.classify_concept_state(2, 5, 0, 1), '启动')

    def test_high_board_formats(self):
        self.assertEqual(run_all._concept_high_board('首板'), 1)
        self.assertEqual(run_all._concept_high_board('9天5板'), 5)
        self.assertEqual(run_all._concept_high_board('3连板'), 3)
        self.assertIsNone(run_all._concept_high_board('--'))


class ConceptAttachTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        rows = [
            _row('芯片概念', 4, 9, 3, '9天5板', ['600001']),        # 加速
            _row('旧题材', 6, 2, 0, '2天1板', ['600001']),          # 退潮
            _row('海南自贸区', 1, 5, 0, '首板', ['600002']),        # 启动
        ]
        with mock.patch.object(run_all, 'http_get', return_value=_payload(rows)), \
                contextlib.redirect_stdout(io.StringIO()):
            self.block = run_all.fetch_ths_concepts(DAY, snapshot_dir=self.tmp.name)

    def test_multi_theme_uses_strongest_state(self):
        s1 = [{'code': '600001'}, {'code': '600002'}, {'code': '600003'}]
        touched = run_all.attach_concept_to_candidates({'s1': s1}, self.block)
        self.assertEqual(touched, 2)
        self.assertEqual(s1[0]['theme']['state'], '加速', '一票多题材按最强状态展示')
        self.assertEqual(s1[0]['theme']['name'], '芯片概念')
        self.assertEqual([t['state'] for t in s1[0]['theme_all']], ['加速', '退潮'])
        self.assertEqual(s1[1]['theme']['state'], '启动')
        self.assertNotIn('theme', s1[2], '未命中题材的候选不加字段')

    def test_unavailable_block_adds_nothing(self):
        s1 = [{'code': '600001'}]
        touched = run_all.attach_concept_to_candidates(
            {'s1': s1}, {'available': False, 'items': []})
        self.assertEqual(touched, 0)
        self.assertNotIn('theme', s1[0])


if __name__ == '__main__':
    unittest.main()
