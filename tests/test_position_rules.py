"""仓位规则验收用例 —— 2026-12-17 起为「观察模式」口径.

规格 (2026-12-17 产品定位调整, 覆盖此前的方案 C 仓位公式):
  0. 观察模式: _calc_position 保留 phase 表仅作展示 (pos_phase_target), 但输出
     executable=False / total_pos_pct=0 / per_stock_pct=0 / max_stocks=0;
     sentiment 带 trading_status="observe_only" 与一句话原因.
     依据 = 250 日合法 T+1 回测 (20251208~20261218, D+1 开盘买、D+2 收盘卖、逐笔扣 0.3%,
            fill_check=PASS): 合成组合 (同日同票去重) n=8099、-0.72%/笔、胜率 40.8%, 7/7 策略净负.
  以下为方案 C 时期的原始规格, 现仅保留 phase 表的数值校验:
  1. RULES 增加「情绪仓位」表: 冰点 0 / 分歧 15 / 震荡 20 / 回暖 25 / 主升 30
  2. 单日新开上限 = min(总仓, 18)，单票 = min(总仓/3, 6)，max_stocks 仍为 3
  3. _calc_position 按 phase 查表，决策分支不再读 blow_up_rate / max_lianban
  4. banner / print_summary / start.sh 摘要 / run_all_result.json 同用真实炸板率字段
  5. 归档 sentiment 增加 blow_up_true_rate / zbd_count / blow_up_basis
  6. /api/dashboard.phase == run_all_result.json sentiment.phase
     （已在 tests/test_dashboard_api.py 覆盖，默认跳过）

约定（当前代码尚未实现，失败信息会注明）:
  - RULES['情绪仓位'] 为 dict 或 (phase, ..., 仓位) 行列表
  - _calc_position 返回 dict 增加单日新开字段 daily_new_pct（兼容 daily_new_pos_pct/new_pos_pct）
  - 统一炸板率字段为 sentiment['blow_up_true_rate']
"""
import contextlib
import inspect
import io
import json
import re
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import run_all  # noqa: E402
import backtest  # noqa: E402

# 2027-01-01 用户操盘体系第 1 条: 情绪定仓位 —— 上升期 100% / 均衡期 50% / 退潮期 0%
EXPECTED_POSITIONS = {
    "冰点/退潮": 0,     # 退潮期: 空仓过夜是纪律
    "分歧期": 25,       # 均衡偏防守
    "震荡期": 50,       # 均衡期
    "回暖期": 50,       # 均衡期 (上升初期)
    "主升期": 100,      # 上升期
}
EXPECTED_SHADOW = {"回暖期": 80, "主升期": 100}


def _canonical_phase(text):
    text = str(text)
    for phase, needle in (
        ("冰点/退潮", "冰点"),
        ("分歧期", "分歧"),
        ("震荡期", "震荡"),
        ("回暖期", "回暖"),
        ("主升期", "主升"),
    ):
        if needle in text:
            return phase
    return None


def _first_number(value):
    match = re.search(r"-?\d+(?:\.\d+)?", str(value))
    return float(match.group()) if match else None


def _emotion_position_table():
    """把 RULES['情绪仓位'] 归一化为 {规范 phase: 数字}；不存在返回 None."""
    raw = run_all.RULES.get("情绪仓位")
    if raw is None:
        return None
    mapping = {}
    if isinstance(raw, dict):
        pairs = list(raw.items())
    elif isinstance(raw, (list, tuple)):
        pairs = []
        for row in raw:
            if isinstance(row, dict):
                pairs.extend(row.items())
            elif isinstance(row, (list, tuple)) and row:
                phase_cell = next((c for c in row if _canonical_phase(c)), None)
                if phase_cell is not None:
                    pairs.append((phase_cell, row[-1]))
    else:
        return None
    for key, value in pairs:
        phase = _canonical_phase(key)
        number = _first_number(value)
        if phase and number is not None:
            mapping[phase] = number
    return mapping


def _calc(phase, candidate_count=3, **sent_overrides):
    sent = {"phase": phase, "strategies_on": True}
    sent.update(sent_overrides)
    rows = [{"code": f"60000{i}", "name": f"测试{i}"} for i in range(candidate_count)]
    with tempfile.TemporaryDirectory() as tmp:
        return run_all._calc_position(sent, rows, [], [], history_path=tmp)


def _daily_new(info):
    for key in ("daily_new_pct", "daily_new_pos_pct", "new_pos_pct"):
        if key in info:
            return info[key]
    return None


class EmotionPositionTableTest(unittest.TestCase):
    def test_rules_has_emotion_position_table(self):
        table = _emotion_position_table()
        self.assertIsNotNone(
            table,
            "待 RULES 增加「情绪仓位」表（当前只有 RULES['情绪闸门'] 的字符串仓位列）",
        )
        issues = []
        for phase, expected in EXPECTED_POSITIONS.items():
            if phase not in table:
                issues.append(f"缺少 {phase}")
            elif abs(table[phase] - expected) > 0.01:
                issues.append(f"{phase}={table[phase]:g}，期望 {expected}")
        self.assertEqual(issues, [], "「情绪仓位」五档不齐: " + "; ".join(issues))


class PositionFormulaTest(unittest.TestCase):
    def test_daily_new_is_zero_in_observe_mode(self):
        """观察模式: 单日新开一律 0 (原 min(总仓,18) 公式不再外露)."""
        cases = [
            ("冰点/退潮", 0.0),
            ("分歧期", 0.0),
            ("震荡期", 0.0),
            ("回暖期", 0.0),
            ("主升期", 0.0),
        ]
        issues = []
        for phase, expected in cases:
            info = _calc(phase, candidate_count=3)
            actual = _daily_new(info)
            if actual is None:
                issues.append(f"{phase}: pos_info 缺少 daily_new_pct")
            elif abs(actual - expected) > 0.01:
                issues.append(f"{phase}: daily_new={actual:g}，期望 {expected:g}")
        self.assertEqual(
            issues,
            [],
            "待 _calc_position 输出单日新开上限 min(total_pos_pct, 18): " + "; ".join(issues),
        )

    def test_per_stock_is_zero_in_observe_mode(self):
        """观察模式: 单票仓位一律 0, 与候选数、phase 均无关."""
        cases = [
            ("分歧期", 1, 0.0),
            ("震荡期", 3, 0.0),
            ("主升期", 3, 0.0),
            ("冰点/退潮", 3, 0.0),
        ]
        issues = []
        for phase, candidates, expected in cases:
            info = _calc(phase, candidate_count=candidates)
            actual = info.get("per_stock_pct")
            if actual is None:
                issues.append(f"{phase}: 缺少 per_stock_pct")
            elif abs(actual - expected) > 0.01:
                issues.append(f"{phase}(候选{candidates}): per_stock={actual:g}，期望 {expected:g}")
        self.assertEqual(
            issues,
            [],
            "待单票公式改为 min(total_pos_pct/3, 6): " + "; ".join(issues),
        )

    def test_max_stocks_is_zero_in_observe_mode(self):
        for phase in ("分歧期", "震荡期", "回暖期", "主升期"):
            with self.subTest(phase=phase):
                info = _calc(phase, candidate_count=3)
                self.assertEqual(info.get("max_stocks"), 0, f"{phase} 观察模式不分配持仓只数")


class PhaseDrivenDecisionTest(unittest.TestCase):
    def test_calc_position_zeroes_but_keeps_phase_table_for_display(self):
        """观察模式: 可执行仓位恒 0; phase 查表值只留在 pos_phase_target 供展示."""
        issues = []
        for phase, expected in EXPECTED_POSITIONS.items():
            # 故意把旧字段设成极端值：若决策仍读旧字段，展示值也会与查表不符
            info = _calc(phase, candidate_count=3, blow_up_rate=99.9, max_lianban=99)
            if info.get("total_pos_pct") != 0:
                issues.append(f"{phase}: total_pos_pct={info.get('total_pos_pct')!r}，观察模式必须 0")
            if info.get("per_stock_pct") != 0:
                issues.append(f"{phase}: per_stock_pct={info.get('per_stock_pct')!r}，观察模式必须 0")
            if info.get("executable") is not False:
                issues.append(f"{phase}: executable={info.get('executable')!r}，必须 False")
            if abs(float(info.get("pos_phase_target", -1)) - expected) > 0.01:
                issues.append(f"{phase}: pos_phase_target={info.get('pos_phase_target')!r}，期望 {expected}")
        self.assertEqual(issues, [], "观察模式输出不合规: " + "; ".join(issues))
        for phase, target in EXPECTED_SHADOW.items():
            info = _calc(phase, candidate_count=3)
            self.assertTrue(info.get("pos_shadow"), f"{phase} 必须标 shadow")
            self.assertEqual(info.get("pos_target_shadow"), target, f"{phase} shadow 原目标")

    def test_calc_position_no_longer_reads_legacy_fields(self):
        src = inspect.getsource(run_all._calc_position)
        issues = []
        if "blow_up_rate" in src:
            issues.append("仍读取 blow_up_rate")
        if "max_lianban" in src:
            issues.append("仍读取 max_lianban")
        if "phase" not in src:
            issues.append("未读取 phase")
        self.assertEqual(
            issues,
            [],
            "待 _calc_position 移除旧炸板率/最高板分支，只按 phase 决策: " + "; ".join(issues),
        )


class RateSourceConsistencyTest(unittest.TestCase):
    """phase 与炸板率必须同源，统一用 sentiment['blow_up_true_rate']."""

    def test_frontend_banner_uses_true_rate(self):
        html = (ROOT / "pages" / "index.html").read_text(encoding="utf-8")
        self.assertIn("blow_up_true_rate", html, "待前端 #banner 改用 blow_up_true_rate")
        self.assertNotIn("s.blow_up_rate", html, "待前端 #banner 移除旧 s.blow_up_rate")

    def test_print_summary_uses_true_rate(self):
        src = inspect.getsource(run_all.print_summary)
        self.assertIn("blow_up_true_rate", src, "待 print_summary 改用 blow_up_true_rate")
        self.assertNotIn("blow_up_rate", src, "待 print_summary 移除旧 blow_up_rate")

    def test_start_sh_summary_uses_true_rate(self):
        src = (ROOT / "start.sh").read_text(encoding="utf-8")
        self.assertIn("blow_up_true_rate", src, "待 start.sh 摘要改用 blow_up_true_rate")
        self.assertNotIn("blow_up_rate", src, "待 start.sh 摘要移除旧 blow_up_rate")

    def test_run_all_result_exposes_true_rate_basis(self):
        with (ROOT / "run_all_result.json").open(encoding="utf-8") as f:
            sent = json.load(f)["sentiment"]
        self.assertIn("phase", sent)
        self.assertIn("blow_up_true_rate", sent)
        self.assertIn("blow_up_basis", sent, "待 run_all_result.json 增加 blow_up_basis")
        self.assertTrue(sent.get("blow_up_basis"), "blow_up_basis 不能为空")


class ArchiveSentimentTest(unittest.TestCase):
    def test_archive_sentiment_has_true_rate_zbd_basis(self):
        sent = {
            "phase": "分歧期",
            "blow_up_rate": 11.1,
            "blow_up_true_rate": 41.2,
            "zbd_count": 3,
            "blow_up_basis": "blow_up_true_rate",
            "strategies_on": True,
            "max_lianban": 4,
        }
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "archive.json"
            with contextlib.redirect_stdout(io.StringIO()):
                backtest.archive_daily(sent=sent, strategies={}, output_path=str(out))
            with out.open(encoding="utf-8") as f:
                archived = json.load(f)["sentiment"]

        self.assertEqual(archived.get("blow_up_true_rate"), 41.2, "归档应保留真实炸板率")
        self.assertEqual(archived.get("zbd_count"), 3, "归档应保留 zbd_count")
        self.assertIn("blow_up_basis", archived, "归档 sentiment 缺少 blow_up_basis")
        self.assertTrue(archived.get("blow_up_basis"), "归档 blow_up_basis 不能为空")


class CircuitBreakerReachabilityTest(unittest.TestCase):
    """P0-5: 连亏熔断改读「最近已回填样本」, 不再被未回填的最近归档挡住."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def _archive(self, offset, gains, short="s1"):
        day = datetime.now().date() - timedelta(days=offset)
        doc = {"date": day.strftime("%Y%m%d"), "sentiment": {"phase": "震荡期"},
               short: [{"code": f"60000{i}", "d1_gain": g} for i, g in enumerate(gains)]}
        (self.root / f"{day.strftime('%Y-%m-%d')}.json").write_text(
            json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        return day.strftime("%Y%m%d")

    def _pos(self):
        return run_all._calc_position({"phase": "震荡期", "strategies_on": True},
                                      [], [], [], history_path=str(self.root))

    def test_fused_when_recent_filled_samples_all_negative(self):
        """验收: 连亏样本下熔断能触发."""
        d2 = self._archive(2, [-1.2, -0.5])
        d3 = self._archive(3, [-2.0])
        info = self._pos()
        self.assertTrue(info["fused"], info.get("fused_basis"))
        self.assertEqual(info["fused_basis"]["dates"], [d2, d3])
        self.assertEqual(info["fused_basis"]["samples"], 3)
        self.assertEqual(info["fused_basis"]["entry_basis"], "d0_close")
        self.assertEqual(info["fused_basis"]["return_basis"], "gross")

    def test_unfilled_newest_archive_does_not_block(self):
        """最近一天还没回填时, 继续往前找已回填样本 (旧实现硬取最近 2 文件 → 恒 False)."""
        self._archive(1, [])
        self._archive(2, [-0.8])
        self._archive(3, [-1.5])
        self.assertTrue(self._pos()["fused"])

    def test_single_filled_day_is_not_enough(self):
        self._archive(1, [])
        self._archive(2, [-0.8])
        info = self._pos()
        self.assertFalse(info["fused"], "窗口需 2 个已回填日, 不得用 1 天当连亏")
        self.assertEqual(info["fused_basis"]["samples"], 1)

    def test_any_positive_sample_is_not_fused(self):
        self._archive(2, [-1.2, 0.3])
        self._archive(3, [-2.0])
        self.assertFalse(self._pos()["fused"])

    def test_no_filled_samples_is_not_fused(self):
        self._archive(1, [])
        self._archive(2, [])
        info = self._pos()
        self.assertFalse(info["fused"])
        self.assertEqual(info["fused_basis"]["samples"], 0)
        self.assertIn("不当 0 猜", info["fused_basis"]["note"])

    def test_observe_mode_position_stays_zero_when_fused(self):
        self._archive(2, [-1.2])
        self._archive(3, [-2.0])
        info = self._pos()
        self.assertTrue(info["fused"])
        self.assertEqual(info["total_pos_pct"], 0.0)
        self.assertFalse(info["executable"])
