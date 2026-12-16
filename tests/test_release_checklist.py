"""验收清单补充项：start.sh 权重步骤 + flask.pid 仓库卫生.

两项都是「是否落地」的事实检查，失败时在断言消息里写明转绿条件。
"""
import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
START_SH = ROOT / "start.sh"
GIT = shutil.which("git")


def _git(*args):
    return subprocess.run(
        [GIT, *args],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )


class ReleaseChecklistTest(unittest.TestCase):
    def test_start_sh_contains_weight_step(self):
        """start.sh 应执行 backtest.py --weight（或等价的 --all）."""
        self.assertTrue(START_SH.is_file(), f"缺少 {START_SH}")
        active_lines = [
            line.strip()
            for line in START_SH.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.strip().startswith("#")
        ]
        body = "\n".join(active_lines)
        has_weight = bool(
            re.search(r"backtest\.py\s+--weight\b", body)
            or re.search(r"backtest\.py\s+--all\b", body)
        )
        self.assertTrue(
            has_weight,
            "start.sh 未包含 `backtest.py --weight`（或 `--all`）步骤；"
            "待 start.sh 在 --stats 之后补上权重导出后转绿。"
            "当前只有: " + ", ".join(re.findall(r"backtest\.py[^\n|]*", body)),
        )

    def test_flask_pid_not_tracked_by_git(self):
        """flask.pid 是运行期 PID 文件，不应留在 git 跟踪里."""
        if not GIT:
            self.skipTest("环境无 git，无法检查跟踪状态")
        proc = _git("ls-files", "--", "flask.pid")
        if proc.returncode != 0:
            self.skipTest(f"git ls-files 失败: {proc.stderr.strip()}")
        tracked = [ln for ln in proc.stdout.splitlines() if ln.strip()]
        self.assertEqual(
            tracked,
            [],
            "flask.pid 仍被 git 跟踪；待执行 `git rm --cached flask.pid`（不 commit）后转绿",
        )

    def test_flask_pid_is_gitignored(self):
        """flask.pid 应被 .gitignore 命中，避免再次误提交."""
        if not GIT:
            self.skipTest("环境无 git，无法检查 .gitignore")
        proc = _git("check-ignore", "-v", "--", "flask.pid")
        if proc.returncode == 1:
            self.fail(
                "flask.pid 未被 .gitignore 命中；待 .gitignore 增加 `flask.pid`"
                "（或 `*.pid`）后转绿"
            )
        self.assertEqual(
            proc.returncode,
            0,
            f"git check-ignore 执行失败({proc.returncode}): {proc.stderr.strip()}",
        )
        self.assertIn("flask.pid", proc.stdout)
