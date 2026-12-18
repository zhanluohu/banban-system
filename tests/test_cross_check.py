"""tools/cross_check.py 旁路自检回归 (离线, 不联网).

覆盖:
  - audit: 正常 exit 0 / 异常 exit 1 / 读不到文件 exit 2
  - audit 字段类型: reasons 非 list / suggest_pos_pct 非数值 / r20·r60 类型与缺失
  - audit 口径对账: r20·r60 与 reasons 文本涨幅一致 / null 视为未知不报警
  - audit 池核对: 代码不在快照 → 异常; 无快照 → 跳过且不算异常; 显式快照缺失 → exit 2
  - audit 公式: s11 plan 档位价/止损价/仓位/止盈幅度
  - audit --write: cross_check 字段契约 (ok/checked/issues/items≤20) 且不改其他字段
  - start.sh 接线: 调用行必须在 run_all.py 之后、部署之前, 且带 `|| true` 不拦部署
  - 页面: 读 d.cross_check, 0 异常用绿标(自检通过 N 项), 有异常才用红标并列前 3 条
"""
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools" / "cross_check.py"
START_SH = ROOT / "start.sh"
PAGE = ROOT / "pages" / "index.html"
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


class WriteModeTest(_TempMixin, unittest.TestCase):
    """--write: 只补顶层 cross_check, 其余字段原样保留."""

    def _audit_write(self, doc, pool_codes=None):
        path = self._write_json(doc)
        args = [sys.executable, str(TOOL), "audit", "--file", str(path), "--write"]
        args += ["--pool-days", "0"] if pool_codes is None else ["--pool", str(self._write_pool(pool_codes))]
        proc = subprocess.run(args, cwd=ROOT, capture_output=True, text=True)
        with open(path, encoding="utf-8") as f:
            written = json.load(f)
        return proc, written

    def test_clean_writes_ok_block(self):
        doc = _doc(s1_chase_next_day=[_row("600001"), _row("600002")])
        proc, written = self._audit_write(doc, pool_codes=["600001", "600002"])
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        block = written["cross_check"]
        self.assertEqual(block, {"ok": True, "checked": 2, "issues": 0, "items": []})
        # 既有字段原样保留 (只多一个 cross_check)
        self.assertEqual({k: v for k, v in written.items() if k != "cross_check"}, doc)

    def test_anomalies_write_items_capped_20(self):
        rows = [_row(f"6001{i:02d}", reasons="换手8%") for i in range(25)]
        doc = _doc(s1_chase_next_day=rows)
        proc, written = self._audit_write(doc, pool_codes=None)
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        block = written["cross_check"]
        self.assertFalse(block["ok"])
        self.assertEqual(block["checked"], 25)
        self.assertEqual(block["issues"], 25)
        self.assertEqual(len(block["items"]), 20, "items 最多保留 20 条")
        item = block["items"][0]
        self.assertEqual(set(item), {"strategy", "code", "name", "kind", "actual"})
        self.assertEqual(item["strategy"], "s1_chase_next_day")
        self.assertEqual(item["name"], "测试股份")
        self.assertEqual(item["kind"], "reasons类型")

    def test_write_keeps_other_fields_and_is_json_loadable(self):
        doc = _doc(s3_eod_buy=[_row("600003", r20=31.58, reasons=["20日涨幅 +30.00%"])])
        proc, written = self._audit_write(doc, pool_codes=["600003"])
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("已写入 cross_check", proc.stdout)
        self.assertEqual(written["date"], "20261218")
        self.assertEqual(written["s3_eod_buy"][0]["code"], "600003")
        self.assertEqual(written["cross_check"]["issues"], 1)

    def test_write_failure_on_unreadable_file(self):
        target = ROOT / "no_such_result.json"
        proc = subprocess.run(
            [sys.executable, str(TOOL), "audit", "--file", str(target), "--write"],
            cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)


class PoolParsingTest(unittest.TestCase):
    def test_all_snapshot_shapes(self):
        self.assertEqual(cc._codes_from_obj({"pool": [{"c": "600001"}]}), {"600001"})
        self.assertEqual(cc._codes_from_obj({"data": {"pool": [{"c": "600002"}]}}), {"600002"})
        self.assertEqual(cc._codes_from_obj(["600003", "600004", "bad"]),
                         {"600003", "600004"})
        self.assertEqual(cc._codes_from_obj({"zt_excluded_codes": ["600005"]}), {"600005"})


class StartShHookTest(unittest.TestCase):
    """start.sh 接线: 只报不拦, 位置在 run_all.py 之后、部署之前."""

    def setUp(self):
        self.lines = START_SH.read_text(encoding="utf-8").splitlines()
        self.idx = next((i for i, line in enumerate(self.lines)
                         if "tools/cross_check.py audit" in line), None)

    def test_hook_line_exists(self):
        self.assertIsNotNone(self.idx, "start.sh 缺少 tools/cross_check.py audit 调用")

    def test_hook_wrapped_with_true(self):
        """自检失败绝不允许阻断部署: 该行必须带 || true."""
        line = self.lines[self.idx]
        self.assertIn("|| true", line)
        self.assertNotIn("exit", line)

    def test_hook_runs_after_run_all_and_before_deploy(self):
        run_idx = next(i for i, line in enumerate(self.lines)
                       if line.strip() == "python3 run_all.py")
        deploy_idx = next(i for i, line in enumerate(self.lines)
                          if line.strip() == "cp run_all_result.json pages/")
        self.assertLess(run_idx, self.idx)
        self.assertLess(self.idx, deploy_idx)

    def test_hook_writes_cross_check_field(self):
        self.assertIn("--write", self.lines[self.idx])


class PageIntegrationTest(unittest.TestCase):
    """页面读 d.cross_check: 0 异常绿标, 有异常红标 + 前 3 条."""

    def setUp(self):
        self.src = PAGE.read_text(encoding="utf-8")
        self.body = self.src.split("function renderCrossCheck(cc){", 1)[1].split(
            "function renderSector", 1)[0]

    def test_page_reads_field_and_has_bar(self):
        self.assertIn('id="cc_bar"', self.src)
        self.assertIn("renderCrossCheck(d.cross_check)", self.src)
        self.assertIn("function renderCrossCheck(cc){", self.src)

    def test_clean_state_shows_pass_without_red(self):
        clean = self.body.split("} else {", 1)[0]
        self.assertIn("自检通过（", clean)
        self.assertIn('class="on"', clean)
        self.assertNotIn('class="off"', clean, "0 异常时不得出现红标")

    def test_issue_state_shows_count_and_top3(self):
        bad = self.body.split("} else {", 1)[1]
        self.assertIn("项异常", bad)
        self.assertIn('class="off"', bad)
        self.assertIn("items.slice(0,3)", bad)

    def test_old_snapshot_without_field_hides_bar(self):
        self.assertIn("box.style.display = 'none'", self.body)

    def test_rendered_fields_are_escaped(self):
        self.assertIn("esc(row.strategy", self.body)
        self.assertIn("esc(row.actual", self.body)

    def test_no_hardcoded_stock_code_in_bar(self):
        """页面自检闸门同口径: 新增区块不得引入硬编码 6 位股票代码."""
        self.assertIsNone(re.search(r'"cd">\d{6}<', self.src))


if __name__ == "__main__":
    unittest.main()
