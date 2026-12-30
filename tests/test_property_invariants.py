"""核心不变量的形式化验证 (property-based, 只用标准库).

三条核心不变量 + 一条口径补充不变量:
  INV-1 新鲜度闸门 fail-closed: data_freshness.status != ok → 不出任何结果
  INV-2 仓位上限: 单票≤6% / 总仓≤30% / 单日新开≤18% / 最多 3 只, 观察模式一律 0
  INV-3 同日同票去重: 合成组合按 (date, code) 去重后每个键只出现一次
  INV-4 口径唯一 (补充): entry_basis/return_basis 同源; 合法 T+1 出场严格晚于入场

形式化方式:
  - 有限状态空间: 穷举全部输入并断言 (枚举规模写在每个用例 docstring, 结论写在
    docs/不变量与属性测试-20261230.md);
  - 无限/连续空间 (价格、随机字符串、任意长度台账): 固定 seed 的 random 随机搜索。
找到反例即失败并打印 seed + 反例; 严禁改断言迁就实现。
"""
import contextlib
import io
import json
import random
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools"
for _p in (ROOT, TOOLS):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import run_all  # noqa: E402
import backtest_history  # noqa: E402
import backtest_synth  # noqa: E402

# 仓位上限 (唯一来源: RULES['铁律'] 第 3 条「单票≤6% 总仓≤30%」+ RULES['参数']['单日新开上限'])
TOTAL_POS_CAP = 30.0
PER_STOCK_CAP = 6.0
DAILY_NEW_CAP = float(run_all.MAX_NEW_POS_PCT)
MAX_STOCKS_CAP = 3


# ============================================================
# INV-1 新鲜度闸门 fail-closed
# ============================================================
class Invariant1FreshnessGateTest(unittest.TestCase):
    """INV-1: 任何非 ok 的数据新鲜度状态都不得产出策略结果.

    对应 lessons #7 / #51 / #94 与 P0-2 硬闸门: 空池/滞后池/非交易日/请求失败
    都必须 status=no_data + 非 0 退出, 不许拿脏数据继续算 (团队核心思想第 4 条)。
    """

    NON_OK_STATUS = ["no_data", "stale", "error", "", "unknown", "OK", "ok "]
    REASONS = [
        "stale_pool: qdate=20261217 != 请求日 20261218",
        "empty_pool: 涨停池 0 只",
        "non_trading_day: 请求日不是交易日",
        "fetch_failed: push2ex 返回空",
    ]
    COUNTS = [0, 1, 10]

    def _run(self, meta, date_str="20261218"):
        with tempfile.TemporaryDirectory() as td:
            fake = Path(td) / "run_all.py"
            fake.write_text("", encoding="utf-8")
            with mock.patch.object(run_all, "__file__", str(fake)), \
                    mock.patch.object(run_all, "scan_today_limit_up",
                                      return_value=([], meta)), \
                    mock.patch.object(sys, "argv", ["run_all.py", date_str]), \
                    contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as ctx:
                    run_all.run()
            out = Path(td) / "run_all_result.json"
            data = json.loads(out.read_text(encoding="utf-8")) if out.exists() else None
        return ctx.exception.code, data

    def test_inv1_exhaustive_status_reason_grid(self):
        """穷举 7 种非 ok 状态 × 4 种不可用原因 × 3 种池规模 = 84 例.

        结论 (2026-12-30): 全部 exit 2 + status=no_data + 0 候选, 未发现反例。
        """
        bad = []
        for status in self.NON_OK_STATUS:
            for reason in self.REASONS:
                for count in self.COUNTS:
                    meta = {"requested": "20261218", "qdate": "20261218",
                            "fetch_ok": status == "no_data", "raw_count": count,
                            "status": status, "reason": reason}
                    code, data = self._run(meta)
                    if code != 2:
                        bad.append((status, reason, count, "exit", code))
                        continue
                    if data is None:
                        bad.append((status, reason, count, "no_json"))
                        continue
                    if data.get("status") != "no_data":
                        bad.append((status, reason, count, "top_status", data.get("status")))
                    sent = data.get("sentiment") or {}
                    if sent.get("strategies_on") is not False:
                        bad.append((status, reason, count, "strategies_on", sent))
                    if sent.get("phase") != "未知":
                        bad.append((status, reason, count, "phase", sent.get("phase")))
                    if (data.get("data_freshness") or {}).get("status") == "ok":
                        # 新鲜度闸门自己必须是"非 ok" (保留原始状态码以便定位, 但不能是 ok)
                        bad.append((status, reason, count, "freshness_ok",
                                    data.get("data_freshness")))
                    for key in run_all.STRATEGY_JSON_KEYS:
                        if key not in data or data[key] != []:
                            bad.append((status, reason, count, "strategy_key", key,
                                        data.get(key)))
                    if any(v != 0 for v in (data.get("counts") or {}).values()):
                        bad.append((status, reason, count, "counts", data.get("counts")))
        self.assertEqual(bad, [], f"fail-closed 反例 {len(bad)}: {bad[:5]}")

    def test_inv1_random_meta_strings_never_leak_results(self):
        """随机 60 个非 ok status/reason 字符串: 仍必须 0 结果 (防新增状态漏判)."""
        rng = random.Random(20261230)
        alphabet = "abcdefghijklmnopqrstuvwxyz_:- 0123456789"
        bad = []
        for case in range(60):
            status = "".join(rng.choice(alphabet) for _ in range(rng.randint(1, 12)))
            if status == "ok":
                continue
            reason = "".join(rng.choice(alphabet) for _ in range(rng.randint(1, 20)))
            meta = {"requested": "20261218", "qdate": "", "fetch_ok": False,
                    "raw_count": rng.randint(0, 50), "status": status, "reason": reason}
            code, data = self._run(meta)
            if code != 2 or not data or data.get("status") != "no_data":
                bad.append((case, status, code, None if not data else data.get("status")))
            elif any(data.get(k) not in ([], 0) for k in run_all.STRATEGY_JSON_KEYS):
                bad.append((case, status, "leaked_rows"))
        self.assertEqual(bad, [], f"seed=20261230, 反例: {bad[:5]}")


# ============================================================
# INV-2 仓位上限
# ============================================================
class Invariant2PositionCapTest(unittest.TestCase):
    """INV-2: 任何 phase / 候选数 / 熔断状态下, 仓位输出不得超过系统上限.

    口径裁决 (2026-12-20): 单票≤6% / 总仓≤30% / 单日新开≤18% / 最多 3 只;
    2026-12-17 起观察模式 executable=False → 可执行仓位一律 0, phase 表只作展示。
    对应 lessons #46 (冰点 0 仓、单票 6% 封顶)、#63 (冰点期 0 仓铁律)、#79 (小样本不给权重)。
    """

    PHASES = list(run_all.POS_BY_PHASE.keys()) + ["", "未知", "随机期", "冰点"]

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.empty_hist = self._tmp.name
        self.fused_hist = str(Path(self._tmp.name) / "fused")
        Path(self.fused_hist).mkdir()
        # 连亏熔断窗口: 最近两个已回填日全部为负
        for offset, gains in ((2, [-1.2, -0.5]), (3, [-2.0])):
            from datetime import date, timedelta
            day = date.today() - timedelta(days=offset)
            (Path(self.fused_hist) / f"{day.isoformat()}.json").write_text(
                json.dumps({"date": day.strftime("%Y%m%d"),
                            "sentiment": {"phase": "震荡期"},
                            "s1": [{"code": f"6000{i:02d}", "d1_gain": g}
                                   for i, g in enumerate(gains)]},
                           ensure_ascii=False),
                encoding="utf-8")

    def _pos(self, phase, n, history):
        sent = {"phase": phase, "strategies_on": True}
        rows = [{"code": f"6000{i:02d}", "name": f"测试{i}"} for i in range(n)]
        return run_all._calc_position(sent, rows, [], [], history_path=history)

    def test_inv2_exhaustive_phase_candidate_grid(self):
        """穷举 9 个 phase × 11 种候选数 (0~10) × 2 种熔断状态 = 198 例.

        结论 (2026-12-30): 全部满足上限, 未发现反例 (观察模式下各仓位字段恒 0)。
        """
        bad = []
        for phase in self.PHASES:
            for n in range(0, 11):
                for hist in (self.empty_hist, self.fused_hist):
                    info = self._pos(phase, n, hist)
                    total = float(info["total_pos_pct"])
                    per = float(info["per_stock_pct"])
                    new = float(info["max_new_pos_pct"])
                    stocks = int(info["max_stocks"])
                    tag = (phase, n, "fused" if hist == self.fused_hist else "empty")
                    if not (0 <= total <= TOTAL_POS_CAP):
                        bad.append(tag + ("total_cap", total))
                    if not (0 <= per <= PER_STOCK_CAP):
                        bad.append(tag + ("per_stock_cap", per))
                    if not (0 <= new <= min(DAILY_NEW_CAP, total) + 1e-9):
                        bad.append(tag + ("daily_new_cap", new, total))
                    if not (0 <= stocks <= MAX_STOCKS_CAP):
                        bad.append(tag + ("max_stocks_cap", stocks))
                    if info["executable"] is False and (total or per or new or stocks):
                        bad.append(tag + ("not_executable_but_nonzero", total, per, new, stocks))
                    if total == 0 and (per or new or stocks):
                        bad.append(tag + ("zero_total_but_positions", per, new, stocks))
                    if total > 0 and stocks > 0 and per * stocks > total + 1e-9:
                        bad.append(tag + ("per_x_stocks_gt_total", per, stocks, total))
                    if abs(float(info["pos_phase_target"])
                           - float(run_all.POS_BY_PHASE.get(phase, 0))) > 1e-9:
                        bad.append(tag + ("phase_target_drift", info["pos_phase_target"]))
                    if float(info["daily_new_pos_pct"]) != new:
                        bad.append(tag + ("alias_drift", info["daily_new_pos_pct"], new))
        self.assertEqual(bad, [], f"仓位上限反例 {len(bad)}: {bad[:5]}")

    def test_inv2_rules_tables_within_caps(self):
        """穷举 RULES 仓位表 5 档 + 影子 2 档: 每档都必须 ≤ 总仓上限, 冰点必须 0."""
        bad = []
        for phase, pct in run_all.POS_BY_PHASE.items():
            if not (0 <= float(pct) <= TOTAL_POS_CAP):
                bad.append(("table", phase, pct))
        if float(run_all.POS_BY_PHASE.get("冰点/退潮", -1)) != 0:
            bad.append(("ice", run_all.POS_BY_PHASE.get("冰点/退潮")))
        for phase, pct in run_all.POS_SHADOW.items():
            if not (0 <= float(pct) <= TOTAL_POS_CAP):
                bad.append(("shadow", phase, pct))
        if not (0 <= DAILY_NEW_CAP <= TOTAL_POS_CAP):
            bad.append(("daily_new_param", DAILY_NEW_CAP))
        self.assertEqual(bad, [], f"仓位表越界: {bad}")

    def test_inv2_unknown_phase_gets_zero_target(self):
        """随机 200 个非法 phase 名: 展示目标必须是 0, 不得套用任一档位."""
        rng = random.Random(20261230)
        bad = []
        for case in range(200):
            phase = "".join(rng.choice("冰点分歧震荡回暖主升期XYZ")
                            for _ in range(rng.randint(1, 8)))
            if phase in run_all.POS_BY_PHASE:
                continue
            info = self._pos(phase, 3, self.empty_hist)
            if float(info["pos_phase_target"]) != 0:
                bad.append((case, phase, info["pos_phase_target"]))
        self.assertEqual(bad, [], f"seed=20261230, 反例: {bad[:5]}")


# ============================================================
# INV-3 同日同票去重
# ============================================================
class Invariant3SameDaySameStockDedupeTest(unittest.TestCase):
    """INV-3: 合成组合按 (date, code) 去重后, 每个键只出现一次且不重排.

    对应 lessons #93 (小样本子群/口径取整)、口径裁决 2026-12-20 的「同日同票去重 n」
    与 tools/backtest_synth.py DEDUPE_RULE: 同键保留 meta.strategies 顺序最先出现的那笔。
    """

    CODES = ["600000", "600001"]
    DATES = ["2026-12-01", "2026-12-02"]
    STRATS = ["s1", "s3"]

    def _rows(self):
        rows = []
        for d in self.DATES:
            for c in self.CODES:
                for s in self.STRATS:
                    rows.append({"date": d, "code": c, "strategy": s,
                                 "ret": 0.0, "ld": False})
        return rows

    def _check(self, ledger, tag):
        kept, dropped = backtest_synth.dedupe(ledger)
        errs = []
        # 期望的 kept = 每个 (date, code) 首次出现的那一笔, 且保持原顺序
        seen, expected_kept = set(), []
        for row in ledger:
            key = (row["date"], row["code"])
            if key not in seen:
                seen.add(key)
                expected_kept.append(row)
        keys = [(r["date"], r["code"]) for r in kept]
        if len(keys) != len(set(keys)):
            errs.append(tag + ("duplicate_key", keys))
        if len(kept) != len(expected_kept):
            errs.append(tag + ("kept_size", len(kept), len(expected_kept)))
        if any(a is not b for a, b in zip(kept, expected_kept)):
            errs.append(tag + ("wrong_row_or_order", [id(r) for r in kept]))
        if len(kept) + len(dropped) != len(ledger):
            errs.append(tag + ("partition", len(kept), len(dropped), len(ledger)))
        dropped_ids = {id(r) for r in dropped}
        kept_ids = {id(r) for r in kept}
        if dropped_ids & kept_ids:
            errs.append(tag + ("same_object_both_sides", len(dropped_ids & kept_ids)))
        # 幂等: 去重结果再跑一次不得再丢任何一笔
        kept2, dropped2 = backtest_synth.dedupe(kept)
        if len(kept2) != len(kept) or dropped2:
            errs.append(tag + ("not_idempotent", len(kept), len(kept2), len(dropped2)))
        return errs

    def test_inv3_exhaustive_short_ledgers(self):
        """穷举 8 种行类型 (2 代码 × 2 日期 × 2 策略) 长度 0~4 的全部序列 = 4681 条台账.

        结论 (2026-12-30): 去重键唯一、保留首笔、保序、可分区、幂等, 未发现反例。
        """
        base = self._rows()
        bad = []
        total = 0
        for length in range(0, 5):
            total += len(base) ** length
            for idx, combo in enumerate(self._iter_product(base, length)):
                ledger = []
                for j, row in enumerate(combo):
                    item = dict(row)
                    item["ret"] = float(j)          # 身份标记: 第几次出现
                    ledger.append(item)
                bad += self._check(ledger, ("exhaustive", length, idx))
                if len(bad) >= 5:
                    break
            if len(bad) >= 5:
                break
        self.assertEqual(bad, [], f"枚举 {total} 条台账, 反例: {bad[:5]}")

    @staticmethod
    def _iter_product(base, length):
        if length == 0:
            yield ()
            return
        for row in base:
            for rest in Invariant3SameDaySameStockDedupeTest._iter_product(base, length - 1):
                yield (row,) + rest

    def test_inv3_random_long_ledgers(self):
        """随机 3000 条台账 (长度 0~50, 代码/日期/策略随机): 去重不变量仍成立."""
        rng = random.Random(20261230)
        bad = []
        for case in range(3000):
            ledger = []
            for j in range(rng.randint(0, 50)):
                ledger.append({
                    "date": rng.choice(self.DATES + ["2026-12-03"]),
                    "code": rng.choice(self.CODES + ["600002", "600003"]),
                    "strategy": rng.choice(self.STRATS),
                    "ret": round(rng.uniform(-15, 15), 2),
                    "ld": False,
                })
            bad += self._check(ledger, ("random", case))
            if len(bad) >= 5:
                break
        self.assertEqual(bad, [], f"seed=20261230, 反例: {bad[:5]}")

    def test_inv3_synth_report_counts(self):
        """随机 200 份报告: ledger_n = 逐笔, dedup_n = 唯一键数, dropped_n = 差值."""
        rng = random.Random(20261230)
        bad = []
        for case in range(200):
            trades = {}
            keys = set()
            ledger_n = 0
            for short in ("s1", "s6"):
                rows = []
                for _ in range(rng.randint(0, 8)):
                    d = rng.choice(self.DATES + ["2026-12-03"])
                    c = rng.choice(self.CODES + ["600002"])
                    ok = rng.random() < 0.8
                    ret = round(rng.uniform(-12, 12), 2) if ok else None
                    rows.append({"date": d, "code": c,
                                 "exits": {"legal": {"status": "ok" if ok else "pending",
                                                     "ret": ret, "ld": False}}})
                    if ok and ret is not None:
                        ledger_n += 1
                        keys.add((d, c))
                trades[short] = rows
            payload = {
                "meta": {"strategies": ["s1", "s6"], "start": "2026-12-01",
                         "end": "2026-12-03", "trading_days": 3,
                         "exit_rule": "legal_t1", "cost_pct": 0.3,
                         "fill_check": "PASS", "no_fill_total": 0},
                "trades": trades,
                "stats": {},
            }
            res = backtest_synth.synth_stats(payload)
            if (res["ledger_n"], res["dedup_n"], res["dropped_n"]) != (
                    ledger_n, len(keys), ledger_n - len(keys)):
                bad.append((case, res["ledger_n"], res["dedup_n"], res["dropped_n"],
                            ledger_n, len(keys)))
        self.assertEqual(bad, [], f"seed=20261230, 反例: {bad[:5]}")


# ============================================================
# INV-4 (补充) 口径唯一
# ============================================================
class Invariant4CaliberTest(unittest.TestCase):
    """INV-4: entry_basis / return_basis 同源可追, 且合法 T+1 出场严格晚于入场.

    团队核心思想第 5 条「口径只一套」: 归档 d1_gain = D0 收盘买 → D+1 收盘卖 (毛收益),
    只有 d0_close 策略与真实入场一致; d1_open/none 只展示不作胜率。
    同时禁止「D+1 买 D+1 卖」: replay_one 的 legal 出场必须晚于入场一个交易日。
    """

    ENTRY_ENUM = ("d0_close", "d1_open", "none")
    PHASES = ["冰点/退潮", "分歧期", "震荡期", "回暖期", "主升期", "未知"]

    def test_inv4_entry_return_basis_consistent(self):
        """穷举 11 策略 × 6 phase × 2 种样本状态 = 132 例: 口径字段必须同源."""
        bad = []
        zero_stats = {}
        filled_stats = {s: {p: {"sample_n": 50, "d1_loss_prob": 30.0,
                                "d1_down7_prob": 10.0, "d1_limitdown_prob": 2.0,
                                "worst5d": -5.0, "sample_range": "x"}
                            for p in self.PHASES}
                        for s in run_all.CANON_SHORTS}
        for short in run_all.CANON_SHORTS:
            expected = run_all.T1_ENTRY_BASIS.get(short)
            if expected not in self.ENTRY_ENUM:
                bad.append((short, "entry_basis_not_in_enum", expected))
                continue
            desc = run_all.T1_ENTRY_BASIS_DESC.get(expected)
            if not desc:
                bad.append((short, "entry_desc_empty", expected))
            if run_all.T1_ARCHIVE_CALIBER.get("return_basis") != "gross":
                bad.append((short, "archive_return_basis",
                            run_all.T1_ARCHIVE_CALIBER.get("return_basis")))
            if not run_all.T1_ARCHIVE_CALIBER.get("return_basis_desc"):
                bad.append((short, "return_desc_empty"))
            if run_all.T1_ARCHIVE_CALIBER.get("entry_basis") != "d0_close":
                bad.append((short, "archive_entry_basis",
                            run_all.T1_ARCHIVE_CALIBER.get("entry_basis")))
            for phase in self.PHASES:
                for label, stats in (("zero", zero_stats), ("filled", filled_stats)):
                    out = run_all.compute_strategy_t1_risk(short, phase, stats)
                    if out["entry_basis"] != expected:
                        bad.append((short, phase, label, "entry_basis",
                                    out["entry_basis"], expected))
                    if out["entry_basis_desc"] != desc:
                        bad.append((short, phase, label, "entry_desc"))
                    if out["return_basis"] != run_all.T1_ARCHIVE_CALIBER["return_basis"]:
                        bad.append((short, phase, label, "return_basis", out["return_basis"]))
                    if label == "zero" and out["risk_grade"] != "unknown":
                        bad.append((short, phase, label, "zero_grade", out["risk_grade"]))
                    if label == "filled" and expected != "d0_close":
                        # 归档基准 D0 收盘 ≠ 真实入场 → 必须显式标注不可比, 不得混桶
                        if "不可比" not in (out.get("risk_note") or ""):
                            bad.append((short, phase, label, "missing_incomparable_note",
                                        out.get("risk_note")))
        self.assertEqual(bad, [], f"口径字段反例 {len(bad)}: {bad[:5]}")

    def _klines(self, rng, n):
        day = 1
        rows = []
        for _ in range(n):
            close = round(rng.uniform(5, 60), 2)
            rows.append({"day": "2026-12-%02d" % day,
                         "open": round(close * rng.uniform(0.95, 1.05), 2),
                         "close": close,
                         "high": round(close * 1.03, 2),
                         "low": round(close * 0.97, 2)})
            day += 1
        return rows

    def test_inv4_legal_exit_strictly_after_entry(self):
        """穷举 K线长度 2~8 × D 位置 × 2 种入场 (open/close) = 56 例 + 随机价格 20 组.

        结论 (2026-12-30): 所有 ok 成交的 legal 出场日 = 入场日下一交易日,
        严格晚于入场 (不存在 D+1 买 D+1 卖), 收益公式与收盘价一致。
        """
        rng = random.Random(20261230)
        bad = []
        for trial in range(20):
            for n in range(2, 9):
                klines = self._klines(rng, n)
                for i in range(n):
                    for strategy, kind in (("s1", "open"), ("s6", "close")):
                        day = backtest_history._norm_date(klines[i]["day"])
                        t = backtest_history.replay_one(strategy, {"code": "600000"},
                                                       day, klines)
                        if t["status"] != "ok":
                            continue
                        j = i if kind == "close" else i + 1
                        if j >= n:
                            bad.append((trial, n, i, strategy, "should_be_pending"))
                            continue
                        legal = t["exits"].get("legal") or {}
                        if t["entry_date"] != klines[j]["day"]:
                            bad.append((trial, n, i, strategy, "entry_date",
                                        t["entry_date"], klines[j]["day"]))
                        if j + 1 >= n:
                            # 入场日就是最后一根 K 线: 合法 T+1 出场尚未发生 → pending
                            if legal.get("status") != "pending":
                                bad.append((trial, n, i, strategy, "should_be_legal_pending",
                                            legal))
                            continue
                        if legal.get("status") != "ok":
                            bad.append((trial, n, i, strategy, "legal_not_ok", legal))
                            continue
                        if legal["date"] != klines[j + 1]["day"]:
                            bad.append((trial, n, i, strategy, "exit_not_next_day",
                                        legal["date"], klines[j + 1]["day"]))
                        if not (legal["date"] > t["entry_date"]):
                            bad.append((trial, n, i, strategy, "exit_not_after_entry",
                                        t["entry_date"], legal["date"]))
                        expected = round((klines[j + 1]["close"] / t["entry_price"] - 1) * 100, 2)
                        if legal["ret"] != expected:
                            bad.append((trial, n, i, strategy, "ret_formula",
                                        legal["ret"], expected))
        self.assertEqual(bad, [], f"合法 T+1 反例 {len(bad)}: {bad[:5]}")

    def test_inv4_limit_entry_is_no_fill(self):
        """属性: 入场价已到涨停价 → status=no_fill 且不产生收益 (不装成交).

        对应「可成交价 + 剔一字 + no_fill 不装成交」核心口径。
        """
        bad = []
        for n in (3, 4, 5):
            klines = [{"day": "2026-12-%02d" % (i + 1), "open": 10.0,
                       "close": 10.0, "high": 10.0, "low": 10.0} for i in range(n)]
            # 让入场 bar 开盘就封在昨收 ×1.1
            j = 1
            lu = backtest_history.limit_up_price(klines[j - 1]["close"])
            klines[j]["open"] = lu
            klines[j]["close"] = lu
            day = backtest_history._norm_date(klines[0]["day"])
            t = backtest_history.replay_one("s1", {"code": "600000"}, day, klines)
            if t["status"] != backtest_history.NO_FILL:
                bad.append((n, "status", t["status"]))
            if t["entry_price"] is not None or t["exits"]:
                bad.append((n, "filled", t["entry_price"], t["exits"]))
            # allow_limit_entry=True 只用于回测压测, 不在默认口径
            t2 = backtest_history.replay_one("s1", {"code": "600000"}, day, klines,
                                            allow_limit_entry=True)
            if t2["status"] != "ok":
                bad.append((n, "allow_limit", t2["status"]))
        self.assertEqual(bad, [], f"no_fill 反例: {bad}")


if __name__ == "__main__":
    unittest.main()
