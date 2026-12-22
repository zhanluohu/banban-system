"""backtest.py --stats 的输出结构与关键列回归.

只校验「命令行能跑通 + 表头/数据行格式稳定」，不校验具体胜率数值
（胜率随 history/ 归档与回填进度变化，写死数字必然误报）。
"""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import backtest  # noqa: E402

HEADER_COLUMNS = ["策略", "score", "phase", "样本", "已回填", "胜率", "均盈%", "均亏%",
                  "盈亏比", "entry_basis"]
GROUP_MARKS = ("A. d0_close 组", "B. d1_open / none 组")


def split_groups(text):
    """把 --stats 输出按 entry_basis 分组切开: [(组名, [行])]; 无分组标题时返回整段."""
    lines = text.splitlines()
    starts = [i for i, ln in enumerate(lines) if ln.startswith(GROUP_MARKS)]
    if not starts:
        return [("全部", lines)]
    out = []
    for n, i in enumerate(starts):
        end = starts[n + 1] if n + 1 < len(starts) else len(lines)
        out.append((lines[i], lines[i:end]))
    return out


class BacktestStatsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        cls.proc = subprocess.run(
            [sys.executable, "backtest.py", "--stats"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
            env=env,
        )
        cls.stdout = cls.proc.stdout or ""
        cls.stderr = cls.proc.stderr or ""

    def _has_table(self):
        return "信号健康度统计" in self.stdout and "无统计数据" not in self.stdout

    def test_exit_code_and_no_traceback(self):
        self.assertEqual(
            self.proc.returncode,
            0,
            f"backtest.py --stats 退出码 {self.proc.returncode}\n"
            f"stdout:\n{self.stdout[-2000:]}\nstderr:\n{self.stderr[-2000:]}",
        )
        self.assertNotIn("Traceback", self.stderr, f"stderr 出现异常栈:\n{self.stderr[-2000:]}")

    def test_header_columns(self):
        if not self._has_table():
            self.skipTest("history/ 暂无可用归档，--stats 走了「无统计数据」分支（环境限制，非代码失败）")
        groups = [g for g in split_groups(self.stdout)
                  if any("策略" in ln and "胜率" in ln for ln in g[1])]
        self.assertTrue(groups, f"未找到统计表头:\n{self.stdout}")
        for name, lines in groups:
            header = next(ln for ln in lines if "策略" in ln and "胜率" in ln)
            for col in HEADER_COLUMNS:
                self.assertIn(col, header, f"{name} 表头缺少关键列 {col!r}: {header!r}")

    def test_data_rows_are_parseable(self):
        if not self._has_table():
            self.skipTest("history/ 暂无可用归档，--stats 走了「无统计数据」分支（环境限制，非代码失败）")

        seen_rows = 0
        for name, lines in split_groups(self.stdout):
            header_idx = next((i for i, ln in enumerate(lines)
                               if "策略" in ln and "胜率" in ln), None)
            if header_idx is None:
                continue
            rows = []
            for line in lines[header_idx + 2:]:
                if not line.strip():
                    continue
                if set(line.strip()) == {"-"}:
                    # 表头下分隔线 / 合计前的分隔线
                    continue
                if "合计" in line:
                    break
                rows.append(line)

            self.assertTrue(rows, f"{name} 表头之后没有数据行:\n{self.stdout}")
            seen_rows += len(rows)
            for line in rows:
                parts = line.split()
                self.assertGreaterEqual(len(parts), 10, f"数据行列数不足: {line!r}")
                # 策略列 s1..s11
                self.assertTrue(parts[0].startswith("s"), f"策略列异常: {line!r}")
                # 样本列必须是非负整数
                try:
                    samples = int(parts[3])
                except ValueError:
                    self.fail(f"样本列不是整数: {line!r}")
                self.assertGreaterEqual(samples, 0, f"样本列不应为负: {line!r}")
                # 胜率列必须是 '--' 或百分数
                self.assertRegex(parts[5], r"^(--|\d+(\.\d+)?%)$", f"胜率列格式异常: {line!r}")
                # P0-4: 每行都要带 entry_basis, 且只能取三种值
                self.assertIn(parts[-1], ("d0_close", "d1_open", "none"),
                              f"entry_basis 列异常: {line!r}")
        self.assertGreater(seen_rows, 0, f"没有任何数据行:\n{self.stdout}")

    def test_d1_open_not_in_d0_close_group(self):
        """P0-4: d1_open 策略不得与 d0_close 同表."""
        if not self._has_table():
            self.skipTest("history/ 暂无可用归档，--stats 走了「无统计数据」分支（环境限制，非代码失败）")
        for name, lines in split_groups(self.stdout):
            rows = [ln for ln in lines if ln[:1] == "s" and len(ln.split()) >= 10]
            if name.startswith("A."):
                for row in rows:
                    self.assertEqual(row.split()[-1], "d0_close", f"A 组混入非 d0_close: {row!r}")
            elif name.startswith("B."):
                for row in rows:
                    self.assertIn(row.split()[-1], ("d1_open", "none"),
                                  f"B 组混入 d0_close: {row!r}")

    def test_summary_line_when_filled(self):
        if not self._has_table():
            self.skipTest("history/ 暂无可用归档，--stats 走了「无统计数据」分支（环境限制，非代码失败）")
        summaries = [ln for ln in self.stdout.splitlines() if "合计" in ln]
        if not summaries:
            self.skipTest("当前没有已回填样本，--stats 按设计不输出合计行")
        for summary in summaries:
            self.assertRegex(summary, r"\d+(\.\d+)?%", f"合计行缺少总胜率: {summary!r}")


class RuleDiffTest(unittest.TestCase):
    """--rule-diff 回归: 旧实现引用未导入的 run_all.RULES → NameError (PR #10 复核 P0)."""

    def test_rule_diff_runs_without_nameerror(self):
        with tempfile.TemporaryDirectory() as tmp:
            hist = Path(tmp)
            payload = {
                "sentiment": {
                    "phase": "冰点/退潮", "blow_up_true_rate": 73.58,
                    "blow_up_basis": "zb_pool", "zbd_count": 18, "zb_pool_count": 21,
                    "zb_new_count": 21, "zb_qdate": "20261216", "degraded": False,
                    "caliber": "zb_pool_abcd_v1", "phase_version": "v2-fullmarket",
                    "rate_caliber": "full_market",
                },
                "s1": [{"code": "600000", "score": 80}],
            }
            (hist / "2026-12-16.json").write_text(
                json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                backtest.rule_diff(history_path=str(hist))
        out = buf.getvalue()
        self.assertIn("Rule-Diff 回测", out)
        self.assertIn("2026-12-16", out)
        self.assertIn("不可计算", out)
        self.assertIn("已废弃", out)
        self.assertNotIn("旧MAX_MV候选=", out, "不得再用 score 阈值冒充 MAX_MV 候选")
        self.assertNotIn("Traceback", out)


class ArchiveIntradayGuardTest(unittest.TestCase):
    """盘中预览不得归档: history/<today>.json 只存收盘定稿 (D0 收盘口径).

    盘中跑 full 链路 (或手跑 backtest.py --archive) 时, 引擎输出的 hot_boards.session
    是 preview, 实时价不是收盘价; 落进 history/ 会让日后 d1_gain 全部偏.
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "history").mkdir()
        patcher = mock.patch.object(backtest, "_HERE", str(self.root))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.main_archive = self.root / "history" / f"{time.strftime('%Y-%m-%d')}.json"

    def _write_result(self, session):
        payload = {
            "date": time.strftime("%Y%m%d"),
            "sentiment": {"phase": "震荡期", "blow_up_true_rate": 63.0, "caliber": "zb_pool_abcd_v1"},
            "hot_boards": {"session": session, "bull_start_top5": []},
            "s1_chase_next_day": [{"code": "600001", "name": "甲", "score": 80}],
        }
        with (self.root / "run_all_result.json").open("w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False)

    def test_preview_session_does_not_write_history(self):
        self._write_result("preview")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertIsNone(backtest.archive_daily(), "盘中预览必须拒绝归档")
        self.assertFalse(self.main_archive.exists(), "盘中运行不得生成/覆盖当日主档")
        self.assertIn("跳过归档", out.getvalue())

    def test_preview_session_keeps_existing_archive_bytes(self):
        self.main_archive.write_text('{"marker":"close"}\n', encoding="utf-8")
        before = self.main_archive.read_bytes()
        self._write_result("preview")
        with contextlib.redirect_stdout(io.StringIO()):
            backtest.archive_daily()
        self.assertEqual(self.main_archive.read_bytes(), before, "当年主档必须逐字节不变")
        self.assertEqual(sorted(p.name for p in (self.root / "history").iterdir()),
                         [self.main_archive.name], "不得产生 _re 备份")

    def test_final_session_archives(self):
        self._write_result("final")
        with contextlib.redirect_stdout(io.StringIO()):
            path = backtest.archive_daily()
        self.assertTrue(path and Path(path).exists(), "收盘定稿必须正常归档")

    def test_explicit_input_bypasses_guard(self):
        """显式传 sent/strategies 的调用 (回测/用例) 由调用方保证口径."""
        self._write_result("preview")
        out_path = self.root / "explicit.json"
        with contextlib.redirect_stdout(io.StringIO()):
            path = backtest.archive_daily(sent={}, strategies={}, output_path=str(out_path))
        self.assertEqual(path, str(out_path))
        self.assertTrue(out_path.exists())


class ArchiveOverwriteTest(unittest.TestCase):
    """同日重复归档: 主档覆盖为最新结果, 旧版本转 _reN 备份且不进统计.

    12-16 现场: history/2026-12-16.json 停在 21:04 (75.0%), 21:42 最终版只落到 _reN
    被统计排除 → 线上 JSON 与归档不一致.
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "history").mkdir()
        patcher = mock.patch.object(backtest, "_HERE", str(self.root))
        patcher.start()
        self.addCleanup(patcher.stop)

    def _write_result(self, rate):
        payload = {
            "date": time.strftime("%Y%m%d"),
            "sentiment": {
                "phase": "冰点/退潮", "blow_up_true_rate": rate, "blow_up_rate": 56.25,
                "zbd_count": 9, "degraded": False, "blow_up_basis": "zb_pool",
                "strategies_on": False, "max_lianban": 3, "caliber": "zb_pool_abcd_v1",
                "rate_caliber": "full_market", "zb_qdate": time.strftime("%Y%m%d"),
                "zb_pool_count": 21, "zb_new_count": 21,
            },
            "s1_chase_next_day": [{"code": "603926", "name": "铁流股份", "score": 87}],
        }
        with (self.root / "run_all_result.json").open("w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False)

    def test_second_archive_overwrites_and_keeps_backup(self):
        self._write_result(75.0)
        first = backtest.archive_daily()
        self._write_result(73.58)
        second = backtest.archive_daily()

        self.assertEqual(first, second, "同日归档必须写同一个主档路径, 不再落到 _reN")
        with open(second, encoding="utf-8") as f:
            main = json.load(f)
        self.assertEqual(main["sentiment"]["blow_up_true_rate"], 73.58, "主档必须是最新结果")

        backups = sorted((self.root / "history").glob("*_re*.json"))
        self.assertEqual(len(backups), 1, f"旧版本应转 1 份 _re 备份, 实际: {backups}")
        with backups[0].open(encoding="utf-8") as f:
            old = json.load(f)
        self.assertEqual(old["sentiment"]["blow_up_true_rate"], 75.0, "_re 备份应保留旧值")

        archives, _skipped = backtest.load_valid_archives()
        self.assertEqual(len(archives), 1, "_re 备份不得进入统计")
        self.assertEqual(archives[0][1]["sentiment"]["blow_up_true_rate"], 73.58)


class SignalHealthGroupingTest(unittest.TestCase):
    """P0-4: d1_gain 统计必须标「D0 收盘买 / 毛收益」, 且按 T1_ENTRY_BASIS 分组不混算."""

    def _archive(self, hist, date, phase="震荡期"):
        payload = {
            "date": date.replace("-", ""),
            "sentiment": {
                "phase": phase, "blow_up_true_rate": 63.0, "blow_up_rate": 56.25,
                "zbd_count": 9, "degraded": False, "blow_up_basis": "zb_pool",
                "strategies_on": True, "max_lianban": 3, "caliber": "zb_pool_abcd_v1",
                "rate_caliber": "full_market", "phase_version": "v2-fullmarket",
                "zb_qdate": date.replace("-", ""), "zb_pool_count": 21, "zb_new_count": 21,
            },
            # d0_close 策略: 胜
            "s6": [{"code": "600000", "name": "甲", "score": 80, "d1_gain": 2.5}],
            # d1_open 策略: 亏 — 若与 s6 混算, 合计胜率会被摊成 50%
            "s1": [{"code": "600001", "name": "乙", "score": 80, "d1_gain": -1.0}],
        }
        (hist / f"{date}.json").write_text(
            json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    def test_caliber_label_and_grouping(self):
        with tempfile.TemporaryDirectory() as tmp:
            hist = Path(tmp)
            self._archive(hist, "2026-12-16")
            self._archive(hist, "2026-12-17")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                backtest.print_signal_health(history_path=str(hist))
        out = buf.getvalue()

        self.assertIn("D0 收盘买", out)
        self.assertIn("毛收益", out)
        self.assertIn("d1_gain = D0 收盘买 → D+1 收盘卖, 毛收益", out)

        _head, rest = out.split("A. d0_close 组", 1)
        group_a, group_b = rest.split("B. d1_open / none 组", 1)
        self.assertIn("s6", group_a)
        self.assertNotIn("s1 ", group_a, "d1_open 策略不得出现在 d0_close 组")
        self.assertIn("s1", group_b)
        self.assertNotIn("s6", group_b)

        for line in group_a.splitlines():
            if line.startswith("s6"):
                self.assertEqual(line.split()[-1], "d0_close", line)
        for line in group_b.splitlines():
            if line.startswith("s1"):
                self.assertEqual(line.split()[-1], "d1_open", line)

        total_a = next(ln for ln in group_a.splitlines() if "合计" in ln)
        total_b = next(ln for ln in group_b.splitlines() if "合计" in ln)
        self.assertIn("100.0%", total_a, "d0_close 组合计必须独立计算")
        self.assertIn("0.0%", total_b, "d1_open 组合计必须独立计算")
        self.assertIn("d0_close", total_a)
        self.assertIn("d1_open/none", total_b)

    def test_none_score_goes_to_unscored_bucket(self):
        """E8: score=None 不得归入 0-50 桶 (s5 无评分)."""
        payload = {
            "date": "20261216",
            "sentiment": {
                "phase": "震荡期", "blow_up_true_rate": 63.0, "blow_up_rate": 56.25,
                "zbd_count": 9, "degraded": False, "blow_up_basis": "zb_pool",
                "strategies_on": True, "max_lianban": 3, "caliber": "zb_pool_abcd_v1",
                "rate_caliber": "full_market", "phase_version": "v2-fullmarket",
                "zb_qdate": "20261216", "zb_pool_count": 21, "zb_new_count": 21,
            },
            "s5": [
                {"code": "600000", "name": "甲", "score": None, "d1_gain": 2.0},
                {"code": "600001", "name": "乙", "score": 40, "d1_gain": -1.0},
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            hist = Path(tmp)
            (hist / "2026-12-16.json").write_text(
                json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                backtest.print_signal_health(history_path=str(hist))
        out = buf.getvalue()
        _head, rest = out.split("B. d1_open / none 组", 1)
        s5_rows = [ln for ln in rest.splitlines() if ln.startswith("s5 ")]
        unscored = [ln for ln in s5_rows if ln.split()[1] == "未评分"]
        self.assertEqual(len(unscored), 1, f"缺少 未评分 桶: {s5_rows}")
        parts = unscored[0].split()
        self.assertEqual(parts[3], "1", f"未评分桶样本数异常: {unscored[0]!r}")
        self.assertEqual(parts[5], "100.0%", f"未评分桶胜率异常: {unscored[0]!r}")
        scored = [ln for ln in s5_rows if ln.split()[1] == "0-50"]
        self.assertEqual(len(scored), 1, f"0-50 桶应只含 score=40 行: {s5_rows}")
        self.assertEqual(scored[0].split()[5], "0.0%")

    def test_total_row_uses_profit_factor_not_mean_return(self):
        """合计行的盈亏比 = 总均盈 / |总均亏|, 不是平均收益."""
        payload = {
            "date": "20261216",
            "sentiment": {
                "phase": "震荡期", "blow_up_true_rate": 63.0, "blow_up_rate": 56.25,
                "zbd_count": 9, "degraded": False, "blow_up_basis": "zb_pool",
                "strategies_on": True, "max_lianban": 3, "caliber": "zb_pool_abcd_v1",
                "rate_caliber": "full_market", "phase_version": "v2-fullmarket",
                "zb_qdate": "20261216", "zb_pool_count": 21, "zb_new_count": 21,
            },
            "s6": [
                {"code": "600001", "name": "甲", "score": 80, "d1_gain": 4.0},
                {"code": "600002", "name": "乙", "score": 80, "d1_gain": -2.0},
                {"code": "600003", "name": "丙", "score": 60, "d1_gain": 1.0},
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            hist = Path(tmp)
            (hist / "2026-12-16.json").write_text(
                json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                backtest.print_signal_health(history_path=str(hist))
        totals = [ln for ln in buf.getvalue().splitlines() if "合计" in ln]
        self.assertEqual(len(totals), 1, f"应有 1 条合计行: {totals}")
        total = totals[0]
        self.assertIn("+2.50", total, f"合计均盈应为 +2.50: {total!r}")
        self.assertIn("-2.00", total, f"合计均亏应为 -2.00: {total!r}")
        self.assertIn("1.25", total, f"合计盈亏比应为 1.25: {total!r}")
        self.assertNotIn("+1.00", total, f"不得把平均收益 +1.00 当盈亏比: {total!r}")


class BackfillMaturityTest(unittest.TestCase):
    """P0-5: D+1 次日即可回填 d1_gain, d3/d5 各自到期才写, 未到期不写 None."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.hist = self.root / "history"
        self.hist.mkdir()

    def _archive(self, day, rows=None, extra=None):
        doc = {
            "date": day.strftime("%Y%m%d"),
            "sentiment": {"phase": "震荡期", "caliber": "zb_pool_abcd_v1"},
            "s1": rows if rows is not None else [
                {"code": "600000", "name": "甲", "score": 80}],
        }
        if extra:
            doc["s1"][0].update(extra)
        path = self.hist / f"{day.strftime('%Y-%m-%d')}.json"
        path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        return path

    def _bars(self, start, n, step=1.0):
        return [{"day": (start + timedelta(days=i)).strftime("%Y-%m-%d"),
                 "open": 10.0, "close": 10.0 + step * i,
                 "high": 10.5 + step * i, "low": 9.5} for i in range(n)]

    def test_archive_three_days_old_fills_d1_only(self):
        """验收: 3 天前的归档, d1_gain 必须已写入; d3/d5 未到期不写."""
        day = datetime.now().date() - timedelta(days=3)
        path = self._archive(day)
        bars = self._bars(day, 3)          # D, D+1, D+2 → 只有 d1 到期
        with mock.patch.object(backtest, "fetch_sina_kline", return_value=bars):
            backtest.backfill_results(history_path=str(self.hist))
        row = json.loads(path.read_text(encoding="utf-8"))["s1"][0]
        self.assertIsInstance(row.get("d1_gain"), float, f"d1_gain 必须已回填: {row}")
        self.assertAlmostEqual(row["d1_gain"], 10.0, places=2)   # (11/10-1)*100
        self.assertNotIn("d3_gain", row, "未到期的 d3 不得写 None 占位")
        self.assertNotIn("d5_gain", row)

    def test_later_run_fills_d3_and_d5(self):
        day = datetime.now().date() - timedelta(days=3)
        path = self._archive(day)
        with mock.patch.object(backtest, "fetch_sina_kline", return_value=self._bars(day, 3)):
            backtest.backfill_results(history_path=str(self.hist))
        with mock.patch.object(backtest, "fetch_sina_kline", return_value=self._bars(day, 6)):
            backtest.backfill_results(history_path=str(self.hist))
        row = json.loads(path.read_text(encoding="utf-8"))["s1"][0]
        self.assertAlmostEqual(row["d3_gain"], 30.0, places=2)
        self.assertAlmostEqual(row["d5_gain"], 50.0, places=2)

    def test_previous_none_placeholders_are_retried(self):
        """旧实现把未到期写成 None 后永久跳过 — 现在必须重试."""
        day = datetime.now().date() - timedelta(days=3)
        path = self._archive(day, extra={"d1_gain": None, "d3_gain": None, "d5_gain": None})
        with mock.patch.object(backtest, "fetch_sina_kline", return_value=self._bars(day, 6)):
            backtest.backfill_results(history_path=str(self.hist))
        row = json.loads(path.read_text(encoding="utf-8"))["s1"][0]
        for key in ("d1_gain", "d3_gain", "d5_gain"):
            self.assertIsInstance(row.get(key), float, f"{key} 应被重试回填: {row}")

    def test_today_archive_is_skipped(self):
        day = datetime.now().date()
        path = self._archive(day)
        with mock.patch.object(backtest, "fetch_sina_kline", return_value=self._bars(day, 3)):
            backtest.backfill_results(history_path=str(self.hist))
        row = json.loads(path.read_text(encoding="utf-8"))["s1"][0]
        self.assertNotIn("d1_gain", row, "当天归档的 D+1 还没出, 不得回填")
