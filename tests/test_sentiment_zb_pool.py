"""炸板率口径 (A+B)/(C+D) — 12-16 原始池基准 + 降级路径 (离线)."""
import contextlib
import io
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import backtest  # noqa: E402
import run_all  # noqa: E402

FIX = ROOT / "tests" / "fixtures"


def _pool(name):
    with (FIX / name).open(encoding="utf-8") as f:
        return json.load(f)["data"]["pool"]


def _zt(n=10, zbc=0, lbc=2):
    """合成主板涨停池: n 只, 前 zbc 只炸过板."""
    return [{"c": f"6000{i:02d}", "n": f"测试{i}", "zbc": 1 if i < zbc else 0, "lbc": lbc}
            for i in range(n)]


class ZbPoolBaselineTest(unittest.TestCase):
    def test_1216_fixture(self):
        """v2 全市场口径锚点: C=32, A=18, B=21 → 73.58% (12-16 实测)."""
        zt, zb = _pool("zt_20261216.json"), _pool("zb_20261216.json")
        sent = run_all.analyze_sentiment(zt, zb_pool=zb, zb_qdate="20261216")
        self.assertEqual(sent["limit_up_count"], 32, "C = 涨停池全市场只数 (不过滤主板/ST)")
        self.assertEqual(sent["blow_up_count"], 18, "A = 涨停池 zbc>0")
        self.assertEqual(sent["zb_pool_count"], 21, "炸板池全市场只数")
        self.assertEqual(sent["zb_new_count"], 21, "B = 与涨停池去重后的新增")
        self.assertEqual(sent["blow_up_true_rate"], 73.58, "(A+B)/(C+B)")
        self.assertEqual(sent["rate_caliber"], "full_market")
        self.assertEqual(sent["phase_version"], "v2-fullmarket")
        self.assertEqual(sent["phase"], "冰点/退潮")
        self.assertFalse(sent["strategies_on"])
        self.assertFalse(sent["degraded"])
        self.assertEqual(sent["blow_up_basis"], "zb_pool")
        self.assertEqual(sent["max_board"], 3, "最高板只取主板口径")

    def test_1216_not_mainboard_filtered(self):
        """确保口径切换没被回退: 主板口径会是 29/17/19=75.0, 全市场是 32/18/21=73.58."""
        zt, zb = _pool("zt_20261216.json"), _pool("zb_20261216.json")
        sent = run_all.analyze_sentiment(zt, zb_pool=zb)
        self.assertNotEqual(sent["limit_up_count"], 29)
        self.assertNotEqual(sent["blow_up_true_rate"], 75.0)

    def test_idempotent(self):
        zt, zb = _pool("zt_20261216.json"), _pool("zb_20261216.json")
        a = run_all.analyze_sentiment(zt, zb_pool=zb)
        b = run_all.analyze_sentiment(zt, zb_pool=zb)
        self.assertEqual(a, b)


class DegradedPathTest(unittest.TestCase):
    """炸板池不可用: L1 旧归档只数 / L2 touched_high, 兜底下限 72% 且与上次取 max."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def _resolve(self, zt, zbd=0, prev=None):
        with mock.patch.object(run_all, "fetch_zb_pool", return_value=None):
            return run_all.resolve_sentiment(zt, zbd_count=zbd, prev_sent=prev,
                                             history_path=self.tmp.name)

    def test_a_l2_floor_72(self):
        sent = self._resolve(_zt(n=10, zbc=0), zbd=0)
        self.assertTrue(sent["degraded"])
        self.assertEqual(sent["degraded_reason"], "zb_pool_unavailable_touched_high")
        self.assertEqual(sent["blow_up_true_rate"], 72.0, "L2 兜底下限 72%")
        self.assertEqual(sent["phase"], "冰点/退潮")
        self.assertFalse(sent["strategies_on"])

    def test_b_not_below_previous(self):
        prev = {"phase": "分歧期", "strategies_on": True, "blow_up_true_rate": 95.0,
                "caliber": "zb_pool_abcd_v1"}
        sent = self._resolve(_zt(n=10, zbc=0), zbd=0, prev=prev)
        self.assertGreaterEqual(sent["blow_up_true_rate"], 95.0, "不得低于上次")

    def test_c_phase_not_looser(self):
        prev = {"phase": "分歧期", "strategies_on": True, "blow_up_true_rate": 60.0,
                "caliber": "zb_pool_abcd_v1"}
        sent = self._resolve(_zt(n=10, zbc=0), zbd=0, prev=prev)
        self.assertGreaterEqual(run_all._POOL_PHASE_RANK[sent["phase"]],
                                run_all._POOL_PHASE_RANK[prev["phase"]])
        self.assertFalse(sent["strategies_on"], "不得从 False 翻 True (此处亦不得放宽)")

    def test_d_converges_instead_of_crashing(self):
        """降级路径一律不宽于冰点: 不抛异常, phase/strategies_on 保持最保守."""
        prev = {"phase": "冰点/退潮", "strategies_on": False,
                "blow_up_true_rate": 10.0, "zb_pool_count": 1,
                "caliber": "zb_pool_abcd_v1"}
        sent = self._resolve(_zt(n=10, zbc=1, lbc=2), zbd=0, prev=prev)
        self.assertEqual(sent["phase"], "冰点/退潮", "兜底 72% → 冰点")
        self.assertFalse(sent["strategies_on"])
        self.assertGreaterEqual(sent["blow_up_true_rate"], 72.0)

    def test_l1_history_count_and_old_archive_skipped(self):
        hist = {"sentiment": {"caliber": "zb_pool_abcd_v1", "zb_pool_count": 5,
                              "blow_up_true_rate": 40.0,
                              "phase": "分歧期", "strategies_on": True}}
        with (Path(self.tmp.name) / "2026-12-15.json").open("w", encoding="utf-8") as f:
            json.dump(hist, f)
        sent = self._resolve(_zt(n=10, zbc=1), zbd=0)
        self.assertEqual(sent["blow_up_basis"], "history")
        self.assertEqual(sent["zb_new_count"], 5)
        self.assertEqual(sent["blow_up_true_rate"], 72.0, "L1 同样受 72% 兜底下限")
        self.assertTrue(sent["degraded"])

        # 无 caliber 的旧档: 即使有 zb_pool_count 也不参与 L1
        (Path(self.tmp.name) / "2026-12-15.json").unlink()
        with (Path(self.tmp.name) / "2026-12-14.json").open("w", encoding="utf-8") as f:
            json.dump({"sentiment": {"zb_pool_count": 5, "phase": "冰点/退潮"}}, f)
        sent2 = self._resolve(_zt(n=10, zbc=1), zbd=2)
        self.assertEqual(sent2["blow_up_basis"], "touched_high", "旧档无 caliber 应跳过 → L2")
        self.assertEqual(sent2["zb_new_count"], 2)


class ZbPoolFetchTest(unittest.TestCase):
    def test_qdate_mismatch_returns_none(self):
        fake = json.dumps({"data": {"qdate": 20261215, "pool": []}})
        with mock.patch.object(run_all, "http_get", return_value=fake):
            self.assertIsNone(run_all.fetch_zb_pool("20261216"))

    def test_stale_meta_kept_when_not_strict(self):
        """strict=False 保留滞后 qdate, 供归档写 None + 来源标注 (PR #10 复核 P0)."""
        fake = json.dumps({"data": {"qdate": 20261215, "pool": []}})
        with mock.patch.object(run_all, "http_get", return_value=fake):
            meta = run_all.fetch_zb_pool("20261216", strict=False)
        self.assertIsNotNone(meta)
        self.assertEqual(meta["date"], "20261215")
        self.assertFalse(meta["fresh"])

    def test_http_failure_returns_none(self):
        with mock.patch.object(run_all, "http_get", return_value=None):
            self.assertIsNone(run_all.fetch_zb_pool("20261216"))

    def test_resolve_stale_qdate_records_source(self):
        """盘前池 qdate 滞后: 拒绝按当日使用, 但 sentiment 必须留来源供归档."""
        stale = {"date": "20261216", "requested": "20261217", "fresh": False,
                 "pool": [], "raw_pool": [], "raw_count": 0, "count": 0}
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(run_all, "fetch_zb_pool", return_value=stale), \
                self.assertLogs("banban", level="WARNING"):
            sent = run_all.resolve_sentiment(_zt(n=10, zbc=1, lbc=2), zbd_count=0,
                                             history_path=tmp)
        self.assertEqual(sent["zb_qdate"], "", "滞后 qdate 不得冒充当日")
        self.assertEqual(sent["zb_qdate_source"], "zb_pool_stale:20261216")
        self.assertTrue(sent["degraded"])


class ArchiveCaliberTest(unittest.TestCase):
    """归档落 zb_pool_count/zb_new_count/zb_qdate/caliber/degraded, B 只认 zb_new_count."""

    def _archive(self, sent):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "archive.json"
            with contextlib.redirect_stdout(io.StringIO()):
                backtest.archive_daily(sent=sent, strategies={}, output_path=str(out))
            with out.open(encoding="utf-8") as f:
                return json.load(f)["sentiment"]

    def test_archive_new_fields(self):
        sent = {"phase": "冰点/退潮", "blow_up_rate": 52.0, "blow_up_true_rate": 67.9,
                "zbd_count": 6, "zb_pool_count": 19, "zb_new_count": 17,
                "zb_qdate": "20261216", "caliber": "zb_pool_abcd_v1", "degraded": False,
                "blow_up_basis": "zb_pool", "strategies_on": False, "max_lianban": 3}
        a = self._archive(sent)
        self.assertEqual(a["zb_pool_count"], 19)
        self.assertEqual(a["zb_new_count"], 17)
        self.assertEqual(a["zb_qdate"], "20261216")
        self.assertEqual(a["caliber"], "zb_pool_abcd_v1", "新档固定写口径版本号")
        self.assertFalse(a["degraded"])
        self.assertEqual(a["zbd_count"], 6, "zbd_count 是盘中跳水实测, 与 B 分开")

    def test_archive_missing_qdate_writes_none_with_source(self):
        """zb_qdate 缺失: 归档写 null + 来源, 且能进 --stats (不再静默跳过)."""
        sent = {"phase": "冰点/退潮", "blow_up_true_rate": 79.07, "zbd_count": 4,
                "zb_pool_count": 0, "zb_new_count": 21, "zb_qdate": "",
                "zb_qdate_source": "zb_pool_stale:20261216",
                "caliber": "zb_pool_abcd_v1", "degraded": True,
                "blow_up_basis": "history", "strategies_on": False, "max_lianban": 3}
        a = self._archive(sent)
        self.assertIsNone(a["zb_qdate"], "缺失 qdate 必须写 None, 不写空串/错日期")
        self.assertEqual(a["zb_qdate_source"], "zb_pool_stale:20261216")
        self.assertEqual(backtest._archive_missing_fields({"sentiment": a}), [],
                         "None + 来源标注的归档必须能进统计")

    def test_archive_limit_up_count_readable_by_heat(self):
        """归档必须落 limit_up_count, 且热度读取器能按归档日期读到 (否则 n 永远 1/60)."""
        sent = {"phase": "回暖", "blow_up_rate": 52.0, "blow_up_true_rate": 60.0,
                "zbd_count": 3, "zb_pool_count": 5, "zb_new_count": 8,
                "zb_qdate": "20261218", "caliber": "zb_pool_abcd_v1", "degraded": False,
                "blow_up_basis": "zb_pool", "strategies_on": True, "max_lianban": 4,
                "limit_up_count": 32}
        today = time.strftime("%Y%m%d")
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / f"{today}.json"
            with contextlib.redirect_stdout(io.StringIO()):
                backtest.archive_daily(sent=sent, strategies={}, output_path=str(out))
            archived = json.loads(out.read_text(encoding="utf-8"))["sentiment"]
            self.assertEqual(archived["limit_up_count"], 32, "归档白名单必须保留涨停家数")
            self.assertIsInstance(archived["limit_up_count"], int, "类型与 sentiment 一致 (int)")
            # 归档日期写 YYYY-MM-DD, 热度读取侧要能归一后读到主档
            self.assertEqual(run_all.load_zt_count_history(tmp).get(today), 32)

    def test_old_sentiment_no_zbd_fallback(self):
        """旧 JSON 重归档: 不写 zb_*/caliber, 原样保留 zbd_count/basis."""
        sent = {"phase": "冰点/退潮", "blow_up_rate": 52.0, "blow_up_true_rate": 67.9,
                "zbd_count": 6, "blow_up_basis": "true", "strategies_on": False}
        a = self._archive(sent)
        for key in ("zb_new_count", "zb_pool_count", "zb_qdate", "caliber"):
            self.assertNotIn(key, a, f"旧 JSON 重归档不得补 {key}")
        self.assertEqual(a["zbd_count"], 6)
        self.assertEqual(a["blow_up_basis"], "true")
        self.assertFalse(a["degraded"])

    def test_new_archive_omits_none_b(self):
        """zb_new_count=None 时不写 null 字段."""
        sent = {"phase": "冰点/退潮", "blow_up_true_rate": 50.0, "zbd_count": 3,
                "zb_pool_count": 6, "zb_new_count": None,
                "caliber": "zb_pool_abcd_v1", "degraded": True}
        a = self._archive(sent)
        self.assertEqual(a["caliber"], "zb_pool_abcd_v1")
        self.assertEqual(a["zb_pool_count"], 6)
        self.assertNotIn("zb_new_count", a, "None 字段不写 null")
        self.assertTrue(a["degraded"])


class ZbOverlapTest(unittest.TestCase):
    """ZT/ZB 有重叠时的合成用例: B 只算去重后新增, zbd_count 不混入 B."""

    def test_overlap_dedup_and_zbd_split(self):
        zt = _zt(n=10, zbc=2, lbc=2)
        zt_codes = {r["c"] for r in zt}
        overlap = [{"c": c, "n": "重叠", "zbc": 1, "lbc": 1} for c in list(zt_codes)[:2]]
        fresh = [{"c": "600090", "n": "新增A", "zbc": 1, "lbc": 1},
                 {"c": "600091", "n": "新增B", "zbc": 1, "lbc": 1}]
        sent = run_all.analyze_sentiment(zt, zb_pool=overlap + fresh, zb_qdate="20261216")
        self.assertEqual(sent["zb_pool_count"], 4, "炸板池主板非ST只数")
        self.assertEqual(sent["zb_new_count"], 2, "B = 与涨停池去重后的新增")
        self.assertEqual(sent["blow_up_true_rate"], 33.33, "(A+B)/(C+B) = (2+2)/(10+2)")
        self.assertEqual(sent["blow_up_basis"], "zb_pool")
        self.assertEqual(sent["caliber"], "zb_pool_abcd_v1")
        self.assertEqual(sent["zbd_count"], 0, "主路径 zbd_count 不冒充 B")
        self.assertFalse(sent["degraded"])


class L1FieldPriorityTest(unittest.TestCase):
    """L1 旧归档: B 优先 zb_new_count, 旧归档只有 zb_pool_count 时回退; 两者都缺走 L2."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def _resolve(self, zt, zbd=0, prev=None):
        with mock.patch.object(run_all, "fetch_zb_pool", return_value=None):
            return run_all.resolve_sentiment(zt, zbd_count=zbd, prev_sent=prev,
                                             history_path=self.tmp.name)

    def test_only_zb_new_count(self):
        prev = {"phase": "回暖期", "strategies_on": True, "blow_up_true_rate": 20.0,
                "caliber": "zb_pool_abcd_v1", "zb_new_count": 3}
        sent = self._resolve(_zt(n=10, zbc=1, lbc=2), prev=prev)
        self.assertEqual(sent["blow_up_basis"], "history")
        self.assertEqual(sent["zb_new_count"], 3, "B 取 zb_new_count")
        self.assertEqual(sent["blow_up_true_rate"], 72.0, "降级兜底下限 72%")
        self.assertTrue(sent["degraded"])

    def test_both_counts_present_prefers_zb_new(self):
        prev = {"phase": "回暖期", "strategies_on": True, "blow_up_true_rate": 20.0,
                "caliber": "zb_pool_abcd_v1", "zb_pool_count": 9, "zb_new_count": 3}
        sent = self._resolve(_zt(n=10, zbc=1, lbc=2), prev=prev)
        self.assertEqual(sent["zb_new_count"], 3, "不得用 zb_pool_count 的 9")
        self.assertEqual(sent["blow_up_true_rate"], 72.0, "降级兜底下限 72%")

    def test_legacy_without_caliber_goes_l2(self):
        """旧档无 caliber 即使有 zb_pool_count, 也不参与 L1, 一律 L2."""
        with tempfile.TemporaryDirectory() as tmp:
            with (Path(tmp) / "2026-12-15.json").open("w", encoding="utf-8") as f:
                json.dump({"sentiment": {"zb_pool_count": 4, "phase": "回暖期"}}, f)
            with mock.patch.object(run_all, "fetch_zb_pool", return_value=None):
                sent = run_all.resolve_sentiment(_zt(n=10, zbc=1, lbc=2), zbd_count=2,
                                                 history_path=tmp)
        self.assertEqual(sent["blow_up_basis"], "touched_high")
        self.assertEqual(sent["zb_new_count"], 2, "旧档 B 不被信任")
        sent2 = self._resolve(_zt(n=10, zbc=1, lbc=2), zbd=2,
                              prev={"zb_pool_count": 4, "phase": "回暖期"})
        self.assertEqual(sent2["blow_up_basis"], "touched_high", "显式 prev 无 caliber 同样不信任")
        self.assertEqual(sent2["zb_new_count"], 2)

    def test_b_zero_is_legitimate_not_missing(self):
        """zb_new_count=0 是合法 B, 不得按 or 回退到 zb_pool_count."""
        prev = {"phase": "冰点/退潮", "strategies_on": False,
                "caliber": "zb_pool_abcd_v1", "zb_new_count": 0, "zb_pool_count": 19}
        sent = self._resolve(_zt(n=29, zbc=17, lbc=2), prev=prev)
        self.assertEqual(sent["blow_up_basis"], "history")
        self.assertEqual(sent["zb_new_count"], 0, "B=0 必须保留, 不能用 19")
        self.assertEqual(sent["blow_up_true_rate"], 72.0, "降级兜底下限 72%")

    def test_both_missing_goes_l2(self):
        prev = {"phase": "主升期", "strategies_on": True, "blow_up_true_rate": 10.0}
        sent = self._resolve(_zt(n=10, zbc=1, lbc=2), zbd=2, prev=prev)
        self.assertEqual(sent["blow_up_basis"], "touched_high", "两者都缺 → L2")
        self.assertEqual(sent["degraded_reason"], "zb_pool_unavailable_touched_high")
        self.assertEqual(sent["zb_new_count"], 2, "L2 用盘中跳水数")
        self.assertGreaterEqual(sent["blow_up_true_rate"], 50.0, "L2 兜底下限 50%")

    def test_empty_archive_history_goes_l2(self):
        with (Path(self.tmp.name) / "2026-12-14.json").open("w", encoding="utf-8") as f:
            json.dump({"sentiment": {"phase": "冰点/退潮"}}, f)  # 旧归档无 zb 字段
        sent = self._resolve(_zt(n=10, zbc=1), zbd=2)
        self.assertEqual(sent["blow_up_basis"], "touched_high")


class CaliberReadSideTest(unittest.TestCase):
    """caliber 版本号: 新档 v1; 旧档读取侧推导 legacy_pool_v0, 不写回文件."""

    def test_legacy_caliber_derived_without_writeback(self):
        with tempfile.TemporaryDirectory() as tmp:
            fp = Path(tmp) / "2026-12-15.json"
            fp.write_text(json.dumps({"sentiment": {"phase": "冰点/退潮",
                                                   "blow_up_rate": 52.0,
                                                   "zb_pool_count": 5}}), encoding="utf-8")
            before = fp.read_text(encoding="utf-8")
            got = run_all._history_sentiments(tmp)
            self.assertEqual(got[0]["caliber"], "legacy_pool_v0")
            self.assertEqual(fp.read_text(encoding="utf-8"), before,
                             "读取侧推导 caliber 不得写回归档文件")

    def test_new_caliber_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            fp = Path(tmp) / "2026-12-16.json"
            fp.write_text(json.dumps({"sentiment": {"phase": "冰点/退潮",
                                                   "caliber": "zb_pool_abcd_v1"}}),
                          encoding="utf-8")
            self.assertEqual(run_all._history_sentiments(tmp)[0]["caliber"],
                             "zb_pool_abcd_v1")

    def test_old_archive_without_zb_fields_goes_l2(self):
        """旧档无 zb_* 且只有 zbd_count: 不回退 zbd_count, 一律 L2."""
        with tempfile.TemporaryDirectory() as tmp:
            fp = Path(tmp) / "2026-12-15.json"
            fp.write_text(json.dumps({"sentiment": {"phase": "回暖期",
                                                   "blow_up_true_rate": 20.0,
                                                   "zbd_count": 7}}), encoding="utf-8")
            with mock.patch.object(run_all, "fetch_zb_pool", return_value=None):
                sent = run_all.resolve_sentiment(_zt(n=10, zbc=1, lbc=2), zbd_count=2,
                                                 history_path=tmp)
        self.assertEqual(sent["blow_up_basis"], "touched_high")
        self.assertEqual(sent["zb_new_count"], 2, "只认本次盘中跳水, 不用旧档 zbd_count=7")
        self.assertEqual(sent["degraded_reason"], "zb_pool_unavailable_touched_high")

    def test_old_json_rearchived_then_resolve_goes_l2(self):
        """旧 JSON 重归档不得补 zb_*: 之后 ZB 池挂掉仍走 L2, 不被贴成 L1."""
        old = {"phase": "冰点/退潮", "blow_up_rate": 52.0, "blow_up_true_rate": 67.9,
               "zbd_count": 6, "blow_up_basis": "true", "strategies_on": False}
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "2026-12-15.json"
            with contextlib.redirect_stdout(io.StringIO()):
                backtest.archive_daily(sent=old, strategies={}, output_path=str(out))
            archived = json.loads(out.read_text(encoding="utf-8"))["sentiment"]
            self.assertNotIn("zb_new_count", archived, "重归档不得补 B=0")
            self.assertNotIn("zb_pool_count", archived)
            with mock.patch.object(run_all, "fetch_zb_pool", return_value=None):
                sent = run_all.resolve_sentiment(_zt(n=10, zbc=5, lbc=2), zbd_count=5,
                                                 history_path=tmp)
        self.assertEqual(sent["blow_up_basis"], "touched_high")
        self.assertEqual(sent["zb_new_count"], 5, "L2 只用本次盘中跳水")
        self.assertEqual(sent["blow_up_true_rate"], 72.0, "降级兜底下限 72%")


class MissingFieldTest(unittest.TestCase):
    """zbc 缺失按保守侧 degraded 并倾向 L2; lbc 缺失不得静默默认."""

    @staticmethod
    def _zt_missing(field, n=10):
        rows = []
        for i in range(n):
            r = {"c": f"6000{i:02d}", "n": f"测试{i}"}
            if field != "zbc":
                r["zbc"] = 1 if i == 0 else 0
            if field != "lbc":
                r["lbc"] = 2
            rows.append(r)
        return rows

    def test_zbc_missing_degrades(self):
        zb = [{"c": "600099", "n": "炸板", "zbc": 1, "lbc": 1}]
        sent = run_all.analyze_sentiment(self._zt_missing("zbc"), zb_pool=zb)
        self.assertTrue(sent["degraded"], "zbc 缺失不能当没炸过")
        self.assertIn("zt_pool_zbc_missing", sent["degraded_reason"])
        self.assertGreaterEqual(sent["blow_up_true_rate"], 50.0, "按保守下限处理")

    def test_zbc_missing_resolve_goes_l2(self):
        zb = {"pool": [{"c": "600099", "n": "炸板", "zbc": 1, "lbc": 1}],
              "date": "20261216"}
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(run_all, "fetch_zb_pool", return_value=zb):
            sent = run_all.resolve_sentiment(self._zt_missing("zbc"), zbd_count=2,
                                             history_path=tmp)
        self.assertEqual(sent["blow_up_basis"], "touched_high", "倾向 L2")
        self.assertIn("zt_pool_zbc_missing", sent["degraded_reason"])

    def test_lbc_missing_not_silent(self):
        with self.assertLogs("banban", level="WARNING") as cm:
            sent = run_all.analyze_sentiment(self._zt_missing("lbc"))
        self.assertTrue(sent["degraded"], "lbc 缺失必须标 degraded")
        self.assertIn("zt_pool_lbc_missing", sent["degraded_reason"])
        self.assertTrue(any("lbc" in m for m in cm.output), "应输出 lbc 缺失 warning")


class MissingFieldLiveTest(unittest.TestCase):
    """live 路径: fetch_zt_pool 归一化后仍保留 zbc/lbc 缺失态."""

    @staticmethod
    def _live_pool(rows):
        raw = json.dumps({"data": {"qdate": "20261216", "pool": rows}})
        with mock.patch.object(run_all, "http_get", return_value=raw):
            return run_all.fetch_zt_pool("20261216")["pool"]

    def test_zbc_missing_survives_normalization(self):
        rows = self._live_pool([{"c": "600000", "n": "甲", "lbc": 2},
                                {"c": "600001", "n": "乙", "lbc": 3}])
        self.assertIsNone(rows[0]["zbc"], "归一化不得把缺失 zbc 补成 0")
        with self.assertLogs("banban", level="WARNING"):
            sent = run_all.analyze_sentiment(rows)
        self.assertTrue(sent["degraded"], "live 缺 zbc 必须 degraded")
        self.assertIn("zt_pool_zbc_missing", sent["degraded_reason"])
        self.assertGreaterEqual(sent["blow_up_true_rate"], 50.0)

    def test_lbc_missing_survives_normalization(self):
        rows = self._live_pool([{"c": "600000", "n": "甲", "zbc": 0},
                                {"c": "600001", "n": "乙", "zbc": 0}])
        self.assertIsNone(rows[0]["lbc"], "归一化不得把缺失 lbc 补成 1")
        with self.assertLogs("banban", level="WARNING") as cm:
            sent = run_all.analyze_sentiment(rows)
        self.assertTrue(sent["degraded"])
        self.assertIn("zt_pool_lbc_missing", sent["degraded_reason"])
        self.assertTrue(any("lbc" in m for m in cm.output))
        self.assertEqual(sent["max_lianban"], 0, "不得静默造出 max_lianban=1")

    def test_empty_or_non_numeric_fields_do_not_raise(self):
        """空串/非数字按缺失处理, 不抛 ValueError; null 同样按缺失."""
        rows = self._live_pool([{"c": "600000", "n": "甲", "zbc": "", "lbc": "abc"},
                                {"c": "600001", "n": "乙", "zbc": None, "lbc": None}])
        self.assertIsNone(rows[0]["zbc"])
        self.assertIsNone(rows[0]["lbc"])
        with self.assertLogs("banban", level="WARNING"):
            sent = run_all.analyze_sentiment(rows)
        self.assertTrue(sent["degraded"])
        self.assertIn("zt_pool_zbc_missing", sent["degraded_reason"])
        self.assertIn("zt_pool_lbc_missing", sent["degraded_reason"])


class WeightExportTest(unittest.TestCase):
    def test_all_legacy_does_not_overwrite_existing(self):
        with tempfile.TemporaryDirectory() as tmp:
            hist = Path(tmp) / "history"
            hist.mkdir()
            (hist / "2026-12-15.json").write_text(json.dumps({
                "sentiment": {"phase": "冰点/退潮"},
                "s1": [{"code": "600000", "d1_gain": 1.0}],
            }), encoding="utf-8")
            out = Path(tmp) / "strategy_weights.json"
            out.write_text('{"keep": true}', encoding="utf-8")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                w = backtest.export_weights(history_path=str(hist), out_path=str(out))
            self.assertEqual(w, {}, "全旧档不产出权重")
            self.assertEqual(out.read_text(encoding="utf-8"), '{"keep": true}',
                             "空结果不得覆盖已有权重文件")
            self.assertIn("不覆盖", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
