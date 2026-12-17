"""停推·观察回归基线 (2026-12-17 业务批准).

决定:
  - s1 竞价追板 / s5 2板接力 / s9 弱转强 / s10 龙虎榜: T+1 期望为负 → 停推观察
  - s7 冲板预警: 盘中实时信号无收盘快照、归档不存预警价 → 无法回测 → 停推观察
代码与门槛不动, 看板照常展示.

覆盖:
  - manifest: push=false + push_status=observe + push_note 写明逐策略理由
  - PUSH_KEYS 只含 s3/s8; 停推策略仍在 STRATEGY_JSON_KEYS 里 (不删票)
  - pages/index.html 的 STRATS 仍包含全部 key, 且 key 顺序与 manifest front.order 一致
  - 推送 markdown 不再出现停推策略 (推送文案与白名单同步)
  - run_all.py --check-registry 同源自检仍全绿
"""
import json
import os
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import run_all  # noqa: E402

MANIFEST = ROOT / "strategy_manifest.json"
INDEX_HTML = ROOT / "pages" / "index.html"

# 2026-12-17 停推清单: T+1 负期望 4 个 + 无法回测 1 个
PAUSED_KEYS = {
    "s1_chase_next_day",
    "s5_two_board_relay",
    "s_weak_turn",
    "s10_dragon_tiger",
}
NO_BACKTEST_KEYS = {"s7_charge_alert"}
PUSH_KEYS_EXPECTED = ["s3_eod_buy", "s8_prev_day_setup"]


def _manifest():
    with MANIFEST.open(encoding="utf-8") as f:
        return json.load(f)


def _strats_block():
    """取出 pages/index.html 里 const STRATS = [...] 的字面量块."""
    src = INDEX_HTML.read_text(encoding="utf-8")
    return src.split("const STRATS = [", 1)[1].split("];", 1)[0]


class PushPolicyTest(unittest.TestCase):
    def test_manifest_marks_paused_strategies(self):
        strategies = {s["key"]: s for s in _manifest()["strategies"]}
        self.assertEqual(len(strategies), 11, "停推不是删策略")
        for key in PAUSED_KEYS:
            s = strategies[key]
            self.assertFalse(s.get("push"), f"{key} 必须 push=false")
            self.assertEqual(s.get("push_status"), "observe", f"{key} 必须标 observe")
            note = s.get("push_note") or ""
            self.assertIn("T+1", note, f"{key} 必须写明停推理由")
            self.assertIn("停推观察", note)
        for key in NO_BACKTEST_KEYS:
            s = strategies[key]
            self.assertFalse(s.get("push"), f"{key} 必须 push=false")
            self.assertEqual(s.get("push_status"), "observe", f"{key} 必须标 observe")
            self.assertIn("无法回测", s.get("push_note") or "", f"{key} 必须写明无法回测")

    def test_paused_strategies_remain_in_json_keys(self):
        """停推 ≠ 下架: 停推策略仍参与扫描与 JSON 输出, 看板才有票可展示."""
        self.assertTrue((PAUSED_KEYS | NO_BACKTEST_KEYS) <= set(run_all.STRATEGY_JSON_KEYS))

    def test_push_keys_exclude_paused(self):
        self.assertEqual(run_all.PUSH_KEYS, PUSH_KEYS_EXPECTED)
        self.assertFalse((PAUSED_KEYS | NO_BACKTEST_KEYS) & set(run_all.PUSH_KEYS))

    def test_frontend_strats_keep_paused_and_match_manifest(self):
        block = _strats_block()
        keys = re.findall(r"\{key:'([^']+)'", block)
        want = [s["key"] for s in sorted(_manifest()["strategies"],
                                         key=lambda s: s["front"]["order"])]
        # key 不改、顺序不动, 只是多一个标题标注
        self.assertEqual(keys, want)
        self.assertTrue((PAUSED_KEYS | NO_BACKTEST_KEYS) <= set(keys), "停推策略不能从前端消失")

    def test_frontend_paused_badge_matches_manifest(self):
        """看板「停推·观察」标签由 manifest 的 positioning 驱动 (#24), 页面不再硬编码停推名单."""
        strategies = {s["key"]: s for s in _manifest()["strategies"]}
        for key in PAUSED_KEYS | NO_BACKTEST_KEYS:
            self.assertEqual(strategies[key].get("positioning"), "停推·观察", key)
        # 推送定位与业务结论一致: s3 可做, s6/s8 少做
        self.assertEqual(strategies["s3_eod_buy"].get("positioning"), "可做")
        self.assertEqual(strategies["s6_dragon_pullback"].get("positioning"), "少做")
        self.assertEqual(strategies["s8_prev_day_setup"].get("positioning"), "少做")
        # 页面读 manifest 渲染定位标签, 不再自带 PAUSED_KEYS 名单
        src = INDEX_HTML.read_text(encoding="utf-8")
        self.assertIn("strategy_manifest.json", src)
        self.assertIn("positioning", src)
        self.assertIn("停推·观察", src)
        self.assertNotIn("PAUSED_KEYS", src, "停推名单只应存在于 manifest")

    def test_push_message_excludes_paused(self):
        """推送文案与白名单同步: 停推策略有票也不进 webhook."""
        out = {"date": "20261217"}
        for key in run_all.STRATEGY_JSON_KEYS:
            out[key] = []
        for key in PAUSED_KEYS | NO_BACKTEST_KEYS:
            out[key] = [{"name": "停推票", "code": "600001"}]
        for key in PUSH_KEYS_EXPECTED:
            out[key] = [{"name": "推送票", "code": "600002"}]
        sent = {"phase": "震荡期", "advice": "test", "strategies_on": True,
                "blow_up_true_rate": 63.0, "max_lianban": 4}
        captured = {}

        class _Resp:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self):
                return b'{"errcode":0}'

        def _fake_urlopen(req, timeout=None):
            captured["body"] = req.data.decode("utf-8")
            return _Resp()

        with mock.patch.dict(os.environ, {"BANBAN_WEBHOOK": "https://example.invalid/hook"}), \
                mock.patch("urllib.request.urlopen", side_effect=_fake_urlopen):
            run_all.push_notify(out, sent, {})

        body = captured.get("body") or ""
        self.assertIn("推送票", body, "s3/s8 仍要推送")
        self.assertNotIn("停推票", body, "s1/s5/s7/s9/s10 有票也不能推送")

    def test_registry_check_passes(self):
        """run_all.py --check-registry 同源: manifest / STRATS / 推送白名单 14 项一致."""
        with mock.patch("builtins.print"):
            self.assertEqual(run_all.check_registry(), 0)


if __name__ == "__main__":
    unittest.main()
