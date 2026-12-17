"""今日环境 / 涨停家数热度回归.

口径 (2026-12-17):
  - 页面「今日环境」只读 JSON env 字段, 页面不硬编码任何数字
  - 涨停家数热度 = 今日涨停家数 ÷ 近 60 个交易日涨停家数中位数
    阈值唯一来源 RULES['涨停家数热度'] (≥1.2 偏热 / ≤0.8 偏冷)
  - 历史不足 60 个交易日 → available=False + level='历史不足', 不按 0 或估算值猜
  - 热度只展示, 不进任何筛选/仓位/推送
"""
import inspect
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import run_all  # noqa: E402

INDEX_HTML = ROOT / "pages" / "index.html"


def _seed(tmp, counts):
    """按日期顺序写归档: counts = [n1, n2, ...] → 20260101 起连续 8 位日期."""
    base = 20260101
    for i, n in enumerate(counts):
        d = str(base + i)
        path = Path(tmp) / f"{d}.json"
        path.write_text(json.dumps({"date": d, "sentiment": {"limit_up_count": n}}),
                        encoding="utf-8")


class ZtHeatTest(unittest.TestCase):
    def test_rules_thresholds(self):
        r = run_all.RULES["涨停家数热度"]
        self.assertEqual(r["窗口"], 60)
        self.assertEqual(r["偏热倍数"], 1.2)
        self.assertEqual(r["偏冷倍数"], 0.8)
        self.assertEqual(run_all.ZT_HEAT_WINDOW, 60)

    def test_insufficient_history_is_not_guessed(self):
        with tempfile.TemporaryDirectory() as tmp:
            _seed(tmp, [50] * 10)
            heat = run_all.build_zt_heat(history_dir=tmp, today_count=48, date_str="20260111")
        self.assertFalse(heat["available"])
        self.assertEqual(heat["level"], "历史不足")
        self.assertIsNone(heat["median"])
        self.assertIsNone(heat["ratio"])
        self.assertEqual(heat["n"], 11)
        self.assertIn("历史不足", heat["note"])

    def test_hot_when_ratio_at_or_above_1_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            _seed(tmp, [50] * 59)          # 59 天 + 今日 = 60
            heat = run_all.build_zt_heat(history_dir=tmp, today_count=60, date_str="20260160")
        self.assertTrue(heat["available"])
        self.assertEqual(heat["median"], 50.0)
        self.assertEqual(heat["ratio"], 1.2)
        self.assertEqual(heat["level"], "偏热")

    def test_cold_when_ratio_at_or_below_0_8(self):
        with tempfile.TemporaryDirectory() as tmp:
            _seed(tmp, [50] * 59)
            heat = run_all.build_zt_heat(history_dir=tmp, today_count=40, date_str="20260160")
        self.assertEqual(heat["ratio"], 0.8)
        self.assertEqual(heat["level"], "偏冷")

    def test_neutral_between_thresholds(self):
        with tempfile.TemporaryDirectory() as tmp:
            _seed(tmp, [50] * 59)
            heat = run_all.build_zt_heat(history_dir=tmp, today_count=50, date_str="20260160")
        self.assertEqual(heat["level"], "中性")

    def test_window_uses_last_60_days_only(self):
        """超过 60 天时只取最近 60 个交易日, 不被远古值拉偏."""
        with tempfile.TemporaryDirectory() as tmp:
            _seed(tmp, [999] * 10 + [50] * 50)
            heat = run_all.build_zt_heat(history_dir=tmp, today_count=50, date_str="20260161")
        self.assertEqual(heat["n"], 60)
        self.assertEqual(heat["median"], 50.0)

    def test_backup_archives_are_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            _seed(tmp, [50] * 59)
            (Path(tmp) / "20260160_re1.json").write_text(
                json.dumps({"date": "20260160", "sentiment": {"limit_up_count": 5}}),
                encoding="utf-8")
            heat = run_all.build_zt_heat(history_dir=tmp, today_count=50, date_str="20260160")
        self.assertEqual(heat["n"], 60)
        self.assertEqual(heat["median"], 50.0)


class EnvBlockTest(unittest.TestCase):
    def test_run_emits_env_block(self):
        """run() 必须输出 env 区块 (字段齐全), 热度由 build_zt_heat 现算."""
        src = inspect.getsource(run_all.run)
        self.assertIn("'env':", src)
        for key in ("'phase'", "'blow_up_true_rate'", "'max_board'", "'zt_count'",
                    "'zb_count'", "'dt_count'", "'zt_heat': build_zt_heat("):
            self.assertIn(key, src, f"run() env 缺 {key}")
        # 热度结构契约 (直接调函数, 不依赖当日 JSON 是否已重生成)
        heat = run_all.build_zt_heat(history_dir=str(ROOT / "history"), today_count=48)
        for key in ("available", "level", "window", "n", "median", "ratio", "thresholds"):
            self.assertIn(key, heat)

    def test_page_reads_env_and_has_history_block(self):
        src = INDEX_HTML.read_text(encoding="utf-8")
        self.assertIn('id="env_bar"', src)
        self.assertIn("renderEnv", src)
        self.assertIn("d.env", src)
        self.assertIn('id="hist_conclusion"', src)
        self.assertIn("open", src.split('id="hist_conclusion"', 1)[1][:40], "历史结论默认展开")

    def test_history_block_cites_reports(self):
        src = INDEX_HTML.read_text(encoding="utf-8")
        block = src.split('id="hist_conclusion"', 1)[1].split("</details>", 1)[0]
        # 基准对照已入库; 另两份报告仓库内没有 → 页面必须写明「待入库」, 不许写成已存在路径
        self.assertIn("docs/基准对照-20261217.md", block)
        self.assertIn("待入库", block)
        for missing in ("docs/闸门叠加回测-20261217.md", "docs/策略出场规则回测-20261217.md"):
            self.assertNotIn(missing, block)
        for phrase in ("−0.29%", "−66.9%", "−13.2%", "不提供买入建议"):
            self.assertIn(phrase, block)

    def test_env_bar_has_no_hardcoded_metrics(self):
        """今日环境区块的数字必须来自 JSON: 页面里只允许出现字段名与阈值文案."""
        src = INDEX_HTML.read_text(encoding="utf-8")
        fn = src.split("function renderEnv(", 1)[1].split("\nfunction ", 1)[0]
        for hard in ("66.67", "48", "23", "12"):   # 今日数值不得写死
            self.assertNotIn(f"'{hard}'", fn)
            self.assertNotIn(f">{hard}<", fn)


if __name__ == "__main__":
    unittest.main()
