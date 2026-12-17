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
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import backtest  # noqa: E402

HEADER_COLUMNS = ["策略", "score", "phase", "样本", "已回填", "胜率", "均盈%", "均亏%", "盈亏比"]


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
        header = next((ln for ln in self.stdout.splitlines() if "策略" in ln and "胜率" in ln), None)
        self.assertIsNotNone(header, f"未找到统计表头:\n{self.stdout}")
        for col in HEADER_COLUMNS:
            self.assertIn(col, header, f"表头缺少关键列 {col!r}: {header!r}")

    def test_data_rows_are_parseable(self):
        if not self._has_table():
            self.skipTest("history/ 暂无可用归档，--stats 走了「无统计数据」分支（环境限制，非代码失败）")

        lines = self.stdout.splitlines()
        header_idx = next(i for i, ln in enumerate(lines) if "策略" in ln and "胜率" in ln)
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

        self.assertTrue(rows, f"表头之后没有数据行:\n{self.stdout}")
        for line in rows:
            parts = line.split()
            self.assertGreaterEqual(len(parts), 9, f"数据行列数不足: {line!r}")
            # 策略列 s1..s10
            self.assertTrue(parts[0].startswith("s"), f"策略列异常: {line!r}")
            # 样本列必须是非负整数
            try:
                samples = int(parts[3])
            except ValueError:
                self.fail(f"样本列不是整数: {line!r}")
            self.assertGreaterEqual(samples, 0, f"样本列不应为负: {line!r}")
            # 胜率列必须是 '--' 或百分数
            self.assertRegex(parts[5], r"^(--|\d+(\.\d+)?%)$", f"胜率列格式异常: {line!r}")

    def test_summary_line_when_filled(self):
        if not self._has_table():
            self.skipTest("history/ 暂无可用归档，--stats 走了「无统计数据」分支（环境限制，非代码失败）")
        if "合计" not in self.stdout:
            self.skipTest("当前没有已回填样本，--stats 按设计不输出合计行")
        summary = next(ln for ln in self.stdout.splitlines() if "合计" in ln)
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
