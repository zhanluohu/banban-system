"""tools/validate_result.py 结构闸门回归.

三例: 正常 / 缺字段 / 类型错; 锁死 exit code 与错误文案（字段路径 + 期望类型）。
"""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools" / "validate_result.py"
RESULT_JSON = ROOT / "run_all_result.json"
MANIFEST = ROOT / "strategy_manifest.json"


def _run(result_path):
    return subprocess.run(
        [sys.executable, str(TOOL), "--file", str(result_path)],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )


class ValidateResultTest(unittest.TestCase):
    def setUp(self):
        self.assertTrue(TOOL.is_file(), f"缺少 {TOOL}")
        with RESULT_JSON.open(encoding="utf-8") as f:
            self.data = json.load(f)
        with MANIFEST.open(encoding="utf-8") as f:
            self.manifest = json.load(f)

    def _write_temp(self, data):
        tmp = tempfile.NamedTemporaryFile(
            "w", suffix=".json", delete=False, encoding="utf-8"
        )
        with tmp as f:
            json.dump(data, f, ensure_ascii=False)
        self.addCleanup(Path(tmp.name).unlink)
        return tmp.name

    def test_valid_result_passes(self):
        proc = _run(RESULT_JSON)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("✅ run_all_result.json 结构校验通过", proc.stdout)

    def test_missing_field_reports_path_and_type(self):
        data = json.loads(json.dumps(self.data))
        data.pop("hot_boards", None)
        path = self._write_temp(data)

        proc = _run(path)
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("❌ run_all_result.json 结构校验失败（只报第一处）", proc.stdout)
        self.assertIn("路径: hot_boards", proc.stdout)
        self.assertIn("期望: dict", proc.stdout)
        self.assertIn("实际: 缺失", proc.stdout)

    def test_type_error_reports_first_candidate_field(self):
        data = json.loads(json.dumps(self.data))
        key = self.manifest["strategies"][0]["key"]
        data[key] = [{"code": "603051", "name": "类型错样例", "score": "62", "reasons": []}]
        path = self._write_temp(data)

        proc = _run(path)
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn(f"路径: {key}[0].score", proc.stdout)
        self.assertIn("期望: int|null", proc.stdout)
        self.assertIn("实际: str '62'", proc.stdout)
        # 只报第一处: 不得把同一条目的其他问题一起刷出来
        self.assertEqual(proc.stdout.count("路径:"), 1, proc.stdout)


if __name__ == "__main__":
    unittest.main()
