"""持有期路径 / 退出规则的纯函数回归 (tools/hold_path_exit_rules.py).

只测离线逻辑: 出票解析 (s5 无 score)、一字板判定、A/B/C 三套退出规则、
T+1 首日可卖、D+10 未到期的 pending。网络取数不在单测里跑。
"""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import hold_path_exit_rules as H  # noqa: E402


def bars(closes, opens=None, highs=None, lows=None):
    out = []
    for k, c in enumerate(closes):
        o = opens[k] if opens else c
        out.append({'day': f'2026-01-{k + 1:02d}', 'open': str(o),
                    'high': str(highs[k] if highs else max(o, c)),
                    'low': str(lows[k] if lows else min(o, c)),
                    'close': str(c), 'volume': '1'})
    return out


class ParsePicksTest(unittest.TestCase):
    def test_handles_s5_without_score_and_s10_with_score(self):
        text = (
            '# 报告\n'
            '### s5 2板接力 — 共 2 个\n'
            '- 2025-12-05: 002585 双星新材, 605299 舒华体育\n'
            '### s10 龙虎榜 — 共 1 个\n'
            '- 2025-12-05: 600973 宝胜股份(score 105)\n'
            '### s11 影子 — 共 1 个\n'
            '- 2025-12-05: 600000 浦发银行(score 1)\n')
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'hb.md'
            path.write_text(text, encoding='utf-8')
            picks = H.parse_picks(path)
        self.assertEqual(picks, [
            ('s5', '20251205', '002585', '双星新材'),
            ('s5', '20251205', '605299', '舒华体育'),
            ('s10', '20251205', '600973', '宝胜股份'),
        ])


class EntryTest(unittest.TestCase):
    def test_sealed_all_day_is_flagged(self):
        b = bars([10, 11, 11], opens=[10, 11, 11], lows=[10, 11, 11])
        status, info = H.entry_info('s3', b, 0)     # s3 = D+1 开盘买
        self.assertEqual(status, 'ok')
        self.assertEqual(info['entry'], 11.0)
        self.assertTrue(info['entry_sealed'])

    def test_opened_board_is_not_sealed(self):
        b = bars([10, 11, 11], opens=[10, 11, 11], lows=[10, 10.9, 11])
        _, info = H.entry_info('s3', b, 0)
        self.assertTrue(info['entry_at_limit'])
        self.assertFalse(info['entry_sealed'])

    def test_s6_uses_d_close(self):
        b = bars([10, 9.5])
        status, info = H.entry_info('s6', b, 0)
        self.assertEqual(status, 'ok')
        self.assertEqual(info['entry'], 10.0)
        self.assertEqual(info['j'], 0)


class RuleTest(unittest.TestCase):
    def test_a_close_take_profit(self):
        b = bars([10, 10] + [10.6] * 9)
        res = H.simulate('A', 'close', b, 0, 1, 10.0)
        self.assertEqual(res['status'], 'ok')
        self.assertEqual(res['ret'], 5.7)          # +6% - 0.3%
        self.assertEqual(res['exit_idx'], 2)

    def test_a_gap_open_uses_open_price(self):
        b = bars([10, 10] + [10.6] * 9, opens=[10, 10] + [10.6] * 9)
        res = H.simulate('A', 'close', b, 0, 1, 10.0)
        self.assertEqual(res['ret'], 5.7)

    def test_a_stop_halves_then_holds_rest_to_d10(self):
        b = bars([10, 10, 9.0] + [9.0] * 8)
        res = H.simulate('A', 'close', b, 0, 1, 10.0)
        self.assertEqual(res['ret'], -10.3)        # 半仓 -10% + 半仓 -10% - 0.3%

    def test_b_halve_then_clear_on_d3(self):
        b = bars([10, 10, 9.5, 9.0] + [9.0] * 7)
        res = H.simulate('B', 'close', b, 0, 1, 10.0)
        self.assertEqual(res['ret'], -7.8)         # 0.5*-5 + 0.5*-10 - 0.3

    def test_c_pending_when_d10_missing(self):
        b = bars([10, 10, 10.5, 10.5, 10.5])
        self.assertEqual(H.simulate('C', 'close', b, 0, 1, 10.0)['status'], 'pending')
        res = H.simulate('A', 'close', b, 0, 1, 10.0)
        self.assertEqual(res['status'], 'ok')      # A 已在 D+2 止盈, 不依赖 D+10

    def test_no_sell_on_entry_day(self):
        """T+1: 入场日不能卖, D+2 才是第一可卖日."""
        b = bars([10, 10, 10.0] + [10.0] * 8, highs=[10, 10, 12.0] + [10.0] * 8)
        res = H.simulate('A', 'intraday', b, 0, 1, 10.0)
        # 入场日 high=10 不触发; D+2 high=12 触发, 成交在 10.5
        self.assertEqual(res['ret'], 4.7)


class DistTest(unittest.TestCase):
    def test_insufficient_below_30(self):
        self.assertTrue(H.dist([{'ret': 1.0, 'ld': False}])['insufficient'])
        self.assertFalse(H.dist([{'ret': 1.0, 'ld': False}] * 30)['insufficient'])

    def test_dedupe_prefers_strategy_order(self):
        trades = [
            {'date': '20260101', 'code': '600000', 'strategy': 's8'},
            {'date': '20260101', 'code': '600000', 'strategy': 's3'},
            {'date': '20260102', 'code': '600000', 'strategy': 's6'},
        ]
        got = {t['date']: t['strategy'] for t in H._dedupe(trades)}
        self.assertEqual(got, {'20260101': 's3', '20260102': 's6'})


if __name__ == '__main__':
    unittest.main()
