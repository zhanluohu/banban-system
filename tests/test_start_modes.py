"""start.sh 两种运行模式 + 部署退出码语义的回归基线.

  bash start.sh              → full: 引擎 + archive/backfill/stats/weight + 闸门 + 部署
  bash start.sh --intraday   → intraday: 引擎 + 闸门 + 部署, 整段跳过回测闭环
  --no-deploy / BANBAN_SKIP_DEPLOY=1 → 主动跳过部署 (exit 0), 不调部署 CLI
  找不到部署 CLI → 主动跳过 (exit 0); 部署真实失败 (CLI 非 0 退出 或 返回缺 "ok":true) → 两种模式都 exit 非 0

这里把 start.sh 复制到临时目录, 用桩 run_all.py / backtest.py / 部署 CLI 执行,
既验证模式分支与部署判定又不触发线上部署; 重点防「部署假成功」与
「盘中模式误跑 --archive 覆盖 history/ 主档」。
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

# 成功: 退出 0 + ok:true
DEPLOY_OK = '#!/bin/bash\nprintf \'%s\\n\' \'{"ok":true,"log_id":"test"}\'\n'
# 真实失败①: 非 0 退出 + ok:false (线上部署冲突等)
DEPLOY_FAIL = '#!/bin/bash\nprintf \'%s\\n\' \'{"ok":false,"error":{"code":"ACTIVE_DEPLOYMENT","message":"site has active deployment"}}\'\nexit 2\n'
# 真实失败②: 退出 0 但 ok:false —— 同样必须判失败, 不能只看退出码
DEPLOY_OKFALSE = '#!/bin/bash\nprintf \'%s\\n\' \'{"ok":false,"error":{"code":"SITE_BUSY"}}\'\n'
# 被调用就记账的成功 CLI: 用来断言「显式跳过时根本没调 CLI」
DEPLOY_SPY = (
    '#!/bin/bash\n'
    'printf \'%s\\n\' "$*" >> deploy_calls.log\n'
    'printf \'%s\\n\' \'{"ok":true,"log_id":"spy"}\'\n'
)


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
        self.okfalse_cli = self._write_cli("deploy_okfalse.sh", DEPLOY_OKFALSE)
        self.spy_cli = self._write_cli("deploy_spy.sh", DEPLOY_SPY)
        # 指向不存在的路径 = 「找不到部署 CLI」的主动跳过分支
        self.missing_cli = self.root / "no_such_trae_deploy"

    def tearDown(self):
        self._tmp.cleanup()

    def _write_cli(self, name, body):
        path = self.root / name
        path.write_text(body, encoding="utf-8")
        path.chmod(0o755)
        return path

    def _run(self, args, deploy_cli, extra_env=None):
        env = dict(os.environ)
        env["BANBAN_DEPLOY_CLI"] = str(deploy_cli)
        # 宿主环境若设了跳过开关会污染断言, 显式归零
        env["BANBAN_SKIP_DEPLOY"] = "0"
        if extra_env:
            env.update(extra_env)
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

    def _deploy_calls(self):
        log = self.root / "deploy_calls.log"
        return log.read_text(encoding="utf-8").splitlines() if log.is_file() else []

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

    def test_full_mode_deploy_failure_exits_nonzero(self):
        """回归「部署假成功」: full 模式真实部署失败必须非 0, 不能再 exit 0."""
        proc = self._run([], self.fail_cli)
        self.assertNotEqual(
            proc.returncode, 0,
            "full 模式部署失败却 exit 0（部署假成功）:\n" + proc.stdout,
        )
        self.assertIn("部署失败", proc.stdout)
        # 文案必须给出实际原因, 不能再误报「CLI 不可用」, 也不能打成「跳过」
        self.assertIn("部署 CLI 退出码 2", proc.stdout)
        self.assertNotIn("CLI 不可用", proc.stdout)
        self.assertNotIn("部署跳过", proc.stdout)
        self.assertNotIn("部署成功", proc.stdout, "失败分支不得出现「部署成功」字样")
        self.assertEqual(self._backtest_calls(), ["--archive", "--backfill", "--stats", "--weight"])

    def test_deploy_failure_prints_error_object_from_cli(self):
        """失败输出要带 CLI 返回的 error 对象 + 日志路径, 便于定位站点冲突等原因."""
        proc = self._run([], self.fail_cli)
        self.assertNotEqual(proc.returncode, 0, proc.stdout)
        self.assertIn("ACTIVE_DEPLOYMENT", proc.stdout)
        self.assertIn("/tmp/banban_deploy.log", proc.stdout)

    def test_deploy_okfalse_with_zero_exit_fails(self):
        """CLI 退出 0 但 ok:false (如站点有活跃部署) 同样算失败."""
        proc = self._run([], self.okfalse_cli)
        self.assertNotEqual(proc.returncode, 0, f"ok:false 被当成成功:\n{proc.stdout}")
        self.assertIn("部署失败", proc.stdout)
        self.assertIn("SITE_BUSY", proc.stdout)

    def test_no_deploy_runs_full_chain_without_calling_cli(self):
        """--no-deploy: 完整链路照跑, 主动跳过部署 (exit 0), 一次部署 CLI 都不调."""
        proc = self._run(["--no-deploy"], self.spy_cli)
        self.assertEqual(proc.returncode, 0, f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}")
        self.assertEqual(
            self._backtest_calls(),
            ["--archive", "--backfill", "--stats", "--weight"],
            "--no-deploy 不得跳过回测闭环",
        )
        self.assertEqual(self._deploy_calls(), [], "--no-deploy 仍然调用了部署 CLI")
        self.assertIn("部署跳过", proc.stdout)
        self.assertIn("显式开关", proc.stdout)
        self.assertNotIn("部署成功", proc.stdout)
        self.assertNotIn("部署失败", proc.stdout)
        self.assertIn("本次未发布", proc.stdout)
        self.assertTrue((self.root / "pages" / "run_all_result.json").is_file())

    def test_env_skip_deploy_equals_flag(self):
        """BANBAN_SKIP_DEPLOY=1 与 --no-deploy 等价."""
        proc = self._run([], self.spy_cli, {"BANBAN_SKIP_DEPLOY": "1"})
        self.assertEqual(proc.returncode, 0, f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}")
        self.assertEqual(self._deploy_calls(), [], "BANBAN_SKIP_DEPLOY=1 仍然调用了部署 CLI")
        self.assertIn("部署跳过", proc.stdout)
        self.assertIn("显式开关", proc.stdout)
        self.assertNotIn("部署失败", proc.stdout)

    def test_missing_cli_is_active_skip_not_failure(self):
        """CLI 不可用 = 主动跳过 (exit 0), 两种模式一致; 文案是「未找到部署 CLI」而非部署失败."""
        for args in ([], ["--intraday"]):
            with self.subTest(args=args):
                proc = self._run(args, self.missing_cli)
                self.assertEqual(proc.returncode, 0, f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}")
                self.assertIn("部署跳过", proc.stdout)
                self.assertIn("未找到部署 CLI", proc.stdout)
                self.assertNotIn("部署失败", proc.stdout)

    def test_default_site_id_is_active(self):
        """默认站点必须是 37nnich32djjngil31j, 过期的 37q43okmd7zywz20dm3 不得残留.

        沿革: 2026-12-21 a9178d3 把默认站点从 37q43... 换成 37nnich...（旧 site 已过期）,
        用例随之更新; 两个 ID 都不许在多处写死, 只认 start.sh 这一处。
        """
        text = START_SH.read_text(encoding="utf-8")
        self.assertIn('SITE_ID="${BANBAN_SITE_ID:-37nnich32djjngil31j}"', text)
        self.assertNotIn("37q43okmd7zywz20dm3", text)

    def test_failure_branch_never_prints_deploy_success(self):
        """源码断言: 「✅ 部署成功」只允许出现在 ok 分支里, 失败分支必须打「❌ 部署失败」."""
        text = START_SH.read_text(encoding="utf-8")
        marker = "if [ \"$CLI_EXIT\" -eq 0 ] && grep -q '\"ok\":true' \"$DEPLOY_LOG\"; then"
        head, sep, tail = text.partition(marker)
        self.assertTrue(sep, "start.sh 未找到部署 ok 判定分支")
        success_branch, sep2, fail_branch = tail.partition("else")
        self.assertTrue(sep2, "start.sh 未找到部署 else 分支")
        self.assertIn("部署成功", success_branch)
        self.assertNotIn("部署成功", fail_branch)
        self.assertIn("❌ 部署失败", fail_branch)

    def test_unknown_argument_is_rejected(self):
        """未知参数不能悄悄落回完整链路(那会顺手归档)."""
        proc = self._run(["--intradayy"], self.ok_cli)
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(self._backtest_calls(), [])


if __name__ == "__main__":
    unittest.main()
