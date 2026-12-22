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
        # 行情字段必须用 fetch_realtime 真实产出的 vol_yi (亿); turnover_wan 不存在
        self.quotes = {
            "002979": {"name": "雷赛智能", "float_mv": 50.0, "pct": 9.99,
                       "sealed": True, "touched_high": True, "vol_yi": 0.5},
            "600376": {"name": "首开股份", "float_mv": 81.77, "pct": 10.0,
                       "sealed": False, "touched_high": False, "vol_yi": 0.1},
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
        self.assertEqual(win["mv_basis"], "float")
        self.assertEqual(win["mv"], 50.0)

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


class LimitUpPriceTest(unittest.TestCase):
    """12-16 002217 ST 误判回归: 2026-07-06 新规后 ST 与同板块同幅 (10%),
    只有名称含「退/整理」才是 5%; 行情源给了真实涨停价 (腾讯 f47) 时必须直接用."""

    def test_real_quote_wins(self):
        self.assertEqual(run_all.limit_up_price("002217", "ST合力泰", 1.10, 1.21), 1.21)

    def test_st_fallback_is_ten_percent(self):
        self.assertEqual(run_all.limit_up_price("002217", "ST合力泰", 1.10, None), 1.21)
        self.assertEqual(run_all.limit_up_price("002217", "ST合力泰", 1.10, "0"), 1.21)

    def test_delist_is_five_percent(self):
        self.assertEqual(run_all.limit_up_price("600001", "退市测试", 10.0, ""), 10.5)
        self.assertEqual(run_all.limit_up_price("600001", "整理测试", 10.0, None), 10.5)

    def test_other_boards_keep_rate(self):
        self.assertEqual(run_all.limit_up_price("300001", "创业测试", 10.0, None), 12.0)
        self.assertEqual(run_all.limit_up_price("830001", "北交测试", 10.0, None), 13.0)


class DragonTigerOrderTest(unittest.TestCase):
    """同分并列必须确定性排序 (净买额降序 → 代码升序), 不能依赖 set/dict 迭代序."""

    def _lhb(self):
        rows = []
        for code, net in (("600003", 0.2), ("600001", 1.0), ("600002", 0.5)):
            rows.append({
                "SECURITY_CODE": code,
                "BILLBOARD_BUY_AMT": 60e8, "BILLBOARD_SELL_AMT": 40e8,
                "BILLBOARD_NET_AMT": net * 1e8,
                "EXPLAIN": "测试席位",
            })
        return json.dumps({"result": {"data": rows}}, ensure_ascii=False)

    def test_tied_scores_ordered_by_net_buy_then_code(self):
        quotes = {
            code: {"name": f"测试{code[-1]}", "float_mv": 50.0, "pct": 10.0,
                   "sealed": True, "touched_high": True, "vol_yi": 1.0}
            for code in ("600001", "600002", "600003")
        }
        with mock.patch.object(run_all, "http_get", return_value=self._lhb()), \
             mock.patch.object(run_all, "fetch_realtime", return_value=quotes):
            first = [r["code"] for r in run_all.scan_dragon_tiger("20261216", top_n=3, force_date=True)]
            second = [r["code"] for r in run_all.scan_dragon_tiger("20261216", top_n=3, force_date=True)]
        self.assertEqual(first, ["600001", "600002", "600003"], "同分应按净买额降序")
        self.assertEqual(first, second, "两次运行名单必须一致")


if __name__ == "__main__":
    unittest.main()
