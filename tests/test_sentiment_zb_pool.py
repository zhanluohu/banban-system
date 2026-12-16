"""炸板率口径 (A+B)/(C+D) — 12-16 原始池基准 + 降级路径 (离线)."""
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

import run_all  # noqa: E402

FIX = ROOT / "tests" / "fixtures"


def _pool(name):
    with (FIX / name).open(encoding="utf-8") as f:
        return json.load(f)["data"]["pool"]


def _zt(n=10, zbc=0, lbc=2):
    """合成主板涨停池: n 只, 前 zbc 只炸过板."""
    return [{"c": f"6000{i:02d}", "n": f"测试{i}", "zbc": 1 if i < zbc else 0, "lbc": lbc}
            for i in range(n)]


class ZbPoolBaselineTest(unittest.TestCase):
    def test_1216_fixture(self):
        zt, zb = _pool("zt_20261216.json"), _pool("zb_20261216.json")
        sent = run_all.analyze_sentiment(zt, zb_pool=zb, zb_qdate="20261216")
        self.assertEqual(sent["limit_up_count"], 29, "C = 涨停池主板非ST只数")
        self.assertEqual(sent["blow_up_count"], 17, "A = 涨停池 zbc>0")
        self.assertEqual(sent["zb_pool_count"], 19, "炸板池主板非ST只数")
        self.assertEqual(sent["zb_new_count"], 19, "B = 与涨停池去重后的新增")
        self.assertEqual(sent["blow_up_true_rate"], 75.0, "(A+B)/(C+D)")
        self.assertEqual(sent["phase"], "冰点/退潮")
        self.assertFalse(sent["strategies_on"])
        self.assertFalse(sent["degraded"])
        self.assertEqual(sent["blow_up_basis"], "zb_pool")

    def test_idempotent(self):
        zt, zb = _pool("zt_20261216.json"), _pool("zb_20261216.json")
        a = run_all.analyze_sentiment(zt, zb_pool=zb)
        b = run_all.analyze_sentiment(zt, zb_pool=zb)
        self.assertEqual(a, b)


class DegradedPathTest(unittest.TestCase):
    """炸板池不可用: L1 旧归档只数 / L2 touched_high(≥50), 且只能更保守."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def _resolve(self, zt, zbd=0, prev=None):
        with mock.patch.object(run_all, "fetch_zb_pool", return_value=None):
            return run_all.resolve_sentiment(zt, zbd_count=zbd, prev_sent=prev,
                                             history_path=self.tmp.name)

    def test_a_l2_floor_50(self):
        sent = self._resolve(_zt(n=10, zbc=0), zbd=0)
        self.assertTrue(sent["degraded"])
        self.assertEqual(sent["degraded_reason"], "zb_pool_unavailable_touched_high")
        self.assertEqual(sent["blow_up_true_rate"], 50.0, "L2 兜底下限 50%")
        self.assertEqual(sent["phase"], "冰点/退潮")
        self.assertFalse(sent["strategies_on"])

    def test_b_not_below_previous(self):
        prev = {"phase": "分歧期", "strategies_on": True, "blow_up_true_rate": 95.0}
        sent = self._resolve(_zt(n=10, zbc=0), zbd=0, prev=prev)
        self.assertGreaterEqual(sent["blow_up_true_rate"], 95.0, "不得低于上次")

    def test_c_phase_not_looser(self):
        prev = {"phase": "分歧期", "strategies_on": True, "blow_up_true_rate": 60.0}
        sent = self._resolve(_zt(n=10, zbc=0), zbd=0, prev=prev)
        self.assertGreaterEqual(run_all._POOL_PHASE_RANK[sent["phase"]],
                                run_all._POOL_PHASE_RANK[prev["phase"]])
        self.assertFalse(sent["strategies_on"], "不得从 False 翻 True (此处亦不得放宽)")

    def test_d_converges_instead_of_crashing(self):
        """降级候选更宽松时: 强制收敛到上次 phase / strategies_on, 不抛异常."""
        prev = {"phase": "冰点/退潮", "strategies_on": False,
                "blow_up_true_rate": 10.0, "zb_pool_count": 1}
        with self.assertLogs("banban", level="WARNING") as cm:
            sent = self._resolve(_zt(n=10, zbc=1, lbc=2), zbd=0, prev=prev)
        self.assertEqual(sent["phase"], "冰点/退潮", "应收敛到更保守的 phase")
        self.assertFalse(sent["strategies_on"], "应保持上次的 strategies_on")
        self.assertIn("converged", sent["degraded_reason"] or "")
        self.assertTrue(any("收敛" in m for m in cm.output), "应输出收敛 warning")

    def test_l1_history_count_and_old_archive_skipped(self):
        hist = {"sentiment": {"zb_pool_count": 5, "blow_up_true_rate": 40.0,
                              "phase": "分歧期", "strategies_on": True}}
        with (Path(self.tmp.name) / "2026-12-15.json").open("w", encoding="utf-8") as f:
            json.dump(hist, f)
        sent = self._resolve(_zt(n=10, zbc=1), zbd=0)
        self.assertEqual(sent["blow_up_basis"], "history")
        self.assertEqual(sent["zb_new_count"], 5)
        self.assertAlmostEqual(sent["blow_up_true_rate"], 40.0, places=1)
        self.assertTrue(sent["degraded"])

        (Path(self.tmp.name) / "2026-12-15.json").unlink()
        with (Path(self.tmp.name) / "2026-12-14.json").open("w", encoding="utf-8") as f:
            json.dump({"sentiment": {"phase": "冰点/退潮"}}, f)  # 旧归档无 zb 字段
        sent2 = self._resolve(_zt(n=10, zbc=1), zbd=2)
        self.assertEqual(sent2["blow_up_basis"], "touched_high", "旧归档缺字段应跳过 → L2")


class ZbPoolFetchTest(unittest.TestCase):
    def test_qdate_mismatch_returns_none(self):
        fake = json.dumps({"data": {"qdate": 20261215, "pool": []}})
        with mock.patch.object(run_all, "http_get", return_value=fake):
            self.assertIsNone(run_all.fetch_zb_pool("20261216"))

    def test_http_failure_returns_none(self):
        with mock.patch.object(run_all, "http_get", return_value=None):
            self.assertIsNone(run_all.fetch_zb_pool("20261216"))


if __name__ == "__main__":
    unittest.main()
