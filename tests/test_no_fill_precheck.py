"""选股阶段可成交性预判 (台账 #30 选股侧 / 任务单 20261220 T5) 回归.

口径:
  - 阈值单一来源 RULES['可成交性预判']: 0.5% / 标记文案「次日高风险买不进」/ 动作 flag_only
  - 距涨停价% = (D 涨停价 ÷ D 收盘价 - 1) × 100, 严格 < 0.5% 触发 (封板 dist=0 也算)
  - 11 个策略每条候选都有 no_fill / no_fill_label / no_fill_dist_pct / no_fill_limit / no_fill_close,
    缺价 → None (不猜), 不删票、不重排、不改 counts
  - 控制台 / 页面 / JSON 汇总可见标记; s3 14:45 预判版同样带字段
"""
import importlib.util
import inspect
import io
import json
import sys
import unittest
from contextlib import redirect_stdout
from decimal import Decimal
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import run_all  # noqa: E402

PAGE = ROOT / "pages" / "index.html"
NO_FILL_KEYS = ("no_fill", "no_fill_label", "no_fill_dist_pct", "no_fill_limit", "no_fill_close")


def _row(code, **kw):
    row = {"code": code, "name": code, "reasons": [], "score": 50}
    row.update(kw)
    return row


def _vars(overrides=None):
    sv = {short: [] for short in run_all.CANON_SHORTS}
    sv.update(overrides or {})
    return sv


class RulesSingleSourceTest(unittest.TestCase):
    def test_rules_block_is_single_source(self):
        block = run_all.RULES["可成交性预判"]
        self.assertEqual(block["收盘距涨停价%"], 0.5)
        self.assertEqual(block["标记文案"], "次日高风险买不进")
        self.assertEqual(block["动作"], "flag_only")
        self.assertEqual(run_all.NO_FILL_DIST_PCT, block["收盘距涨停价%"])
        self.assertEqual(run_all.NO_FILL_LABEL, block["标记文案"])
        self.assertEqual(run_all.NO_FILL_ACTION, block["动作"])

    def test_assert_rules_ready_passes(self):
        run_all.assert_rules_ready()


class DistTest(unittest.TestCase):
    def test_basic_distance(self):
        d = run_all.no_fill_dist_pct(20.0, 20.1)
        self.assertEqual(d, Decimal("0.5"), "正好 0.5% 必须算成精确 0.5, 不能被浮点噪声推过线")

    def test_sealed_close_at_limit_is_zero(self):
        self.assertEqual(run_all.no_fill_dist_pct(11.0, 11.0), 0)

    def test_missing_or_invalid_is_none(self):
        for close, cap in ((None, 11.0), (10.0, None), (0, 11.0), (10.0, 0),
                           (-1, 11.0), (10.0, -1), ("abc", 11.0), (10.0, "abc"),
                           (float("nan"), 11.0)):
            self.assertIsNone(run_all.no_fill_dist_pct(close, cap), f"{close!r}/{cap!r} 应为 None")


class RowAttachTest(unittest.TestCase):
    def _row_after(self, row, rt_map):
        return run_all._no_fill_row(row, rt_map)

    def test_within_threshold_flagged_with_audit_fields(self):
        row = self._row_after(_row("600001"), {"600001": {"price": 10.98, "limit_up": 11.0}})
        self.assertIs(row["no_fill"], True)
        self.assertEqual(row["no_fill_label"], "次日高风险买不进")
        self.assertEqual(row["no_fill_dist_pct"], 0.18)
        self.assertEqual(row["no_fill_limit"], 11.0)
        self.assertEqual(row["no_fill_close"], 10.98)

    def test_exact_half_percent_boundary_not_flagged(self):
        """严格 < 0.5%: 20.0 → 20.1 正好 0.5%, 不标."""
        row = self._row_after(_row("600001"), {"600001": {"price": 20.0, "limit_up": 20.1}})
        self.assertIs(row["no_fill"], False)
        self.assertIsNone(row["no_fill_label"])
        self.assertEqual(row["no_fill_dist_pct"], 0.5)

    def test_just_inside_threshold_flagged(self):
        row = self._row_after(_row("600001"), {"600001": {"price": 20.01, "limit_up": 20.1}})
        self.assertIs(row["no_fill"], True)
        self.assertEqual(row["no_fill_dist_pct"], 0.45)

    def test_far_from_limit_not_flagged(self):
        row = self._row_after(_row("600001"), {"600001": {"price": 10.0, "limit_up": 11.0}})
        self.assertIs(row["no_fill"], False)
        self.assertEqual(row["no_fill_dist_pct"], 10.0)
        self.assertIsNone(row["no_fill_label"])

    def test_fallback_limit_up_from_prev_uses_board_rule(self):
        """行情缺 limit_up 时按 limit_up_price() (昨收×板块幅度) 算, 不另写一套."""
        row = self._row_after(_row("600001"), {"600001": {"price": 10.98, "prev": 10.0}})
        self.assertIs(row["no_fill"], True)
        self.assertEqual(row["no_fill_limit"], 11.0)
        row300 = self._row_after(_row("300001"), {"300001": {"price": 11.98, "prev": 10.0}})
        self.assertIs(row300["no_fill"], True, "创业板按 20% 涨停价 12.0 算")
        self.assertEqual(row300["no_fill_limit"], 12.0)

    def test_fallback_close_from_row_when_rt_price_missing(self):
        row = self._row_after(_row("600001", price=10.99), {"600001": {"limit_up": 11.0}})
        self.assertIs(row["no_fill"], True)
        self.assertEqual(row["no_fill_close"], 10.99)

    def test_missing_quote_writes_null_fields(self):
        row = self._row_after(_row("600001"), {})
        for key in NO_FILL_KEYS:
            self.assertIn(key, row, f"{key} 键必须恒存在")
            self.assertIsNone(row[key], f"{key} 缺失应为 None, 不猜")

    def test_partial_quote_without_prev_is_unknown(self):
        row = self._row_after(_row("600001"), {"600001": {"price": 10.98}})
        self.assertIsNone(row["no_fill"])
        self.assertIsNone(row["no_fill_dist_pct"])
        self.assertIsNone(row["no_fill_limit"])


class AttachPrecheckTest(unittest.TestCase):
    def test_all_strategies_fields_no_deletion_and_summary(self):
        flagged_codes = {"600001", "600003"}
        quotes = {}
        overrides = {}
        for i, short in enumerate(run_all.CANON_SHORTS):
            code = f"6000{i + 1:02d}"
            overrides[short] = [_row(code)]
            if i == 3:                       # s4: 无行情 → unknown
                continue
            quotes[code] = {"price": 10.98, "limit_up": 11.0} if code in flagged_codes \
                else {"price": 10.0, "limit_up": 11.0}
        sv = _vars(overrides)
        before = {short: [dict(r) for r in sv[short]] for short in run_all.CANON_SHORTS}

        buf = io.StringIO()
        with redirect_stdout(buf):
            summary = run_all.attach_no_fill_precheck(sv, rt_map=quotes)

        # 不删票、不重排、不改原有字段
        for short in run_all.CANON_SHORTS:
            self.assertEqual([r["code"] for r in sv[short]],
                             [r["code"] for r in before[short]], f"{short} 不得删票/重排")
            for r in sv[short]:
                for key in NO_FILL_KEYS:
                    self.assertIn(key, r, f"{short} 候选缺 {key}")
                self.assertEqual(r["score"], 50)

        self.assertEqual(summary["version"], "no-fill-precheck-v1")
        self.assertEqual(summary["threshold_pct"], 0.5)
        self.assertEqual(summary["label"], "次日高风险买不进")
        self.assertEqual(summary["action"], "flag_only")
        self.assertIn("0.5", summary["basis"])
        self.assertEqual(summary["counts"], {"total": 11, "flagged": 2, "unknown": 1})
        self.assertEqual(list(summary["by_strategy"]), run_all.CANON_SHORTS)
        self.assertEqual(summary["by_strategy"]["s1"],
                         {"total": 1, "flagged": 1, "unknown": 0, "codes": ["600001"]})
        self.assertEqual(summary["by_strategy"]["s3"]["codes"], ["600003"])
        self.assertEqual(summary["by_strategy"]["s4"],
                         {"total": 1, "flagged": 0, "unknown": 1, "codes": []})
        self.assertEqual(summary["by_strategy"]["s2"]["flagged"], 0)
        self.assertEqual(summary["codes"], ["600001", "600003"])
        out = buf.getvalue()
        self.assertIn("次日高风险买不进", out)
        self.assertIn("只标记不删票", out)

    def test_same_stock_in_two_strategies_counts_rows_codes_dedup(self):
        sv = _vars({"s1": [_row("600001")], "s3": [_row("600001")]})
        with redirect_stdout(io.StringIO()):
            summary = run_all.attach_no_fill_precheck(
                sv, rt_map={"600001": {"price": 10.99, "limit_up": 11.0}})
        self.assertEqual(summary["counts"], {"total": 2, "flagged": 2, "unknown": 0})
        self.assertEqual(summary["by_strategy"]["s1"]["flagged"], 1)
        self.assertEqual(summary["by_strategy"]["s3"]["flagged"], 1)
        self.assertEqual(summary["codes"], ["600001"], "codes 按票去重")

    def test_empty_input_still_returns_stable_summary(self):
        with redirect_stdout(io.StringIO()):
            summary = run_all.attach_no_fill_precheck(_vars(), rt_map={})
        self.assertEqual(summary["counts"], {"total": 0, "flagged": 0, "unknown": 0})
        self.assertEqual(summary["codes"], [])
        for short in run_all.CANON_SHORTS:
            self.assertEqual(summary["by_strategy"][short],
                             {"total": 0, "flagged": 0, "unknown": 0, "codes": []})


class RunWiringTest(unittest.TestCase):
    def test_run_calls_precheck_after_cap_and_before_t1(self):
        src = inspect.getsource(run_all.run)
        self.assertIn("attach_no_fill_precheck(strategy_vars, rt_map=ret_ctx['rt'])", src)
        self.assertLess(src.index("cap_strategy_output(mapping)"), src.index("attach_no_fill_precheck("))
        self.assertLess(src.index("attach_no_fill_precheck("), src.index("apply_t1_risk("))
        self.assertIn("'no_fill_precheck': no_fill_block", src)

    def test_print_strategy_marks_only_flagged_rows(self):
        flagged = _row("600001", no_fill=True, no_fill_label="次日高风险买不进",
                       no_fill_dist_pct=0.18, no_fill_limit=11.0, no_fill_close=10.98)
        plain = _row("600002", no_fill=False, no_fill_label=None,
                     no_fill_dist_pct=4.76, no_fill_limit=11.0, no_fill_close=10.5)
        unknown = _row("600003", no_fill=None)
        buf = io.StringIO()
        with redirect_stdout(buf):
            run_all.print_strategy(1, "🥇", "测试", [flagged, plain, unknown],
                                   [("code", "", "8"), ("name", "", "8")])
        out = buf.getvalue()
        self.assertEqual(out.count("次日高风险买不进"), 1)
        self.assertIn("距涨停价 0.18%", out)


class S3PreviewTest(unittest.TestCase):
    def test_preview_rows_carry_no_fill_fields(self):
        rows_from_strategy = [{"code": "600001", "name": "甲", "score": 60,
                               "to": 8.0, "seal_min": 600}]
        rt = {"600001": {"price": 10.98, "prev": 10.0, "limit_up": 11.0,
                         "sealed": True, "pct": 9.8}}
        with mock.patch.object(run_all, "strategy3_尾盘选票", return_value=rows_from_strategy):
            pv = run_all.build_s3_preview([], [], "20261217", now="2026-12-17 14:45:00", rt_map=rt)
        self.assertEqual(pv["status"], "preview")
        row = pv["rows"][0]
        self.assertIs(row["no_fill"], True)
        self.assertEqual(row["no_fill_label"], "次日高风险买不进")
        self.assertEqual(row["no_fill_dist_pct"], 0.18)
        self.assertEqual(row["no_fill_limit"], 11.0)


class PageAndSchemaTest(unittest.TestCase):
    def test_page_renders_badge_only_when_no_fill_true(self):
        html = PAGE.read_text(encoding="utf-8")
        self.assertIn("it.no_fill===true", html)
        self.assertIn("r.no_fill===true", html)       # s3 14:45 预判版
        self.assertIn("次日高风险买不进", html)

    def _load_validator(self):
        spec = importlib.util.spec_from_file_location(
            "validate_result", ROOT / "tools" / "validate_result.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def _minimal_doc(self, keys):
        doc = {"date": "20261221", "time": "2026-12-21 15:05:00",
               "sentiment": {}, "hot_boards": {},
               "no_fill_precheck": {
                   "version": "no-fill-precheck-v1", "threshold_pct": 0.5,
                   "label": "次日高风险买不进", "action": "flag_only", "basis": "x",
                   "counts": {"total": 1, "flagged": 1, "unknown": 0},
                   "by_strategy": {"s1": {"total": 1, "flagged": 1, "unknown": 0,
                                          "codes": ["600001"]}},
                   "codes": ["600001"]}}
        for key in keys:
            doc[key] = []
        doc[keys[0]] = [{"code": "600001", "name": "甲", "reasons": [], "score": 50,
                         "no_fill": True, "no_fill_label": "次日高风险买不进",
                         "no_fill_dist_pct": 0.18, "no_fill_limit": 11.0,
                         "no_fill_close": 10.98}]
        return doc

    def test_validate_accepts_no_fill_and_old_snapshot(self):
        vr = self._load_validator()
        keys = vr.load_manifest(ROOT / "strategy_manifest.json")
        n_strat, n_rows = vr.validate(self._minimal_doc(keys), keys)
        self.assertEqual(n_strat, len(keys))
        self.assertEqual(n_rows, 1)
        doc = self._minimal_doc(keys)
        doc[keys[0]][0].update({"no_fill": None, "no_fill_label": None,
                                "no_fill_dist_pct": None, "no_fill_limit": None,
                                "no_fill_close": None})
        vr.validate(doc, keys)
        with (ROOT / "run_all_result.json").open(encoding="utf-8") as f:
            vr.validate(json.load(f), keys)

    def test_validate_rejects_bad_no_fill_types(self):
        vr = self._load_validator()
        keys = vr.load_manifest(ROOT / "strategy_manifest.json")
        doc = self._minimal_doc(keys)
        doc[keys[0]][0]["no_fill"] = "yes"
        with self.assertRaises(vr.SchemaError) as ctx:
            vr.validate(doc, keys)
        self.assertIn("no_fill", str(ctx.exception))
        self.assertIn("bool|null", str(ctx.exception))

        doc = self._minimal_doc(keys)
        doc["no_fill_precheck"]["counts"]["flagged"] = -1
        with self.assertRaises(vr.SchemaError) as ctx:
            vr.validate(doc, keys)
        self.assertIn("no_fill_precheck.counts.flagged", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
