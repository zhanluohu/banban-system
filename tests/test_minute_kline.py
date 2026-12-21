"""分钟 K 线模块回归（minute_kline）—— 不联网.

锁四件事:
  1. 代码 → symbol 前缀映射（沪/深/北/已带前缀）
  2. 脏 bar（缺字段/非数值）被丢弃，不按 0 补
  3. 缓存命中不重复请求，且 datalen 截断取最新的 N 根
  4. 量比在样本不足时返回 None（不按 1 猜），scale 非 5/15/30/60 直接报错
"""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import minute_kline as mk  # noqa: E402


class SymbolTest(unittest.TestCase):
    def test_prefix_mapping(self):
        self.assertEqual(mk.to_symbol("600000"), "sh600000")
        self.assertEqual(mk.to_symbol("688981"), "sh688981")
        self.assertEqual(mk.to_symbol("000001"), "sz000001")
        self.assertEqual(mk.to_symbol("300750"), "sz300750")
        self.assertEqual(mk.to_symbol("830799"), "bj830799")
        self.assertEqual(mk.to_symbol("sh600000"), "sh600000")

    def test_bad_code(self):
        with self.assertRaises(ValueError):
            mk.to_symbol("abc")
        with self.assertRaises(ValueError):
            mk.to_symbol("60000")


class NormalizeTest(unittest.TestCase):
    def test_drop_invalid_rows(self):
        raw = [
            {"day": "2026-12-21 11:30:00", "open": "10.5", "high": "10.6",
             "low": "10.4", "close": "10.55", "volume": "1000"},
            {"day": "2026-12-21 14:00:00", "open": "x", "high": "1", "low": "1",
             "close": "1", "volume": "1"},
            {"high": "1"},
        ]
        bars = mk._normalize(raw)
        self.assertEqual(len(bars), 1)
        self.assertIsInstance(bars[0]["close"], float)


class CacheTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self._orig_cache = mk.CACHE_DIR
        mk.CACHE_DIR = str(self.tmp)

        # 拦网络：任何真实请求都判失败，证明走的是缓存
        self._orig_urlopen = mk.urllib.request.urlopen

        def _boom(*a, **kw):
            raise AssertionError("缓存命中时不应发起网络请求")

        mk.urllib.request.urlopen = _boom

    def tearDown(self):
        mk.CACHE_DIR = self._orig_cache
        mk.urllib.request.urlopen = self._orig_urlopen

    def _seed(self, symbol, scale, bars):
        p = Path(mk._cache_path(symbol, scale))
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"ts": 0, "data": bars}), encoding="utf-8")

    def test_cache_read_and_tail(self):
        bars = [{"day": f"2026-12-21 10:{i:02d}:00", "open": "1", "high": "1",
                 "low": "1", "close": str(10 + i), "volume": "100"} for i in range(10)]
        self._seed("sh600000", 60, bars)
        got = mk.fetch_minute_kline("600000", 60, datalen=3)
        self.assertEqual(len(got), 3)
        self.assertEqual(got[-1]["close"], 19.0)          # 截最新 3 根

    def test_expired_cache_falls_back_to_network_and_returns_empty(self):
        p = Path(mk._cache_path("sh600000", 60))
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"ts": 0, "data": [{"day": "2026-12-21 10:00:00",
                                                    "open": "1", "high": "1", "low": "1",
                                                    "close": "1", "volume": "1"}]}),
                     encoding="utf-8")
        old = time.time() - 3600
        os.utime(p, (old, old))                       # 把 mtime 拨到一小时前
        # ttl=60 → 缓存过期 → 走网络 → 被拦 → 返回 []（不拿旧缓存冒充）
        self.assertEqual(mk.fetch_minute_kline("600000", 60, ttl=60), [])

    def test_no_cache_always_hits_network(self):
        self._seed("sh600000", 60, [{"day": "2026-12-21 10:00:00", "open": "1",
                                     "high": "1", "low": "1", "close": "1",
                                     "volume": "1"}])
        self.assertEqual(mk.fetch_minute_kline("600000", 60, use_cache=False), [])


class VolumeRatioTest(unittest.TestCase):
    def _bars(self, vols):
        return [{"volume": v} for v in vols]

    def test_ratio(self):
        self.assertEqual(mk.volume_ratio(self._bars([100, 100, 100, 100, 100, 200])), 2.0)

    def test_insufficient_samples(self):
        self.assertIsNone(mk.volume_ratio(self._bars([100, 200])))

    def test_zero_base(self):
        self.assertIsNone(mk.volume_ratio(self._bars([0, 0, 0, 0, 0, 100])))


class ScaleTest(unittest.TestCase):
    def test_rejects_daily_scale(self):
        with self.assertRaises(ValueError):
            mk.fetch_minute_kline("600000", 240)


if __name__ == "__main__":
    unittest.main()
