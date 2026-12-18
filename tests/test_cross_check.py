"""tools/cross_check.py 旁路交叉核对回归 (离线, 不联网).

覆盖:
  - audit: 正常 exit 0 / 异常 exit 1 / 读不到文件 exit 2
  - audit 字段类型: reasons 非 list / suggest_pos_pct 非数值 / r20·r60 类型与缺失
  - audit 口径对账: r20·r60 与 reasons 文本涨幅一致 / null 视为未知不报警
  - audit 池核对: 代码不在快照 → 异常; 无快照 → 跳过且不算异常
  - audit 公式: s11 plan 档位价/止损价/仓位/止盈幅度
  - vote: 注入假客户端验证 ≥2 票入选、1 票淘汰、三家全错不产出、缺 Key exit 2、Key 不打印
"""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools" / "cross_check.py"
MANIFEST = ROOT / "strategy_manifest.json"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import cross_check as cc  # noqa: E402
import run_all  # noqa: E402


def _doc(**overrides):
    """最小可用结果文件: manifest 里每个策略键都给空列表, 再按用例覆盖."""
    doc = {"date": "20261218", "time": "2026-12-18 15:05:00",
           "sentiment": {}, "hot_boards": {}}
    for key in cc.load_manifest_keys():
        doc[key] = []
    doc.update(overrides)
    return doc


def _row(code="600001", **overrides):
    row = {"code": code, "name": "测试股份", "score": 60,
           "reasons": ["换手8%"], "r20": 5.0, "r60": -3.0}
    row.update(overrides)
    return row


class _TempMixin:
    def _write_json(self, payload, suffix=".json"):
        tmp = tempfile.NamedTemporaryFile("w", suffix=suffix, delete=False, encoding="utf-8")
        with tmp as f:
            json.dump(payload, f, ensure_ascii=False)
        self.addCleanup(Path(tmp.name).unlink)
        return Path(tmp.name)

    def _write_pool(self, codes):
        return self._write_json({"pool": [{"c": code} for code in codes]})


class AuditCliTest(_TempMixin, unittest.TestCase):
    """audit 走真实 CLI (subprocess), 锁退出码与异常清单文案."""

    def _run(self, doc, pool_codes=None, extra=()):
        path = self._write_json(doc)
        args = [sys.executable, str(TOOL), "audit", "--file", str(path), *extra]
        if pool_codes is None:
            args += ["--pool-days", "0"]      # 关掉自动发现, 让用例不依赖 .cache
        else:
            args += ["--pool", str(self._write_pool(pool_codes))]
        return subprocess.run(args, cwd=ROOT, capture_output=True, text=True)

    def test_clean_result_exits_0(self):
        doc = _doc(s1_chase_next_day=[_row("600001"), _row("600002")])
        proc = self._run(doc, pool_codes=["600001", "600002"])
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("✅ 无异常 (0 处)", proc.stdout)
        # 正常项不打印: 只有表头/摘要, 没有代码行
        self.assertNotIn("600001", proc.stdout)

    def test_reasons_not_list_is_anomaly(self):
        doc = _doc(s1_chase_next_day=[_row("600001", reasons="换手8%")])
        proc = self._run(doc, pool_codes=["600001"])
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("s1_chase_next_day", proc.stdout)
        self.assertIn("600001", proc.stdout)
        self.assertIn("reasons类型", proc.stdout)
        self.assertIn("'换手8%'", proc.stdout)
        self.assertIn("共 1 处异常", proc.stdout)

    def test_suggest_pos_pct_must_be_number(self):
        doc = _doc(s3_eod_buy=[_row("600003", suggest_pos_pct="6.0")])
        proc = self._run(doc, pool_codes=["600003"])
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("suggest_pos_pct类型", proc.stdout)
        self.assertIn("'6.0'", proc.stdout)

    def test_r20_type_missing_and_text_mismatch(self):
        doc = _doc(
            s3_eod_buy=[_row("600004", r20="31.58", reasons=["20日涨幅 +31.58%"])],
            s5_two_board_relay=[_row("600005", r20=31.58, reasons=["20日涨幅 +30.00%"])],
            s6_dragon_pullback=[_row("600006", r60=None)],
        )
        proc = self._run(doc, pool_codes=["600004", "600005", "600006"])
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("r20类型", proc.stdout)
        self.assertIn("r20与reasons不一致", proc.stdout)
        self.assertIn("600005", proc.stdout)
        # r60=null 是「日K缺失·未知」的既定语义, 不报警
        self.assertNotIn("600006", proc.stdout)

    def test_r60_missing_field(self):
        row = _row("600007")
        row.pop("r60")
        proc = self._run(_doc(s8_prev_day_setup=[row]), pool_codes=["600007"])
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("r60缺失", proc.stdout)

    def test_code_not_in_pool_snapshot(self):
        doc = _doc(s1_chase_next_day=[_row("600008")])
        proc = self._run(doc, pool_codes=["600099"])
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("代码不在池快照", proc.stdout)
        self.assertIn("未命中", proc.stdout)

    def test_pool_skip_without_snapshot_is_not_anomaly(self):
        doc = _doc(s1_chase_next_day=[_row("600010")])
        proc = self._run(doc, pool_codes=None)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("跳过代码存在性核对", proc.stdout)
        self.assertIn("✅ 无异常", proc.stdout)

    def test_plan_formula_passes_and_fails(self):
        plan = run_all.s11_build_plan(10.0, limit_up=11.0, limit_down=9.0, p0_date="20261217")
        ok_doc = _doc(s11_pre_ambush=[_row("600011", plan=plan)])
        proc = self._run(ok_doc, pool_codes=["600011"])
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

        broken = json.loads(json.dumps(plan))
        broken["stops"]["L1"] = broken["stops"]["L1"] + 0.5
        bad_doc = _doc(s11_pre_ambush=[_row("600011", plan=broken)])
        proc = self._run(bad_doc, pool_codes=["600011"])
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("plan.stops与公式不一致", proc.stdout)
        self.assertIn("L1", proc.stdout)

    def test_unreadable_file_exits_2(self):
        proc = subprocess.run(
            [sys.executable, str(TOOL), "audit", "--file", str(ROOT / "no_such_result.json")],
            cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertIn("无法读取", proc.stdout)

    def test_explicit_pool_missing_exits_2(self):
        """显式指定的池快照不存在时不许静默跳过核对."""
        doc = _doc(s1_chase_next_day=[_row("600001")])
        proc = self._run(doc, extra=["--pool", str(ROOT / "no_such_pool.json")])
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertIn("池快照文件不存在", proc.stdout)


    def test_real_result_json_audits_clean_offline(self):
        """今日产物本身必须能离线跑通 (池核对关掉, 不依赖 .cache)."""
        proc = subprocess.run(
            [sys.executable, str(TOOL), "audit",
             "--file", str(ROOT / "run_all_result.json"), "--pool-days", "0"],
            cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("✅ 无异常", proc.stdout)


class PoolParsingTest(unittest.TestCase):
    def test_all_snapshot_shapes(self):
        self.assertEqual(cc._codes_from_obj({"pool": [{"c": "600001"}]}), {"600001"})
        self.assertEqual(cc._codes_from_obj({"data": {"pool": [{"c": "600002"}]}}), {"600002"})
        self.assertEqual(cc._codes_from_obj(["600003", "600004", "bad"]),
                         {"600003", "600004"})
        self.assertEqual(cc._codes_from_obj({"zt_excluded_codes": ["600005"]}), {"600005"})


class VoteTest(_TempMixin, unittest.TestCase):
    """vote 用注入的假客户端, 全程不联网."""

    def setUp(self):
        cc._SECRETS.clear()

    def _vote(self, clients, doc=None, extra=(), pool_codes=None):
        doc = doc or _doc(s1_chase_next_day=[
            _row("600001", name="甲股"), _row("600002", name="乙股"), _row("600003", name="丙股")])
        path = self._write_json(doc)
        if pool_codes is None:
            pool_codes = ["600001", "600002", "600003"]
        argv = ["vote", "--file", str(path), "--pool", str(self._write_pool(pool_codes)), *extra]
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = cc.main(argv, clients=clients)
        return code, buf.getvalue()

    def test_two_votes_included_one_vote_dropped(self):
        clients = {
            "deepseek": lambda prompt: '["600001","600002"]',
            "zhipu": lambda prompt: '["600001","600003"]',
            "kimi": lambda prompt: '["600003"]',
        }
        code, out = self._vote(clients)
        self.assertEqual(code, 0, out)
        self.assertIn("600001", out)
        self.assertIn("600003", out)
        self.assertIn("共识 2 只", out)
        # 600002 只有 1 票, 不进共识表
        self.assertNotIn("600002", out.split("支持模型")[-1])

    def test_min_votes_3_filters_two_vote_code(self):
        clients = {
            "deepseek": lambda prompt: '["600001"]',
            "zhipu": lambda prompt: '["600001"]',
            "kimi": lambda prompt: '["600002"]',
        }
        code, out = self._vote(clients, extra=["--min-votes", "3"])
        self.assertEqual(code, 0, out)
        self.assertIn("无 ≥3 票标的", out)

    def test_all_three_disagree_produces_nothing(self):
        clients = {
            "deepseek": lambda prompt: '["600001"]',
            "zhipu": lambda prompt: '["600002"]',
            "kimi": lambda prompt: '["600003"]',
        }
        code, out = self._vote(clients)
        self.assertEqual(code, 0, out)
        self.assertIn("无 ≥2 票标的", out)
        self.assertNotIn("支持模型", out)

    def test_all_providers_fail_exits_3(self):
        def boom(prompt):
            raise cc.ProviderError("HTTP 502 bad gateway")

        clients = {"deepseek": boom, "zhipu": boom, "kimi": boom}
        code, out = self._vote(clients)
        self.assertEqual(code, 3, out)
        self.assertIn("三家全部失败", out)
        self.assertNotIn("支持模型", out)

    def test_hallucinated_codes_ignored(self):
        clients = {
            "deepseek": lambda prompt: '["999999","600001"]',
            "zhipu": lambda prompt: "我推荐 999999 和 000000",
            "kimi": lambda prompt: '["600001"]',
        }
        code, out = self._vote(clients)
        self.assertEqual(code, 0, out)
        self.assertIn("600001", out)
        self.assertNotIn("999999", out)
        # 只回幻觉代码的那家算「没有名单内的代码」
        self.assertIn("zhipu 调用失败", out)

    def test_audit_failure_blocks_vote(self):
        called = []
        clients = {name: (lambda prompt: called.append(name) or "[]") for name in cc.PROVIDERS}
        doc = _doc(s1_chase_next_day=[_row("600001", reasons="换手8%")])
        path = self._write_json(doc)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = cc.main(["vote", "--file", str(path), "--pool-days", "0"], clients=clients)
        out = buf.getvalue()
        self.assertEqual(code, 1, out)
        self.assertIn("audit 未通过", out)
        self.assertEqual(called, [], "audit 未通过时不得调用任何模型")

    def test_min_votes_below_2_rejected_by_cli(self):
        proc = subprocess.run(
            [sys.executable, str(TOOL), "vote", "--min-votes", "1"],
            cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertIn("≥2 票", proc.stderr)

    def test_missing_key_exits_2_without_leaking(self):
        with tempfile.TemporaryDirectory() as tmp:
            old_env = os.environ.pop("BANBAN_LLM_KEYS", None)
            old_home = os.environ.get("HOME")
            os.environ["HOME"] = tmp
            try:
                doc = _doc(s1_chase_next_day=[_row("600001")])
                path = self._write_json(doc)
                pool = self._write_pool(["600001"])
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    code = cc.main(["vote", "--file", str(path), "--pool", str(pool)])
                out = buf.getvalue()
            finally:
                os.environ["HOME"] = old_home
                if old_env is not None:
                    os.environ["BANBAN_LLM_KEYS"] = old_env
        self.assertEqual(code, 2, out)
        for name in ("deepseek", "zhipu", "kimi"):
            self.assertIn(f"缺少 {name} 的 Key", out)
        self.assertIn("BANBAN_LLM_KEYS", out)
        self.assertIn("~/.banban_keys.json", out)

    def test_keys_are_redacted_in_output(self):
        secret = "sk-unit-test-SECRET-42"
        keys_json = json.dumps({
            "deepseek": secret, "zhipu": secret, "kimi": secret})
        configs, source = cc.load_provider_keys(env_value=keys_json)
        self.assertEqual(len(configs), 3)
        self.assertIn("BANBAN_LLM_KEYS", source)
        self.assertNotIn(secret, cc.redact(f"boom {secret} end"))
        self.assertEqual(cc.redact(f"boom {secret} end"), "boom *** end")

        def leaky(prompt):
            raise RuntimeError(f"auth failed for {secret}")

        code, out = self._vote({"deepseek": leaky, "zhipu": leaky, "kimi": leaky})
        self.assertEqual(code, 3, out)
        self.assertNotIn(secret, out)
        self.assertIn("***", out)


class ParseCodesTest(unittest.TestCase):
    def test_json_array_and_regex(self):
        allowed = ["600001", "600002"]
        self.assertEqual(cc.parse_codes('["600001","600002","999999"]', allowed),
                         ["600001", "600002"])
        self.assertEqual(cc.parse_codes("我选 600002 和 600001", allowed),
                         ["600002", "600001"])
        self.assertEqual(cc.parse_codes("无", allowed), [])


if __name__ == "__main__":
    unittest.main()
