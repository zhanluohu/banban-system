"""首板追高门槛 (20 个交易日涨幅 ≤15%) / 60 日涨幅风险 / 板块退潮 回归.

口径来源: RULES['首板追高'] / RULES['高涨幅风险'] / sector.sector_decline (2026-12-17):
  - 首板追高只对首板子集生效: s1 (连板数=1) / s2 (接力板数=1) / s7; 连板放行, s3/s5 不加;
  - r20/r60 = 现价 ÷ 20/60 个交易日前收盘 - 1; 日K 缺失 → None, 不按 0 猜;
  - 60 日涨幅 >80% → risk_flags 标记 + 建议仓位折半 (只对占仓位的 s1/s3/s5);
  - 退潮 = 东财 hybk 行业口径今日涨停家数 < 上一交易日, 只展示不改门槛.
"""
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import run_all  # noqa: E402

TODAY = "2026-12-17"


def _bars(closes):
    """远古日期, 保证 _hot_closes 不会因「>= 今天」丢弃 (CI 机器日期不确定)."""
    return [{"day": "2000-01-01", "close": c} for c in closes]


def _row(code, **kw):
    row = {"code": code, "name": code, "reasons": [], "score": 50}
    row.update(kw)
    return row


def _empty_vars():
    return {short: [] for short in run_all.CANON_SHORTS}


class PriceReturnTest(unittest.TestCase):
    def test_n_trading_day_return(self):
        closes = [float(i) for i in range(1, 32)]      # 1..31, 31 是今日
        self.assertAlmostEqual(run_all.price_return(closes, 20), round((31 / 11 - 1) * 100, 2))

    def test_insufficient_bars_is_none_not_zero(self):
        self.assertIsNone(run_all.price_return([10.0] * 20, 20))

    def test_bad_base_price_is_none(self):
        self.assertIsNone(run_all.price_return([0.0] + [10.0] * 20, 20))


class AttachPriceReturnsTest(unittest.TestCase):
    def _run(self, rows_by_short, kline=None, prices=None):
        strategy_vars = _empty_vars()
        strategy_vars.update(rows_by_short)
        rt = {c: {"price": p} for c, p in (prices or {}).items()}
        fetch = kline or (lambda code: _bars([10.0] * 70))
        return strategy_vars, run_all.attach_price_returns(
            strategy_vars, rt_map=rt, kline_fetch=fetch, today=TODAY)

    def test_s1_gate_only_applies_to_first_board_subset(self):
        """s1 首板子集超 15% 剔除; 连板票不受首板门槛约束 (但会带 r20)."""
        rows = [_row("600001", lb=1), _row("600002", lb=2)]
        # 价格 12 / 基准 10 → r20 = +20% (>15%)
        sv, ctx = self._run({"s1": rows}, prices={"600001": 12.0, "600002": 12.0})
        self.assertEqual([r["code"] for r in sv["s1"]], ["600002"])
        self.assertEqual(ctx["gate"]["s1"]["rejected"], 1)
        self.assertEqual(ctx["gate"]["s1"]["not_first_board"], 1)
        self.assertAlmostEqual(sv["s1"][0]["r20"], 20.0)

    def test_s2_gate_only_on_first_board_subset(self):
        """s2 候选池是 D-1 涨停池: 连板接力 (lb>1) 放行, 只拦首板子集 (lb==1)."""
        sv, ctx = self._run(
            {"s2": [_row("600001", lb=1), _row("600002", lb=2), _row("600003", lb=3)]},
            prices={"600001": 12.0, "600002": 12.0, "600003": 12.0})
        self.assertEqual([r["code"] for r in sv["s2"]], ["600002", "600003"])
        self.assertEqual(ctx["gate"]["s2"]["rejected"], 1)
        self.assertEqual(ctx["gate"]["s2"]["not_first_board"], 2)

    def test_s7_are_gated(self):
        sv, ctx = self._run({"s7": [_row("600003")]}, prices={"600003": 9.0})
        self.assertEqual([r["code"] for r in sv["s7"]], ["600003"])
        self.assertEqual(ctx["gate"]["s7"]["passed"], 1)

    def test_s3_not_gated(self):
        sv, _ctx = self._run({"s3": [_row("600001", lb=1)]}, prices={"600001": 12.0})
        self.assertEqual(len(sv["s3"]), 1, "s3 尾盘选票不加首板追高门槛")

    def test_s2_row_lb_is_relay_board_count(self):
        """s2 的 lb = 接力板数: D-1 涨停票 lbc+1, 活跃池新票 1 (首板)."""
        q = {'name': 'X', 'pct': 3.0, 'buy_power': 1.6, 'gap_up': 1.0, 'price': 11.0,
             'open': 10.5, 'total_mv': 50.0, 'vol_yi': 0.8}
        rt = {'600001': dict(q), '600002': dict(q)}
        d1_zt = [{'代码': '600001', '连板数': 2}]
        rows = run_all.strategy2_盘中预判(rt, d1_zt)
        by_code = {r['code']: r for r in rows}
        self.assertEqual(by_code['600001']['lb'], 3)
        self.assertEqual(by_code['600002']['lb'], 1)

    def test_s5_not_gated(self):
        sv, _ctx = self._run({"s5": [_row("600001", lb=2)]}, prices={"600001": 12.0})
        self.assertEqual(len(sv["s5"]), 1, "s5 二板接力不加首板追高门槛")

    def test_missing_kline_does_not_pass_gate(self):
        """日K缺失 → r20=None: 需要门槛的首板候选不收 (不按 0 猜), 计入 unknown."""
        sv, ctx = self._run({"s2": [_row("600001", lb=1)]},
                            kline=lambda code: [], prices={"600001": 10.0})
        self.assertEqual(sv["s2"], [])
        self.assertEqual(ctx["gate"]["s2"]["unknown"], 1)

    def test_r60_over_80_flagged(self):
        """60 日涨幅 >80% 打标记: 用 s2 连板票验证 (s3 已被 60日≤20% 硬门槛先剔除, 见下条)."""
        sv, ctx = self._run({"s2": [_row("600001", lb=2)]}, prices={"600001": 20.0})
        row = sv["s2"][0]
        self.assertAlmostEqual(row["r60"], 100.0)
        self.assertTrue(any("60日涨幅" in f for f in row["risk_flags"]))
        self.assertEqual(ctx["r60_codes"], ["600001"])

    def test_s3_r60_gate_rejects_high_gain(self):
        """s3 尾盘选票硬门槛: 60 日涨幅 >20% 剔除 (高位不接力)."""
        sv, _ctx = self._run({"s3": [_row("600001")]}, prices={"600001": 20.0})
        self.assertEqual(sv["s3"], [], "60 日 +100% 的票不该进 s3")

    def test_s3_r60_gate_keeps_low_gain(self):
        """s3 低位启动放行: 60 日涨幅 ≤20% 保留, 且仍能吃到 60 日风险标记."""
        sv, _ctx = self._run({"s3": [_row("600001")]}, prices={"600001": 10.5})
        self.assertEqual(len(sv["s3"]), 1)
        self.assertAlmostEqual(sv["s3"][0]["r60"], 5.0)
        self.assertEqual(sv["s3"][0]["risk_flags"], [])

    def test_s8_gate_requires_callback_and_low_r60(self):
        """s8 T-1 埋伏硬门槛: 今日回调 ≥2% + R60 ≤30% + 概率 ≥55%."""
        ok = _row("600001", pct=-3.0, next_day_limit_up_prob=60)
        flat = _row("600002", pct=1.0, next_day_limit_up_prob=60)      # 未回调
        high = _row("600003", pct=-3.0, next_day_limit_up_prob=60)     # R60 超标
        lowp = _row("600004", pct=-3.0, next_day_limit_up_prob=40)     # 概率不够

        def fetch(code):
            return _bars([10.0] * 60 + [16.0] * 10) if code == "600003" else _bars([10.0] * 70)

        sv, _ctx = self._run({"s8": [ok, flat, high, lowp]},
                             kline=fetch, prices={"600001": 9.7, "600002": 10.1,
                                                  "600003": 16.0, "600004": 9.7})
        self.assertEqual([r["code"] for r in sv["s8"]], ["600001"])

    def test_r20_over_80_flagged_without_r60(self):
        """20 日涨幅 ≥80% 也算涨幅巨大: 60 日不达标时单独吃 r20_extreme."""
        # 前 40 根 20 元 → 60 日基准高; 后 30 根 10 元 → 20 日基准 10 元
        bars = _bars([20.0] * 40 + [10.0] * 30)
        sv, ctx = self._run({"s2": [_row("600001", lb=2)]},
                            kline=lambda code: bars, prices={"600001": 18.5})
        row = sv["s2"][0]
        self.assertAlmostEqual(row["r20"], 85.0)
        self.assertLess(row["r60"], 0)
        self.assertTrue(any("20日涨幅" in f for f in row["risk_flags"]))
        self.assertFalse(any("60日涨幅" in f for f in row["risk_flags"]))
        self.assertEqual(ctx["r20_risk_codes"], ["600001"])
        self.assertEqual(ctx["r60_codes"], [])

    def test_flags_are_list_not_string(self):
        """数据类型契约 (lessons #56): risk_flags 一律 list."""
        sv, _ctx = self._run({"s3": [_row("600001")]}, prices={"600001": 10.0})
        self.assertIsInstance(sv["s3"][0]["risk_flags"], list)


class SuggestPosTest(unittest.TestCase):
    def test_hot_r60_halves_position(self):
        rows = [_row("600001"), _row("600002", risk_flags=["60日涨幅 +100.00% (> 80%)"])]
        sv = _empty_vars()
        sv["s3"] = rows
        run_all.attach_suggest_pos(sv, {"per_stock_pct": 6.0})
        self.assertEqual(rows[0]["suggest_pos_pct"], 6.0)
        self.assertEqual(rows[1]["suggest_pos_pct"], 3.0)

    def test_hot_r20_halves_position(self):
        rows = [_row("600001", risk_flags=["20日涨幅 +84.80% (>= 80%)"])]
        sv = _empty_vars()
        sv["s3"] = rows
        run_all.attach_suggest_pos(sv, {"per_stock_pct": 6.0})
        self.assertEqual(rows[0]["suggest_pos_pct"], 3.0)

    def test_both_flags_halve_only_once(self):
        """60 日与 20 日两条同时命中 → 只折半一次 (3%, 不是 1.5%)."""
        rows = [_row("600001", risk_flags=["60日涨幅 +100.00% (> 80%)",
                                          "20日涨幅 +84.80% (>= 80%)"])]
        sv = _empty_vars()
        sv["s1"] = rows
        run_all.attach_suggest_pos(sv, {"per_stock_pct": 6.0})
        self.assertEqual(rows[0]["suggest_pos_pct"], 3.0)

    def test_no_position_means_no_field(self):
        rows = [_row("600001")]
        sv = _empty_vars()
        sv["s2"] = rows
        run_all.attach_suggest_pos(sv, {"per_stock_pct": 0.0})
        self.assertNotIn("suggest_pos_pct", rows[0])


class SectorDeclineTest(unittest.TestCase):
    def _scan(self, today_rows, prev_rows):
        with mock.patch.object(run_all, "http_get", return_value=None):
            return run_all.scan_sector_board(today_rows, {"strategies_on": True},
                                             prev_zt=prev_rows, prev_date="20261216")

    def test_declining_board_flagged(self):
        today = [{"代码": "600001", "名称": "甲", "行业": "汽车零部", "连板数": 1, "涨幅": 10.0, "炸板次数": 0},
                 {"代码": "600002", "名称": "乙", "行业": "汽车零部", "连板数": 1, "涨幅": 10.0, "炸板次数": 0},
                 {"代码": "600003", "名称": "丙", "行业": "电池", "连板数": 1, "涨幅": 10.0, "炸板次数": 0}]
        prev = [{"代码": "600001", "名称": "甲", "行业": "汽车零部"},
                {"代码": "600004", "名称": "丁", "行业": "汽车零部"},
                {"代码": "600005", "名称": "戊", "行业": "汽车零部"}]
        sb = self._scan(today, prev)
        auto = next(h for h in sb["hybk_stats"] if h["name"] == "汽车零部")
        self.assertEqual(auto["zt_prev"], 3)
        self.assertEqual(auto["zt_delta"], -1)
        self.assertTrue(auto["declining"])
        battery = next(h for h in sb["hybk_stats"] if h["name"] == "电池")
        self.assertFalse(battery["declining"])
        names = {b["name"]: b for b in sb["sector_decline"]["boards"]}
        self.assertIn("汽车零部", names)
        self.assertTrue(sb["sector_decline"]["available"])

    def test_missing_prev_pool_is_unavailable_not_zero(self):
        today = [{"代码": "600001", "名称": "甲", "行业": "汽车零部", "连板数": 1, "涨幅": 10.0, "炸板次数": 0}]
        sb = self._scan(today, [])
        self.assertFalse(sb["sector_decline"]["available"])
        self.assertIsNone(sb["hybk_stats"][0]["zt_prev"])
        self.assertFalse(sb["hybk_stats"][0]["declining"])


class GateRulesTest(unittest.TestCase):
    def test_rules_constants(self):
        self.assertEqual(run_all.RULES["首板追高"]["20日涨幅上限"], 15)
        self.assertEqual(run_all.RULES["首板追高"]["适用策略"], ["s1", "s2", "s7"])
        self.assertEqual(run_all.RULES["高涨幅风险"]["60日涨幅%"], 80)
        self.assertEqual(run_all.RULES["高涨幅风险"]["20日涨幅%"], 80)
        self.assertEqual(run_all.RET20_RISK, 80)
        self.assertEqual(run_all.RET60_POS_DIVISOR, 2)
        self.assertEqual(run_all.RULES["高涨幅风险"]["仓位折半"], 2)


if __name__ == "__main__":
    unittest.main()
