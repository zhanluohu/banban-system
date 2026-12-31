"""账户回撤硬规则回归（run_all.account_drawdown_guard + tools/account_guard）.

为什么锁: RULES['账户回撤'] 把「峰值回撤 ≥12% → 停止开新仓, 观察 5 个交易日」写进了代码，
数据来自 state/account.json。这里锁四条语义:
  1. 文件缺失 / 数值非法 → unknown，不生效、也不按 0 猜
  2. 回撤 ≥ 阈值 → breached，action 写明归零观察 N 个交易日
  3. 回撤 < 阈值 → ok
  4. 录入工具只抬高峰值（除非 --reset / --peak），同日重复录入只留一行
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import run_all  # noqa: E402
import account_guard  # noqa: E402


class GuardTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def _write(self, doc):
        p = self.tmp / "account.json"
        p.write_text(json.dumps(doc), encoding="utf-8")
        return str(p)

    def test_missing_file_is_unknown_and_not_breached(self):
        st = run_all.account_drawdown_guard(path=str(self.tmp / "nope.json"))
        self.assertEqual(st["status"], "unknown")
        self.assertFalse(st["breached"])
        self.assertIsNone(st["drawdown_pct"])
        self.assertIn("不猜", st["action"])

    def test_invalid_numbers_are_unknown(self):
        p = self._write({"peak_equity": "abc", "current_equity": 1000})
        st = run_all.account_drawdown_guard(path=p)
        self.assertEqual(st["status"], "unknown")

    def test_breach_at_threshold(self):
        # 2027-01-01 用户裁决: 峰值回撤 12%~15% 停止开新仓, 取下沿 12% 先刹车
        p = self._write({"peak_equity": 100000, "current_equity": 88000})
        st = run_all.account_drawdown_guard(path=p)
        self.assertTrue(st["breached"])
        self.assertEqual(st["status"], "breached")
        self.assertEqual(st["drawdown_pct"], -12.0)
        self.assertIn("归零观察 5 个交易日", st["action"])

    def test_below_threshold_is_ok(self):
        p = self._write({"peak_equity": 100000, "current_equity": 95000})   # -5% > -12%
        st = run_all.account_drawdown_guard(path=p)
        self.assertEqual(st["status"], "ok")
        self.assertFalse(st["breached"])
        self.assertEqual(st["drawdown_pct"], -5.0)

    def test_env_json_enables_guard_in_cloud(self):
        """云端无 state/ 文件: BANBAN_ACCOUNT_JSON 注入即生效 (Secret 方案)."""
        doc = json.dumps({"peak_equity": 200000, "current_equity": 170000})
        with mock.patch.dict(run_all.os.environ, {"BANBAN_ACCOUNT_JSON": doc}):
            st = run_all.account_drawdown_guard(path=None)
        self.assertEqual(st["status"], "breached")
        self.assertEqual(st["source"], "env:BANBAN_ACCOUNT_JSON")
        self.assertEqual(st["drawdown_pct"], -15.0)

    def test_env_json_overrides_file(self):
        p = self._write({"peak_equity": 100000, "current_equity": 99000})   # 文件是 -1%
        doc = json.dumps({"peak_equity": 100000, "current_equity": 80000})  # env 是 -20%
        with mock.patch.dict(run_all.os.environ, {"BANBAN_ACCOUNT_JSON": doc}):
            st = run_all.account_drawdown_guard(path=None)
        self.assertEqual(st["drawdown_pct"], -20.0)

    def test_env_json_broken_is_unknown(self):
        with mock.patch.dict(run_all.os.environ, {"BANBAN_ACCOUNT_JSON": "{not json"}):
            st = run_all.account_drawdown_guard(path=None)
        self.assertEqual(st["status"], "unknown")
        self.assertFalse(st["breached"])

    def test_env_empty_falls_back_to_file(self):
        p = self._write({"peak_equity": 100000, "current_equity": 86000})   # -14% > -12%
        with mock.patch.dict(run_all.os.environ, {"BANBAN_ACCOUNT_JSON": ""}):
            st = run_all.account_drawdown_guard(path=p)
        self.assertEqual(st["status"], "breached")

    def test_thresholds_come_from_rules(self):
        self.assertEqual(run_all.RULES["账户回撤"]["峰值回撤%"], 12)
        self.assertEqual(run_all.RULES["账户回撤"]["锁定期交易日"], 5)
        self.assertEqual(run_all.ACC_DD_MAX, 12.0)
        self.assertEqual(run_all.ACC_DD_LOCK_DAYS, 5)


class RecordTest(unittest.TestCase):
    def setUp(self):
        self.path = str(Path(tempfile.mkdtemp()) / "state" / "account.json")

    def test_first_record_sets_peak(self):
        doc = account_guard.record(100000, path=self.path, today="2026-12-21")
        self.assertEqual(doc["peak_equity"], 100000.0)
        self.assertEqual(doc["current_equity"], 100000.0)

    def test_new_high_raises_peak(self):
        account_guard.record(100000, path=self.path, today="2026-12-20")
        doc = account_guard.record(120000, path=self.path, today="2026-12-21")
        self.assertEqual(doc["peak_equity"], 120000.0)

    def test_drawdown_does_not_lower_peak(self):
        account_guard.record(100000, path=self.path, today="2026-12-20")
        doc = account_guard.record(88000, path=self.path, today="2026-12-21")
        self.assertEqual(doc["peak_equity"], 100000.0)
        self.assertEqual(doc["current_equity"], 88000.0)

    def test_reset_lowers_peak(self):
        account_guard.record(100000, path=self.path, today="2026-12-20")
        doc = account_guard.record(60000, path=self.path, reset=True, today="2026-12-21")
        self.assertEqual(doc["peak_equity"], 60000.0)

    def test_same_day_recorded_once(self):
        account_guard.record(100000, path=self.path, today="2026-12-21")
        doc = account_guard.record(99000, path=self.path, today="2026-12-21")
        self.assertEqual(len(doc["history"]), 1)
        self.assertEqual(doc["history"][0]["equity"], 99000.0)

    def test_non_positive_rejected(self):
        with self.assertRaises(ValueError):
            account_guard.record(0, path=self.path)


if __name__ == "__main__":
    unittest.main()
