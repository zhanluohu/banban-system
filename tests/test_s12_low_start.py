"""⑫ 低位启动 (s12) 回归基线 — 阈值/边界/异常跳过.

覆盖（对应用户验收清单）:
  - 一字板: 开=高=低=收 的涨停票照常入名单, 不给它开小灶也不静默丢掉
  - 3 板排除: 近 3 日涨停 3 次 / D0 连板 >2 → 剔除
  - 距离恰好 MA60 边界: close/MA60−1 == −20% 必须通过 (规则是 ≤)
  - 旧字段 dd250 仍在, 且不再作门槛
  - 批量信号日阈值: 99 否 / 100 是 / 101 是
  - K 线不足: <250 日跳过; <60 日按「上市不足」跳过
  - ST: 名称含 ST/退 的票不进候选
  - 无票日: 池里没有符合条件 → 返回 [], 页面显示「今日无符合条件」
另外锁死: 买入区间/加仓/止盈止损全部来自 RULES['低位启动'], 不推送/不进权重.
"""
import datetime
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import run_all  # noqa: E402
import backtest  # noqa: E402

CFG = run_all.RULES['低位启动']
D0 = '20261218'


def _bars(n=260, close=10.0, high=20.0, last=D0, one_word=False, volume='1000',
          ma60_dev=-0.25):
    """构造新浪日K (升序).

    ma60_dev: 让最后 60 根收盘均值满足目标偏离 (默认 -25%, 过新门槛);
    最后一根收盘 = close; 前 59 根统一调到 target_ma 所需值.
    """
    d = datetime.datetime.strptime(last, '%Y%m%d')
    prev = (close / (1 + ma60_dev) * 60 - close) / 59
    out = []
    for i in range(n):
        day = (d - datetime.timedelta(days=(n - 1 - i))).strftime('%Y-%m-%d')
        is_last = (i == n - 1)
        c = close if is_last else prev
        h = high if not is_last else (close if one_word else high)
        out.append({'day': day, 'open': str(c), 'high': str(h), 'low': str(c),
                    'close': str(c), 'volume': volume})
    return out


def _pool_row(code, name='测试股份', lb=1, zdp=10.0, hs=6.0, amount=2e8, ltsz=40e8,
              fbt=93009, zbc=0):
    return {'c': code, 'n': name, 'zdp': zdp, 'hs': hs, 'amount': amount,
            'ltsz': ltsz, 'fbt': fbt, 'zbc': zbc, 'lbc': lb}


class LowStartRowTest(unittest.TestCase):
    def test_ma60_exact_minus20_boundary_passes(self):
        """close/MA60−1 == −20% 属于「≤」, 必须通过 (A/B 新门槛)."""
        row, reason = run_all._low_start_row('600001', '边界股', D0, 1,
                                             _bars(close=10.0, high=20.0, ma60_dev=-0.20),
                                             pool_row=_pool_row('600001'))
        self.assertIsNone(reason)
        self.assertEqual(row['dev60'], -20.0)
        self.assertEqual(row['ma60'], 12.5)

    def test_ma60_above_minus20_is_rejected(self):
        """偏离 −19% (不够低) → 剔除."""
        row, reason = run_all._low_start_row('600002', '不够低', D0, 1,
                                             _bars(close=10.0, high=20.0, ma60_dev=-0.19),
                                             pool_row=_pool_row('600002'))
        self.assertIsNone(row)
        self.assertEqual(reason, 'not_low')

    def test_dd250_is_display_only_not_gate(self):
        """dd250 仅展示: 距 250 日高点只跌 5%, 但 MA60 偏离 −25% → 仍通过."""
        row, reason = run_all._low_start_row('600009', 'dd不作为门槛', D0, 1,
                                             _bars(close=10.0, high=10.5, ma60_dev=-0.25),
                                             pool_row=_pool_row('600009'))
        self.assertIsNone(reason)
        self.assertGreater(row['dd250'], -10.0)
        self.assertEqual(row['dev60'], -25.0)
        self.assertIn('dd250', row, '旧字段必须保留')

    def test_one_word_board_is_kept(self):
        """一字板没有额外过滤: 它是 1 次涨停, 低位达标就进名单."""
        row, reason = run_all._low_start_row('600003', '一字板', D0, 1,
                                             _bars(close=10.0, high=20.0, one_word=True),
                                             pool_row=_pool_row('600003'))
        self.assertIsNone(reason)
        self.assertEqual(row['zt3'], 1)
        self.assertEqual(row['seal_min'], 9 * 60 + 30)

    def test_buy_add_and_exit_hints_come_from_config(self):
        row, _ = run_all._low_start_row('600004', '提示股', D0, 2,
                                        _bars(close=10.0, high=20.0),
                                        pool_row=_pool_row('600004', lb=2))
        pl = row['plan']
        self.assertEqual(pl['buy_low'], 10.0)
        self.assertEqual(pl['buy_high'], round(10.0 * CFG['买入上限系数'], 2))
        self.assertEqual(pl['add_at'], round(10.0 * CFG['加仓系数'], 2))
        self.assertEqual(pl['take_profit_pct'], CFG['止盈%'])
        self.assertEqual(pl['stop_loss_pct'], CFG['止损%'])
        self.assertEqual(pl['max_hold_days'], CFG['最长持有交易日'])
        self.assertIsInstance(row['reasons'], list)
        self.assertIsNone(row['score'], '不造评分: 只按 dd250 展示排序')

    def test_gap_over_7pct_marks_abandon(self):
        pl = run_all._low_start_plan(10.0, gap_pct=7.01)
        self.assertEqual(pl['entry_note'], '不追，放弃')
        pl2 = run_all._low_start_plan(10.0, gap_pct=7.0)
        self.assertEqual(pl2['entry_note'], '可参考买入区间')

    def test_kline_short_is_skipped_with_reason(self):
        row, reason = run_all._low_start_row('600005', 'K线不足', D0, 1,
                                             _bars(n=200, close=10.0, high=20.0),
                                             pool_row=_pool_row('600005'))
        self.assertIsNone(row)
        self.assertEqual(reason, 'kline_lt_window')

    def test_listed_less_than_60_days_is_skipped(self):
        row, reason = run_all._low_start_row('600006', '次新', D0, 1,
                                             _bars(n=50, close=10.0, high=20.0),
                                             pool_row=_pool_row('600006'))
        self.assertIsNone(row)
        self.assertEqual(reason, 'listed_lt_min')

    def test_zero_volume_is_skipped(self):
        row, reason = run_all._low_start_row('600007', '停牌', D0, 1,
                                             _bars(close=10.0, high=20.0, volume='0'),
                                             pool_row=_pool_row('600007'))
        self.assertIsNone(row)
        self.assertEqual(reason, 'zero_volume')

    def test_non_limit_up_today_is_still_judged(self):
        """D0 不在涨停池也能用日K判 MA60; 池内没有的字段写 None (不估)."""
        row, reason = run_all._low_start_row('600008', '昨涨停', D0, 1,
                                             _bars(close=10.0, high=20.0), pool_row=None)
        self.assertIsNone(reason)
        self.assertEqual(row['dev60'], -25.0)
        self.assertEqual(row['ma60'], round(10.0 / 0.75, 2))
        self.assertIsNone(row['to'])
        self.assertIsNone(row['amt'])
        self.assertIsNone(row['mv'])
        self.assertIsNone(row['seal_min'])
        self.assertIsNone(row['zb'])


class LowStartScanTest(unittest.TestCase):
    def _scan(self, days, bars=None):
        bars = bars or (lambda code: _bars(close=10.0, high=20.0))
        with mock.patch.object(run_all, '_low_start_trading_days', return_value=days):
            return run_all.scan_low_start(D0, kline_fetch=bars)

    def test_three_boards_excluded(self):
        """近 3 日涨停 3 次 → 3 板及以上, 不做."""
        d = [('20261218', [_pool_row('600101', lb=3)]),
             ('20261217', [_pool_row('600101', lb=2)]),
             ('20261216', [_pool_row('600101', lb=1)])]
        self.assertEqual(self._scan(d), [])

    def test_d0_lianban_over_2_excluded(self):
        """D0 连板数 >2 的票即使 3 日只计到 2 次, 也按「3 板不做」剔除."""
        d = [('20261218', [_pool_row('600102', lb=3)]),
             ('20261217', [_pool_row('600102', lb=2)])]
        self.assertEqual(self._scan(d), [])

    def test_st_is_excluded(self):
        d = [('20261218', [_pool_row('600103', name='*ST测试', lb=1)])]
        self.assertEqual(self._scan(d), [])

    def test_no_candidate_day_returns_empty(self):
        d = [('20261218', [_pool_row('600104', lb=1)])]
        out = self._scan(d, bars=lambda code: _bars(n=200, close=10.0, high=20.0))
        self.assertEqual(out, [], 'K线不足也必须是空名单, 不能拿脏数据凑')

    def test_normal_candidate_sorted_by_dd250(self):
        d = [('20261218', [_pool_row('600105'), _pool_row('600106')])]
        bars = {'600105': _bars(close=10.0, high=20.0),
                '600106': _bars(close=6.0, high=20.0)}
        out = self._scan(d, bars=lambda code: bars[code])
        self.assertEqual([r['code'] for r in out], ['600106', '600105'])
        self.assertEqual(out[0]['dd250'], -70.0)


class LowStartPolicyTest(unittest.TestCase):
    def test_manifest_registers_s12_last(self):
        with (ROOT / 'strategy_manifest.json').open(encoding='utf-8') as f:
            m = json.load(f)
        s12 = next(s for s in m['strategies'] if s['short'] == 's12')
        self.assertEqual(s12['order'], max(s['order'] for s in m['strategies']))
        self.assertEqual(m['console_order'][-1], 's12')
        self.assertFalse(s12['push'])
        self.assertFalse(s12.get('weight', True), 's12 不进权重')

    def test_frontend_has_s12_card(self):
        html = (ROOT / 'pages' / 'index.html').read_text(encoding='utf-8')
        block = html.split('const STRATS = [', 1)[1].split('];', 1)[0]
        self.assertIn("key:'s12_low_start'", block)
        self.assertIn('今日无符合条件', html)
        self.assertIn('add_at', html)

    def test_weight_export_excludes_s12(self):
        self.assertIn('s12', backtest.NO_WEIGHT_KEYS)
        self.assertNotIn('s12', backtest.SHADOW_KEYS)

    def test_run_skips_weight_truncation_for_s12(self):
        src = __import__('inspect').getsource(run_all.run)
        self.assertIn("short == 's12'", src)

    def test_ice_keeps_s12_observation_list(self):
        """观察模式 ≠ 冰点停出票: 冰点只清 11 个策略, s12 名单保留 (前端同步放行)."""
        src = __import__('inspect').getsource(run_all.run)
        self.assertIn("if short == 's12':", src)
        self.assertIn('保留观察名单', src)
        html = (ROOT / 'pages' / 'index.html').read_text(encoding='utf-8')
        self.assertIn("s.strategies_on || st.key==='s12_low_start'", html)

    def test_config_is_single_source(self):
        self.assertEqual(CFG['低位窗口'], 250)
        self.assertEqual((CFG['均线窗口'], CFG['MA60偏离上限']), (60, -0.20))
        self.assertEqual(CFG['批量信号日阈值'], 100)
        self.assertEqual((CFG['涨停数下限'], CFG['涨停数上限'], CFG['连板上限']), (1, 2, 2))
        self.assertEqual(CFG['代码前缀'], ['600', '601', '603', '605', '000', '001', '002'])
        self.assertNotIn('高点比例', CFG, '旧 50% 门槛必须从配置移除')

    def test_batch_threshold_boundary(self):
        """命中数 99/100/101 → batch_day false/true/true; 期望值随标记切换."""
        self.assertFalse(run_all.low_start_batch_info(99)['batch_day'])
        self.assertEqual(run_all.low_start_batch_info(99)['label'], '常态日')
        self.assertEqual(run_all.low_start_batch_info(99)['expectation_pct'], CFG['常态日期望%'])
        for hits in (100, 101):
            info = run_all.low_start_batch_info(hits)
            self.assertTrue(info['batch_day'])
            self.assertEqual(info['label'], '暴跌反弹日')
            self.assertEqual(info['expectation_pct'], CFG['批量日期望%'])
        self.assertEqual(run_all.low_start_batch_info(100)['threshold'], 100)

    def test_frontend_renders_batch_label(self):
        html = (ROOT / 'pages' / 'index.html').read_text(encoding='utf-8')
        self.assertIn('renderS12Batch', html)
        self.assertIn('暴跌反弹日', html)
        self.assertIn('常态日', html)
        self.assertIn('d.s12_batch', html)


if __name__ == '__main__':
    unittest.main()
