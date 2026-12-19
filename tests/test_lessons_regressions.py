"""memory/lessons.md 关键案例的回归断言.

覆盖:
  #36  s2/s4/s6 候选池必须用 D-1 涨停池（今日涨停票永远进不了弱形态门槛）
  #43  zt_list 没有 gap 字段，竞价 gap_up 过滤只能在 run() 用 fetch_realtime 做
  #56  reasons 一律是 list（s10 曾输出字符串导致前端 .map() 崩整页）
"""
import inspect
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import run_all  # noqa: E402


def _d1_zt(codes=("600001",)):
    return [
        {"代码": code, "名称": f"昨涨停{code[-2:]}", "连板数": 1, "流通市值": 50e8}
        for code in codes
    ]


def _quote(**overrides):
    """构造 fetch_realtime 风格的行情快照（单位：total_mv=亿, vol_yi=亿）。"""
    q = {
        "name": "测试股份",
        "code": "600001",
        "price": 10.3,
        "prev": 10.0,
        "open": 10.0,
        "high": 10.4,
        "low": 9.9,
        "pct": 3.0,
        "buy_power": 2.0,
        "gap_up": 1.0,
        "amp": 5.0,
        "vol_yi": 1.0,
        "total_mv": 50.0,
        "sealed": False,
        "touched_high": True,
    }
    q.update(overrides)
    return q


class CandidatePoolLesson36Test(unittest.TestCase):
    """#36: 候选池用 D-1 涨停池，而不是今日涨停池."""

    def setUp(self):
        # 任何真实网络请求都视为测试失败（本用例必须是纯离线）
        patcher = mock.patch.object(
            run_all, "fetch_realtime", side_effect=AssertionError("回归用例不应发起网络请求")
        )
        self.addCleanup(patcher.stop)
        patcher.start()

    def test_s2_accepts_d1_limit_up_pullback(self):
        d1 = _d1_zt(["600001"])
        rt = {"600001": _quote(pct=3.0, touched_high=True)}
        got = run_all.strategy2_盘中预判(rt, d1, None)
        self.assertEqual([r["code"] for r in got], ["600001"], "D-1 涨停 + 今日 3% 回落应进入 s2")

    def test_s4_accepts_d1_limit_up_not_touched_today(self):
        d1 = _d1_zt(["600001"])
        rt = {"600001": _quote(pct=3.0, sealed=False, touched_high=False)}
        got = run_all.strategy4_尾盘预判(rt, d1, None)
        self.assertEqual([r["code"] for r in got], ["600001"], "D-1 涨停 + 今日未封过应进入 s4")

    def test_s6_accepts_d1_limit_up_green(self):
        d1 = _d1_zt(["600001"])
        rt = {"600001": _quote(pct=-3.0, amp=5.0)}
        got = run_all.strategy6_龙回头(rt, d1)
        self.assertEqual([r["code"] for r in got], ["600001"], "D-1 涨停 + 今日绿盘应进入 s6")

    def test_today_limit_up_never_passes_weak_filters(self):
        """今日 +10% 的票不该出现在 s2/s4/s6（#36 的自检问题）。"""
        d1 = _d1_zt(["600001"])
        rt = {"600001": _quote(pct=10.0, sealed=True, touched_high=True)}
        self.assertEqual(run_all.strategy2_盘中预判(rt, d1, None), [], "s2 不应纳入今日涨停票")
        self.assertEqual(run_all.strategy4_尾盘预判(rt, d1, None), [], "s4 不应纳入今日涨停票")
        self.assertEqual(run_all.strategy6_龙回头(rt, d1), [], "s6 不应纳入今日涨停票")

    def test_run_wires_s2_s4_s6_to_d1_pool(self):
        """静态接线检查：run() 必须把 d1_zt 传给 s2/s4/s6（#36 的真实出错点）。"""
        src = inspect.getsource(run_all.run)
        self.assertRegex(src, r"scan_today_limit_up\(d\)", "缺少 D-1 涨停池扫描")
        self.assertRegex(src, r"strategy2_盘中预判\(\s*rt_d1\s*,\s*d1_zt", "s2 未接 D-1 池")
        self.assertRegex(src, r"strategy4_尾盘预判\(\s*rt_d1\s*,\s*d1_zt", "s4 未接 D-1 池")
        self.assertRegex(src, r"strategy6_龙回头\(\s*rt_d1\s*,\s*d1_zt\s*\)", "s6 未接 D-1 池")

    def test_artifact_pct_ranges_match_strategy_definitions(self):
        """归档产物中 s2/s4 必须是 0~5%，s6 必须 <=0%（防止候选池回退）。"""
        with (ROOT / "run_all_result.json").open(encoding="utf-8") as f:
            data = json.load(f)
        for key in ("s2_intraday_predict", "s4_eod_predict_next"):
            for row in data.get(key, []):
                self.assertGreaterEqual(row.get("pct", 0), 0, f"{key} 出现负涨幅: {row}")
                self.assertLessEqual(row.get("pct", 0), 5, f"{key} 出现 >5% 涨幅: {row}")
        for row in data.get("s6_dragon_pullback", []):
            self.assertLessEqual(row.get("pct", 0), 0, f"s6 出现红盘票: {row}")


class GapFieldLesson43Test(unittest.TestCase):
    """#43: 涨停池没有竞价字段，gap 过滤必须在 run() 用 fetch_realtime.gap_up."""

    def test_scan_today_limit_up_returns_no_gap_field(self):
        src = inspect.getsource(run_all.scan_today_limit_up)
        self.assertNotIn("'gap'", src, "scan_today_limit_up 不应返回 gap 字段")
        self.assertNotIn("gap_up", src, "scan_today_limit_up 没有竞价数据，不应引用 gap_up")

    def test_strategy1_does_not_read_gap_from_zt(self):
        src = inspect.getsource(run_all.strategy1_竞价追板)
        self.assertNotIn(".get('gap'", src)
        self.assertNotIn('.get("gap"', src)

    def test_strategy1_keeps_candidate_without_gap_field(self):
        """没有 gap 字段时，硬门槛全过的票必须仍被返回（曾经的 bug 是静默跳过）。"""
        z = {
            "代码": "600002",
            "名称": "测试股份",
            "炸板次数": 1,
            "连板数": 2,
            "首次封板时间": "10:00:00",
            "换手率": 10.0,
            "成交额": 3e8,
            "流通市值": 50e8,
        }
        got = run_all.strategy1_竞价追板([z])
        self.assertEqual([r["code"] for r in got], ["600002"])

    def test_run_applies_gap_up_filter_with_realtime(self):
        src = inspect.getsource(run_all.run)
        self.assertIn("fetch_realtime(s1_codes)", src, "s1 竞价过滤未使用 fetch_realtime")
        self.assertIn("'gap_up'", src, "s1 竞价过滤未使用 gap_up 字段")
        self.assertRegex(src, r"2\s*<=\s*s1_rt", "缺少竞价高开 2% 下限")


class ReasonsTypeLesson56Test(unittest.TestCase):
    """#56: reasons 一律 list；前端必须有 Array.isArray 防御."""

    def test_all_present_reasons_are_lists(self):
        with (ROOT / "run_all_result.json").open(encoding="utf-8") as f:
            data = json.load(f)

        checked = 0
        for key, rows in data.items():
            if not isinstance(rows, list):
                continue
            for idx, row in enumerate(rows):
                if not isinstance(row, dict) or "reasons" not in row:
                    continue
                checked += 1
                self.assertIsInstance(
                    row["reasons"], list, f"{key}[{idx}] 的 reasons 必须是 list，实际 {type(row['reasons']).__name__}"
                )
                for item in row["reasons"]:
                    self.assertIsInstance(item, str, f"{key}[{idx}] reasons 元素必须是字符串: {item!r}")
        if checked == 0:
            # 非交易日 / 冰点 0 仓日: 允许没有任何候选, 但必须是显式空态 (策略列表为空 + 情绪关闸),
            # 不能是字段丢失或脏数据; 有候选时仍逐条校验 reasons 必须是 list[str]。
            self.assertFalse((data.get("sentiment") or {}).get("strategies_on", True),
                             "无候选只允许出现在冰点/0 仓日, 不可静默丢失候选")
            for key in run_all.STRATEGY_JSON_KEYS:
                rows = data.get(key)
                self.assertIsInstance(rows, list, f"{key} 必须是列表 (键不可删)")
                self.assertEqual(rows, [], f"{key} 在 0 仓日必须是空列表")
            return
        self.assertGreater(checked, 0, "产物里没有任何 reasons 字段，无法验证类型契约")

    def test_s10_reasons_present_and_list(self):
        with (ROOT / "run_all_result.json").open(encoding="utf-8") as f:
            data = json.load(f)
        for idx, row in enumerate(data.get("s10_dragon_tiger", [])):
            self.assertIn("reasons", row, f"s10[{idx}] 缺少 reasons")
            self.assertIsInstance(row["reasons"], list, f"s10[{idx}] reasons 必须是 list")

    def test_s10_source_stores_list_not_joined_string(self):
        src = inspect.getsource(run_all.scan_dragon_tiger)
        self.assertIn("'reasons': reasons", src)
        self.assertNotRegex(src, r"join\(reasons\)")

    def test_frontend_guards_reasons_type(self):
        html = (ROOT / "pages" / "index.html").read_text(encoding="utf-8")
        self.assertIn("Array.isArray(it.reasons)", html, "前端缺少 reasons 类型防御")
        self.assertNotIn("(it.reasons||[]).map", html, "前端仍存在对字符串直接 .map 的旧写法")
