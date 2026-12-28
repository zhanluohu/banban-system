"""start.sh 两种运行模式的回归基线.

  bash start.sh              → full: 引擎 + archive/backfill/stats/weight + 闸门 + 部署
  bash start.sh --intraday   → intraday: 引擎 + 闸门 + 部署, 整段跳过回测闭环

这里把 start.sh 复制到临时目录, 用桩 run_all.py / backtest.py / 部署 CLI 执行,
既验证模式分支又不触发线上部署; 重点防「盘中模式误跑 --archive 覆盖 history/ 主档」。
"""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
START_SH = ROOT / "start.sh"
MANIFEST = ROOT / "strategy_manifest.json"
INDEX_HTML = ROOT / "pages" / "index.html"

FAKE_RUN_ALL = """\
import datetime, json
now = datetime.datetime.now()
with open('strategy_manifest.json', encoding='utf-8') as f:
    manifest = json.load(f)
out = {
    'date': now.strftime('%Y%m%d'),
    'time': now.strftime('%Y-%m-%d %H:%M:%S'),
    'status': 'ok',
    'data_freshness': {'status': 'ok', 'reason': ''},
    'sentiment': {'phase': '震荡期', 'blow_up_true_rate': 63.0,
                  'max_lianban': 4, 'strategies_on': True},
    'hot_boards': {'session': 'preview', 'bull_start_top5': []},
}
for s in manifest['strategies']:
    out[s['key']] = []
with open('run_all_result.json', 'w', encoding='utf-8') as f:
    json.dump(out, f, ensure_ascii=False)
"""

FAKE_BACKTEST = """\
import pathlib, sys
with open('backtest_calls.log', 'a', encoding='utf-8') as f:
    f.write(' '.join(sys.argv[1:]) + '\\n')
"""

DEPLOY_OK = '#!/bin/bash\nprintf \'%s\\n\' \'{"ok":true,"log_id":"test"}\'\n'
DEPLOY_FAIL = '#!/bin/bash\nprintf \'%s\\n\' \'{"ok":false,"error":{"code":"TEST"}}\'\nexit 2\n'


class StartModeTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        shutil.copy(START_SH, self.root / "start.sh")
        shutil.copy(MANIFEST, self.root / "strategy_manifest.json")
        # start.sh 的 JSON 结构闸门调用 tools/validate_result.py, 临时目录要带上
        shutil.copytree(ROOT / "tools", self.root / "tools")
        (self.root / "pages").mkdir()
        shutil.copy(INDEX_HTML, self.root / "pages" / "index.html")
        (self.root / "run_all.py").write_text(FAKE_RUN_ALL, encoding="utf-8")
        (self.root / "backtest.py").write_text(FAKE_BACKTEST, encoding="utf-8")
        # 当日主档要能在盘中模式后逐字节比对
        (self.root / "history").mkdir()
        self.main_archive = self.root / "history" / "2026-12-17.json"
        self.main_archive.write_text('{"date":"20261217","marker":"main"}\n', encoding="utf-8")
        self.ok_cli = self._write_cli("deploy_ok.sh", DEPLOY_OK)
        self.fail_cli = self._write_cli("deploy_fail.sh", DEPLOY_FAIL)

    def tearDown(self):
        self._tmp.cleanup()

    def _write_cli(self, name, body):
        path = self.root / name
        path.write_text(body, encoding="utf-8")
        path.chmod(0o755)
        return path

    def _run(self, args, deploy_cli):
        env = dict(os.environ)
        env["BANBAN_DEPLOY_CLI"] = str(deploy_cli)
        return subprocess.run(
            ["bash", str(self.root / "start.sh"), *args],
            cwd=str(self.root),
            env=env,
            capture_output=True,
            text=True,
            timeout=180,
        )

    def _backtest_calls(self):
        log = self.root / "backtest_calls.log"
        return log.read_text(encoding="utf-8").split() if log.is_file() else []

    def test_intraday_skips_backtest_chain_and_deploys(self):
        """--intraday: exit 0, 只跑引擎+部署, 一次 backtest.py 都不调."""
        proc = self._run(["--intraday"], self.ok_cli)
        self.assertEqual(proc.returncode, 0, f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}")
        self.assertEqual(self._backtest_calls(), [], "盘中模式不得调用 backtest.py")
        self.assertIn("盘中发布", proc.stdout)
        self.assertIn("✅ 部署成功", proc.stdout)
        self.assertTrue((self.root / "run_all_result.json").is_file())
        self.assertTrue((self.root / "pages" / "run_all_result.json").is_file())

    def test_intraday_keeps_history_main_archive(self):
        """--intraday 前后 history/ 当日主档必须逐字节不变, 且不产生 _re 备份."""
        before = self.main_archive.read_bytes()
        proc = self._run(["--intraday"], self.ok_cli)
        self.assertEqual(proc.returncode, 0, f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}")
        self.assertEqual(self.main_archive.read_bytes(), before, "history/ 当日主档被改写")
        self.assertEqual(
            sorted(p.name for p in (self.root / "history").iterdir()),
            ["2026-12-17.json"],
            "盘中模式不应在 history/ 产生任何新文件",
        )

    def test_full_mode_still_runs_backtest_chain(self):
        """默认无参数: 行为不变, 四步回测闭环按序执行."""
        proc = self._run([], self.ok_cli)
        self.assertEqual(proc.returncode, 0, f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}")
        self.assertEqual(
            self._backtest_calls(),
            ["--archive", "--backfill", "--stats", "--weight"],
            "完整链路的回测步骤顺序被改动",
        )
        self.assertIn("✅ 部署成功", proc.stdout)

    def test_intraday_deploy_failure_exits_nonzero(self):
        """盘中模式部署失败必须非 0, 不允许静默跳过."""
        proc = self._run(["--intraday"], self.fail_cli)
        self.assertNotEqual(proc.returncode, 0, f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}")
        self.assertIn("部署失败", proc.stdout)

    def test_deploy_false_cli_exits_nonzero_with_reason(self):
        """待办 01 验收: BANBAN_DEPLOY_CLI=/bin/false 必须 exit 1 且打印原因."""
        proc = self._run([], "/bin/false")
        self.assertNotEqual(proc.returncode, 0, f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}")
        self.assertIn("❌ 部署失败：", proc.stdout)
        self.assertRegex(proc.stdout, r"CLI 退出码 \d+", "无 error.message/code 时应打印退出码")
        self.assertNotIn("部署成功", proc.stdout)

    def test_full_mode_deploy_failure_exits_nonzero(self):
        """默认模式部署失败必须非 0 并打印原因, 不得把未上线当成功 (P0-1)."""
        proc = self._run([], self.fail_cli)
        self.assertNotEqual(proc.returncode, 0, f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}")
        self.assertIn("❌ 部署失败：", proc.stdout)
        self.assertIn("TEST", proc.stdout, "失败原因(error.code)未打印")
        self.assertNotIn("部署成功", proc.stdout, "失败分支不得出现「部署成功」字样")
        self.assertNotIn("🎉 完成!", proc.stdout, "部署失败不得继续打印完成横幅")

    def test_default_site_id_is_active(self):
        """默认站点必须是 37sihyg4rk70doe18cu, 已失效的 37nnich32djjngil31j / 37q43okmd7zywz20dm3 不得残留.

        沿革: 2026-12-21 a9178d3 把默认站点从 37q43... 换成 37nnich...（旧 site 已过期）,
        2026-12-28 平台侧 37nnich... 返回 SERVICE_993500 deploy target not found, 换成新建站点 37sihy...;
        用例随之更新; ID 不许在多处写死, 只认 start.sh:184 这一处。
        """
        text = START_SH.read_text(encoding="utf-8")
        self.assertIn('SITE_ID="${BANBAN_SITE_ID:-37sihyg4rk70doe18cu}"', text)
        self.assertNotIn("37q43okmd7zywz20dm3", text)
        self.assertNotIn("37nnich32djjngil31j", text)

    def test_failure_branch_never_prints_deploy_success(self):
        """源码断言: 「✅ 部署成功」只允许出现在 DEPLOY_OK 分支里."""
        text = START_SH.read_text(encoding="utf-8")
        head, sep, tail = text.partition('if [ "$DEPLOY_OK" = "1" ]; then')
        self.assertTrue(sep, "start.sh 未找到 DEPLOY_OK 分支")
        success_branch, sep2, fail_branch = tail.partition("else")
        self.assertTrue(sep2, "start.sh 未找到部署 else 分支")
        self.assertIn("部署成功", success_branch)
        self.assertNotIn("部署成功", fail_branch)
        self.assertIn("❌ 部署失败：", fail_branch)
        self.assertIn("exit 1", fail_branch, "部署失败分支必须显式 exit 1")

    def test_unknown_argument_is_rejected(self):
        """未知参数不能悄悄落回完整链路(那会顺手归档)."""
        proc = self._run(["--intradayy"], self.ok_cli)
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(self._backtest_calls(), [])

    def test_no_deploy_runs_full_chain_without_calling_cli(self):
        """--no-deploy: 完整链路与四道闸门照跑, 但一次部署 CLI 都不调 (CI runner 无 CLI).

        用 fail_cli 当探测器: 若误调 CLI 必然出现「❌ 部署失败」.
        """
        proc = self._run(["--no-deploy"], self.fail_cli)
        self.assertEqual(proc.returncode, 0, f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}")
        self.assertEqual(
            self._backtest_calls(),
            ["--archive", "--backfill", "--stats", "--weight"],
            "--no-deploy 不得跳过回测闭环",
        )
        self.assertIn("跳过线上部署", proc.stdout)
        self.assertNotIn("部署成功", proc.stdout)
        self.assertNotIn("❌ 部署失败", proc.stdout)
        self.assertIn("本次未发布", proc.stdout)
        self.assertTrue((self.root / "pages" / "run_all_result.json").is_file())


if __name__ == "__main__":
    unittest.main()
