"""T+1 风险闸门回归 (docs/SPEC-T1-risk-gate-v1.md).

覆盖 2026-12-17 拍板口径 (v2):
  - 个股级: 距 MA20 >15% 且 (龙虎榜净卖 或 换手 >15%) → t1_danger, 不推送
  - 策略级熔断已停用 (归档桶 n=0 不可达) → T+1 拦截只由个股级承担
  - n<30 一律 unknown: 不拦、不当 0
  - 归档基准 D0 收盘与 D+1 开盘入场的策略不可混桶 (s1/s5/s8/s9/s10 → unknown)
  - 未启用的 18%/5%、8%/2%、25%/10% 只留档, 不参与计算
  - 个股级依据 (D+5 中位 -7.23% / D+1 跌停率 8.5%) 与复算常数一致
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import run_all  # noqa: E402

CLOSES = [10.0] * 20


class StockFlagsTest(unittest.TestCase):
    def test_over_ma20_and_hot_turnover_is_danger(self):
        f = run_all.t1_stock_flags(12.0, CLOSES, 20.0, None)
        self.assertTrue(f["t1_danger"])
        self.assertEqual(f["t1_status"], "ok")
        self.assertAlmostEqual(f["ma20_dev"], 20.0, places=1)
        self.assertTrue(any("距MA20" in x for x in f["t1_flags"]))
        self.assertTrue(any("换手" in x for x in f["t1_flags"]))

    def test_over_ma20_with_lhb_net_sell_is_danger(self):
        f = run_all.t1_stock_flags(12.0, CLOSES, 3.0, -0.8)
        self.assertTrue(f["t1_danger"])
        self.assertTrue(any("净卖" in x for x in f["t1_flags"]))

    def test_over_ma20_but_lhb_buy_and_normal_turnover_is_safe(self):
        f = run_all.t1_stock_flags(12.0, CLOSES, 3.0, 1.2)
        self.assertFalse(f["t1_danger"])
        self.assertEqual(f["t1_status"], "ok")

    def test_close_to_ma20_never_danger(self):
        f = run_all.t1_stock_flags(10.5, CLOSES, 30.0, -2.0)
        self.assertFalse(f["t1_danger"])
        self.assertLessEqual(f["ma20_dev"], 15.0)

    def test_exactly_15pct_is_not_danger(self):
        f = run_all.t1_stock_flags(11.5, CLOSES, 20.0, None)
        self.assertAlmostEqual(f["ma20_dev"], 15.0, places=1)
        self.assertFalse(f["t1_danger"], "阈值是严格大于 15%, 等于不拦")

    def test_without_turnover_and_lhb_cannot_fire(self):
        f = run_all.t1_stock_flags(12.0, CLOSES, None, None)
        self.assertFalse(f["t1_danger"])
        self.assertEqual(f["t1_status"], "missing_turnover_and_lhb")

    def test_insufficient_kline_is_unknown_not_zero(self):
        f = run_all.t1_stock_flags(12.0, [10.0] * 19, 30.0, -1.0)
        self.assertFalse(f["t1_danger"])
        self.assertEqual(f["t1_status"], "unknown")
        self.assertIsNone(f["ma20"])
        self.assertIsNone(f["ma20_dev"])

    def test_no_price_is_unknown(self):
        f = run_all.t1_stock_flags(0, CLOSES, 30.0, -1.0)
        self.assertEqual(f["t1_status"], "unknown")
        self.assertFalse(f["t1_danger"])


def _bucket(n, down7, limitdown, loss=50.0):
    return {"sample_n": n, "d1_loss_prob": loss, "d1_down7_prob": down7,
            "d1_limitdown_prob": limitdown, "worst5d": -12.0,
            "sample_range": "20260101-20260601"}


class StrategyRiskTest(unittest.TestCase):
    def test_no_sample_is_unknown(self):
        r = run_all.compute_strategy_t1_risk("s6", "震荡期", {})
        self.assertEqual(r["risk_grade"], "unknown")
        self.assertEqual(r["sample_n"], 0)
        self.assertEqual(r["risk_src"], "none")
        self.assertIsNone(r["d1_down7_prob"])

    def test_n_below_30_is_unknown_not_zero(self):
        stats = {"s6": {"震荡期": _bucket(29, 80.0, 40.0)}}
        r = run_all.compute_strategy_t1_risk("s6", "震荡期", stats)
        self.assertEqual(r["risk_grade"], "unknown")
        self.assertEqual(r["sample_n"], 29)
        self.assertIn("样本不足", r["risk_note"])

    def test_strategy_circuit_is_disabled(self):
        """策略级熔断 n=0 不可达 → 停用; 概率再高也不产生 high/熔断."""
        stats = {"s6": {"震荡期": _bucket(40, 90.0, 50.0)}}
        r = run_all.compute_strategy_t1_risk("s6", "震荡期", stats)
        self.assertEqual(r["risk_grade"], "high")          # 评级保留, 只是不熔断
        self.assertEqual(r["circuit_status"], "disabled")
        self.assertIn("停用", r["risk_note"])

    def test_below_thresholds_not_high(self):
        stats = {"s6": {"震荡期": _bucket(40, 24.9, 9.9, loss=50.0)}}
        r = run_all.compute_strategy_t1_risk("s6", "震荡期", stats)
        self.assertEqual(r["risk_grade"], "low")

    def test_mid_grade_when_loss_prob_high(self):
        stats = {"s6": {"震荡期": _bucket(40, 10.0, 2.0, loss=60.0)}}
        r = run_all.compute_strategy_t1_risk("s6", "震荡期", stats)
        self.assertEqual(r["risk_grade"], "mid")

    def test_entry_basis_mismatch_stays_unknown(self):
        """s1 真实入场 D+1 开盘, 归档基准 D0 收盘 → 不许拿错基准去熔断."""
        stats = {"s1": {"震荡期": _bucket(100, 50.0, 20.0, loss=80.0)}}
        r = run_all.compute_strategy_t1_risk("s1", "震荡期", stats)
        self.assertEqual(r["risk_grade"], "unknown")
        self.assertEqual(r["risk_src"], "archive")
        self.assertEqual(r["entry_basis"], "d1_open")
        self.assertIn("不可比", r["risk_note"])

    def test_s3_entry_basis_is_d1_open(self):
        """s3 的 D0 收盘是封板涨停价 (737 笔可成交 0 笔) → 真实入场 D+1 开盘, 归档桶不可熔断."""
        self.assertEqual(run_all.T1_ENTRY_BASIS["s3"], "d1_open")
        stats = {"s3": {"震荡期": _bucket(100, 50.0, 20.0, loss=80.0)}}
        r = run_all.compute_strategy_t1_risk("s3", "震荡期", stats)
        self.assertEqual(r["risk_grade"], "unknown")
        self.assertEqual(r["risk_basis"], "d0_close")
        self.assertIn("不可比", r["risk_note"])

    def test_disabled_thresholds_are_documented_not_used(self):
        self.assertEqual([x[1] for x in run_all.T1_RULES["未启用"]], [18, 8, 25])
        self.assertEqual(run_all.T1_STRATEGY_CIRCUIT, "disabled")

    def test_stock_level_evidence_matches_recompute(self):
        st = run_all.T1_RULES["个股高危样本"]
        self.assertEqual(st["n_unique"], 196)
        self.assertEqual(st["n_rows"], 236)
        self.assertEqual(round(st["d5_median"], 2), -7.23)
        self.assertEqual(round(st["d1_limitdown"], 1), 8.5)
        self.assertEqual(st["range"], "20260915-20261216")
        self.assertIn("D0 收盘", st["basis"])
        self.assertIn("D+1 开盘", st["basis"])
        self.assertIn("tools/t1_danger_stats.py", st["command"])


def _bars(n=20, close=10.0):
    # 日期取远古, 保证 _hot_closes 不会因「>= 今天」被丢弃 (CI 机器日期不确定)
    return [{"day": "2000-01-01", "close": close} for _ in range(n)]


def _vars(rows, short="s3"):
    out = {s: [] for s in run_all.CANON_SHORTS}
    out[short] = rows
    return out


class ApplyT1RiskTest(unittest.TestCase):
    def test_annotate_stock_danger_without_strategy_circuit(self):
        rows = [{"code": "600001", "name": "甲", "score": 80, "to": 20.0, "reasons": []},
                {"code": "600002", "name": "乙", "score": 70, "to": 3.0, "reasons": []}]
        stats = {"s6": {"震荡期": _bucket(40, 90.0, 50.0)}}
        rt = {"600001": {"price": 12.0}, "600002": {"price": 10.5}}
        block, danger = run_all.apply_t1_risk(
            _vars(rows, "s6"), {"phase": "震荡期"}, "20261217", stats_map=stats,
            rt_map=rt, kline_fetch=lambda code: _bars(), lhb_map={})
        self.assertEqual(danger, {"600001"})
        self.assertTrue(rows[0]["t1_danger"])
        self.assertFalse(rows[1]["t1_danger"])
        # 策略级熔断停用: 概率再高也不整策略停推
        self.assertEqual(block["circuit"], [])
        self.assertEqual(block["circuit_status"], "disabled")
        self.assertEqual(rows[0]["risk"]["risk_grade"], "high")  # 评级保留, 只是不熔断
        self.assertEqual(block["stocks"]["danger"], 1)
        self.assertEqual(block["stocks"]["unknown"], 0)
        # 每条候选都带策略级风险字段 (SPEC §1.1), 不删票
        self.assertEqual(rows[0]["risk"]["circuit_status"], "disabled")
        self.assertEqual(block["stocks"]["total"], 2)
        # 个股级依据随 JSON 输出, 页面才能就近标口径
        ds = block["danger_stats"]
        self.assertEqual(ds["n_unique"], 196)
        self.assertEqual(ds["n_rows"], 236)
        self.assertEqual(round(ds["d5_median"], 2), -7.23)
        self.assertEqual(round(ds["d1_limitdown"], 1), 8.5)
        self.assertNotIn("circuit_down7_pct", block["thresholds"])

    def test_non_push_strategy_never_circuits(self):
        """s6 是 d0_close 但不推送 → 熔断对它没意义, 不进 circuit 列表."""
        rows = [{"code": "600001", "name": "甲", "score": 80, "to": 20.0, "reasons": []}]
        stats = {"s6": {"震荡期": _bucket(40, 30.0, 12.0)}}
        block, _danger = run_all.apply_t1_risk(
            _vars(rows, "s6"), {"phase": "震荡期"}, "20261217", stats_map=stats,
            rt_map={"600001": {"price": 12.0}}, kline_fetch=lambda code: _bars(), lhb_map={})
        self.assertEqual(block["circuit"], [])
        self.assertEqual(rows[0]["risk"]["risk_grade"], "high", "评级保留, 只是不熔断")

    def test_s3_basis_change_leaves_no_circuit_candidate(self):
        """s3 改 d1_open 后, 高样本也不再熔断 (基准不可比)."""
        rows = [{"code": "600001", "name": "甲", "score": 80, "to": 20.0, "reasons": []}]
        stats = {"s3": {"震荡期": _bucket(40, 30.0, 12.0)}}
        block, _danger = run_all.apply_t1_risk(
            _vars(rows), {"phase": "震荡期"}, "20261217", stats_map=stats,
            rt_map={"600001": {"price": 12.0}}, kline_fetch=lambda code: _bars(), lhb_map={})
        self.assertEqual(block["circuit"], [])
        self.assertEqual(rows[0]["risk"]["risk_grade"], "unknown")

    def test_unknown_sample_never_circuits(self):
        rows = [{"code": "600001", "name": "甲", "score": 80, "to": 3.0, "reasons": []}]
        block, danger = run_all.apply_t1_risk(
            _vars(rows), {"phase": "震荡期"}, "20261217", stats_map={},
            rt_map={"600001": {"price": 10.5}}, kline_fetch=lambda code: _bars(),
            lhb_map={})
        self.assertEqual(block["circuit"], [])
        self.assertFalse(danger)
        self.assertEqual(rows[0]["risk"]["risk_grade"], "unknown")

    def test_kline_unavailable_is_unknown(self):
        rows = [{"code": "600001", "name": "甲", "score": 80, "to": 30.0, "reasons": []}]
        block, danger = run_all.apply_t1_risk(
            _vars(rows), {"phase": "震荡期"}, "20261217", stats_map={},
            rt_map={"600001": {"price": 12.0}}, kline_fetch=lambda code: [], lhb_map={})
        self.assertEqual(danger, set())
        self.assertEqual(rows[0]["t1_status"], "unknown")
        self.assertEqual(block["stocks"]["unknown"], 1)


class ArchiveStatsTest(unittest.TestCase):
    def test_skip_rerun_backups_and_missing_gain(self):
        import json
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            def write(name, doc):
                with open(Path(tmp) / name, "w", encoding="utf-8") as f:
                    json.dump(doc, f, ensure_ascii=False)
            write("2026-12-16.json", {"date": "2026-12-16", "sentiment": {"phase": "震荡期"},
                                      "s3": [{"code": "600001", "d1_gain": -8.0},
                                             {"code": "600002", "d1_gain": 2.0},
                                             {"code": "600003"}]})
            write("2026-12-16_re1.json", {"date": "2026-12-16", "sentiment": {"phase": "震荡期"},
                                          "s3": [{"code": "600001", "d1_gain": -99.0}]})
            stats = run_all.load_archive_t1_stats(tmp)
        b = stats["s3"]["震荡期"]
        self.assertEqual(b["sample_n"], 2, "只算已回填样本, _re 备份不计入")
        self.assertEqual(b["d1_loss_prob"], 50.0)
        self.assertEqual(b["d1_down7_prob"], 50.0)
        self.assertEqual(b["worst5d"], -8.0)
        self.assertEqual(b["sample_range"], "20261216-20261216")


if __name__ == "__main__":
    unittest.main()


class T1CaliberLabelTest(unittest.TestCase):
    """P0-4: d1_gain 的 T1 输出必须显式标「D0 收盘买」与「毛收益」, 且逐策略带 entry_basis."""

    def _block(self):
        rows = [{"code": "600001", "name": "甲", "score": 80, "to": 3.0, "reasons": []}]
        block, _danger = run_all.apply_t1_risk(
            _vars(rows, "s1"), {"phase": "震荡期"}, "20261217", stats_map={},
            rt_map={"600001": {"price": 10.5}}, kline_fetch=lambda code: _bars(), lhb_map={})
        return block, rows[0]

    def test_block_carries_archive_caliber(self):
        block, _row = self._block()
        cal = block["d1_gain_caliber"]
        self.assertEqual(cal["entry_basis"], "d0_close")
        self.assertEqual(cal["entry_basis_desc"], "D0 收盘买")
        self.assertEqual(cal["return_basis"], "gross")
        self.assertIn("毛收益", cal["return_basis_desc"])
        self.assertIn("D+1 收盘", cal["exit_desc"])
        self.assertEqual(block["entry_basis_map"]["s6"], "d0_close")
        self.assertEqual(block["entry_basis_map"]["s1"], "d1_open")

    def test_each_strategy_risk_has_basis_and_return_label(self):
        block, row = self._block()
        for short, risk in block["by_strategy"].items():
            self.assertEqual(risk["entry_basis"], run_all.T1_ENTRY_BASIS[short], short)
            self.assertTrue(risk["entry_basis_desc"], short)
            self.assertEqual(risk["return_basis"], "gross", short)
            self.assertIn("毛收益", risk["return_basis_desc"], short)
        self.assertEqual(row["risk"]["entry_basis"], "d1_open")
        self.assertEqual(row["risk"]["entry_basis_desc"], "D+1 开盘买")
        self.assertEqual(row["risk"]["return_basis"], "gross")
