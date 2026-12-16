"""s10 龙虎榜字段回归 (离线 fixture): 东财真实字段是 BILLBOARD_* / SUM_*.

旧实现读 BUY_AMT/SELL_AMT (接口里根本没有) → 净买额恒为 0, "净买/买占比" 两项加分从未生效.
本用例锁死: 净买额、买占比必须真正参与打分.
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

FIX = ROOT / "tests" / "fixtures"


def _lhb_raw():
    with (FIX / "lhb_20261216.json").open(encoding="utf-8") as f:
        return json.dumps(json.load(f), ensure_ascii=False)


class DragonTigerFieldsTest(unittest.TestCase):
    def setUp(self):
        # 002979: 净买 +1.98亿, 买占比 66%; 600376: 净卖 -0.22亿, 买占比 27%
        self.quotes = {
            "002979": {"name": "雷赛智能", "total_mv": 50.0, "pct": 9.99,
                       "sealed": True, "touched_high": True, "turnover_wan": 5000},
            "600376": {"name": "首开股份", "total_mv": 81.77, "pct": 10.0,
                       "sealed": False, "touched_high": False, "turnover_wan": 1000},
        }

    def _run(self):
        with mock.patch.object(run_all, "http_get", return_value=_lhb_raw()), \
             mock.patch.object(run_all, "fetch_realtime", return_value=self.quotes):
            return run_all.scan_dragon_tiger("20261216", force_date=True)

    def test_net_buy_and_buy_ratio_score(self):
        res = {r["code"]: r for r in self._run()}
        win = res["002979"]
        # 50 基础 + 20 净买 + 10 买占比 + 15 触板放量 + 10 封板
        self.assertEqual(win["score"], 105)
        # lhb_net_buy 单位亿, 旧实现这里是 0
        self.assertAlmostEqual(win["lhb_net_buy"], 1.98, places=2)
        self.assertIn("净买+2.0亿", win["reasons"])
        self.assertIn("买占比66%", win["reasons"])
        self.assertIsInstance(win["reasons"], list)

        lose = res["600376"]
        self.assertEqual(lose["score"], 50)          # 净卖/卖占比只提示不加分
        self.assertAlmostEqual(lose["lhb_net_buy"], -0.22, places=2)
        self.assertIn("净卖-0.2亿", lose["reasons"])
        self.assertIn("卖占比73%⚠️", lose["reasons"])

    def test_fixture_has_real_billboard_keys(self):
        """防止回退到不存在的 BUY_AMT/SELL_AMT."""
        items = json.loads(_lhb_raw())["result"]["data"]
        for it in items:
            self.assertIn("BILLBOARD_BUY_AMT", it)
            self.assertIn("BILLBOARD_SELL_AMT", it)
            self.assertNotIn("BUY_AMT", it)


if __name__ == "__main__":
    unittest.main()
