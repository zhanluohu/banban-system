"""三层记忆权重的样本量收缩 (lessons #79).

口径:
  - 权重 = 0.5 + (胜率² - 0.5) × min(1, n / WEIGHT_MIN_SAMPLES)
  - n ≥ WEIGHT_MIN_SAMPLES(30) 时完全采用样本值; n 越小越贴近中性 0.5
  - 熔断 (胜率 0% 清零) 只在 n ≥ 30 时允许, 避免 3 个样本清空整个策略
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import backtest  # noqa: E402
import run_all  # noqa: E402


class ShrunkWeightTest(unittest.TestCase):
    def test_small_sample_pulls_toward_neutral(self):
        # n=5, 胜率 100% → 0.5 + 0.5 × (5/30) = 0.5833 → 0.58, 不是 1.0
        self.assertEqual(backtest.shrunk_weight(1.0, 5), 0.58)

    def test_zero_win_rate_small_sample_is_not_zero(self):
        # 5 战全败: 0.5 + (-0.5) × 0.1667 = 0.4167 → 0.42, 不是 0 (不触发截断/清零)
        self.assertEqual(backtest.shrunk_weight(0.0, 5), 0.42)

    def test_enough_samples_uses_raw_win_rate_squared(self):
        self.assertEqual(backtest.shrunk_weight(0.6, 30), 0.36)
        self.assertEqual(backtest.shrunk_weight(0.5, 500), 0.25)

    def test_tiny_sample_of_two_stays_neutral(self):
        self.assertEqual(backtest.shrunk_weight(1.0, 2), 0.5)

    def test_bad_win_rate_falls_back_to_neutral(self):
        self.assertEqual(backtest.shrunk_weight(None, 40), 0.5)

    def test_threshold_is_shared_by_engine_and_backtest(self):
        self.assertEqual(backtest.WEIGHT_MIN_SAMPLES, run_all.WEIGHT_MIN_SAMPLES)
        self.assertEqual(run_all.WEIGHT_MIN_SAMPLES, 30)


class ExportWeightsTest(unittest.TestCase):
    """export_weights 落盘时带 weight_source, 且小样本走收缩口径."""

    def _archive(self, phase, gains):
        rows = [{"code": f"60000{i}", "d1_gain": g} for i, g in enumerate(gains)]
        return {"sentiment": {"phase": phase, "phase_version": "v2-fullmarket"},
                "s3_eod_buy": rows, "s3": rows}

    def test_small_sample_is_marked_shrunk(self):
        data = self._archive("震荡期", [2.0, 1.0, -0.5, 3.0, 0.5])   # n=5, 4 胜
        with tempfile.TemporaryDirectory() as td:
            out = str(Path(td) / "weights.json")
            with mock.patch.object(backtest, "load_valid_archives",
                                   return_value=([("fake.json", data)], [])):
                weights = backtest.export_weights(out_path=out)
            self.assertTrue(Path(out).exists())
            cell = weights["s3"]["震荡期"][1]
            self.assertEqual(cell["samples"], 5)
            self.assertEqual(cell["weight"], backtest.shrunk_weight(0.8, 5))
            self.assertEqual(cell["weight_source"], "shrunk")
            self.assertEqual(json.loads(Path(out).read_text(encoding="utf-8"))["s3"]["震荡期"]["1"]["samples"], 5)

    def test_enough_samples_marked_sample(self):
        data = self._archive("震荡期", [1.0] * 18 + [-1.0] * 12)     # n=30, 胜率 0.6
        with tempfile.TemporaryDirectory() as td:
            out = str(Path(td) / "weights.json")
            with mock.patch.object(backtest, "load_valid_archives",
                                   return_value=([("fake.json", data)], [])):
                weights = backtest.export_weights(out_path=out)
            cell = weights["s3"]["震荡期"][1]
            self.assertEqual(cell["weight"], 0.36)
            self.assertEqual(cell["weight_source"], "sample")


if __name__ == "__main__":
    unittest.main()

