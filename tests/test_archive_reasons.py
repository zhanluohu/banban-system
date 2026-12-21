"""归档补 reasons 回归（backtest.archive_daily）.

为什么锁: 归档原先只落 code/name/score/lb/zb/seal_min，reasons 只活到当日 JSON，
第二天就没了 → 复盘只能看盈亏不能按「为什么选它」归因。这里锁三件事:
  1. 每天每只票都带 reasons，且是 list[str]
  2. 非列表输入（字符串 / None / 数字）归一为列表，不写 null
  3. 回填（backfill）在行上就地补字段，不得把 reasons 冲掉
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import backtest  # noqa: E402


class ArchiveReasonsTest(unittest.TestCase):
    def _archive(self, strategies):
        sent = {"phase": "震荡期", "blow_up_rate": 63.0, "blow_up_true_rate": 63.0,
                "caliber": "zb_pool_abcd_v1", "blow_up_basis": "true",
                "zb_pool_count": 10, "zb_new_count": 3, "limit_up_count": 40,
                "max_lianban": 3}
        tmp = Path(tempfile.mkdtemp()) / "2026-12-21.json"
        backtest.archive_daily(sent=sent, strategies=strategies, output_path=str(tmp))
        with tmp.open(encoding="utf-8") as f:
            return json.load(f)

    def test_reasons_written_as_list(self):
        doc = self._archive({"s1": [{"code": "600000", "name": "浦发银行", "score": 60,
                                     "lb": 1, "zb": 0, "seal_min": 600,
                                     "reasons": ["封板早", "换手够"]}]})
        row = doc["s1"][0]
        self.assertEqual(row["reasons"], ["封板早", "换手够"])
        self.assertIsInstance(row["reasons"], list)

    def test_non_list_reasons_normalized(self):
        doc = self._archive({"s1": [
            {"code": "600001", "reasons": "单条字符串"},
            {"code": "600002", "reasons": None},
            {"code": "600003"},
        ]})
        rows = doc["s1"]
        self.assertEqual(rows[0]["reasons"], ["单条字符串"])
        self.assertEqual(rows[1]["reasons"], [])
        self.assertEqual(rows[2]["reasons"], [])          # 缺失字段补空列表，不写 null

    def test_reasons_dropped_none_items(self):
        doc = self._archive({"s1": [{"code": "600004", "reasons": ["ok", None, 3]}]})
        self.assertEqual(doc["s1"][0]["reasons"], ["ok", "3"])

    def test_backfill_keeps_reasons(self):
        """回填只改 d*_gain 系列，不得删除 reasons（模拟行已带 reasons 再跑 _gain_filled 路径）。"""
        row = {"code": "600005", "name": "测试", "score": 55, "lb": 2, "zb": 1,
               "seal_min": 600, "reasons": ["硬门槛全过"], "d1_gain": 1.2}
        self.assertTrue(backtest._gain_filled(row, 1))
        self.assertEqual(row["reasons"], ["硬门槛全过"])


if __name__ == "__main__":
    unittest.main()
