"""tushare 数据源 (limit_list_d) 离线用例: 字段映射 / 分页 / 区间切日 / token 缺失回退.

CI 不联网: _tushare_call 全部被 mock, fixture 是脱敏样例.
token 只从环境变量读, 用例里用假 token 验证"不落盘".
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import backtest_history as H  # noqa: E402

FIX = ROOT / "tests" / "fixtures"


def _rows():
    with (FIX / "tushare_limit_list_d.json").open(encoding="utf-8") as f:
        payload = json.load(f)
    fields = payload["data"]["fields"]
    return [dict(zip(fields, it)) for it in payload["data"]["items"]]


class TushareMappingTest(unittest.TestCase):
    def test_field_mapping(self):
        by_day, dropped = H.split_limit_list_by_day(_rows(), "20261215", "20261216", "U")
        self.assertEqual(sorted(by_day), ["20261215", "20261216"])
        self.assertEqual(dropped, 2, "Z 行 + 区间外行都要丢弃")
        a = by_day["20261216"][0]
        self.assertEqual(a["c"], "600001", "ts_code → 6 位代码")
        self.assertEqual(a["n"], "甲股份")
        self.assertEqual(a["fbt"], "093000", "first_time '09:30:00' → HHMMSS")
        self.assertEqual(a["zbc"], 0, "open_times → zbc")
        self.assertEqual(a["lbc"], 1, "limit_times → lbc")
        self.assertEqual(a["hs"], 8.5, "turnover_ratio → hs")
        self.assertAlmostEqual(a["ltsz"], 500000.0 * H.TUSHARE_MV_UNIT, msg="float_mv 万元 → 元")
        self.assertAlmostEqual(a["amount"], 123456.7 * H.TUSHARE_AMT_UNIT, msg="amount 千元 → 元")
        self.assertEqual(a["hybk"], "银行", "industry → hybk")
        b = by_day["20261216"][1]
        self.assertEqual(b["fbt"], "093000", "'093000' 也转成 HHMMSS")
        self.assertEqual(b["zbc"], 2)
        self.assertEqual(b["lbc"], 2)

    def test_hhmmss_variants(self):
        self.assertEqual(H._hhmmss("09:30:00"), "093000")
        self.assertEqual(H._hhmmss("93000"), "093000")
        self.assertEqual(H._hhmmss(93000), "093000")
        self.assertEqual(H._hhmmss("930"), "093000")
        self.assertEqual(H._hhmmss(""), "")
        self.assertEqual(H._hhmmss(None), "")

    def test_date_outside_range_dropped(self):
        by_day, dropped = H.split_limit_list_by_day(_rows(), "20261216", "20261216", "U")
        self.assertEqual(sorted(by_day), ["20261216"])
        self.assertEqual(dropped, 3, "2 行是 12-15/12-14, 1 行是 Z 类型")


class TusharePaginationTest(unittest.TestCase):
    def test_offsets_until_short_page(self):
        calls = []

        def fake_call(api, params, token):
            calls.append((api, params["offset"], params["limit"]))
            if params["offset"] == 0:
                return [{"trade_date": "20261216", "ts_code": f"6000{i:02d}.SH"} for i in range(2500)], None
            return [{"trade_date": "20261216", "ts_code": "600999.SH"}], None

        with mock.patch.object(H, "_tushare_call", side_effect=fake_call):
            rows, err = H.fetch_limit_list_range("20261216", "20261216", "U", "t")
        self.assertIsNone(err)
        self.assertEqual(len(rows), 2501)
        self.assertEqual([c[1] for c in calls], [0, 2500], "2500 条一页, 第二页不足即停")
        self.assertTrue(all(c[0] == "limit_list_d" for c in calls))


class TushareDayFetchTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_zt_day_cached_without_token(self):
        with mock.patch.object(H, "_tushare_call", return_value=(_rows(), None)):
            res = H.fetch_zt_tushare(H._norm_date("20261216"), "TOKEN_SHOULD_NOT_APPEAR",
                                     self.tmp.name)
        self.assertTrue(res["ok"])
        self.assertEqual(res["qdate"], "20261216")
        self.assertEqual(len(res["pool"]), 2)
        self.assertEqual(res["dropped"], 3, "12-15/12-14 越界 + 1 行 Z 类型")
        blob = Path(self.tmp.name, "20261216", "zt_tushare.json").read_text(encoding="utf-8")
        self.assertNotIn("TOKEN_SHOULD_NOT_APPEAR", blob, "token 不能写进缓存")

    def test_zb_day_uses_z_type(self):
        seen = {}

        def fake_call(api, params, token):
            seen.update(params)
            return ([{"trade_date": "20261216", "ts_code": "600009.SH", "limit": "Z",
                      "name": "炸板股", "close": 9.0, "pct_chg": 6.2, "float_mv": 300000.0,
                      "amount": 5000.0, "open_times": 2, "limit_times": 1,
                      "first_time": "09:31:00", "turnover_ratio": 5.0}], None)

        with mock.patch.object(H, "_tushare_call", side_effect=fake_call):
            res = H.fetch_zb_tushare(H._norm_date("20261216"), "t", self.tmp.name)
        self.assertEqual(seen["limit_type"], "Z")
        self.assertEqual(res["pool"][0]["c"], "600009")
        self.assertEqual(res["pool"][0]["zbc"], 2)


class TokenSourceTest(unittest.TestCase):
    def test_auto_without_token_falls_back(self):
        src, note = H.resolve_source("auto", "")
        self.assertEqual(src, "eastmoney")
        self.assertIn("TUSHARE_TOKEN", note)

    def test_explicit_tushare_without_token_falls_back(self):
        src, note = H.resolve_source("tushare", "")
        self.assertEqual(src, "eastmoney")
        self.assertIn("回退东财", note)

    def test_auto_with_token(self):
        self.assertEqual(H.resolve_source("auto", "x")[0], "tushare")
        self.assertEqual(H.resolve_source("eastmoney", "x")[0], "eastmoney")

    def test_token_read_from_env_only(self):
        old = os.environ.pop("TUSHARE_TOKEN", None)
        try:
            self.assertEqual(H.tushare_token(), "")
            os.environ["TUSHARE_TOKEN"] = "  abc  "
            self.assertEqual(H.tushare_token(), "abc")
        finally:
            os.environ.pop("TUSHARE_TOKEN", None)
            if old is not None:
                os.environ["TUSHARE_TOKEN"] = old


if __name__ == "__main__":
    unittest.main()
