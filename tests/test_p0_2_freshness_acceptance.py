"""P0-2 数据新鲜度硬闸门 — 独立验收用例 (回归测试工程师, 2026-12-20).

与产出方 tests/test_data_freshness_gate.py 不共用数据/断言:
  · 涨停池用 2026-12-18 真实接口快照 (tests/fixtures/p0_2_zt_pool_20261218.json),
    不手写假行情行; 走真实的 fetch_push2ex_pool 分页 + 主板/市值过滤
  · run() 层冻结系统时钟后调用真实 run_all.run(), 不绕过 scan_today_limit_up
  · start.sh 层独立实现假 run_all/backtest/部署 CLI, 断言退出码 + 产物 + 是否调用部署

验收口径 (任务书第 1~3 条):
  1) 滞后池 / 空池 / 非交易日 → exit 非 0 或 status=no_data, 且不复制 pages 副本、不调部署 CLI
  2) 正常数据 (2026-12-18 快照当作当日池) → exit 0, 正常路径可用
  3) run_all 退出 0 但 status=no_data → start.sh 必须拦住
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time as _real_time
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import run_all  # noqa: E402

SNAPSHOT_FILE = ROOT / "tests" / "fixtures" / "p0_2_zt_pool_20261218.json"
SNAPSHOT_RAW = SNAPSHOT_FILE.read_text(encoding="utf-8")
# 快照口径: 2026-12-18 全市场涨停 50 只, 过主板+市值≤100亿后 39 只
SNAPSHOT_ROWS = 39


def empty_payload(qdate):
    return json.dumps({"rc": 0, "data": {"tc": 0, "qdate": qdate, "pool": []}})


def qdate_missing_payload():
    snap = json.loads(SNAPSHOT_RAW)
    data = dict(snap["data"])
    data["qdate"] = ""
    return json.dumps({"rc": 0, "data": data})


def zt_stub(payload_for_date):
    """只应答 ZT 池 URL, 其他接口一律空串 (降级路径), payload_for_date(date_str) 决定返回."""
    def _http_get(url, headers=None, timeout=15, max_retries=2):
        if "getTopicZTPool" not in url:
            return ""
        date = url.split("date=", 1)[1].split("&", 1)[0] if "date=" in url else ""
        return payload_for_date(date)
    return _http_get


class FrozenTime:
    """把 run_all 里的 time 冻结到指定时刻, 其余函数透传给真 time."""

    def __init__(self, moment):
        self._moment = moment

    def strftime(self, fmt, *args):
        return _real_time.strftime(fmt, *args) if args else self._moment.strftime(fmt)

    def strptime(self, *args):
        return _real_time.strptime(*args)

    def localtime(self, *args):
        return _real_time.localtime(*args)

    def mktime(self, *args):
        return _real_time.mktime(*args)

    def time(self):
        return self._moment.timestamp()

    def sleep(self, _seconds):
        return None


class ScanLayerGateTest(unittest.TestCase):
    """scan_today_limit_up: 真实快照 + 真实分页/过滤, 三种不可用场景必须无票."""

    def _scan(self, requested, payload):
        with mock.patch.object(run_all, "http_get", side_effect=zt_stub(lambda _d: payload)):
            return run_all.scan_today_limit_up(requested, with_meta=True)

    def test_real_20261218_snapshot_passes(self):
        rows, meta = self._scan("20261218", SNAPSHOT_RAW)
        self.assertEqual(meta["status"], "ok", meta)
        self.assertEqual(meta["qdate"], "20261218")
        self.assertEqual(meta["raw_count"], 50)
        self.assertEqual(len(rows), SNAPSHOT_ROWS)

    def test_stale_pool_no_rows(self):
        rows, meta = self._scan("20261221", SNAPSHOT_RAW)  # 快照 qdate=20261218
        self.assertEqual(meta["status"], "no_data")
        self.assertTrue(meta["reason"].startswith("stale_pool"), meta["reason"])
        self.assertEqual(rows, [])

    def test_empty_pool_no_rows(self):
        rows, meta = self._scan("20261221", empty_payload("20261221"))
        self.assertEqual(meta["status"], "no_data")
        self.assertTrue(meta["reason"].startswith("empty_pool"), meta["reason"])
        self.assertEqual(rows, [])

    def test_non_trading_day_no_rows(self):
        """2026-12-20 是周日: 即使源给了上一交易日快照也不得放行."""
        rows, meta = self._scan("20261220", SNAPSHOT_RAW)
        self.assertEqual(meta["status"], "no_data")
        self.assertTrue(meta["reason"].startswith("non_trading_day"), meta["reason"])
        self.assertEqual(rows, [])

    def test_fetch_failed_no_rows(self):
        rows, meta = self._scan("20261221", None)  # http_get 返回空串 → 池接口失败
        self.assertEqual(meta["status"], "no_data")
        self.assertTrue(meta["reason"].startswith("fetch_failed"), meta["reason"])
        self.assertEqual(rows, [])

    def test_qdate_missing_no_rows(self):
        rows, meta = self._scan("20261221", qdate_missing_payload())
        self.assertEqual(meta["status"], "no_data")
        self.assertTrue(meta["reason"].startswith("qdate_missing"), meta["reason"])
        self.assertEqual(rows, [])


class RunLayerGateTest(unittest.TestCase):
    """真实 run_all.run(): 冻结时钟 + 快照喂 ZT 池, 校验退出码/落盘 JSON."""

    def _run(self, moment, payload_for_date, argv_date=None):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        fake_self = Path(tmp.name) / "run_all.py"
        fake_self.write_text("", encoding="utf-8")
        argv = ["run_all.py"] + ([argv_date] if argv_date else [])
        with mock.patch.object(run_all, "__file__", str(fake_self)), \
                mock.patch.object(run_all, "time", FrozenTime(moment)), \
                mock.patch.object(run_all, "http_get",
                                  side_effect=zt_stub(payload_for_date)), \
                mock.patch.object(sys, "argv", argv):
            try:
                run_all.run()
                code = 0
            except SystemExit as exc:
                code = exc.code
        out = Path(tmp.name) / "run_all_result.json"
        data = json.loads(out.read_text(encoding="utf-8")) if out.exists() else None
        return code, data

    def test_fresh_snapshot_normal_path_exit_0(self):
        """验收第 2 条: 2026-12-18 快照当作当日池 → exit 0, 正常结果可落盘."""
        code, data = self._run(datetime(2026, 12, 18, 15, 5, 0),
                               lambda _d: SNAPSHOT_RAW)
        self.assertEqual(code, 0, data)
        self.assertIsNotNone(data)
        self.assertEqual(data["date"], "20261218")
        self.assertEqual(data["status"], "ok")
        self.assertEqual(data["data_freshness"]["status"], "ok")
        self.assertEqual(sorted(data["counts"]), sorted(run_all.STRATEGY_JSON_KEYS))
        for key in run_all.STRATEGY_JSON_KEYS:
            self.assertIsInstance(data[key], list, key)

    def test_each_no_data_case_exits_2_without_candidates(self):
        """验收第 1 条: 三类不可用都必须 exit 2, status=no_data, 且策略 0 候选."""
        cases = [
            ("stale_pool", datetime(2026, 12, 21, 15, 5, 0), lambda _d: SNAPSHOT_RAW),
            ("empty_pool", datetime(2026, 12, 21, 15, 5, 0),
             lambda d: empty_payload(d)),
            ("non_trading_day", datetime(2026, 12, 20, 15, 5, 0),
             lambda _d: SNAPSHOT_RAW),
        ]
        for expected, moment, payload in cases:
            with self.subTest(reason=expected):
                code, data = self._run(moment, payload)
                self.assertEqual(code, 2, f"{expected}: fail-closed 必须 exit 2")
                self.assertIsNotNone(data)
                self.assertEqual(data["status"], "no_data")
                self.assertEqual(data["data_freshness"]["status"], "no_data")
                self.assertTrue(data["data_freshness"]["reason"].startswith(expected),
                                data["data_freshness"]["reason"])
                self.assertFalse(data["sentiment"]["strategies_on"])
                self.assertEqual(data["sentiment"]["phase"], "未知")
                for key in run_all.STRATEGY_JSON_KEYS:
                    self.assertEqual(data[key], [], f"{expected}: {key} 必须为空")
                self.assertEqual(set(data["counts"].values()), {0})

    def test_argv_date_does_not_bypass_gate(self):
        """保留项: 闸门以系统日为准, 传 argv 历史日期也不能绕过非交易日拦截."""
        code, data = self._run(datetime(2026, 12, 20, 15, 5, 0),
                               lambda _d: SNAPSHOT_RAW, argv_date="20261218")
        self.assertEqual(code, 2, data)
        self.assertEqual(data["status"], "no_data")
        self.assertTrue(data["data_freshness"]["reason"].startswith("non_trading_day"))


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

DEPLOY_CLI = """\
#!/bin/bash
touch deployed.marker
printf '%s\\n' '{"ok":true}'
"""


class StartShGateTest(unittest.TestCase):
    """start.sh 层: 临时目录里替换 run_all/backtest/部署 CLI, 只看可观测产物."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        shutil.copy(ROOT / "start.sh", self.root / "start.sh")
        shutil.copy(ROOT / "strategy_manifest.json", self.root / "strategy_manifest.json")
        shutil.copytree(ROOT / "tools", self.root / "tools")
        (self.root / "pages").mkdir()
        shutil.copy(ROOT / "pages" / "index.html", self.root / "pages" / "index.html")
        (self.root / "run_all.py").write_text(FAKE_RUN_ALL, encoding="utf-8")
        (self.root / "backtest.py").write_text(FAKE_BACKTEST, encoding="utf-8")
        self.cli = self.root / "deploy_ok.sh"
        self.cli.write_text(DEPLOY_CLI, encoding="utf-8")
        self.cli.chmod(0o755)

    def _write_result(self, status, fresh_status, reason, date=None, drop_status=False):
        manifest = json.loads((ROOT / "strategy_manifest.json").read_text(encoding="utf-8"))
        doc = {
            "date": date or datetime.now().strftime("%Y%m%d"),
            "time": "2026-12-20 15:05:00",
            "status": status,
            "data_freshness": {"status": fresh_status, "reason": reason},
            "sentiment": {"phase": "未知" if status != "ok" else "分歧期",
                          "blow_up_true_rate": 0 if status != "ok" else 66.0,
                          "max_lianban": 0 if status != "ok" else 3,
                          "strategies_on": status == "ok"},
            "hot_boards": {"session": "preview", "bull_start_top5": []},
        }
        if drop_status:
            doc.pop("status")
        for s in manifest["strategies"]:
            doc[s["key"]] = []
        (self.root / "fixture_result.json").write_text(
            json.dumps(doc, ensure_ascii=False), encoding="utf-8")

    def _start(self, fake_exit, mode="--intraday"):
        env = dict(os.environ)
        env["BANBAN_DEPLOY_CLI"] = str(self.cli)
        env["FAKE_EXIT"] = str(fake_exit)
        argv = ["bash", str(self.root / "start.sh")] + ([mode] if mode else [])
        return subprocess.run(
            argv, cwd=str(self.root), env=env, capture_output=True, text=True, timeout=120,
        )

    def _assert_blocked(self, fake_exit, mode="--intraday"):
        proc = self._start(fake_exit, mode)
        out = proc.stdout + proc.stderr
        self.assertNotEqual(proc.returncode, 0, out)
        self.assertFalse((self.root / "pages" / "run_all_result.json").exists(),
                         "闸门未过不得复制页面副本")
        self.assertFalse((self.root / "deployed.marker").exists(),
                         "闸门未过不得调用部署 CLI")
        return out

    def test_stale_pool_run_all_exit2_blocks(self):
        self._write_result("no_data", "no_data", "stale_pool: qdate=20261218 != 请求日 20261221")
        self._assert_blocked(fake_exit=2)

    def test_empty_pool_run_all_exit2_blocks(self):
        self._write_result("no_data", "no_data", "empty_pool: 涨停池 0 只")
        self._assert_blocked(fake_exit=2)

    def test_non_trading_day_run_all_exit2_blocks(self):
        self._write_result("no_data", "no_data", "non_trading_day: 请求日不是交易日")
        self._assert_blocked(fake_exit=2)

    def test_exit0_but_status_no_data_still_blocked(self):
        """验收第 3 条: run_all 退出 0 但 status=no_data → start.sh 自己必须拦住."""
        self._write_result("no_data", "no_data", "empty_pool: 涨停池 0 只")
        out = self._assert_blocked(fake_exit=0)
        self.assertIn("数据新鲜度闸门未通过", out)
        self.assertIn("status=no_data", out)

    def test_exit0_status_ok_but_freshness_no_data_blocked(self):
        """防御性: 顶层 status=ok 但 data_freshness=no_data (不一致) 也必须拦."""
        self._write_result("ok", "no_data", "stale_pool: qdate=20261218")
        self._assert_blocked(fake_exit=0)

    @unittest.expectedFailure
    def test_exit0_missing_status_field_blocked(self):
        """旧快照没有 status 字段 → 应 fail-closed 拒绝部署.

        已知缺陷 (复核-P0-2-20261220.md §缺陷 1): start.sh:81-84 用空格拼 GATE 再 read,
        空 status 字段会被 bash read 当连续空白吞掉, 后面的 data_freshness/reason 左移,
        结果 RSTATUS 拿到 "ok" → 闸门放行。修复后此用例会 XPASS, 届时去掉 expectedFailure。
        """
        self._write_result("ok", "ok", "", drop_status=True)
        self._assert_blocked(fake_exit=0)

    def test_fresh_ok_deploys(self):
        """正向对照: 当日 + status=ok + freshness=ok 必须放行并真的调部署 CLI."""
        self._write_result("ok", "ok", "")
        proc = self._start(fake_exit=0)
        out = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 0, out)
        self.assertIn("数据新鲜度校验通过", out)
        self.assertTrue((self.root / "pages" / "run_all_result.json").exists())
        self.assertTrue((self.root / "deployed.marker").exists())

    def test_run_all_nonzero_exit_aborts_before_archive(self):
        """run_all 非 0 → full 模式也不得进入归档/部署 (set -e 生效)."""
        self._write_result("ok", "ok", "")
        proc = self._start(fake_exit=2, mode=None)  # full 模式 (默认链路)
        out = proc.stdout + proc.stderr
        self.assertNotEqual(proc.returncode, 0, out)
        self.assertFalse((self.root / "backtest_calls.log").exists(),
                         "run_all 失败后不得再跑归档/回测")
        self.assertFalse((self.root / "deployed.marker").exists())


if __name__ == "__main__":
    unittest.main()
