"""tools/backtest_synth.py 回归: 合成组合「同日同票去重 / 等权 / 扣成本」可复算.

覆盖:
  - 去重规则: key=(date, code), 同键保留 meta.strategies 顺序最先出现的策略
  - 成本: 取 meta.cost_pct 逐笔扣, 与逐策略表同一 stats_for 实现
  - 段渲染内容: 去重规则 / 权重 / 成本 / 样本起止 / 逐笔 vs 去重后 n
  - 写回 md 幂等 (重复执行只保留一段)
  - 拒绝非 legal_t1 报告
"""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools"
for p in (ROOT, TOOLS):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import backtest_synth  # noqa: E402


def _trade(date, code, ret):
    return {"date": date, "code": code,
            "exits": {"legal": {"status": "ok", "ret": ret, "ld": ret <= -9.8}}}


def _payload(exit_rule="legal_t1"):
    return {
        "meta": {
            "strategies": ["s1", "s6"], "start": "20261201", "end": "20261203",
            "trading_days": 3, "exit_rule": exit_rule, "cost_pct": 0.3,
            "fill_check": "PASS", "no_fill_total": 2, "no_fill": {"s1": 2, "s6": 0},
        },
        "trades": {
            "s1": [_trade("2026-12-01", "600000", 2.0), _trade("2026-12-01", "600001", -1.0)],
            "s6": [_trade("2026-12-01", "600000", 1.0), _trade("2026-12-02", "600002", 3.0)],
        },
        "stats": {"s1": {"legal": {"mean": 0.5}}, "s6": {"legal": {"mean": -0.2}}},
    }


class SynthStatsTest(unittest.TestCase):
    def test_dedupe_keeps_first_strategy_in_order(self):
        res = backtest_synth.synth_stats(_payload())
        self.assertEqual(res["ledger_n"], 4)
        self.assertEqual(res["dedup_n"], 3)
        self.assertEqual(res["dropped_n"], 1)
        self.assertEqual(res["per_strategy"]["s1"], {"ledger": 2, "kept": 2})
        self.assertEqual(res["per_strategy"]["s6"], {"ledger": 2, "kept": 1})

    def test_cost_applied_per_trade(self):
        res = backtest_synth.synth_stats(_payload())
        # 去重后收益 = 2.0 / -1.0 / 3.0, 逐笔扣 0.3 → 1.7 / -1.3 / 2.7
        self.assertEqual(res["cost_pct"], 0.3)
        self.assertAlmostEqual(res["stats"]["mean"], round((1.7 - 1.3 + 2.7) / 3, 2), places=2)
        self.assertEqual(res["stats"]["win_rate"], 66.7)
        self.assertAlmostEqual(res["stats"]["median"], 1.7, places=2)
        self.assertEqual(res["stats"]["dd7"], 0.0)

    def test_window_and_negative_count(self):
        res = backtest_synth.synth_stats(_payload())
        self.assertEqual(res["window"]["sample_start"], "2026-12-01")
        self.assertEqual(res["window"]["sample_end"], "2026-12-02")
        self.assertEqual(res["negative_strategies"], ["s6"])

    def test_section_lists_rules_and_basis(self):
        section = backtest_synth.render_section(backtest_synth.synth_stats(_payload()),
                                                "hb_test.json")
        for must in (backtest_synth.BEGIN, backtest_synth.END,
                     "去重规则", "等权", "0.3%", "样本起止", "逐笔样本",
                     "去重后 n", "fill_check=PASS"):
            self.assertIn(must, section)

    def test_write_into_md_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            md = Path(tmp) / "hb_test.md"
            md.write_text("# 历史回测\n\n正文\n", encoding="utf-8")
            section = backtest_synth.render_section(
                backtest_synth.synth_stats(_payload()), "hb_test.json")
            backtest_synth.write_into_md(str(md), section)
            backtest_synth.write_into_md(str(md), section)
            text = md.read_text(encoding="utf-8")
            self.assertEqual(text.count(backtest_synth.BEGIN), 1, "重复写回不得叠加段落")
            self.assertIn("# 历史回测", text, "原有内容必须保留")
            self.assertIn("合成组合", text)


class SynthCliTest(unittest.TestCase):
    def test_cli_rejects_non_legal_t1(self):
        with tempfile.TemporaryDirectory() as tmp:
            js = Path(tmp) / "hb_x.json"
            js.write_text(json.dumps(_payload("legacy_same_day")), encoding="utf-8")
            proc = subprocess.run([sys.executable, "tools/backtest_synth.py", "--json", str(js)],
                                  cwd=str(ROOT), capture_output=True, text=True,
                                  encoding="utf-8", errors="replace")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("legal_t1", proc.stdout + proc.stderr)

    def test_cli_write_updates_section(self):
        with tempfile.TemporaryDirectory() as tmp:
            js = Path(tmp) / "hb_y.json"
            js.write_text(json.dumps(_payload()), encoding="utf-8")
            md = Path(tmp) / "hb_y.md"
            md.write_text("# 历史回测\n", encoding="utf-8")
            proc = subprocess.run([sys.executable, "tools/backtest_synth.py",
                                   "--json", str(js), "--write"],
                                  cwd=str(ROOT), capture_output=True, text=True,
                                  encoding="utf-8", errors="replace")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            text = md.read_text(encoding="utf-8")
        self.assertIn(backtest_synth.BEGIN, text)
        self.assertIn("去重后 n", text)


if __name__ == "__main__":
    unittest.main()
