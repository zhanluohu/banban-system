"""今日环境 / 涨停家数热度回归.

口径 (2026-12-17):
  - 页面「今日环境」只读 JSON env 字段, 页面不硬编码任何数字
  - 涨停家数热度 = 今日涨停家数 ÷ 近 60 个交易日涨停家数中位数
    阈值唯一来源 RULES['涨停家数热度'] (≥1.2 偏热 / ≤0.8 偏冷)
  - 历史不足 60 个交易日 → available=False + level='历史不足', 不按 0 或估算值猜
  - 热度只展示, 不进任何筛选/仓位/推送
  - 炸板三分量 (2026-12-18 P0): 合计 = 池内 A + 池外新增 B,
    真实炸板率 = 合计 / (涨停 + 池外新增) → 页面「炸板 47（池内 30 + 池外 17）」可自行验算
"""
import inspect
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import run_all  # noqa: E402

INDEX_HTML = ROOT / "pages" / "index.html"
FIX = ROOT / "tests" / "fixtures"
NODE = shutil.which("node")


def _seed(tmp, counts):
    """按日期顺序写归档: counts = [n1, n2, ...] → 20260101 起连续 8 位日期."""
    base = 20260101
    for i, n in enumerate(counts):
        d = str(base + i)
        path = Path(tmp) / f"{d}.json"
        path.write_text(json.dumps({"date": d, "sentiment": {"limit_up_count": n}}),
                        encoding="utf-8")


class ZtHeatTest(unittest.TestCase):
    def test_rules_thresholds(self):
        r = run_all.RULES["涨停家数热度"]
        self.assertEqual(r["窗口"], 60)
        self.assertEqual(r["偏热倍数"], 1.2)
        self.assertEqual(r["偏冷倍数"], 0.8)
        self.assertEqual(run_all.ZT_HEAT_WINDOW, 60)

    def test_insufficient_history_is_not_guessed(self):
        with tempfile.TemporaryDirectory() as tmp:
            _seed(tmp, [50] * 10)
            heat = run_all.build_zt_heat(history_dir=tmp, today_count=48, date_str="20260111")
        self.assertFalse(heat["available"])
        self.assertEqual(heat["level"], "历史不足")
        self.assertIsNone(heat["median"])
        self.assertIsNone(heat["ratio"])
        self.assertEqual(heat["n"], 11)
        self.assertIn("历史不足", heat["note"])

    def test_hot_when_ratio_at_or_above_1_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            _seed(tmp, [50] * 59)          # 59 天 + 今日 = 60
            heat = run_all.build_zt_heat(history_dir=tmp, today_count=60, date_str="20260160")
        self.assertTrue(heat["available"])
        self.assertEqual(heat["median"], 50.0)
        self.assertEqual(heat["ratio"], 1.2)
        self.assertEqual(heat["level"], "偏热")

    def test_cold_when_ratio_at_or_below_0_8(self):
        with tempfile.TemporaryDirectory() as tmp:
            _seed(tmp, [50] * 59)
            heat = run_all.build_zt_heat(history_dir=tmp, today_count=40, date_str="20260160")
        self.assertEqual(heat["ratio"], 0.8)
        self.assertEqual(heat["level"], "偏冷")

    def test_neutral_between_thresholds(self):
        with tempfile.TemporaryDirectory() as tmp:
            _seed(tmp, [50] * 59)
            heat = run_all.build_zt_heat(history_dir=tmp, today_count=50, date_str="20260160")
        self.assertEqual(heat["level"], "中性")

    def test_window_uses_last_60_days_only(self):
        """超过 60 天时只取最近 60 个交易日, 不被远古值拉偏."""
        with tempfile.TemporaryDirectory() as tmp:
            _seed(tmp, [999] * 10 + [50] * 50)
            heat = run_all.build_zt_heat(history_dir=tmp, today_count=50, date_str="20260161")
        self.assertEqual(heat["n"], 60)
        self.assertEqual(heat["median"], 50.0)

    def test_backup_archives_are_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            _seed(tmp, [50] * 59)
            (Path(tmp) / "20260160_re1.json").write_text(
                json.dumps({"date": "20260160", "sentiment": {"limit_up_count": 5}}),
                encoding="utf-8")
            heat = run_all.build_zt_heat(history_dir=tmp, today_count=50, date_str="20260160")
        self.assertEqual(heat["n"], 60)
        self.assertEqual(heat["median"], 50.0)


class EnvBlockTest(unittest.TestCase):
    def test_run_emits_env_block(self):
        """run() 必须输出 env 区块 (字段齐全), 热度由 build_zt_heat 现算."""
        src = inspect.getsource(run_all.run)
        self.assertIn("'env':", src)
        for key in ("'phase'", "'blow_up_true_rate'", "'max_board'", "'zt_count'",
                    "'dt_count'", "'zt_heat': build_zt_heat("):
            self.assertIn(key, src, f"run() env 缺 {key}")
        self.assertIn("**build_env_zb(sent)", src, "env 必须带炸板三分量 (合计可反算)")
        helper = inspect.getsource(run_all.build_env_zb)
        for key in ("'zb_count'", "'zb_pool_count'", "'zb_new_count'", "'zb_total_count'"):
            self.assertIn(key, helper, f"build_env_zb 缺 {key}")
        # 热度结构契约 (直接调函数, 不依赖当日 JSON 是否已重生成)
        heat = run_all.build_zt_heat(history_dir=str(ROOT / "history"), today_count=48)
        for key in ("available", "level", "window", "n", "median", "ratio", "thresholds"):
            self.assertIn(key, heat)

    def test_page_reads_env_and_has_history_block(self):
        src = INDEX_HTML.read_text(encoding="utf-8")
        self.assertIn('id="env_bar"', src)
        self.assertIn("renderEnv", src)
        self.assertIn("d.env", src)
        self.assertIn('id="hist_conclusion"', src)
        self.assertIn("open", src.split('id="hist_conclusion"', 1)[1][:40], "历史结论默认展开")

    def test_history_block_cites_reports(self):
        src = INDEX_HTML.read_text(encoding="utf-8")
        block = src.split('id="hist_conclusion"', 1)[1].split("</details>", 1)[0]
        # 2026-12-17 起唯一对外口径 = 合法 T+1; 旧当日回转的基准对照数字必须从页面移除
        self.assertIn("docs/口径-gap与胜率归因.md", block)
        # 2026-12-19 用户拍板: 基准对照整块删除 (页面占位一起清), 不再保留「待重算」占位
        self.assertNotIn("基准对照", block)
        self.assertNotIn("−0.29%", block)
        self.assertNotIn("−66.9%", block)
        for phrase in ("−0.60%", "41.8%", "不提供买入建议"):
            self.assertIn(phrase, block)

    def test_env_bar_has_no_hardcoded_metrics(self):
        """今日环境区块的数字必须来自 JSON: 页面里只允许出现字段名与阈值文案."""
        src = INDEX_HTML.read_text(encoding="utf-8")
        fn = src.split("function renderEnv(", 1)[1].split("\nfunction ", 1)[0]
        for hard in ("66.67", "48", "23", "12"):   # 今日数值不得写死
            self.assertNotIn(f"'{hard}'", fn)
            self.assertNotIn(f">{hard}<", fn)


def _zt(n=10, zbc=0, lbc=2):
    """合成主板涨停池: n 只, 前 zbc 只炸过板."""
    return [{"c": f"6000{i:02d}", "n": f"测试{i}", "zbc": 1 if i < zbc else 0, "lbc": lbc}
            for i in range(n)]


def _zb(codes):
    return [{"c": code, "n": "炸" + code} for code in codes]


class EnvZbBreakdownTest(unittest.TestCase):
    """env 炸板三分量: 合计 = 池内 + 池外新增, 且能与真实炸板率互相反算."""

    def test_identity_with_pool_overlap(self):
        """炸板池有 3 只与涨停池重叠: 合计只加去重后的 B, 页面 47 / (50+17) 才等于 70.15%."""
        zt = _zt(50, zbc=30)
        zb = _zb([f"6030{i:02d}" for i in range(17)] + ["600000", "600001", "600002"])
        sent = run_all.analyze_sentiment(zt, zb_pool=zb)
        env = run_all.build_env_zb(sent)
        self.assertEqual(env["zb_count"], 30, "池内炸板 A")
        self.assertEqual(env["zb_new_count"], 17, "池外新增 B")
        self.assertEqual(env["zb_pool_count"], 20, "炸板池只数 (去重前)")
        self.assertEqual(env["zb_total_count"], 47, "炸板合计 = 池内 30 + 池外 17")
        calc = env["zb_total_count"] / (sent["limit_up_count"] + env["zb_new_count"]) * 100
        self.assertAlmostEqual(calc, sent["blow_up_true_rate"], delta=0.01,
                               msg="合计 / (涨停 + 池外新增) 必须等于真实炸板率")

    def test_identity_matches_1216_fixture(self):
        """12-16 实测档 (C=32/A=18/B=21/无重叠): 47/67 式反算同样成立."""
        with (FIX / "zt_20261216.json").open(encoding="utf-8") as f:
            zt = json.load(f)["data"]["pool"]
        with (FIX / "zb_20261216.json").open(encoding="utf-8") as f:
            zb = json.load(f)["data"]["pool"]
        sent = run_all.analyze_sentiment(zt, zb_pool=zb)
        env = run_all.build_env_zb(sent)
        self.assertEqual((env["zb_count"], env["zb_new_count"], env["zb_total_count"]),
                         (18, 21, 39))
        calc = env["zb_total_count"] / (sent["limit_up_count"] + env["zb_new_count"]) * 100
        self.assertAlmostEqual(calc, sent["blow_up_true_rate"], delta=0.01)
        self.assertEqual(sent["blow_up_true_rate"], 73.58)

    def test_missing_fields_degrade_to_none(self):
        """老档/降级缺字段: 一律 None, 不拼 0 也不编造合计."""
        empty = run_all.build_env_zb({})
        for key in ("zb_count", "zb_pool_count", "zb_new_count", "zb_total_count"):
            self.assertIsNone(empty[key], f"{key} 缺字段应为 None")
        partial = run_all.build_env_zb({"blow_up_count": 30})
        self.assertEqual(partial["zb_count"], 30)
        self.assertIsNone(partial["zb_total_count"], "缺 B 时不猜合计")


def _js_fn(src, name):
    """从 index.html 截出顶层 function 源码 (node 实跑用)."""
    start = src.index(f"function {name}(")
    end = src.index("\nfunction ", start + 1)
    return src[start:end]


@unittest.skipUnless(NODE, "node 不可用, 跳过页面渲染实跑")
class EnvBarRenderTest(unittest.TestCase):
    """页面「今日环境」实跑: 炸板家数必须带两个分项, 老快照缺字段不崩."""

    @classmethod
    def setUpClass(cls):
        src = INDEX_HTML.read_text(encoding="utf-8")
        cls.asnum_src = _js_fn(src, "asNum")
        cls.render_src = _js_fn(src, "renderEnv")

    def _render(self, env, sent):
        script = "\n".join([
            self.asnum_src,
            self.render_src,
            "const box = {innerHTML:'', style:{}};",
            "globalThis.document = {getElementById: () => box};",
            f"renderEnv({json.dumps(env, ensure_ascii=False)}, "
            f"{json.dumps(sent, ensure_ascii=False)});",
            "process.stdout.write(box.innerHTML);",
        ])
        proc = subprocess.run([NODE, "-e", script], capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, f"页面渲染报错: {proc.stderr}")
        return proc.stdout

    def test_renders_total_with_two_parts(self):
        html = self._render({"zt_count": 50, "blow_up_true_rate": 70.15,
                             "zb_count": 30, "zb_pool_count": 30,
                             "zb_new_count": 17, "zb_total_count": 47}, {})
        self.assertIn("炸板家数", html)
        self.assertIn(">47<", html, "合计必须显示")
        self.assertIn("池内 30", html)
        self.assertIn("池外 17", html)

    def test_old_snapshot_without_new_fields(self):
        """老快照只有 blow_up_count: 退回原显示, 不出现 undefined/NaN."""
        html = self._render({}, {"blow_up_count": 30, "limit_up_count": 50})
        self.assertIn("炸板家数", html)
        self.assertIn(">30<", html)
        self.assertNotIn("undefined", html)
        self.assertNotIn("NaN", html)
        self.assertNotIn("池外", html)

    def test_partial_fields_do_not_crash(self):
        """只有合计没有分项: 只显示合计, 不报错也不显示半截表达式."""
        html = self._render({"zb_total_count": 47, "zt_count": 50}, {})
        self.assertIn("炸板家数", html)
        self.assertIn(">47<", html)
        self.assertNotIn("池内", html)
        self.assertNotIn("undefined", html)
        self.assertNotIn("NaN", html)


class BannerZbCaliberTest(unittest.TestCase):
    """横幅炸板合计/炸板率必须用 zb_new_count, 不得把去重前的 zb_pool_count 当池外新增."""

    def test_banner_uses_zb_new_count(self):
        src = INDEX_HTML.read_text(encoding="utf-8")
        fn = src.split("function renderAll(", 1)[1].split("\nfunction ", 1)[0]
        self.assertIn("bannerZb(s)", fn, "横幅必须走 bannerZb 统一口径")
        code = "\n".join(l for l in fn.splitlines() if not l.strip().startswith("//"))
        self.assertNotIn("zb_pool_count", code, "横幅不得直接引用去重前的 zb_pool_count")
        self.assertIn("zb_new_count", _js_fn(src, "bannerZb"))


@unittest.skipUnless(NODE, "node 不可用, 跳过横幅口径实跑")
class BannerZbRenderTest(unittest.TestCase):
    """横幅炸板口径实跑: 合计 = 池内 + 池外新增, 与 blow_up_true_rate 反算一致.

    核心用例: 炸板池 20 只, 其中 3 只同时在涨停池 → 池外新增 B = 17, 合计 = 池内 + 17.
    旧实现误用 zb_pool_count (20) 当 B, 会算成 池内 + 20, 炸板率也对不上真值.
    """

    @classmethod
    def setUpClass(cls):
        src = INDEX_HTML.read_text(encoding="utf-8")
        cls.asnum_src = _js_fn(src, "asNum")
        cls.banner_src = _js_fn(src, "bannerZb")

    def _banner(self, sent):
        script = "\n".join([
            self.asnum_src,
            self.banner_src,
            f"process.stdout.write(JSON.stringify(bannerZb("
            f"{json.dumps(sent, ensure_ascii=False)})));",
        ])
        proc = subprocess.run([NODE, "-e", script], capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, f"bannerZb 报错: {proc.stderr}")
        return json.loads(proc.stdout)

    def test_pool_overlap_only_counts_deduped_new(self):
        """炸板池 20 只、其中 3 只同时在涨停池: 合计 = 池内 + (20-3), 与真实炸板率一致."""
        zt = _zt(50, zbc=30)
        zb = _zb([f"6030{i:02d}" for i in range(17)] + ["600000", "600001", "600002"])
        sent = run_all.analyze_sentiment(zt, zb_pool=zb)
        self.assertEqual((sent["zb_pool_count"], sent["zb_new_count"]), (20, 17))

        banner = self._banner(sent)
        self.assertEqual(banner["total"], sent["blow_up_count"] + (20 - 3),
                         "合计必须 = 池内 30 + 池外新增 17, 不能加去重前的 20")
        self.assertEqual(banner["total"], 47)
        self.assertEqual(banner["expr"], "池内30 + 池外新增17",
                         "分项必须标池外新增 (去重后), 不是炸板池 20")
        self.assertAlmostEqual(
            banner["total"] / (sent["limit_up_count"] + sent["zb_new_count"]) * 100,
            sent["blow_up_true_rate"], delta=0.01,
            msg="横幅合计反算的炸板率必须等于 blow_up_true_rate")
        self.assertEqual(banner["formula"], "(30+17)/(50+17)")

    def test_old_snapshot_falls_back_without_nan(self):
        """老快照无 zb_new_count: 退回 zb_pool_count (保持旧行为), 不出现 undefined/NaN."""
        banner = self._banner({"blow_up_count": 18, "zb_pool_count": 21, "limit_up_count": 32})
        self.assertEqual(banner["total"], 39)
        self.assertEqual(banner["expr"], "池内18 + 炸板池21")
        self.assertEqual(banner["formula"], "(18+21)/(32+21)")
        self.assertNotIn("undefined", json.dumps(banner, ensure_ascii=False))
        self.assertNotIn("NaN", json.dumps(banner, ensure_ascii=False))

    def test_zero_new_count_is_kept(self):
        """zb_new_count=0 是合法值, 不得按 or 回退到 zb_pool_count."""
        banner = self._banner({"blow_up_count": 18, "zb_new_count": 0,
                               "zb_pool_count": 19, "limit_up_count": 32})
        self.assertEqual(banner["total"], 18)
        self.assertIn("池外新增0", banner["expr"])

    def test_only_in_pool_count(self):
        """只有池内炸板数: 合计 = 池内, 不拼半截表达式."""
        banner = self._banner({"blow_up_count": 18, "limit_up_count": 32})
        self.assertEqual(banner["total"], 18)
        self.assertEqual(banner["expr"], "")
        self.assertEqual(banner["formula"], "")


if __name__ == "__main__":
    unittest.main()
