"""tools/check_doc_numbers.py 的回归: 文档里的行数/lessons 条数/策略数必须与磁盘一致."""
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools" / "check_doc_numbers.py"


class DocNumbersTest(unittest.TestCase):
    def test_doc_numbers_match_disk(self):
        proc = subprocess.run(
            [sys.executable, str(TOOL)],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("✅ 文档数字一致", proc.stdout)


if __name__ == "__main__":
    unittest.main()
