"""s7 冲板预警的量比口径回归: 只认腾讯 f[49], 不用 QSPool 的 lb.

背景: QSPool 的 `lb` 与腾讯 f[49] 实测相关仅 0.17 (2026-12-17 全市场主板 66 只),
既不是量比也不是连板数 (连板数在 ZTPool 是 `lbc`); 拿它套 1.5/2.0 阈值会把量能分打偏.
"""
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import run_all  # noqa: E402


def _pool_row(code='600001', name='测试股份', zdp=8.0, price=10.0, ztp=10.10,
              mv_yi=50.0, hs=8.0, amount=3e8, lb=9.9):
    """东财 QSPool 原始行: p/ztp 单位厘, ltsz 单位元, lb 不是量比.

    默认 ztp=10.10 → 距板 1.0% (≤1.5% 档, 避免浮点边界 1.5000000000000036 落到下一档).
    """
    return {'c': code, 'n': name, 'zdp': zdp,
            'p': int(round(price * 1000)), 'ztp': int(round(ztp * 1000)),
            'ltsz': mv_yi * 1e8, 'hs': hs, 'amount': amount, 'lb': lb}


class ScanChargeWatchTest(unittest.TestCase):
    def _scan(self, pool, rt):
        with mock.patch.object(run_all, 'http_get',
                               return_value=json.dumps({'data': {'pool': pool}})), \
                mock.patch.object(run_all, 'fetch_realtime', return_value=rt) as spy:
            self.rt_spy = spy
            return run_all.scan_charge_watch()

    def test_vol_ratio_comes_from_tencent_not_qspool_lb(self):
        # 池 lb=9.9 若被当量比会拿满 20 分; 腾讯 f49=1.0 → 量能项 0 分
        out = self._scan([_pool_row(lb=9.9)], {'600001': {'vol_ratio': 1.0}})
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]['vol_ratio'], 1.0, "输出量比字段 vol_ratio 必须取腾讯 f[49]")
        self.assertEqual(out[0]['mv_basis'], 'float')
        self.assertEqual(out[0]['score'], 70, "基础10+距板30+换手15+市值15, 量比不加分")
        self.assertNotIn('量比', ' '.join(out[0]['reasons']))

    def test_high_vol_ratio_adds_points(self):
        out = self._scan([_pool_row()], {'600001': {'vol_ratio': 2.5}})
        self.assertEqual(out[0]['score'], 90, "量比 ≥2 加 20 分")
        self.assertIn('量比2.5', out[0]['reasons'])

    def test_missing_vol_ratio_is_none_and_not_scored(self):
        with self.assertLogs('banban', level='WARNING') as cm:
            out = self._scan([_pool_row(lb=9.9)], {})
        self.assertEqual(len(out), 1, "量比缺失只是不加分, 预警票不剔除")
        self.assertIsNone(out[0]['vol_ratio'])
        self.assertEqual(out[0]['score'], 70)
        self.assertTrue(any('量比缺失' in line for line in cm.output))

    def test_quotes_are_batched_by_pool_code(self):
        rows = [_pool_row(code=f'6000{i:02d}', name=f'测试{i}') for i in range(3)]
        rt = {r['c']: {'vol_ratio': 1.6} for r in rows}
        out = self._scan(rows, rt)
        self.assertEqual(len(out), 3)
        self.assertEqual(sorted(self.rt_spy.call_args[0][0]),
                         ['600000', '600001', '600002'], "一次批量行情覆盖池内主板票")


if __name__ == '__main__':
    unittest.main()
