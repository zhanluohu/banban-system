"""server.py /api/dashboard 的集成验收（默认跳过）.

验收线: /api/dashboard 顶层 phase == run_all_result.json 的 sentiment.phase。

为什么默认跳过:
  - 需要 Flask（仓库没有 requirements.txt，可能未安装）；
  - 起服务会先跑 run_all.py（真实网络 + 会重写 run_all_result.json），耗时且受数据源波动影响。

手动运行:
  pip3 install flask
  BANBAN_RUN_INTEGRATION=1 python3 -m unittest tests.test_dashboard_api -v
可选: BANBAN_INTEGRATION_TIMEOUT=300（默认 240 秒）
"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUN_INTEGRATION = os.environ.get("BANBAN_RUN_INTEGRATION") == "1"
TIMEOUT = int(os.environ.get("BANBAN_INTEGRATION_TIMEOUT", "240"))

try:
    import flask  # noqa: F401

    HAS_FLASK = True
except ImportError:
    HAS_FLASK = False


def _free_port():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


@unittest.skipUnless(
    RUN_INTEGRATION,
    "集成用例默认跳过；设置 BANBAN_RUN_INTEGRATION=1 且安装 Flask 后手动运行",
)
class DashboardPhaseIntegrationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not HAS_FLASK:
            raise unittest.SkipTest("Flask 未安装：pip3 install flask 后再跑集成用例")

        cls.port = _free_port()
        cls.base_url = f"http://127.0.0.1:{cls.port}"
        cls.log_path = tempfile.mktemp(prefix="banban-server-", suffix=".log")
        cls.log_file = open(cls.log_path, "w", encoding="utf-8")
        env = os.environ.copy()
        env["BANBAN_PORT"] = str(cls.port)
        env["PYTHONIOENCODING"] = "utf-8"
        cls.proc = subprocess.Popen(
            [sys.executable, "server.py"],
            cwd=str(ROOT),
            env=env,
            stdout=cls.log_file,
            stderr=subprocess.STDOUT,
        )
        try:
            cls.dashboard = cls._wait_for_dashboard()
        except Exception:
            cls.tearDownClass()
            raise

    @classmethod
    def tearDownClass(cls):
        proc = getattr(cls, "proc", None)
        if proc and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
        log_file = getattr(cls, "log_file", None)
        if log_file and not log_file.closed:
            log_file.close()
        log_path = getattr(cls, "log_path", None)
        if log_path and os.path.exists(log_path):
            os.unlink(log_path)

    @classmethod
    def _log_tail(cls, limit=3000):
        try:
            with open(cls.log_path, encoding="utf-8", errors="replace") as f:
                return f.read()[-limit:]
        except OSError:
            return "<无日志>"

    @classmethod
    def _wait_for_dashboard(cls):
        deadline = time.time() + TIMEOUT
        last = "未发出请求"
        while time.time() < deadline:
            if cls.proc.poll() is not None:
                raise AssertionError(
                    f"server.py 提前退出 code={cls.proc.returncode}\n{cls._log_tail()}"
                )
            try:
                with urllib.request.urlopen(cls.base_url + "/api/dashboard", timeout=5) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                if data.get("phase") and data.get("result"):
                    return data
                last = f"phase={data.get('phase')!r}, result={'有' if data.get('result') else '无'}"
            except Exception as exc:  # 启动期连接拒绝是正常现象
                last = f"{type(exc).__name__}: {exc}"
            time.sleep(2)
        raise unittest.SkipTest(
            f"等待 /api/dashboard 就绪超时（{TIMEOUT}s，最后一次: {last}）。"
            f"服务日志:\n{cls._log_tail()}"
        )

    def _artifact_phase(self):
        with (ROOT / "run_all_result.json").open(encoding="utf-8") as f:
            return json.load(f)["sentiment"]["phase"]

    def test_dashboard_has_core_keys(self):
        for key in ("result", "phase", "blow_up_rate", "blow_up_rate_pool", "rate_caliber",
                    "max_lb", "served_at"):
            self.assertIn(key, self.dashboard, f"/api/dashboard 缺少字段 {key}")

    def test_blow_up_rate_uses_true_caliber(self):
        """顶层 blow_up_rate 必须与 phase 同口径 (全市场真值), 池内旧值放 blow_up_rate_pool。"""
        sent = (self.dashboard.get("result") or {}).get("sentiment") or {}
        self.assertEqual(self.dashboard.get("blow_up_rate"), sent.get("blow_up_true_rate"))
        self.assertEqual(self.dashboard.get("blow_up_rate_pool"), sent.get("blow_up_rate"))
        self.assertEqual(self.dashboard.get("rate_caliber"), sent.get("rate_caliber"))

    def test_top_level_phase_matches_artifact(self):
        """验收线: 顶层 phase 必须与 run_all_result.json 的 sentiment.phase 一致。"""
        expected = self._artifact_phase()
        actual = self.dashboard.get("phase")
        self.assertEqual(
            actual,
            expected,
            "phase 不一致: /api/dashboard=%r, run_all_result.json=%r；"
            "server.light_refresh 用 ZTPool 内炸板率算 phase，run_all 用真实炸板率"
            "（含跳水），阈值边界会分叉。证据: dashboard blow_up_rate=%r max_lb=%r"
            % (actual, expected, self.dashboard.get("blow_up_rate"), self.dashboard.get("max_lb")),
        )

    def test_nested_result_phase_matches_artifact(self):
        """result 来自 full_refresh 读盘，应与 run_all_result.json 完全一致。"""
        nested = ((self.dashboard.get("result") or {}).get("sentiment") or {}).get("phase")
        self.assertEqual(nested, self._artifact_phase())
