# -*- coding: utf-8 -*-
"""Task 1 回归: 卖出纪律路径 (_simulate_discipline_exit / replay_one disc / path10)、
高开闸门 A/B、情绪阶段叠加、报告章节、tools/backtest_synth.py --exit-key.
纯离线, 不联网。
"""
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools"
for p in (ROOT, TOOLS):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import backtest_history as H  # noqa: E402
import backtest_synth as S  # noqa: E402


def _bar(day, o, h, l, c):
    return {"day": day, "open": o, "high": h, "low": l, "close": c}


class DisciplineExitCoreTest(unittest.TestCase):
    """_simulate_discipline_exit 核心语义 (裁决 §3.2)."""

    def test_same_day_both_stop_loss_first(self):
        # 同日 low<=-10% 且 high>=+3% → 止损优先, 按止损价成交
        klines = [_bar("d1", 10.0, 10.5, 8.9, 9.5)]
        res = H._simulate_discipline_exit(klines, 0, 10.0, 0.03, 0.10)
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["exit_reason"], "sl")
        self.assertAlmostEqual(res["ret"], -10.0)
        self.assertEqual(res["exit_day"], 1)
        self.assertEqual(res["exit_price"], 9.0)
        self.assertTrue(res["same_day_both"])
        self.assertEqual(res["first_tp3_day"], 1)
        self.assertEqual(res["first_sl10_day"], 1)
        self.assertAlmostEqual(res["mfe10"], 5.0)
        self.assertAlmostEqual(res["mae10"], -11.0)

    def test_sl_gap_exit_at_open(self):
        # 低开跳空低于止损价 → 按 open 成交
        klines = [_bar("d1", 8.8, 10.5, 8.5, 9.5)]
        res = H._simulate_discipline_exit(klines, 0, 10.0, 0.03, 0.10)
        self.assertEqual(res["exit_reason"], "sl_gap")
        self.assertAlmostEqual(res["ret"], -12.0)
        self.assertEqual(res["exit_day"], 1)
        self.assertEqual(res["exit_price"], 8.8)

    def test_tp_gap_exit_at_open(self):
        # 高开跳空高于止盈价 → 按 open 成交
        klines = [_bar("d1", 10.5, 10.6, 10.1, 10.4)]
        res = H._simulate_discipline_exit(klines, 0, 10.0, 0.03, 0.10)
        self.assertEqual(res["exit_reason"], "tp_gap")
        self.assertAlmostEqual(res["ret"], 5.0)
        self.assertEqual(res["exit_day"], 1)
        self.assertEqual(res["exit_price"], 10.5)

    def test_tp_gap_wins_over_same_day_sl(self):
        # open>=tp 时即使日内 low<=sl 也按 tp_gap (开盘已卖出)
        klines = [_bar("d1", 10.4, 10.5, 8.8, 9.0)]
        res = H._simulate_discipline_exit(klines, 0, 10.0, 0.03, 0.10)
        self.assertEqual(res["exit_reason"], "tp_gap")
        self.assertAlmostEqual(res["ret"], 4.0)
        self.assertEqual(res["exit_day"], 1)
        self.assertTrue(res["same_day_both"])

    def test_time_exit_on_tenth_bar_close(self):
        klines = [_bar(f"d{i}", 10.0, 10.1, 9.9, 10.0) for i in range(1, 10)]
        klines.append(_bar("d10", 10.0, 10.2, 9.9, 10.2))
        klines.append(_bar("d11", 10.0, 10.9, 9.9, 10.9))  # 窗口外, 不应使用
        res = H._simulate_discipline_exit(klines, 0, 10.0, 0.03, 0.10)
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["exit_reason"], "time")
        self.assertEqual(res["exit_day"], 10)
        self.assertAlmostEqual(res["ret"], 2.0)
        self.assertEqual(res["exit_price"], 10.2)
        self.assertAlmostEqual(res["mfe10"], 2.0)

    def test_pending_when_bars_insufficient(self):
        klines = [_bar(f"d{i}", 10.0, 10.1, 9.9, 10.0) for i in range(1, 6)]
        res = H._simulate_discipline_exit(klines, 0, 10.0, 0.03, 0.10)
        self.assertEqual(res["status"], "pending")
        self.assertIsNone(res["ret"])
        self.assertIsNone(res["exit_reason"])
        self.assertIsNone(res["exit_day"])
        self.assertAlmostEqual(res["mfe10"], 1.0)
        self.assertAlmostEqual(res["mae10"], -1.0)
        res2 = H._simulate_discipline_exit(klines, 5, 10.0, 0.03, 0.10)
        self.assertEqual(res2["status"], "pending")
        self.assertIsNone(res2["mfe10"])
        self.assertIsNone(res2["mae10"])
        self.assertFalse(res2["same_day_both"])

    def test_pending_but_trigger_returns_ok(self):
        # 数据不足 10 日但窗口内已触发 → 正常返回 ok, 不进 pending
        klines = [_bar("d1", 10.0, 10.1, 9.95, 10.0),
                  _bar("d2", 10.0, 10.4, 9.95, 10.3)]
        res = H._simulate_discipline_exit(klines, 0, 10.0, 0.03, 0.10)
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["exit_reason"], "tp")
        self.assertEqual(res["exit_day"], 2)
        self.assertAlmostEqual(res["ret"], 3.0)
        self.assertAlmostEqual(res["mfe10"], 4.0)
        self.assertEqual(res["first_tp3_day"], 2)

    def test_high_low_missing_fallback(self):
        # 既有 fixture 只有 day/open/close → high/low 用 open/close 兜底
        tp_bars = [{"day": "d1", "open": 10.0, "close": 10.5},
                   {"day": "d2", "open": 10.4, "close": 10.4}]
        res = H._simulate_discipline_exit(tp_bars, 0, 10.0, 0.03, 0.10)
        self.assertEqual(res["exit_reason"], "tp")
        self.assertEqual(res["exit_day"], 1)
        self.assertAlmostEqual(res["mfe10"], 5.0)
        sl_bars = [{"day": "d1", "open": 10.0, "close": 8.9}]
        res2 = H._simulate_discipline_exit(sl_bars, 0, 10.0, 0.03, 0.10)
        self.assertEqual(res2["exit_reason"], "sl")
        self.assertAlmostEqual(res2["mae10"], -11.0)

    def test_path_fields_full_window(self):
        klines = [
            _bar("d1", 10.0, 10.1, 9.95, 10.0),
            _bar("d2", 10.0, 10.6, 9.8, 10.2),
            _bar("d3", 10.2, 10.4, 8.8, 9.0),
        ]
        res = H._simulate_discipline_exit(klines, 0, 10.0, 0.05, 0.10)
        # disc_tp5: d2 high 10.6>=10.5 → 止盈; 路径仍统计整个可用窗口
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["exit_reason"], "tp")
        self.assertEqual(res["exit_day"], 2)
        self.assertAlmostEqual(res["ret"], 5.0)
        self.assertAlmostEqual(res["mfe10"], 6.0)
        self.assertAlmostEqual(res["mae10"], -12.0)
        self.assertEqual(res["first_tp3_day"], 2)
        self.assertEqual(res["first_tp5_day"], 2)
        self.assertEqual(res["first_sl10_day"], 3)
        self.assertTrue(res["same_day_both"])


class ReplayDisciplineTest(unittest.TestCase):
    """replay_one 集成: legal/d3/d5 不变, 追加 disc_tp3/disc_tp5 + path10."""

    DAY = date(2026, 12, 16)

    def test_open_entry_disc_and_legal_unchanged(self):
        klines = [
            _bar("2026-12-16", 10.0, 10.2, 9.8, 10.0),   # D
            _bar("2026-12-17", 10.0, 10.1, 9.95, 10.05),  # D+1 入场
            _bar("2026-12-18", 10.1, 10.4, 10.0, 10.35),  # D+2 触 +3%
            _bar("2026-12-21", 10.3, 10.7, 10.2, 10.6),   # D+3 触 +5%
        ]
        tr = H.replay_one("s1", {"code": "600000"}, self.DAY, klines)
        self.assertEqual(tr["entry_date"], "2026-12-17")
        self.assertEqual(tr["entry_price"], 10.0)
        # legal/d3/d5 语义不变
        self.assertEqual(tr["exits"]["legal"]["date"], "2026-12-18")
        self.assertEqual(tr["exits"]["legal"]["ret"], 3.5)
        self.assertEqual(tr["exits"]["d3"]["date"], "2026-12-21")
        self.assertEqual(tr["exits"]["d3"]["ret"], 6.0)
        self.assertEqual(tr["exits"]["d5"]["status"], "pending")
        # disc_tp3 / disc_tp5
        d3 = tr["exits"]["disc_tp3"]
        self.assertEqual(d3["status"], "ok")
        self.assertEqual(d3["exit_reason"], "tp")
        self.assertEqual(d3["exit_day"], 2)
        self.assertEqual(d3["date"], "2026-12-18")
        self.assertAlmostEqual(d3["ret"], 3.0)
        d5 = tr["exits"]["disc_tp5"]
        self.assertEqual(d5["status"], "ok")
        self.assertEqual(d5["exit_reason"], "tp")
        self.assertEqual(d5["exit_day"], 3)
        self.assertEqual(d5["date"], "2026-12-21")
        self.assertAlmostEqual(d5["ret"], 5.0)
        self.assertIn("path10", tr)
        for k in ("mfe10", "mae10", "first_tp3_day", "first_tp5_day",
                  "first_sl10_day", "same_day_both"):
            self.assertIn(k, tr["path10"])
        self.assertEqual(tr["path10"]["first_tp3_day"], 2)
        self.assertEqual(tr["path10"]["first_tp5_day"], 3)

    def test_s6_close_entry_starts_next_trading_day(self):
        days = [f"2026-12-{16 + i:02d}" for i in range(11)]
        # D 日 bar 故意制造极端 high/low: 若错误从 i 起算会立即触发
        klines = [_bar(days[0], 10.0, 15.0, 8.0, 10.0)]
        for i in range(1, 10):
            klines.append(_bar(days[i], 10.0, 10.1, 9.9, 10.0))
        klines.append(_bar(days[10], 10.0, 10.2, 9.9, 10.2))
        tr = H.replay_one("s6", {"code": "600000"}, self.DAY, klines)
        self.assertEqual(tr["entry_date"], "2026-12-16")
        self.assertEqual(tr["entry_price"], 10.0)
        self.assertEqual(tr["exits"]["legal"]["date"], "2026-12-17")
        d3 = tr["exits"]["disc_tp3"]
        self.assertEqual(d3["status"], "ok")
        self.assertEqual(d3["exit_reason"], "time")
        self.assertEqual(d3["exit_day"], 10)
        self.assertEqual(d3["date"], days[10])
        self.assertAlmostEqual(d3["ret"], 2.0)
        self.assertIsNone(tr["path10"]["first_tp3_day"])
        self.assertIsNone(tr["path10"]["first_tp5_day"])
        self.assertIsNone(tr["path10"]["first_sl10_day"])
        self.assertFalse(tr["path10"]["same_day_both"])
        self.assertAlmostEqual(tr["path10"]["mfe10"], 2.0)

    def test_no_fill_skips_discipline(self):
        klines = [
            _bar("2026-12-16", 10.0, 10.2, 9.9, 10.0),
            _bar("2026-12-17", 11.0, 11.0, 11.0, 11.0),  # 涨停价 11.0 → no_fill
            _bar("2026-12-18", 11.0, 11.5, 10.9, 11.2),
        ]
        tr = H.replay_one("s1", {"code": "600000"}, self.DAY, klines)
        self.assertEqual(tr["status"], H.NO_FILL)
        self.assertEqual(tr["exits"], {})
        self.assertNotIn("disc_tp3", tr["exits"])
        self.assertNotIn("path10", tr)
        tr2 = H.replay_one("s1", {"code": "600000"}, self.DAY, klines,
                           allow_limit_entry=True)
        self.assertIn("disc_tp3", tr2["exits"])
        self.assertIn("path10", tr2)
        self.assertEqual(tr2["exits"]["disc_tp3"]["status"], "ok")

    def test_stats_for_supports_disc_key(self):
        tr = {"exits": {"disc_tp3": {"status": "ok", "ret": 3.0, "ld": False},
                        "disc_tp5": {"status": "pending"}}}
        st = H.stats_for([tr], "disc_tp3", cost=H.COST_PCT)
        self.assertEqual(st["n"], 1)
        self.assertAlmostEqual(st["mean"], 2.7)
        self.assertEqual(st["win_rate"], 100.0)
        self.assertEqual(H.stats_for([tr], "disc_tp5", cost=H.COST_PCT)["n"], 0)


class PhaseDeriveTest(unittest.TestCase):
    """情绪阶段派生 (阈值同 run_all.classify_phase) + 策略×阶段聚合."""

    @staticmethod
    def _zt(code, zbc, lbc, name="甲股"):
        return {"c": code, "n": name, "zbc": zbc, "lbc": lbc}

    def test_phase_ice_by_blow_up_rate(self):
        rows = [self._zt(f"60000{i}", 1 if i < 3 else 0, 2) for i in range(4)]
        ph = H.derive_day_phase(rows, [])
        self.assertEqual(ph["phase"], "冰点/退潮")
        self.assertAlmostEqual(ph["rate"], 75.0)
        self.assertEqual(ph["basis"], "zt_only")
        self.assertEqual(ph["max_board"], 2)
        self.assertTrue(ph["max_board_ok"])

    def test_phase_zb_pool_dedup_and_warm(self):
        rows = [self._zt(f"60000{i}", 0, 3) for i in range(8)]
        zb = [{"c": "600100", "n": "乙股"}, {"c": "600101", "n": "丙股"},
              {"c": "600000", "n": "甲股"}]  # 600000 与 ZT 重复不算新增
        ph = H.derive_day_phase(rows, zb)
        self.assertEqual(ph["basis"], "zt_zb")
        self.assertAlmostEqual(ph["rate"], 20.0)
        self.assertEqual(ph["phase"], "回暖期")

    def test_phase_main_up_and_max_board_ice(self):
        rows = [self._zt(f"60001{i}", 0, 7) for i in range(4)]
        ph = H.derive_day_phase(rows, [])
        self.assertEqual(ph["phase"], "主升期")
        rows_ice = [self._zt(f"60002{i}", 0, 1) for i in range(4)]
        ph2 = H.derive_day_phase(rows_ice, [])
        self.assertEqual(ph2["phase"], "冰点/退潮")
        self.assertTrue(ph2["max_board_ok"])

    def test_phase_missing_fields_unknown_or_degraded(self):
        ph = H.derive_day_phase([{"c": "600000", "n": "甲股"}], [])
        self.assertEqual(ph["phase"], "未知")
        self.assertEqual(ph["basis"], "zbc_missing")
        self.assertTrue(ph["zbc_missing"])
        ph_empty = H.derive_day_phase([], [])
        self.assertEqual(ph_empty["phase"], "未知")
        self.assertEqual(ph_empty["basis"], "no_zt")
        # lbc 缺失: max_board_ok=False, 不得触发「最高板≤1 → 冰点」
        ph3 = H.derive_day_phase([{"c": "600000", "n": "甲股", "zbc": 0}], [])
        self.assertFalse(ph3["max_board_ok"])
        self.assertEqual(ph3["phase"], "回暖期")

    def test_phase_breakdown_ice_summary(self):
        trades = {"s1": [
            {"date": "2026-12-16",
             "exits": {"legal": {"status": "ok", "ret": 2.0, "ld": False}}},
            {"date": "2026-12-17",
             "exits": {"legal": {"status": "ok", "ret": -1.0, "ld": False}}},
        ]}
        days = [
            {"date": "20261216", "phase": "冰点/退潮", "phase_basis": "zt_only"},
            {"date": "20261217", "phase": "回暖期", "phase_basis": "zt_zb"},
        ]
        ps = H.phase_breakdown(trades, ["s1"], days, cost=0.3)
        self.assertEqual(ps["ice"]["n"], 1)
        self.assertAlmostEqual(ps["ice"]["mean"], 1.7)
        self.assertEqual(ps["overall"]["n"], 2)
        self.assertEqual(ps["basis_counts"], {"zt_only": 1, "zt_zb": 1})
        self.assertEqual(ps["by_strategy"]["s1"]["回暖期"]["n"], 1)
        self.assertEqual(ps["by_strategy"]["s1"]["冰点/退潮"]["n"], 1)


class _PoolStore:
    def __init__(self, rows, amounts):
        self.rows = rows
        self.amounts = amounts
        self.amount_missing = 0

    def pool(self, kind, day):
        if kind == "ZT":
            return {"ok": True, "pool": self.rows, "reason": ""}
        return {"ok": True, "pool": [], "reason": ""}

    def amount(self, day, code):
        return self.amounts.get(code)


class GapGuardTest(unittest.TestCase):
    DAY = date(2026, 12, 16)

    def test_gap_guard_strategies_cover_open_entry(self):
        # 默认开启的闸门覆盖 D+1 开盘入场的 s3/s5/s8/s9/s10; s1 自有 2~7% 竞价纪律, s6 D 收盘入场
        self.assertEqual(H.GAP_GUARD_STRATEGIES, ("s3", "s5", "s8", "s9", "s10"))
        self.assertNotIn("s1", H.GAP_GUARD_STRATEGIES)
        self.assertNotIn("s6", H.GAP_GUARD_STRATEGIES)

    def test_filter_gap_guard_threshold_default_on_and_disable(self):
        signals = [{"code": c, "name": c} for c in ("600000", "600001", "600002")]
        gaps = {"600000": 7.01, "600001": 7.0, "600002": None}
        dropped = []
        # 默认 gap_guard=True: 高开 >7% 剔除, 边界 7.0 与 gap=None 保留
        kept_default = H.filter_gap_guard(signals, lambda codes: gaps, "s5",
                                          gap_dropped=dropped, day=self.DAY)
        self.assertEqual([r["code"] for r in kept_default], ["600001", "600002"])
        self.assertEqual(len(dropped), 1)
        self.assertEqual(dropped[0]["strategy"], "s5")
        self.assertEqual(dropped[0]["gap"], 7.01)
        self.assertEqual(dropped[0]["date"], "2026-12-16")
        self.assertEqual(dropped[0]["sig"]["code"], "600000")
        for strat in ("s3", "s8", "s9", "s10"):
            kept = H.filter_gap_guard(signals, lambda codes: gaps, strat, True,
                                      [], self.DAY)
            self.assertEqual([r["code"] for r in kept], ["600001", "600002"], strat)
        dropped_off = []
        kept_off = H.filter_gap_guard(signals, lambda codes: gaps, "s5", False,
                                      dropped_off, self.DAY)
        self.assertEqual(len(kept_off), 3)
        self.assertEqual(dropped_off, [])
        # s1 不适用高开闸门 (自身已有 2~7% 竞价纪律); s6 D 收盘入场也不适用
        kept_s1 = H.filter_gap_guard(signals, lambda codes: gaps, "s1", True,
                                     dropped_off, self.DAY)
        self.assertEqual(len(kept_s1), 3)
        kept_s6 = H.filter_gap_guard(signals, lambda codes: gaps, "s6", True,
                                     dropped_off, self.DAY)
        self.assertEqual(len(kept_s6), 3)

    def _gap_fixture(self):
        codes = ["600000", "600001", "600002"]
        rows = [{"c": c, "n": "股" + c, "p": 10.0, "zdp": 9.9, "fbt": 100000,
                 "zbc": 0, "lbc": 2, "hs": 6.0, "ltsz": 30e8, "amount": 2e8,
                 "hybk": "测试"} for c in codes]
        store = _PoolStore(rows, {c: 2e8 for c in codes})
        raw = [{"code": c, "name": "股" + c} for c in codes]
        klines = {
            "600000": [_bar("2026-12-16", 9.8, 10.0, 9.7, 10.0),
                       _bar("2026-12-17", 10.8, 10.9, 10.5, 10.6)],  # gap +8%
            "600001": [_bar("2026-12-16", 9.8, 10.0, 9.7, 10.0),
                       _bar("2026-12-17", 10.7, 10.8, 10.5, 10.6)],  # gap +7%
            "600002": [_bar("2026-12-16", 9.8, 10.0, 9.7, 10.0)],   # 无 D+1 → 保留
        }
        kidx = {c: {b["day"]: i for i, b in enumerate(bars)}
                for c, bars in klines.items()}
        gap_fn = H.make_entry_gap(self.DAY, klines, kidx)
        return store, raw, gap_fn

    def test_run_day_strategies_gap_guard_s5_default_on(self):
        store, raw, gap_fn = self._gap_fixture()
        codes = ["600000", "600001", "600002"]
        quotes = lambda _codes: {}
        with mock.patch.object(H.R, "strategy5_2板接力", return_value=raw):
            got_off = H.run_day_strategies(self.DAY, store, quotes, None, None,
                                           ["s5"], gap_fn, gap_guard=False)
            dropped = []
            got_on = H.run_day_strategies(self.DAY, store, quotes, None, None,
                                          ["s5"], gap_fn, gap_dropped=dropped)
        # gap_guard=False 关闭; 不传参 = 默认开启
        self.assertEqual([r["code"] for r in got_off["s5"]], codes)
        self.assertEqual([r["code"] for r in got_on["s5"]], ["600001", "600002"])
        self.assertEqual(len(dropped), 1)
        self.assertEqual(dropped[0]["code"], "600000")
        self.assertEqual(dropped[0]["gap"], 8.0)
        self.assertEqual(dropped[0]["date"], "2026-12-16")

    def test_run_day_strategies_gap_guard_s3_s9_s10_default_on(self):
        store, raw, gap_fn = self._gap_fixture()
        quotes = lambda _codes: {}
        cases = (
            ("s3", mock.patch.object(H.R, "strategy3_尾盘选票", return_value=raw)),
            ("s9", mock.patch.object(H.W, "scan_weak_turn", return_value=raw)),
            ("s10", mock.patch.object(H.R, "scan_dragon_tiger", return_value=raw)),
        )
        for strat, patcher in cases:
            with patcher:
                dropped = []
                got = H.run_day_strategies(self.DAY, store, quotes, None, None,
                                           [strat], gap_fn, gap_dropped=dropped)
            self.assertEqual([r["code"] for r in got[strat]],
                             ["600001", "600002"], strat)
            self.assertEqual(len(dropped), 1, strat)
            self.assertEqual(dropped[0]["strategy"], strat)
            self.assertEqual(dropped[0]["gap"], 8.0)


class ReportAndSynthTest(unittest.TestCase):
    def _payload(self, with_gap_guard=True, with_phase_stats=False):
        trade = {
            "date": "2026-12-16", "code": "600000", "name": "甲股", "status": "ok",
            "entry_kind": "open", "entry_date": "2026-12-17", "entry_price": 10.0,
            "exits": {
                "legal": {"status": "ok", "date": "2026-12-18", "price": 10.2,
                          "ret": 2.0, "ld": False},
                "d3": {"status": "pending"}, "d5": {"status": "pending"},
                "disc_tp3": {"status": "ok", "date": "2026-12-18", "price": 10.3,
                             "ret": 3.0, "ld": False, "exit_reason": "tp", "exit_day": 2},
                "disc_tp5": {"status": "pending"},
            },
            "path10": {"mfe10": 5.0, "mae10": -2.0, "first_tp3_day": 2,
                       "first_tp5_day": None, "first_sl10_day": None,
                       "same_day_both": False},
        }
        trades = {"s1": [trade]}
        fill = {"s1": H.fill_stats([trade])}
        meta = {
            "generated_at": "2026-12-20 10:00:00", "start": "20261216",
            "end": "20261218", "trading_days": 1, "strategies": ["s1"],
            "holds": [1, 3, 5], "entry": {"s1": "open"},
            "exit_rule": "legal_t1", "cost_pct": H.COST_PCT,
            "allow_limit_entry": False,
            **H.fill_gate_meta(False, fill, ["s1"]),
            "legacy_d1_exit": False, "qdate_policy": "content",
            "data_source": "ths", "elapsed_sec": 1.0,
        }
        day = {"date": "20261216", "zt": 4, "zb": 0, "qs": 0, "lhb": 0,
               "zt_stale": False, "zb_stale": False, "lhb_ok": True,
               "lhb_reason": "", "zt_dup_rows": 0, "zt_qdate": "20261216",
               "zb_qdate": "", "quote_derived": 0,
               "phase": "冰点/退潮", "phase_rate": 75.0,
               "phase_max_board": 2, "phase_basis": "zt_only"}
        stats = {"s1": {
            "legal": H.stats_for(trades["s1"], "legal", cost=H.COST_PCT),
            "d3": {}, "d5": {},
            "disc_tp3": H.stats_for(trades["s1"], "disc_tp3", cost=H.COST_PCT),
            "disc_tp5": {},
        }}
        payload = {
            "meta": meta, "days": [day], "missing_days": [],
            "signals": {"s1": []}, "trades": trades, "stats": stats,
            "fill": fill, "online_check": {}, "no_kline_codes": [],
        }
        if with_phase_stats:
            payload["phase_stats"] = H.phase_breakdown(
                trades, ["s1"], [day], cost=H.COST_PCT)
        if with_gap_guard:
            payload["meta"]["gap_guard"] = True
            payload["gap_guard"] = {
                "threshold_pct": 7.0, "strategies": ["s1", "s5"],
                "dropped_total": 1,
                "by_strategy": {"s5": {
                    "dropped": {"signals": 1, "n": 1, "win_rate": 0.0, "mean": -8.0},
                    "kept": {"signals": 2, "n": 2, "win_rate": 50.0, "mean": 1.0},
                    "all": {"signals": 3, "n": 3, "win_rate": 33.3, "mean": -2.0},
                }},
                "post_filter_mean": {"s1": 1.7},
            }
        return payload

    def test_markdown_has_discipline_phase_and_gap_sections(self):
        with tempfile.TemporaryDirectory() as tmp:
            md = Path(tmp) / "hb.md"
            H.write_markdown(str(md), self._payload(with_gap_guard=True))
            text = md.read_text(encoding="utf-8")
        for must in ("### 3.2 纪律路径", "纪律TP3/SL10/D10", "纪律TP5/SL10/D10",
                     "成本敏感性", "| 0.3% |", "| 0.75% |",
                     "### 3.3 策略 × 情绪阶段", "冰点/退潮", "冰点期汇总",
                     "合法 T+1 交易 1 笔", "### 3.4 高开闸门对照",
                     "被滤组", "保留组", "全体", "剔除后各策略合法 T+1 均值"):
            self.assertIn(must, text, must)

    def test_markdown_without_gap_guard_has_no_gap_section(self):
        with tempfile.TemporaryDirectory() as tmp:
            md = Path(tmp) / "hb.md"
            H.write_markdown(str(md), self._payload(with_gap_guard=False))
            text = md.read_text(encoding="utf-8")
        self.assertIn("### 3.2 纪律路径", text)
        self.assertIn("### 3.3 策略 × 情绪阶段", text)
        self.assertNotIn("### 3.4 高开闸门对照", text)

    def test_selfcheck_still_works_with_disc_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            sc = Path(tmp) / "sc.md"
            H.write_selfcheck(str(sc), self._payload())
            text = sc.read_text(encoding="utf-8")
        self.assertIn("fill_check=PASS", text)

    def _synth_payload(self):
        def tr(d, code, legal, disc3):
            return {
                "date": d, "code": code,
                "exits": {
                    "legal": {"status": "ok", "ret": legal, "ld": False},
                    "disc_tp3": ({"status": "ok", "ret": disc3, "ld": False}
                                 if disc3 is not None else {"status": "pending"}),
                },
            }
        return {
            "meta": {
                "strategies": ["s1", "s6"], "start": "20261201", "end": "20261203",
                "trading_days": 3, "exit_rule": "legal_t1", "cost_pct": 0.3,
                "fill_check": "PASS", "no_fill_total": 0,
            },
            "trades": {
                "s1": [tr("2026-12-01", "600000", 2.0, 5.0),
                       tr("2026-12-01", "600001", -1.0, -10.0)],
                "s6": [tr("2026-12-01", "600000", 1.0, 3.0),
                       tr("2026-12-02", "600002", 3.0, None)],
            },
            "stats": {
                "s1": {"legal": {"mean": 0.5}, "disc_tp3": {"mean": -2.0}},
                "s6": {"legal": {"mean": -0.2}, "disc_tp3": {"mean": 1.0}},
            },
        }

    def test_synth_default_legal_unchanged(self):
        res = S.synth_stats(self._synth_payload())
        self.assertEqual(res["ledger_n"], 4)
        self.assertEqual(res["dedup_n"], 3)
        self.assertEqual(res["dropped_n"], 1)
        self.assertEqual(res["negative_strategies"], ["s6"])
        section = S.render_section(res, "hb_x.json")
        self.assertIn(S.BEGIN, section)
        self.assertIn(S.END, section)
        self.assertNotIn("synth:disc_tp3", section)

    def test_synth_disc_tp3_stats_and_markers(self):
        payload = self._synth_payload()
        res = S.synth_stats(payload, exit_key="disc_tp3")
        self.assertEqual(res["exit_key"], "disc_tp3")
        self.assertEqual(res["ledger_n"], 3)
        self.assertEqual(res["dedup_n"], 2)
        self.assertEqual(res["dropped_n"], 1)
        self.assertEqual(res["negative_strategies"], ["s1"])
        self.assertAlmostEqual(res["stats"]["mean"], -2.8)
        self.assertEqual(res["stats"]["win_rate"], 50.0)
        mb, me = S.markers_for("disc_tp3")
        section = S.render_section(res, "hb_x.json")
        self.assertIn(mb, section)
        self.assertIn(me, section)
        self.assertNotIn(S.BEGIN, section)
        self.assertIn("--exit-key disc_tp3", section)
        self.assertIn("不改合法 T+1", section)
        # 写入 md: legal 段与 disc 段互不覆盖且幂等
        with tempfile.TemporaryDirectory() as tmp:
            md = Path(tmp) / "hb_x.md"
            md.write_text("# 历史回测\n", encoding="utf-8")
            legal_sec = S.render_section(S.synth_stats(payload), "hb_x.json")
            S.write_into_md(str(md), legal_sec)
            S.write_into_md(str(md), section, begin=mb, end=me)
            S.write_into_md(str(md), section, begin=mb, end=me)
            text = md.read_text(encoding="utf-8")
        self.assertEqual(text.count(S.BEGIN), 1)
        self.assertEqual(text.count(mb), 1)
        self.assertIn("`legal_t1`（合法 T+1", text)
        self.assertIn("disc_tp3", text)
        self.assertEqual(S.markers_for("legal"), (S.BEGIN, S.END))
        self.assertEqual(S.markers_for("disc_tp5")[0], "<!-- synth:disc_tp5:begin "
                         "(tools/backtest_synth.py 生成, 勿手改) -->")

    def test_synth_cli_exit_key_help_and_write(self):
        proc_help = subprocess.run([sys.executable, "tools/backtest_synth.py", "--help"],
                                   cwd=str(ROOT), capture_output=True, text=True,
                                   encoding="utf-8", errors="replace")
        self.assertEqual(proc_help.returncode, 0)
        self.assertIn("--exit-key", proc_help.stdout)
        with tempfile.TemporaryDirectory() as tmp:
            js = Path(tmp) / "hb_z.json"
            md = Path(tmp) / "hb_z.md"
            js.write_text(json.dumps(self._synth_payload()), encoding="utf-8")
            md.write_text("# 历史回测\n", encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, "tools/backtest_synth.py", "--json", str(js),
                 "--exit-key", "disc_tp3", "--write"],
                cwd=str(ROOT), capture_output=True, text=True,
                encoding="utf-8", errors="replace")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            text = md.read_text(encoding="utf-8")
        self.assertIn(S.markers_for("disc_tp3")[0], text)
        self.assertIn(S.markers_for("disc_tp3")[1], text)
        self.assertNotIn(S.BEGIN, text)


if __name__ == "__main__":
    unittest.main()
