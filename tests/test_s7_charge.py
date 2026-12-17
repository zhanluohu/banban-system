"""s7 冲板预警回归: 量比只认腾讯 f[49], 不用 QSPool 的 lb (连板语义).

QSPool 没有量比字段; 旧实现把 lb 当量比打分并输出, 与 s11 同一处语义分叉 (lessons #62)。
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


def _pool_row(code='600001', name='测试股份', zdp=8.0, price=10.5, ztp=10.7,
              hs=10.0, amount=2e8, ltsz=9e9, lb=9.9):
    """东财 QSPool 行: p/ztp 单位厘, amount/ltsz 单位元."""
    return {'c': code, 'n': name, 'zdp': zdp, 'p': int(price * 1000),
            'ztp': int(ztp * 1000), 'hs': hs, 'amount': amount,
            'ltsz': ltsz, 'lb': lb}


def _rt(code='600001', vol_ratio=2.5):
    """腾讯实时行 (s7 只用量比)."""
    return {code: {'code': code, 'name': '测试股份', 'price': 10.5,
                   'vol_ratio': vol_ratio}}


def _scan(pool, rt):
    with mock.patch.object(run_all, 'http_get',
                           return_value=json.dumps({'data': {'pool': pool}})), \
            mock.patch.object(run_all, 'fetch_realtime', return_value=rt):
        return run_all.scan_charge_watch()


class ChargeWatchVolumeRatioTest(unittest.TestCase):
    def test_uses_tencent_volume_ratio(self):
        out = _scan([_pool_row(lb=9.9)], _rt(vol_ratio=2.5))
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]['lb'], 2.5, 'lb 必须输出腾讯 f[49] 量比')
        self.assertIn('量比2.5', out[0]['reasons'])
        self.assertNotIn('量比9.9', out[0]['reasons'])
        # 基础10 + 距板15 + 换手15 + 量比20 = 60 (市值90亿不加分)
        self.assertEqual(out[0]['score'], 60)

    def test_pool_lb_cannot_rescue_low_tencent_volume_ratio(self):
        """池内 lb=9.9 若被当量比会 +20 过线; 腾讯量比 1.4 必须不过门槛."""
        self.assertEqual(_scan([_pool_row(lb=9.9)], _rt(vol_ratio=1.4)), [],
                         '低量比 + 市值90亿: 10+15+15=40 < 55, 不能被池内 lb 抬过线')

    def test_missing_volume_ratio_is_null_not_zero(self):
        # 市值50亿 + 换手10% + 距板1.9% → 10+15+15+15=55 可上榜
        out = _scan([_pool_row(ltsz=5e9)], _rt(vol_ratio=None))
        self.assertEqual(len(out), 1)
        self.assertIsNone(out[0]['lb'], '量比缺失输出 null, 不按 0 或池内 lb 猜')
        self.assertFalse(any(r.startswith('量比') for r in out[0]['reasons']))

    def test_tencent_unavailable_does_not_fall_back_to_lb(self):
        self.assertEqual(_scan([_pool_row(lb=9.9)], {}), [],
                         '腾讯失败 → 量比未知, 不能回退 QSPool lb')


if __name__ == '__main__':
    unittest.main()
