"""backtest.py --stats 的输出结构与关键列回归.

只校验「命令行能跑通 + 表头/数据行格式稳定」，不校验具体胜率数值
（胜率随 history/ 归档与回填进度变化，写死数字必然误报）。
"""
import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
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
