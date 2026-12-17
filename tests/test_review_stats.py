"""tools/review_stats.py 的回归: 脚本必须能编译、能真正被执行 (CI 在 Python 3.11 下跑)."""
import py_compile
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools" / "review_stats.py"


class ReviewStatsTest(unittest.TestCase):
    def test_script_compiles(self):
        # 3.11 下曾因 f-string 嵌套同类引号报 SyntaxError; py_compile 让语法错在收集阶段就暴露
        with tempfile.TemporaryDirectory() as tmp:
            py_compile.compile(
                str(TOOL),
                cfile=str(Path(tmp) / "review_stats.pyc"),
                doraise=True,
            )

    def test_script_runs_text_and_markdown(self):
        for args, expected in (([], "📊 评审统计"), (["--markdown"], "平均问题数")):
            proc = subprocess.run(
                [sys.executable, str(TOOL), *args],
                cwd=ROOT,
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn(expected, proc.stdout)


if __name__ == "__main__":
    unittest.main()
