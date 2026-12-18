"""s5 2板接力 · 炸板次数上限回归 (docs/裁决-s5炸板次数门槛-v1.md §0.1).

口径:
  - s5 原有下限「炸≥1」(炸过才有人换手) 保留;
  - 2026-12-18 补上限「炸≤2」, 与铁律#8「炸≥3 不做」对齐 (run_all.py:2470);
  - 只作用于 s5, s1 的 H2 与其他策略不在本用例范围。
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import run_all  # noqa: E402


def _zt(code="600001", name="甲", seal="10:00:00", zb=1, to=12.0, lb=2,
        ltsz=40e8, amount=5e8):
    """默认行 = 刚好卡进 s5 五道硬门槛 (连板2 / 炸1 / 换手12% / 09:59:59 封 / 40亿)."""
    return {"代码": code, "名称": name, "首次封板时间": seal, "炸板次数": zb,
            "换手率": to, "连板数": lb, "流通市值": ltsz, "成交额": amount}


class S5ZbcGateTest(unittest.TestCase):
    def test_baseline_row_passes(self):
        """默认行必须能过门槛 —— 防止用例本身写错 (lessons #36)."""
        out = run_all.strategy5_2板接力([_zt()])
        self.assertEqual([r["code"] for r in out], ["600001"])
        self.assertEqual([r["zb"] for r in out], [1])

    def test_zbc_1_and_2_pass(self):
        rows = [_zt(code="600001", zb=1), _zt(code="600002", zb=2)]
        got = {r["code"] for r in run_all.strategy5_2板接力(rows)}
        self.assertEqual(got, {"600001", "600002"})

    def test_zbc_3_4_6_blocked(self):
        """炸 3 / 4 / 6 必须被拦 (周五 603578 炸6、000573 炸4 属此类)."""
        rows = [_zt(code="600003", zb=3), _zt(code="603578", zb=6),
                _zt(code="000573", zb=4), _zt(code="600001", zb=1)]
        got = [r["code"] for r in run_all.strategy5_2板接力(rows)]
        self.assertEqual(got, ["600001"])

    def test_zbc_zero_blocked_by_lower_bound(self):
        """炸 0 仍被既有下限「炸≥1」拦下 (本次未改下限, 不是新上限的作用)."""
        self.assertEqual(run_all.strategy5_2板接力([_zt(code="600004", zb=0)]), [])

    def test_upper_bound_does_not_leak_to_s1(self):
        """s1 的 H2 是 ≥3 淘汰; 本次不动 s1, 炸 3 在 s1 侧仍是同一行代码."""
        src = Path(ROOT / "run_all.py").read_text(encoding="utf-8")
        self.assertIn("if z['炸板次数'] >= 3: continue", src)      # s1 H2 原样
        self.assertIn("if z['炸板次数'] > 2: continue", src)       # s5 新上限


if __name__ == "__main__":
    unittest.main()
