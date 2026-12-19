"""观察模式回归基线 (2026-12-17 产品定位调整).

决定 (覆盖此前的「停推 s1/s5/s9/s10, 仍推 s3/s8」):
  - 依据 250 日合法 T+1 回测 (D+1 开盘买、D+2 收盘卖、扣 0.3%): 合成 -0.60%/笔、胜率 41.8%, 6/7 策略净负
  - 11 策略 push 一律 false → PUSH_KEYS 为空 → 不推送
  - positioning 统一「观察 · 不占仓位」, push_note 写明依据
代码与门槛不动, 看板照常展示 (数据/情绪/归档/回测/妖股榜/可买清单全保留).

覆盖:
  - manifest: 11 策略 push=false + push_status=observe + push_note 写明依据
  - PUSH_KEYS 为空; 全部策略仍在 STRATEGY_JSON_KEYS 里 (不删票)
  - pages/index.html 的 STRATS 仍包含全部 key, 且 key 顺序与 manifest front.order 一致
  - push_notify 在观察模式下不发任何消息
  - run_all.py --check-registry 同源自检仍全绿
"""
import json
import os
import re
import sys
import inspect
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import run_all  # noqa: E402
import backtest  # noqa: E402

MANIFEST = ROOT / "strategy_manifest.json"
INDEX_HTML = ROOT / "pages" / "index.html"

# 2026-12-17 观察模式: 全部 11 个策略 push=false (原「停推 5 个、仍推 s3/s8」已被覆盖)
PUSH_KEYS_EXPECTED = []

# 2026-12-19 用户拍板: s2/s4/s7/s11 统一置为观察(非候选源), 开关 = manifest.observe_keys
OBSERVE_EXPECTED = ["s2", "s4", "s7", "s11"]


def _manifest():
    with MANIFEST.open(encoding="utf-8") as f:
        return json.load(f)


def _strats_block():
    """取出 pages/index.html 里 const STRATS = [...] 的字面量块."""
    src = INDEX_HTML.read_text(encoding="utf-8")
    return src.split("const STRATS = [", 1)[1].split("];", 1)[0]


class PushPolicyTest(unittest.TestCase):
    def test_manifest_marks_every_strategy_observe(self):
        strategies = {s["key"]: s for s in _manifest()["strategies"]}
        self.assertEqual(len(strategies), 11, "观察模式不是删策略")
        for key, s in strategies.items():
            self.assertFalse(s.get("push"), f"{key} 必须 push=false")
            self.assertEqual(s.get("push_status"), "observe", f"{key} 必须标 observe")
            self.assertEqual(s.get("positioning"), "观察 · 不占仓位", f"{key} 定位必须是观察 · 不占仓位")
            note = s.get("push_note") or ""
            self.assertIn("250 日", note, f"{key} 必须写明 250 日回测依据")
            self.assertIn("合法 T+1", note, f"{key} 必须写明合法 T+1 口径")
            self.assertIn("净负", note, f"{key} 必须写明 6/7 策略净负的依据")

    def test_all_strategies_remain_in_json_keys(self):
        """观察模式 ≠ 下架: 11 策略仍参与扫描与 JSON 输出, 看板才有票可展示."""
        keys = set(run_all.STRATEGY_JSON_KEYS)
        self.assertEqual(set(run_all.CANON_SHORTS), set(run_all.CANON_SHORTS))
        self.assertEqual(len(keys), 11)
        for s in _manifest()["strategies"]:
            self.assertIn(s["key"], keys)

    def test_push_keys_is_empty(self):
        self.assertEqual(run_all.PUSH_KEYS, PUSH_KEYS_EXPECTED)
        self.assertEqual(run_all.PUSH_KEYS, [], "观察模式不得有任何推送策略")

    def test_frontend_strats_keep_all_and_match_manifest(self):
        block = _strats_block()
        keys = re.findall(r"\{key:'([^']+)'", block)
        want = [s["key"] for s in sorted(_manifest()["strategies"],
                                         key=lambda s: s["front"]["order"])]
        # key 不改、顺序不动, 只是定位标签变成「观察 · 不占仓位」
        self.assertEqual(keys, want)
        self.assertEqual(len(keys), 11)

    def test_frontend_observe_badge_matches_manifest(self):
        """看板定位标签由 manifest 的 positioning 驱动 (#24), 页面不再硬编码停推名单."""
        strategies = {s["key"]: s for s in _manifest()["strategies"]}
        for key, s in strategies.items():
            self.assertEqual(s.get("positioning"), "观察 · 不占仓位", key)
        # 页面读 manifest 渲染定位标签, 不再自带停推/可做名单
        src = INDEX_HTML.read_text(encoding="utf-8")
        self.assertIn("strategy_manifest.json", src)
        self.assertIn("positioning", src)
        self.assertNotIn("PAUSED_KEYS", src, "停推名单只应存在于 manifest")

    def test_push_message_sends_nothing_in_observe_mode(self):
        """观察模式: 有票也不发任何 webhook 消息."""
        out = {"date": "20261217"}
        for key in run_all.STRATEGY_JSON_KEYS:
            out[key] = [{"name": "观察票", "code": "600002"}]
        sent = {"phase": "震荡期", "advice": "test", "strategies_on": True,
                "blow_up_true_rate": 63.0, "max_lianban": 4}
        captured = {}

        def _fake_urlopen(req, timeout=None):
            captured["body"] = req.data.decode("utf-8")
            raise AssertionError("观察模式不应发起任何推送请求")

        with mock.patch.dict(os.environ, {"BANBAN_WEBHOOK": "https://example.invalid/hook"}), \
                mock.patch("urllib.request.urlopen", side_effect=_fake_urlopen):
            run_all.push_notify(out, sent, {})

        self.assertEqual(captured, {}, "观察模式必须一条都不推")

    def test_registry_check_passes(self):
        """run_all.py --check-registry 同源: manifest / STRATS / 推送白名单 15 项一致."""
        with mock.patch("builtins.print"):
            self.assertEqual(run_all.check_registry(), 0)

    # ===== 🧪 观察(非候选源)开关: s2/s4/s7/s11 =====
    def test_manifest_observe_switch(self):
        m = _manifest()
        self.assertEqual(m.get("observe_keys"), OBSERVE_EXPECTED,
                         "观察开关必须落在 manifest 顶层 observe_keys")
        self.assertIn("一键恢复", m.get("observe_note") or "",
                      "manifest 必须写明怎么恢复")
        shorts = {s["short"] for s in m["strategies"]}
        self.assertEqual(set(OBSERVE_EXPECTED) - shorts, set(), "observe 短码必须都在 strategies 里")

    def test_run_all_observe_scope(self):
        self.assertEqual(list(run_all.OBSERVE_SHORTS), OBSERVE_EXPECTED)
        want_keys = [s["key"] for s in _manifest()["strategies"] if s["short"] in OBSERVE_EXPECTED]
        self.assertEqual(run_all.OBSERVE_KEYS, want_keys)
        # 不推送 + 不占仓位: 两条硬约束
        for key in run_all.OBSERVE_KEYS:
            self.assertNotIn(key, run_all.PUSH_KEYS)
        self.assertEqual(set(OBSERVE_EXPECTED) & set(run_all.POSITION_SHORTS), set())
        self.assertIn("_calc_position(sent, s1, s3, s5)", inspect.getsource(run_all.run))

    def test_observe_skips_weight_truncation(self):
        src = inspect.getsource(run_all.run)
        self.assertIn("short in OBSERVE_SHORTS", src,
                      "观察策略必须跳过权重截断 (不进候选池输入)")

    def test_weights_export_excludes_observe(self):
        archive = [("2026-12-18.json", {
            "date": "2026-12-18",
            "sentiment": {"phase": "回暖期", "phase_version": "v2-fullmarket"},
            "s1": [{"code": "600001", "score": 80, "d1_gain": 2.0}],
            "s2": [{"code": "600002", "score": 70, "d1_gain": 3.0}],
            "s4": [{"code": "600003", "score": 70, "d1_gain": 1.0}],
            "s7": [{"code": "600004", "score": 70, "d1_gain": 2.0}],
            "s11": [{"code": "600005", "score": 60, "d1_gain": 1.5}],
        })]
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.object(backtest, "load_valid_archives", return_value=(archive, [])):
                weights = backtest.export_weights(history_path=td,
                                                  out_path=os.path.join(td, "w.json"))
        self.assertIn("s1", weights)
        for short in OBSERVE_EXPECTED:
            self.assertNotIn(short, weights, f"观察策略 {short} 不得进入权重导出")

    def test_page_labels_observe_and_hotboard(self):
        src = INDEX_HTML.read_text(encoding="utf-8")
        self.assertIn("observe_keys", src, "页面观察标签必须读 manifest.observe_keys")
        self.assertIn("meta.observe", src)
        self.assertIn("非候选源", src)
        # 妖股榜标题必须明标非候选源
        head = src.split("🔥 妖股榜 · 全市场主板多头刚启动", 1)[1][:300]
        self.assertIn("非候选源", head)
        # 四张观察卡不许残留「可买/推荐」话术
        for phrase in ("可买", "推荐"):
            self.assertNotIn(phrase, src.split("function renderCardHead", 1)[1].split("\nfunction ", 1)[0])

    def test_hot_boards_not_candidate_source(self):
        with (ROOT / "run_all_result.json").open(encoding="utf-8") as f:
            meta = (json.load(f).get("hot_boards") or {}).get("meta") or {}
        self.assertIs(meta.get("candidate_source"), False,
                      "妖股榜 meta 必须明标非候选源")


if __name__ == "__main__":
    unittest.main()
