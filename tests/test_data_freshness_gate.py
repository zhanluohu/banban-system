"""P0-2 数据新鲜度硬闸门回归: 滞后池 / 空池 / 非交易日必须 fail-closed, 不得部署.

三类用例都实际构造并执行:
  1) normal 层: 打桩 fetch_push2ex_pool, 校验 scan_today_limit_up 透传 qdate + status
  2) run() 层: 打桩 scan_today_limit_up, 校验写出 status=no_data 且 SystemExit(2)
  3) start.sh 层: 临时目录桩 run_all.py, 校验 exit 非 0 且不复制页面产物/不调部署 CLI
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import run_all  # noqa: E402

ZT_ROW = {"c": "600001", "n": "测试股份", "ltsz": 50e8, "amount": 2e8, "hs": 8.0,
          "fbt": 100000, "zbc": 0, "lbc": 1, "zdp": 10.0, "p": 10.0,
          "fund": 1e8, "hybk": "测试"}


class ScanFreshnessTest(unittest.TestCase):
    """scan_today_limit_up: qdate 透传 + 三种不可用场景的状态码."""

    def _scan(self, requested, qdate, pool):
        with mock.patch.object(run_all, "fetch_push2ex_pool", return_value=(pool, qdate)):
            return run_all.scan_today_limit_up(requested, with_meta=True)

    def test_fresh_pool_returns_qdate(self):
        rows, meta = self._scan("20261218", "20261218", [ZT_ROW])
        self.assertEqual(meta["status"], "ok")
        self.assertEqual(meta["requested"], "20261218")
        self.assertEqual(meta["qdate"], "20261218")
        self.assertEqual([r["代码"] for r in rows], ["600001"])

    def test_stale_pool_fails_closed(self):
        """滞后池: qdate 比请求日旧, 必须 no_data 且不返回票 (旧版会当成今日池)."""
        rows, meta = self._scan("20261218", "20261217", [ZT_ROW])
        self.assertEqual(meta["status"], "no_data")
        self.assertTrue(meta["reason"].startswith("stale_pool"), meta["reason"])
        self.assertEqual(rows, [])

    def test_empty_pool_fails_closed(self):
        """空池: 请求成功但 0 只, 必须 no_data, 不得当「今日 0 只」正常结果."""
        rows, meta = self._scan("20261218", "20261218", [])
        self.assertEqual(meta["status"], "no_data")
        self.assertTrue(meta["reason"].startswith("empty_pool"), meta["reason"])
        self.assertEqual(rows, [])

    def test_non_trading_day_fails_closed(self):
        """非交易日: 2026-12-20 是周日, 即使源返回上一交易日池也必须 no_data."""
        rows, meta = self._scan("20261220", "20261218", [ZT_ROW])
        self.assertEqual(meta["status"], "no_data")
        self.assertTrue(meta["reason"].startswith("non_trading_day"), meta["reason"])
        self.assertEqual(rows, [])

    def test_fetch_failure_fails_closed(self):
        """请求失败 (None) 与空池分开标记, 不得静默当 0 只."""
        rows, meta = self._scan("20261218", None, None)
        self.assertEqual(meta["status"], "no_data")
        self.assertTrue(meta["reason"].startswith("fetch_failed"), meta["reason"])
        self.assertEqual(rows, [])


class RunFailClosedTest(unittest.TestCase):
    """run() 遇到不可用池必须写 status=no_data 并以非 0 退出 (不部署)."""

    def _run(self, meta):
        with tempfile.TemporaryDirectory() as td:
            fake = Path(td) / "run_all.py"
            fake.write_text("", encoding="utf-8")
            with mock.patch.object(run_all, "__file__", str(fake)), \
                    mock.patch.object(run_all, "scan_today_limit_up",
                                      return_value=([], meta)), \
                    mock.patch.object(sys, "argv", ["run_all.py", meta["requested"]]):
                with self.assertRaises(SystemExit) as ctx:
                    run_all.run()
            data = json.loads((Path(td) / "run_all_result.json").read_text(encoding="utf-8"))
        return ctx.exception.code, data

    def _assert_no_data(self, meta, reason_prefix):
        code, data = self._run(meta)
        self.assertEqual(code, 2, "fail-closed 必须以 exit 2 结束")
        self.assertEqual(data["status"], "no_data")
        self.assertEqual(data["data_freshness"]["status"], "no_data")
        self.assertTrue(data["data_freshness"]["reason"].startswith(reason_prefix))
        self.assertFalse(data["sentiment"]["strategies_on"], "数据不可用时不得放行策略")
        self.assertEqual(data["sentiment"]["phase"], "未知")

    def test_stale_pool_run_exits_2(self):
        self._assert_no_data({"requested": "20261218", "qdate": "20261217",
                              "fetch_ok": True, "raw_count": 10,
                              "status": "no_data",
                              "reason": "stale_pool: qdate=20261217 != 请求日 20261218"},
                             "stale_pool")

    def test_empty_pool_run_exits_2(self):
        self._assert_no_data({"requested": "20261218", "qdate": "20261218",
                              "fetch_ok": True, "raw_count": 0,
                              "status": "no_data", "reason": "empty_pool: 涨停池 0 只"},
                             "empty_pool")

    def test_non_trading_day_run_exits_2(self):
        self._assert_no_data({"requested": "20261220", "qdate": "20261218",
                              "fetch_ok": True, "raw_count": 10,
                              "status": "no_data",
                              "reason": "non_trading_day: 请求日不是交易日"},
                             "non_trading_day")


FAKE_RUN_ALL = """\
import os, shutil, sys
shutil.copy('fixture_result.json', 'run_all_result.json')
sys.exit(int(os.environ.get('FAKE_EXIT', '0')))
"""

FAKE_BACKTEST = """\
import sys
with open('backtest_calls.log', 'a', encoding='utf-8') as f:
    f.write(' '.join(sys.argv[1:]) + '\\n')
"""

DEPLOY_OK = "#!/bin/bash\ntouch deployed.marker\nprintf '%s\\n' '{\"ok\":true}'\n"


class StartShFreshnessGateTest(unittest.TestCase):
    """start.sh 的 data_freshness 闸门: 三类不可用结果都不得发布."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        shutil.copy(ROOT / "start.sh", self.root / "start.sh")
        shutil.copy(ROOT / "strategy_manifest.json", self.root / "strategy_manifest.json")
        shutil.copytree(ROOT / "tools", self.root / "tools")
        (self.root / "pages").mkdir()
        shutil.copy(ROOT / "pages" / "index.html", self.root / "pages" / "index.html")
        (self.root / "run_all.py").write_text(FAKE_RUN_ALL, encoding="utf-8")
        (self.root / "backtest.py").write_text(FAKE_BACKTEST, encoding="utf-8")
        self.cli = self.root / "deploy_ok.sh"
        self.cli.write_text(DEPLOY_OK, encoding="utf-8")
        self.cli.chmod(0o755)

    def tearDown(self):
        self._tmp.cleanup()

    def _fixture(self, status, fresh_status, reason, drop_status=False, drop_fresh_status=False):
        manifest = json.loads((ROOT / "strategy_manifest.json").read_text(encoding="utf-8"))
        doc = {
            "date": datetime.now().strftime("%Y%m%d"),
            "time": "2026-12-20 15:05:00",
            "status": status,
            "data_freshness": {"status": fresh_status, "reason": reason},
            "sentiment": {"phase": "未知" if status != "ok" else "震荡期",
                          "blow_up_true_rate": 0 if status != "ok" else 63.0,
                          "max_lianban": 0 if status != "ok" else 4,
                          "strategies_on": status == "ok"},
            "hot_boards": {"session": "preview", "bull_start_top5": []},
        }
        if drop_status:
            doc.pop("status")
        if drop_fresh_status:
            doc["data_freshness"].pop("status")
        for s in manifest["strategies"]:
            doc[s["key"]] = []
        (self.root / "fixture_result.json").write_text(
            json.dumps(doc, ensure_ascii=False), encoding="utf-8")

    def _run(self, fake_exit, mode="--intraday"):
        env = dict(os.environ)
        env["BANBAN_DEPLOY_CLI"] = str(self.cli)
        env["FAKE_EXIT"] = str(fake_exit)
        argv = ["bash", str(self.root / "start.sh")] + ([mode] if mode else [])
        return subprocess.run(
            argv, cwd=str(self.root), env=env, capture_output=True, text=True, timeout=120,
        )

    def _assert_blocked(self, status, fresh_status, reason):
        self._fixture(status, fresh_status, reason)
        proc = self._run(2)
        out = proc.stdout + proc.stderr
        self.assertNotEqual(proc.returncode, 0, out)
        self.assertFalse((self.root / "pages" / "run_all_result.json").exists(),
                         "闸门未过不得复制页面产物")
        self.assertFalse((self.root / "deployed.marker").exists(), "闸门未过不得调用部署 CLI")

    def test_stale_pool_not_deployed(self):
        self._assert_blocked("no_data", "no_data",
                             "stale_pool: qdate=20261217 != 请求日 20261218")

    def test_empty_pool_not_deployed(self):
        self._assert_blocked("no_data", "no_data", "empty_pool: 涨停池 0 只")

    def test_non_trading_day_not_deployed(self):
        self._assert_blocked("no_data", "no_data", "non_trading_day: 请求日不是交易日")

    def test_start_sh_gate_blocks_no_data_even_if_run_all_exits_zero(self):
        """防御性: 即使 run_all 退出 0, 只要 data_freshness=no_data 就拒绝部署."""
        self._fixture("no_data", "no_data", "stale_pool: qdate=20261217")
        proc = self._run(0)
        out = proc.stdout + proc.stderr
        self.assertNotEqual(proc.returncode, 0, out)
        self.assertIn("数据新鲜度闸门未通过", out)
        self.assertFalse((self.root / "deployed.marker").exists())

    def test_missing_top_status_field_blocked(self):
        """顶层 status 缺失时不得因字段左移把 data_freshness.status=ok 当成 RSTATUS=ok."""
        self._fixture("ok", "ok", "", drop_status=True)
        proc = self._run(0)
        out = proc.stdout + proc.stderr
        self.assertNotEqual(proc.returncode, 0, out)
        self.assertIn("数据新鲜度闸门未通过", out)
        self.assertFalse((self.root / "deployed.marker").exists())

    def test_missing_freshness_status_blocked(self):
        """data_freshness.status 缺失/为空时同样按不通过处理."""
        self._fixture("ok", "ok", "", drop_fresh_status=True)
        proc = self._run(0)
        out = proc.stdout + proc.stderr
        self.assertNotEqual(proc.returncode, 0, out)
        self.assertIn("数据新鲜度闸门未通过", out)
        self.assertFalse((self.root / "deployed.marker").exists())

    def test_full_mode_no_data_does_not_archive(self):
        """no_data 且 run_all 退出 0 时, 归档/回测必须被闸门挡在前面, 不得写 history."""
        self._fixture("no_data", "no_data", "empty_pool: 涨停池 0 只")
        proc = self._run(0, mode=None)  # 默认 full 链路
        out = proc.stdout + proc.stderr
        self.assertNotEqual(proc.returncode, 0, out)
        self.assertFalse((self.root / "backtest_calls.log").exists(),
                         "闸门未过不得调用 backtest.py --archive/--backfill/--stats/--weight")
        self.assertFalse((self.root / "deployed.marker").exists())

    def test_fresh_ok_still_deploys(self):
        """正向对照: status=ok + data_freshness=ok 时闸门放行, 不被误拦."""
        self._fixture("ok", "ok", "")
        proc = self._run(0)
        out = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 0, out)
        self.assertIn("数据新鲜度校验通过", out)
        self.assertTrue((self.root / "pages" / "run_all_result.json").exists())
        self.assertTrue((self.root / "deployed.marker").exists())


if __name__ == "__main__":
    unittest.main()
