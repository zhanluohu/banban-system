"""今日妖股榜回归 (docs/SPEC-今日榜单-妖股Top5-Top6.md).

覆盖:
  - 候选池 ZTPool ∪ QSPool 并集与字段来源 (lbc 只来自 ZTPool, 不在涨停池记 0)
  - 资金流: 窗口求和单位归一 (元→亿)、行数不足 null、连续净流入天数、f52=f55+f56 校验、背离
  - 形态: 多头向上 ≥23 根 / 底部刚启动 ≥60 根+量能 / 数据不足 null / emdatah5 降级去量能条件
  - 涨停基因 zt10 (日K统计 + zttj 降级)
  - 评分与全序排序 (同分不依赖 dict/set 迭代序)
  - 榜单门槛/漏斗、总市值取 tshare 而非 ltsz、失败降级不造数据
  - 只出小市值 Top5（强势 Top6 已下线）；已封板剔除并计数回显
"""
import datetime as _dt
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import run_all  # noqa: E402


def _pool_row(code='600001', name='测试股份', zdp=6.0, hs=8.0, amount=3e8,
              tshare=5e9, ltsz=3e9, price=10.0, lbc=None, zttj=(10, 1)):
    """东财池原始行: p 单位厘, amount/tshare/ltsz 单位元."""
    row = {'c': code, 'n': name, 'zdp': zdp, 'hs': hs, 'amount': amount,
           'tshare': tshare, 'ltsz': ltsz, 'p': int(round(price * 1000)),
           'ztp': int(round(price * 1.1 * 1000)),
           'zttj': {'days': zttj[0], 'ct': zttj[1]} if zttj else None}
    if lbc is not None:
        row['lbc'] = lbc
    return row


def _flow_rows(n=20, main=1e8, lg=6e7, xl=4e7, end='2026-12-16'):
    """emdatah5 行: [日期, 主力f52, 小单, 中单, 大单f55, 特大单f56, 占比×5, 收盘f62, 涨跌幅]."""
    base = _dt.date(2026, 9, 1)
    rows = []
    for i in range(n):
        day = (base + _dt.timedelta(days=i)).isoformat()
        rows.append([day, f'{main:.1f}', '0', '0', f'{lg:.1f}', f'{xl:.1f}',
                     '0', '0', '0', '0', '0', '10.00', '1.00'])
    if rows:
        rows[-1][0] = end
    return rows


def _bars(closes, end='2026-12-16', volume=1_000_000):
    """日 K 序列: closes 为收盘价列表, 最后一根日期固定为 end."""
    base = _dt.date(2026, 8, 1)
    out = []
    for i, c in enumerate(closes):
        out.append({'day': (base + _dt.timedelta(days=i)).isoformat(),
                    'open': f'{c:.2f}', 'high': f'{c:.2f}', 'low': f'{c:.2f}',
                    'close': f'{c:.2f}', 'volume': str(volume)})
    if out:
        out[-1]['day'] = end
    return out


def _bars_up(n=60, jump_days=2):
    """n 根日K, 最后 jump_days 根各涨 10% → zt10 = jump_days (与涨停基因一致)."""
    closes = [10.0] * (n - jump_days)
    for _ in range(jump_days):
        closes.append(round(closes[-1] * 1.1, 2))
    return _bars(closes)


class MergePoolsTest(unittest.TestCase):
    def test_union_dedupes_and_takes_fields_from_right_pool(self):
        zt = [_pool_row(code='600001', lbc=3, tshare=5e9),
              _pool_row(code='000009', name='仅涨停池', lbc=2)]
        qs = [_pool_row(code='600001', lbc=None, tshare=0),
              _pool_row(code='000002', name='仅强势池', lbc=None)]
        merged = run_all._hot_merge_pools(zt, qs)
        self.assertEqual(set(merged), {'600001', '000009', '000002'}, "必须是并集, 且按代码去重")
        self.assertEqual(merged['600001']['lbc'], 3, "lbc 只能来自 ZTPool")
        self.assertEqual(merged['600001']['tshare'], 5e9, "QSPool 缺 tshare 时用 ZTPool 补")
        self.assertEqual(merged['000002']['lbc'], 0, "不在涨停池的票 lbc=0, 不得默认成 1")
        self.assertEqual(merged['000009']['lbc'], 2, "仅在 ZTPool 的票也要保留")

    def test_empty_inputs(self):
        self.assertEqual(run_all._hot_merge_pools(None, None), {})
        self.assertEqual(run_all._hot_merge_pools([], []), {})


class FlowWindowTest(unittest.TestCase):
    def test_window_sum_unit_and_insufficient_rows(self):
        rows = _flow_rows(n=3, main=1e8)
        self.assertEqual(run_all._hot_window_sum(rows, 1, 2), 2.0, "元→亿元, 2 位小数")
        self.assertIsNone(run_all._hot_window_sum(rows, 1, 5), "行数不足返回 null, 不补 0 不缩窗口")
        self.assertIsNone(run_all._hot_window_sum([], 1, 1))

    def test_streak(self):
        self.assertEqual(run_all._hot_streak([1, 2, 3]), 3)
        self.assertEqual(run_all._hot_streak([1, -1, 2]), 1, "断一天算断")
        self.assertEqual(run_all._hot_streak([1, 0, 2]), 1, "=0 也算断")
        self.assertEqual(run_all._hot_streak([-1, -2]), 0, "最新为负 → streak=0, 不是 null")
        self.assertIsNone(run_all._hot_streak([]), "无数据是 null, 不是 0")

    def test_flow_block_windows_identity_and_divergence(self):
        # 大单在出、特大单在进 → divergence；f52 恒等于 f55+f56
        rows = _flow_rows(n=12, main=5e7, lg=-1.5e8, xl=2e8)
        flow, closes = run_all._hot_flow_block(rows, session='final', today='2026-12-16')
        self.assertEqual(flow['main']['d10'], 5.0)
        self.assertAlmostEqual(flow['lg']['d10'] + flow['xl']['d10'], flow['main']['d10'], delta=0.02)
        self.assertEqual(flow['range10_main'], flow['main']['d10'], "区间净额 = 主力 10 日")
        self.assertFalse(flow['inconsistent'])
        self.assertTrue(flow['divergence'], "符号相反且差≥1亿 → 背离")
        self.assertEqual(flow['asof'], '2026-12-16')
        self.assertIsNone(flow['today_partial'])
        self.assertEqual(len(closes), 12)

    def test_flow_block_flags_inconsistent_identity(self):
        rows = _flow_rows(n=12, main=9e7, lg=1e7, xl=1e7)   # 9e7 != 2e7
        flow, _ = run_all._hot_flow_block(rows, session='final', today='2026-12-16')
        self.assertTrue(flow['inconsistent'], "|f52-(f55+f56)|>1元 必须标 inconsistent")

    def test_preview_uses_previous_trading_day(self):
        rows = _flow_rows(n=12, main=1e8, end='2026-12-16')
        flow, _ = run_all._hot_flow_block(rows, session='preview', today='2026-12-16')
        self.assertEqual(flow['asof'], rows[-2][0], "盘中整块按上一交易日")
        self.assertEqual(flow['streak_asof'], rows[-2][0])
        self.assertIsNotNone(flow['today_partial'])
        self.assertEqual(flow['today_partial']['main'], 1.0)
        self.assertTrue(flow['provisional'])
        self.assertEqual(flow['main']['d1'], 1.0)

    def test_flow_block_empty(self):
        self.assertEqual(run_all._hot_flow_block([]), (None, []))


class ShapeTest(unittest.TestCase):
    def test_insufficient_bars_return_null(self):
        shape = run_all._hot_shape_block(_bars([10.0 + 0.1 * i for i in range(10)]), [],
                                         today='2026-12-16')
        self.assertIsNone(shape['bull_align'], "不足 23 根 → null, 不是 false")
        self.assertIsNone(shape['bottom_start'], "不足 60 根 → null")
        self.assertEqual(shape['src'], 'sina')

    def test_bull_align_true_on_uptrend(self):
        shape = run_all._hot_shape_block(_bars([10.0 + 0.1 * i for i in range(60)]), [],
                                         today='2026-12-16')
        self.assertTrue(shape['bull_align'], "MA5>MA10>MA20 且 close>MA5 且 MA20 向上")
        self.assertFalse(shape['degraded'])
        self.assertFalse(shape['bottom_start'], "60 日区间最高位, 不是底部启动")

    def test_no_kline_falls_back_to_em_closes(self):
        closes = [10 + 0.1 * i for i in range(60)]
        shape = run_all._hot_shape_block([], closes, today='2026-12-16')
        self.assertEqual(shape['src'], 'emdatah5_close')
        self.assertTrue(shape['degraded'])
        self.assertTrue(shape['bull_align'])
        self.assertIsNone(shape['vol_ratio5'], "降级无成交量")

    def test_no_source_marks_unavailable(self):
        shape = run_all._hot_shape_block([], [], today='2026-12-16')
        self.assertEqual(shape['src'], 'none')
        self.assertIsNone(shape['bull_align'])
        self.assertIsNone(shape['bottom_start'])
        self.assertTrue(shape['degraded'])

    def test_bottom_start_requires_volume_when_available(self):
        # 60 根: 前 40 根高位 30, 之后砸到 10 (最低点在 52), 最近 7 根拉升到 13.4
        closes = [30.0] * 40 + [11.5] * 12 + [10.0] + [10.6, 11.2, 11.8, 12.2, 12.6, 13.0, 13.4]
        self.assertEqual(len(closes), 60)
        bars = _bars(closes)
        bars[-1]['volume'] = '2000000'        # 今日放量 2 倍
        shape = run_all._hot_shape_block(bars, [], today='2026-12-16')
        self.assertLessEqual(shape['pos60'], run_all.HOT_BOTTOM_POS60_MAX)
        self.assertGreaterEqual(shape['r5'], run_all.HOT_BOTTOM_R5_MIN)
        self.assertTrue(shape['bottom_start'], f"应识别底部刚启动: {shape}")
        bars[-1]['volume'] = '500000'          # 缩量 → 量比不足
        shape2 = run_all._hot_shape_block(bars, [], today='2026-12-16')
        self.assertFalse(shape2['bottom_start'], "量比不足 1.5 不算启动")


class Zt10Test(unittest.TestCase):
    def test_counts_limit_up_days_from_kline(self):
        closes = [10.0] * 5 + [11.0, 12.1, 12.2, 13.42, 13.5] + [13.6, 13.7, 13.8, 13.9, 14.0]
        self.assertGreaterEqual(
            run_all._hot_zt10(_bars(closes), {}, today='2026-12-16'), 2)

    def test_fallback_to_zttj_only_within_10_days(self):
        self.assertEqual(run_all._hot_zt10([], {'zttj': {'days': 5, 'ct': 2}}), 2)
        self.assertIsNone(run_all._hot_zt10([], {'zttj': {'days': 30, 'ct': 4}}),
                          "zttj.days>10 不是 10 日窗口 → null")
        self.assertIsNone(run_all._hot_zt10([], {}), "无日K也无 zttj → null")


class ScoreAndSortTest(unittest.TestCase):
    def _row(self, **kw):
        row = {'code': '600001', 'pct': 10.0, 'turnover': 30.0, 'amount': 20.0,
               'zt10': 4, 'lbc': 1, 'total_mv': 50.0,
               'flow': {'main': {'d5': 3.0}, 'lg': {'d5': 0.5}, 'xl': {'d5': 2.5},
                        'inconsistent': False, 'divergence': False},
               'shape': {'bull_align': True, 'bottom_start': True}}
        row.update(kw)
        return row

    def test_full_score(self):
        self.assertEqual(run_all._hot_score(self._row()), 100.0, "满分 100 封顶")

    def test_missing_flow_scores_zero_without_penalty(self):
        # 用未触顶的样本比较, 避免 100 分封顶掩盖差额
        base = dict(pct=5.0, turnover=10.0, amount=5.0, zt10=1, shape={'bull_align': True})
        with_flow = run_all._hot_score(self._row(**base))
        without = run_all._hot_score(self._row(flow=None, **base))
        self.assertEqual(with_flow - without, 30.0, "资金流缺失只是 0 分, 不扣分")
        inconsistent = run_all._hot_score(
            self._row(flow={'main': {'d5': 3.0}, 'inconsistent': True}, **base))
        self.assertEqual(inconsistent, without, "口径不一致不参与排序加分")

    def test_sort_key_total_order(self):
        a = self._row(code='600002', total_mv=50.0)
        b = self._row(code='600001', total_mv=50.0)
        self.assertEqual([r['code'] for r in sorted([a, b], key=run_all._hot_sort_key)],
                         ['600001', '600002'], "同分同额按代码升序, 不依赖字典顺序")
        unknown = self._row(code='600000', total_mv=None)
        self.assertEqual(sorted([unknown, a], key=run_all._hot_sort_key)[-1]['code'], '600000',
                         "总市值缺失的票排最后")

    def test_tags_are_list_and_capped(self):
        tags = run_all._hot_tags(self._row(flow={'main': {'d5': 5.0}, 'streak_main': 4,
                                                 'divergence': True, 'provisional': True}))
        self.assertIsInstance(tags, list, "reasons/tags 一律 list (lessons #56)")
        self.assertLessEqual(len(tags), 4)


class ScanHotBoardsTest(unittest.TestCase):
    def _scan(self, zt, qs, rt=None, flows=None, bars=None, now='2026-12-16 16:00:00'):
        flows, bars = flows or {}, bars or {}
        with mock.patch.object(run_all, 'fetch_push2ex_pool',
                               side_effect=[(zt, '20261216'), (qs, '20261216')]), \
                mock.patch.object(run_all, 'fetch_realtime', return_value=rt or {}), \
                mock.patch.object(run_all, 'fetch_em_flow_history',
                                  side_effect=lambda c: flows.get(c, [])), \
                mock.patch.object(run_all, 'fetch_sina_kline',
                                  side_effect=lambda c: bars.get(c, [])):
            return run_all.scan_hot_boards('20261216', now=now)

    def test_qspool_unavailable_returns_empty_board(self):
        hb = self._scan(zt=[_pool_row()], qs=[])
        self.assertEqual(hb['small_cap_yaogu_top5'], [])
        self.assertNotIn('strong_yaogu_top6', hb, "强势榜已下线, JSON 不再输出该字段")
        self.assertEqual(hb['meta']['reason'], 'qspool_unavailable')
        self.assertEqual(hb['meta']['degraded_reasons'], ['qspool_unavailable'])

    def test_ztpool_missing_is_partial(self):
        hb = self._scan(zt=[], qs=[_pool_row()], bars={'600001': _bars_up()})
        self.assertTrue(hb['meta']['partial'])
        self.assertIn('ztpool_unavailable', hb['meta']['degraded_reasons'])
        self.assertEqual(len(hb['small_cap_yaogu_top5']), 1, "涨停池缺失仍要出榜, 只标注不完整")

    def test_total_mv_uses_tshare_not_ltsz(self):
        rt = {'600001': {'price': 10.0, 'pct': 6.0, 'total_mv': 999.0}}
        hb = self._scan(zt=[], qs=[_pool_row(tshare=5e9, ltsz=3e9)], rt=rt,
                        bars={'600001': _bars_up()})
        row = hb['small_cap_yaogu_top5'][0]
        self.assertEqual(row['total_mv'], 50.0, "总市值 = tshare/1e8, 不是 ltsz 或 f44")

    def test_hard_thresholds_and_funnel(self):
        rows = [
            _pool_row(code='600001', zdp=4.9),                 # 涨幅不足
            _pool_row(code='600002', hs=4.9),                  # 换手不足
            _pool_row(code='600003', amount=1.9e8),            # 成交额不足
            _pool_row(code='600004', tshare=250e8),            # 总市值超 100 亿
            _pool_row(code='600005', zttj=(10, 0), lbc=1),     # 无妖股基因
            _pool_row(code='300006'),                          # 非主板
            _pool_row(code='600007', name='ST测试'),            # ST
            _pool_row(code='600008'),                          # 唯一合格
        ]
        hb = self._scan(zt=[], qs=rows, bars={'600008': _bars_up()})
        self.assertEqual([r['code'] for r in hb['small_cap_yaogu_top5']], ['600008'])
        self.assertEqual(hb['meta']['funnel']['mainboard'], 7, "300006 被主板边界挡掉")
        self.assertEqual(hb['meta']['funnel']['zt_gene'], 1)

    def test_sealed_stock_excluded_and_counted(self):
        """用户口径 2026-12-17: 已封板(买不进)剔除, 剔除数写 meta 供页面回显."""
        sealed = _pool_row(code='600009', zdp=10.0)
        sealed['p'] = sealed['ztp']                            # p >= ztp → 已封板
        open_row = _pool_row(code='600010', zdp=6.0)
        hb = self._scan(zt=[], qs=[sealed, open_row],
                        bars={'600009': _bars_up(), '600010': _bars_up()})
        self.assertEqual([r['code'] for r in hb['small_cap_yaogu_top5']], ['600010'])
        self.assertEqual(hb['meta']['sealed_excluded_codes'], ['600009'])

    def test_sealed_by_realtime_flag_excluded(self):
        rt = {'600001': {'sealed': True, 'price': 11.0, 'pct': 10.0}}
        hb = self._scan(zt=[], qs=[_pool_row()], rt=rt, bars={'600001': _bars_up()})
        self.assertEqual(hb['small_cap_yaogu_top5'], [])
        self.assertEqual(hb['meta']['sealed_excluded_codes'], ['600001'])

    def test_flow_failure_degrades_without_fake_data(self):
        hb = self._scan(zt=[], qs=[_pool_row()], bars={'600001': _bars_up()})
        row = hb['small_cap_yaogu_top5'][0]
        self.assertIsNone(row['flow'], "资金流失败必须 null, 不能补 0")
        self.assertIn('600001', hb['meta']['flow_failed_codes'])
        self.assertTrue(hb['meta']['flow_degraded'], "失败率 >50% → flow_degraded")
        self.assertGreater(row['score'], 0, "资金流缺失不扣分, 仍可上榜")

    def test_repeat_runs_identical_order(self):
        rows = [_pool_row(code=f'6000{i:02d}', name=f'测试{i}', lbc=2) for i in range(1, 5)]
        bars = {r['c']: _bars_up() for r in rows}
        first = [r['code'] for r in self._scan(zt=rows, qs=rows, bars=bars)['small_cap_yaogu_top5']]
        second = [r['code'] for r in self._scan(zt=rows, qs=rows, bars=bars)['small_cap_yaogu_top5']]
        self.assertEqual(first, second, "同一输入两次顺序必须一致 (无 dict/set 迭代序依赖)")
        self.assertEqual(first, sorted(first), "同分同额按代码升序")

    def test_preview_marks_provisional_and_keeps_today_partial(self):
        hb = self._scan(zt=[], qs=[_pool_row()],
                        flows={'600001': _flow_rows(n=12, end='2026-12-16')},
                        bars={'600001': _bars_up()}, now='2026-12-16 10:30:00')
        self.assertEqual(hb['session'], 'preview')
        row = hb['small_cap_yaogu_top5'][0]
        self.assertTrue(row['flow']['provisional'])
        self.assertIsNotNone(row['flow']['today_partial'])
        self.assertEqual(row['flow']['asof'], row['flow']['streak_asof'])

    def test_after_close_session_is_final(self):
        hb = self._scan(zt=[], qs=[_pool_row(tshare=3e10)], bars={'600001': _bars_up()},
                        now='2026-12-16 15:06:00')
        self.assertEqual(hb['session'], 'final')

    def test_json_contract_keys(self):
        hb = self._scan(zt=[], qs=[_pool_row()], bars={'600001': _bars_up()})
        for key in ('asof', 'session', 'unit', 'caliber', 'small_cap_yaogu_top5', 'meta'):
            self.assertIn(key, hb)
        self.assertNotIn('strong_yaogu_top6', hb, "强势榜已下线")
        self.assertNotIn('strong', hb['meta']['shortfall'], "shortfall 只保留小市值")
        self.assertIn('sealed_excluded_codes', hb['meta'])
        row = hb['small_cap_yaogu_top5'][0]
        for key in ('rank', 'code', 'name', 'price', 'pct', 'total_mv', 'turnover',
                    'amount', 'flow', 'shape', 'zt10', 'lbc', 'score', 'tags'):
            self.assertIn(key, row)
        self.assertIsInstance(row['tags'], list)


class NotAStrategyTest(unittest.TestCase):
    """榜单是纯展示: 不能污染策略注册表/归档/权重."""

    def test_hot_boards_not_in_strategy_keys(self):
        self.assertNotIn('hot_boards', run_all.STRATEGY_JSON_KEYS)
        self.assertNotIn('hot_boards', run_all.PUSH_KEYS)

    def test_result_json_has_hot_boards(self):
        import json
        with (ROOT / 'run_all_result.json').open(encoding='utf-8') as f:
            data = json.load(f)
        hb = data.get('hot_boards')
        self.assertIsInstance(hb, dict, "run_all_result.json 必须有 hot_boards")
        for key in ('small_cap_yaogu_top5', 'meta'):
            self.assertIn(key, hb)
        self.assertNotIn('strong_yaogu_top6', hb, "强势榜已下线, 产物里不应再有该字段")
        for row in hb['small_cap_yaogu_top5']:
            self.assertRegex(row['code'], r'^(600|601|603|605|000|001|002|003)',
                             f"榜单出现非主板票: {row}")
            self.assertIsInstance(row['tags'], list)
            self.assertNotIn('ST', row['name'])
            self.assertIsNotNone(row['total_mv'], "小市值榜必须有总市值")
            self.assertLessEqual(row['total_mv'], run_all.HOT_SMALL_MV_MAX_YI)


class FrontendContractTest(unittest.TestCase):
    """前端只渲一张榜 + 「刷新快照」两种场景的接数方式."""

    def setUp(self):
        self.html = (ROOT / 'pages' / 'index.html').read_text(encoding='utf-8')

    def test_strong_board_removed(self):
        self.assertNotIn('strong_yaogu_top6', self.html, "前端不应再引用强势榜字段")
        self.assertNotIn('强势妖股 Top6（', self.html)
        self.assertIn('小市值妖股 Top5', self.html)

    def test_sealed_exclusion_is_visible(self):
        self.assertIn('已封板 ${sealed} 只已剔除', self.html)

    def test_refresh_button_backend_then_static(self):
        self.assertIn("fetch('/api/dashboard?t='+Date.now()", self.html)
        self.assertIn("fetch('./run_all_result.json?t='+Date.now()", self.html)
        self.assertIn("cache:'no-store'", self.html)
        self.assertIn('数据生成于', self.html)
        self.assertIn('后端未更新，请稍后重试', self.html)


if __name__ == '__main__':
    unittest.main()
