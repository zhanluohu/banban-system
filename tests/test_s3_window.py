"""s3 尾盘时间窗回归: 14:45 预判版 + 15:05 确认版差异 (用户拍板的需求).

口径:
  - 14:35~15:05 用实时价算预判名单与挂单区间, 允许 15:00 前下单
  - 15:05 完整版照旧归档; 预判版只进 JSON 字段 s3_preview_1445, 不写归档不进回测
  - 页面同时显示两组结果并标出差异 (新增/落空/变化/一致)
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import run_all  # noqa: E402

DATE = "20261217"


def _zt(code="600001", name="甲", seal="10:00:00", zb=0, to=8.0, lb=1,
        ltsz=40e8, amount=5e8):
    return {"代码": code, "名称": name, "首次封板时间": seal, "炸板次数": zb,
            "换手率": to, "连板数": lb, "流通市值": ltsz, "成交额": amount}


def _rt(price=11.0, pct=9.99, sealed=True):
    return {"price": price, "pct": pct, "sealed": sealed}


class S3WindowTest(unittest.TestCase):
    def test_before_window_has_no_preview(self):
        pv = run_all.build_s3_preview([_zt()], [], DATE, now="2026-12-17 10:00:00")
        self.assertEqual(pv["status"], "not_yet")
        self.assertEqual(pv["rows"], [])

    def test_preview_uses_realtime_price_and_order_range(self):
        pv = run_all.build_s3_preview(
            [_zt()], [], DATE, now="2026-12-17 14:45:00",
            rt_map={"600001": _rt(price=11.0, pct=9.99)})
        self.assertEqual(pv["status"], "preview")
        self.assertEqual(len(pv["rows"]), 1)
        row = pv["rows"][0]
        self.assertEqual(row["price"], 11.0)
        self.assertEqual(row["pct"], 9.99)
        self.assertAlmostEqual(row["order_low"], 10.98, places=2)
        self.assertAlmostEqual(row["order_high"], 11.02, places=2)
        self.assertEqual(row["to"], 8.0)
        self.assertEqual(pv["diff"], None)

    def test_order_high_never_exceeds_limit_up(self):
        """挂单上沿必须 ≤ 涨停价 (超涨停价在交易所是废单; 台账 02)."""
        low, high = run_all._s3_order_range(11.0, 11.0)
        self.assertEqual(high, 11.0)          # price == 涨停价 → 上沿就是涨停价
        self.assertLessEqual(low, high)
        low, high = run_all._s3_order_range(10.995, 11.0)
        self.assertEqual(high, 11.0)          # 1.002 会上穿涨停价 → 截断到涨停价
        low, high = run_all._s3_order_range(11.0, None)   # 拿不到涨停价: 原区间
        self.assertEqual(high, 11.02)

    def test_preview_row_order_high_capped_by_limit_up(self):
        rt = {**_rt(price=11.0, pct=9.99), "limit_up": 11.0, "prev": 10.0}
        pv = run_all.build_s3_preview([_zt()], [], DATE,
                                      now="2026-12-17 14:45:00",
                                      rt_map={"600001": rt})
        row = pv["rows"][0]
        self.assertEqual(row["order_high"], 11.0)
        self.assertEqual(row["limit_up"], 11.0)

    def test_preview_falls_back_to_compute_limit_up(self):
        """行情源没给 limit_up 时用 limit_up_price() 按规则算 (主板 10%), 不另一套逻辑."""
        rt = {**_rt(price=11.0, pct=9.99), "prev": 10.0}
        pv = run_all.build_s3_preview([_zt()], [], DATE,
                                      now="2026-12-17 14:45:00",
                                      rt_map={"600001": rt})
        row = pv["rows"][0]
        self.assertEqual(row["limit_up"], 11.0)
        self.assertEqual(row["order_high"], 11.0)

    def test_preview_drops_unsealed(self):
        zt = [_zt(), _zt(code="600002", name="乙", seal="10:30:00")]
        pv = run_all.build_s3_preview(
            zt, [], DATE, now="2026-12-17 14:45:00",
            rt_map={"600001": _rt(), "600002": _rt(sealed=False)})
        self.assertEqual([r["code"] for r in pv["rows"]], ["600001"])
        self.assertIn("已开板剔除", pv["note"])

    def test_ice_point_blocks_preview(self):
        pv = run_all.build_s3_preview([_zt()], [], DATE, now="2026-12-17 14:45:00",
                                      strategies_on=False)
        self.assertEqual(pv["status"], "blocked")
        self.assertEqual(pv["rows"], [])

    def test_close_inherits_preview_and_diffs_confirmed(self):
        prev = {"date": DATE, "s3_preview_1445": {"rows": [
            {"code": "600001", "name": "甲", "pct": 9.99, "score": 85, "to": 8.0,
             "order_low": 10.98, "order_high": 11.02},
            {"code": "600003", "name": "丙", "pct": 5.0, "score": 60, "to": 7.0},
        ]}}
        confirmed = [{"code": "600001", "name": "甲", "score": 85, "to": 8.0},
                     {"code": "600002", "name": "乙", "score": 85, "to": 8.0}]
        pv = run_all.build_s3_preview(
            [], confirmed, DATE, now="2026-12-17 15:05:30", prev_result=prev,
            rt_map={"600001": _rt(pct=10.0), "600002": _rt(pct=10.0),
                    "600003": _rt(pct=4.0, sealed=False)})
        self.assertEqual(pv["status"], "confirmed")
        self.assertEqual(pv["confirmed_count"], 2)
        d = pv["diff"]
        self.assertEqual([r["code"] for r in d["added"]], ["600002"])
        self.assertEqual([r["code"] for r in d["removed"]], ["600003"])
        self.assertEqual([r["code"] for r in d["changed"]], ["600001"])
        self.assertEqual(d["same"], 0)
        self.assertEqual(d["changed"][0]["pct_1445"], 9.99)
        self.assertEqual(d["changed"][0]["close_pct"], 10.0)

    def test_close_without_preview_is_honest(self):
        pv = run_all.build_s3_preview([], [], DATE, now="2026-12-17 15:05:30",
                                      prev_result={"date": DATE})
        self.assertEqual(pv["status"], "no_preview")
        self.assertEqual(pv["rows"], [])

    def test_previous_day_preview_not_inherited(self):
        prev = {"date": "20261216", "s3_preview_1445": {"rows": [{"code": "600001"}]}}
        pv = run_all.build_s3_preview([], [], DATE, now="2026-12-17 15:05:30",
                                      prev_result=prev)
        self.assertEqual(pv["status"], "no_preview")

    def test_preview_is_not_a_strategy_key(self):
        """预判版不许进归档/回测: 归档只认 manifest 的 11 个策略键."""
        self.assertNotIn("s3_preview_1445", run_all.STRATEGY_JSON_KEYS)
        self.assertNotIn("s3_preview_1445", run_all.CANON_SHORTS)


if __name__ == "__main__":
    unittest.main()
