# -*- coding: utf-8 -*-
"""lessons #81: 历史日涨停池回查不能被 qdate 判成 stale.

push2ex 的 data.qdate 恒为「接口当前交易日」(今天), 对 date=<历史日> 的请求它照样写今天。
把 qdate 拿去做历史校验 → D-1 池永远 stale → s2/s4/s6 结构性恒空 (12-21 实测: 12-18 有 50 只,
qdate 却写 20261221)。本文件锁住两条语义:
  1) 当日请求: qdate != 请求日 仍然判 stale (防盘前拿昨日池当今日, lessons #57/#58)
  2) 历史请求 + allow_historical=True: 非空即用, qdate 不参与判定; 周末/空池仍是 no_data
"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import run_all  # noqa: E402

ROW = {"c": "002045", "n": "国光电器", "p": 13460, "zdp": 9.96, "amount": 9.2e8,
       "ltsz": 7.56e9, "hs": 12.1, "lbc": 3, "fbt": 92500, "fund": 3.4e7,
       "zbc": 0, "hybk": "消费电子"}


class HistoricalPoolTest(unittest.TestCase):
    def _scan(self, requested, qdate, rows, allow_historical=False):
        with mock.patch.object(run_all, "fetch_push2ex_pool",
                               return_value=(rows, qdate)):
            return run_all.scan_today_limit_up(requested, with_meta=True,
                                               allow_historical=allow_historical)

    def test_today_stale_pool_still_rejected(self):
        """当日请求: qdate 滞后仍判 stale (不能因为放宽历史口径把当日闸门拆了)."""
        rows, meta = self._scan("20261221", "20261218", [ROW])
        self.assertEqual(rows, [])
        self.assertEqual(meta["status"], "no_data")
        self.assertTrue(meta["reason"].startswith("stale_pool"), meta["reason"])

    def test_past_date_with_today_qdate_is_usable(self):
        """历史请求: qdate=today 是接口常态, 不能因此判 stale."""
        rows, meta = self._scan("20261218", "20261221", [ROW], allow_historical=True)
        self.assertEqual(meta["status"], "ok")
        self.assertIn("historical_pool", meta["reason"])
        self.assertEqual([r["代码"] for r in rows], ["002045"])
        self.assertEqual(rows[0]["连板数"], 3)

    def test_past_date_without_flag_keeps_old_strictness(self):
        """不传 allow_historical 时行为不变 (向后兼容)."""
        rows, meta = self._scan("20261218", "20261221", [ROW])
        self.assertEqual(rows, [])
        self.assertTrue(meta["reason"].startswith("stale_pool"))

    def test_past_date_empty_pool_is_no_data(self):
        """历史日是休市/无数据时不能当「0 只涨停」用."""
        rows, meta = self._scan("20261217", "20261221", [], allow_historical=True)
        self.assertEqual(rows, [])
        self.assertEqual(meta["status"], "no_data")
        self.assertTrue(meta["reason"].startswith("empty_pool"), meta["reason"])

    def test_weekend_still_no_data(self):
        """周末即便池非空也拒绝 (节假日/周末无行情)."""
        rows, meta = self._scan("20261219", "20261221", [ROW], allow_historical=True)
        self.assertEqual(rows, [])
        self.assertTrue(meta["reason"].startswith("non_trading_day"), meta["reason"])

    def test_run_uses_allow_historical(self):
        """接线: run() 的 D-1 回查必须带 allow_historical=True."""
        import inspect
        src = inspect.getsource(run_all.run)
        self.assertIn("allow_historical=True", src)


if __name__ == "__main__":
    unittest.main()
