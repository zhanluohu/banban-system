"""同花顺涨停池适配器离线用例: 按 total 翻页 / high_days 解析 / unix→HHMMSS / 截断判 degraded."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import backtest_history as H  # noqa: E402


def _row(code, name, days, open_num, ts):
    return {'code': code, 'name': name, 'change_rate': 10.0, 'latest': 10.0,
            'open_num': open_num, 'high_days': days, 'high_days_value': 65537,
            'first_limit_up_time': str(ts), 'turnover_rate': 5.0,
            'currency_value': 5e9, 'order_amount': 1e7, 'reason_type': '测试'}


PAGES = {
    1: {'status_code': 0, 'data': {'page': {'total': 3, 'limit': 200},
                                   'info': [_row('600001', '甲', '首板', None, 1797403731),
                                            _row('600002', '乙', '3连板', 2, 1797385212)]}},
    2: {'status_code': 0, 'data': {'page': {'total': 3, 'limit': 200},
                                   'info': [_row('600003', '丙', '7天5板', 1, 1797402519)]}},
}


class ThsPoolTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_ths_hhmmss_fixed_beijing_tz(self):
        # 同花顺 first_limit_up_time 是北京时间戳: 宿主 TZ 改成 UTC 也必须解析成北京时间
        import os
        import time as _time
        old_tz = os.environ.get('TZ')
        try:
            os.environ['TZ'] = 'UTC'
            if hasattr(_time, 'tzset'):
                _time.tzset()
            self.assertEqual(H._ths_hhmmss(1797384600), '093000')
            self.assertEqual(H._ths_hhmmss('1797404223'), '145703')
            self.assertEqual(H._ths_hhmmss(None), '')
            self.assertEqual(H._ths_hhmmss('bad'), '')
        finally:
            if old_tz is None:
                os.environ.pop('TZ', None)
            else:
                os.environ['TZ'] = old_tz
            if hasattr(_time, 'tzset'):
                _time.tzset()

    def test_pagination_and_mapping(self):
        calls = []

        def fake_get(url, **kw):
            page = int(url.split('page=')[1].split('&')[0])
            calls.append(page)
            return json.dumps(PAGES[page], ensure_ascii=False)

        with mock.patch.object(H.R, 'http_get', side_effect=fake_get):
            res = H.fetch_zt_ths(H._norm_date('20261216'), self.tmp.name)
        self.assertEqual(calls, [1, 2], "total=3 > 第一页 2 条, 必须翻第二页")
        self.assertTrue(res['ok'], res['reason'])
        self.assertEqual(res['tc'], 3)
        rows = {r['c']: r for r in res['pool']}
        self.assertEqual(rows['600001']['lbc'], 1, '首板=1')
        self.assertEqual(rows['600002']['lbc'], 3, 'N连板=N')
        self.assertEqual(rows['600003']['lbc'], 5, 'N天M板=M')
        self.assertEqual(rows['600002']['zbc'], 2, 'open_num→zbc')
        self.assertEqual(rows['600001']['zbc'], 0, 'None=未炸板')
        self.assertRegex(rows['600001']['fbt'], r'^\d{6}$', 'unix→HHMMSS')
        self.assertEqual(rows['600001']['ltsz'], 5e9)

    def test_truncated_marks_degraded(self):
        def fake_get(url, **kw):
            return json.dumps(PAGES[1], ensure_ascii=False)   # 永远只给第一页

        with mock.patch.object(H.R, 'http_get', side_effect=fake_get):
            res = H.fetch_zt_ths(H._norm_date('20261215'), self.tmp.name)
        self.assertFalse(res['ok'])
        self.assertIn('page_truncated', res['reason'])

    def test_all_open_num_null_degrades(self):
        page = {'status_code': 0, 'data': {'page': {'total': 2},
                                           'info': [_row('600001', '甲', '首板', None, 1797403731),
                                                    _row('600002', '乙', '首板', None, 1797385212)]}}

        with mock.patch.object(H.R, 'http_get', return_value=json.dumps(page)):
            res = H.fetch_zt_ths(H._norm_date('20261214'), self.tmp.name)
        self.assertFalse(res['ok'])
        self.assertEqual(res['reason'], 'open_num_all_null')


if __name__ == '__main__':
    unittest.main()
