"""妖股榜 v2 回归: 全市场主板 · 多头刚启动 (docs/SPEC-全市场主板-多头刚启动榜.md).

覆盖:
  - 日 K 归一: 丢掉 >= today 的当日根, 用实时价补今日一根
  - 多头刚启动 (M5): MA5>MA10>MA20 + 3 日内金叉 + 站上 MA20 1~5 日 + MA20 近 3 日上行
    + 拐头前 MA20 的 3 日斜率 ≤0.2% (前期走平)
  - 防追高: 距 MA20 ≤20% 且近 5 日 ≤15% 且近 20 日 ≤25%
  - 首次启动: 近 5 日无涨停 (zt5=0) 硬条件
  - 涨停剔除三判: p >= ztp / 腾讯 sealed / code ∈ ZTPool, 任一命中即剔除并计数
  - 基础门槛: 涨幅 0~9.5% / 换手 ≥3% / 成交额 ≥1.5 亿 / 总市值 15~100 亿 / 量比 ≥1.5
  - 启动分: 新鲜度(金叉/站上 MA20) 30 + 量能(量比) 25 + 涨幅 20 + 换手 15 + 成交额 10;
    zt10 / bottom_start 不参与打分
  - 排序全序、不足 5 只如实少、空榜降级不造数据、前端单榜契约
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

TODAY = '2026-12-16'
NOW_FINAL = '2026-12-16 16:00:00'
NOW_PREVIEW = '2026-12-16 10:30:00'


def _series(flat=57, steps=(0.01, 0.01), today_mult=1.0):
    """57 根 10.00 平地 + 2 根 +1% + 今日价: 金叉 2 日前, 站上 MA20 3 日, MA20 上行."""
    closes = [10.0] * flat
    for s in steps:
        closes.append(round(closes[-1] * (1 + s), 4))
    return closes + [round(closes[-1] * today_mult, 4)]


def _bars(closes, end='2026-12-15'):
    """日 K 序列: 最后一根日期 = end (默认上一交易日, 今日由实时价补)."""
    end_d = _dt.date.fromisoformat(end)
    start = end_d - _dt.timedelta(days=len(closes) - 1)
    return [{'day': (start + _dt.timedelta(days=i)).isoformat(),
             'open': f'{c:.4f}', 'high': f'{c:.4f}', 'low': f'{c:.4f}',
             'close': f'{c:.4f}', 'volume': '1000000'}
            for i, c in enumerate(closes)]


def _mkt(code='600001', name='测试股份', price=10.2, pct=3.0, turnover=6.0,
         amount=3.0, mv=50.0):
    """新浪全市场快照行 (单位已在入口归一: 金额/市值=亿元, 换手/涨幅=%)."""
    return {'code': code, 'name': name, 'price': price, 'pct': pct,
            'turnover': turnover, 'amount': amount, 'total_mv': mv}


def _rt(code='600001', price=10.2, pct=3.0, vol_ratio=1.5, sealed=False,
        limit_up=None, total_mv=None):
    """腾讯实时行: 量比 f[49] / sealed / 涨停价 f47."""
    return {'code': code, 'name': '测试股份', 'price': price, 'pct': pct,
            'vol_ratio': vol_ratio, 'sealed': sealed,
            'limit_up': (price * 1.1 if limit_up is None else limit_up),
            'total_mv': (total_mv if total_mv is not None else 50.0)}


def _flow_rows(n=20, main=1e8, lg=6e7, xl=4e7, end=TODAY):
    """emdatah5 行: [日期, 主力f52, 小单, 中单, 大单f55, 特大单f56, 占比×5, 收盘f62, 涨跌幅]."""
    rows = []
    for i in range(n):
        day = (_dt.date(2026, 9, 1) + _dt.timedelta(days=i)).isoformat()
        rows.append([day, f'{main:.1f}', '0', '0', f'{lg:.1f}', f'{xl:.1f}',
                     '0', '0', '0', '0', '0', '10.00', '1.00'])
    if rows:
        rows[-1][0] = end
    return rows


class PageCopyConsistencyTest(unittest.TestCase):
    """页面妖股榜文案必须与后端 HOT_MIN_VOL_RATIO 一致 (P2-3)."""

    def test_volume_ratio_copy_matches_backend(self):
        html = (ROOT / "pages" / "index.html").read_text(encoding="utf-8")
        ratio = f"{run_all.HOT_MIN_VOL_RATIO:g}"
        self.assertIn(f"放量 ≥{ratio} 倍", html)
        self.assertIn(f"量比≥{ratio}", html)
        self.assertNotIn("量比≥1.2", html, "页面仍残留旧量比 1.2 文案")
        self.assertNotIn("放量 ≥1.2", html, "页面仍残留旧放量 1.2 文案")


class ClosesTest(unittest.TestCase):
    def test_strips_today_bar_and_appends_price(self):
        bars = _bars([10.0, 10.1, 10.2], end='2026-12-16')
        closes = run_all._hot_closes(bars, 10.5, TODAY)
        self.assertEqual(closes, [10.0, 10.1, 10.5], "当日根必须丢掉, 换成实时价, 不重复计算")

    def test_malformed_bars_return_empty(self):
        self.assertEqual(run_all._hot_closes([{'day': '2026-12-15'}], 10.0, TODAY), [],
                         "缺 close 字段 → 整段不可用, 不用半份数据猜")

    def test_empty_bars_still_appends_today_price(self):
        self.assertEqual(run_all._hot_closes([], 11.0, TODAY), [11.0])


class MaBlockTest(unittest.TestCase):
    def test_bull_start_ok(self):
        ok, ma = run_all._hot_ma_block(_series())
        self.assertTrue(ok, f"MA5>MA10>MA20 + 金叉2日 + 站上3日 + MA20上行 应通过: {ma}")
        self.assertEqual(ma['status'], 'ok')
        self.assertEqual(ma['cross_days'], 2)
        self.assertEqual(ma['days_above_ma20'], 3)
        self.assertTrue(ma['ma20_up'])
        self.assertLessEqual(ma['prev_slope'], run_all.HOT_MA20_PREV_SLOPE_MAX)
        self.assertLess(ma['dist_ma20'], run_all.HOT_MAX_DIST_MA20_PCT)
        self.assertLess(ma['r5'], run_all.HOT_MAX_R5_PCT)
        self.assertLess(ma['r20'], run_all.HOT_MAX_R20_PCT)

    def test_insufficient_bars_not_guessed(self):
        ok, ma = run_all._hot_ma_block([10.0] * 20)
        self.assertFalse(ok)
        self.assertEqual(ma['status'], 'insufficient', "K 数不足是 status=insufficient, 不是 false 结论")

    def test_long_uptrend_has_no_recent_cross(self):
        closes = [10.0] * 40 + [round(10.0 * (1.006 ** i), 4) for i in range(1, 20)]
        ok, ma = run_all._hot_ma_block(closes)
        self.assertIsNone(ma['cross_days'], "金叉发生在 3 日以前 → 不算刚启动")
        self.assertFalse(ok)

    def test_ma20_must_be_rising(self):
        ok, ma = run_all._hot_ma_block([10.0] * 60)
        self.assertFalse(ma['ma20_up'], "MA20 走平不是上行")
        self.assertFalse(ok)

    def test_days_above_ma20_counts_first_usable_bar(self):
        """站上 MA20 的天数要从最早可算 MA20 的那根算起 (少算 1 天 = 门槛被放宽)."""
        closes = [round(10.0 + 0.1 * i, 4) for i in range(run_all.HOT_MIN_BARS)]
        ok, ma = run_all._hot_ma_block(closes)
        self.assertEqual(ma['status'], 'ok')
        today, first_usable = run_all.HOT_MIN_BARS - 1, 19
        self.assertEqual(ma['days_above_ma20'], today - first_usable + 1,
                         "20 日均线最早可从第 20 根算起, 循环下界漏掉 i=19 会少算 1 天")

    def test_days_above_ma20_cap_participates(self):
        with mock.patch.object(run_all, 'HOT_MA20_ABOVE_MAX', 2):
            ok, _ = run_all._hot_ma_block(_series())
        self.assertFalse(ok, "站上 MA20 超过上限必须被拦下 (本样本 3 日)")

    def test_days_above_ma20_cap_defaults_to_five(self):
        self.assertEqual(run_all.HOT_MA20_ABOVE_MAX, 5, "M5 回退到 1~5 日")

    def test_prev_slope_gate_participates(self):
        """B3: 拐头前 MA20 的 3 日斜率 >0.2% (已经在涨) 必须拦下."""
        ok, ma = run_all._hot_ma_block(_series())
        self.assertTrue(ok)
        self.assertAlmostEqual(ma['prev_slope'], 0.0, places=3, msg="平地样本前期斜率应为 0")
        with mock.patch.object(run_all, 'HOT_MA20_PREV_SLOPE_MAX', -1.0):
            ok2, _ = run_all._hot_ma_block(_series())
        self.assertFalse(ok2, "前期斜率条件必须真的参与判定 (不是只算不用)")

    def test_cross_window_participates(self):
        with mock.patch.object(run_all, 'HOT_MA_CROSS_DAYS', 1):
            ok, _ = run_all._hot_ma_block(_series())
        self.assertFalse(ok, "金叉 2 日前, 窗口收到 1 日必须拦下")

    def test_ma_order_required(self):
        # 震荡下跌: MA5 < MA10 < MA20
        closes = [12.0 - 0.02 * i for i in range(60)]
        ok, ma = run_all._hot_ma_block(closes)
        self.assertFalse(ok)
        self.assertLess(ma['ma5'], ma['ma20'])


class ZtCountTest(unittest.TestCase):
    def test_counts_limit_up_in_window(self):
        self.assertEqual(run_all._hot_zt_count(_series(), 5), 0)
        jump = [10.0] * 55 + [11.0, 11.0, 11.0, 11.0, 11.0]   # 近期第 5 根 +10%
        self.assertEqual(run_all._hot_zt_count(jump, 5), 1, "10% 那根计入近 5 日涨停")

    def test_insufficient_bars_returns_none(self):
        self.assertIsNone(run_all._hot_zt_count([10.0] * 5, 5), "K 数不足是未知 (None), 不按 0 猜")

    def test_threshold_is_9_8(self):
        closes = [10.0, 10.9, 10.9, 10.9, 10.9, 10.9]      # +9.0% 不算涨停
        self.assertEqual(run_all._hot_zt_count(closes, 5), 0)
        closes2 = [10.0, 10.98, 10.98, 10.98, 10.98, 10.98]  # +9.8% 算涨停
        self.assertEqual(run_all._hot_zt_count(closes2, 5), 1)


class ScoreAndSortTest(unittest.TestCase):
    def _row(self, **kw):
        row = {'code': '600001', 'pct': 10.0, 'turnover': 30.0, 'amount': 20.0,
               'vol_ratio': 3.0, 'total_mv': 50.0,
               'ma': {'cross_days': 0, 'days_above_ma20': 1},
               'flow': {'main': {'d5': 3.0}, 'lg': {'d5': 0.5}, 'xl': {'d5': 2.5},
                        'inconsistent': False, 'divergence': False},
               'shape': {'bull_align': True, 'bottom_start': False}}
        row.update(kw)
        return row

    def test_full_score(self):
        self.assertEqual(run_all._hot_score(self._row()), 100.0,
                         "启动分 = 新鲜度30 + 量能25 + 涨幅20 + 换手15 + 成交额10")

    def test_zt10_and_bottom_start_removed_from_score(self):
        without = self._row(zt10=0)
        with_dead = self._row(zt10=4, shape={'bull_align': True, 'bottom_start': True})
        self.assertEqual(run_all._hot_score(without), run_all._hot_score(with_dead),
                         "zt10(恒0,15分) 与 bottom_start(恒False,5分) 已摘掉, 不再影响启动分")

    def test_flow_not_in_startup_score(self):
        rich = self._row()
        none = self._row(flow=None)
        self.assertEqual(run_all._hot_score(rich), run_all._hot_score(none),
                         "资金流只做同分次级键, 不进启动分")

    def test_freshness_rewards_newer_start(self):
        new = run_all._hot_score(self._row(ma={'cross_days': 0, 'days_above_ma20': 1}))
        old = run_all._hot_score(self._row(ma={'cross_days': 2, 'days_above_ma20': 5}))
        self.assertEqual(new - old, 22.0, "金叉 0 vs 2 日 (15-5=10) + 站上 MA20 1 vs 5 日 (15-3=12)")

    def test_volume_ratio_tiers(self):
        base = self._row(ma={}, pct=0.0, turnover=3.0, amount=1.5)
        for vr, pts in ((3.0, 25), (2.5, 22), (2.0, 18), (1.5, 12)):
            self.assertEqual(run_all._hot_score(dict(base, vol_ratio=vr)), pts,
                             f"量比 {vr} 应得 {pts} 分")

    def test_missing_fields_score_zero_without_penalty(self):
        self.assertEqual(run_all._hot_score({}), 0.0, "字段缺失按 0 分, 不抛错")
        self.assertEqual(run_all._hot_score({'pct': None, 'turnover': None,
                                             'amount': None, 'vol_ratio': None}), 0.0)

    def test_sort_key_total_order(self):
        a = self._row(code='600002')
        b = self._row(code='600001')
        self.assertEqual([r['code'] for r in sorted([a, b], key=run_all._hot_sort_key)],
                         ['600001', '600002'], "同分同额按代码升序, 不依赖字典顺序")

    def test_sort_by_startup_score_before_flow(self):
        high = self._row(code='600002', ma={'cross_days': 0, 'days_above_ma20': 1},
                         flow={'main': {'d5': 0.0}})
        low = self._row(code='600001', ma={'cross_days': 2, 'days_above_ma20': 5},
                        flow={'main': {'d5': 9.0}})
        high['score'], low['score'] = run_all._hot_score(high), run_all._hot_score(low)
        self.assertEqual([r['code'] for r in sorted([low, high], key=run_all._hot_sort_key)],
                         ['600002', '600001'], "启动分优先, 资金流只做次级键")

    def test_tags_are_list_and_capped(self):
        tags = run_all._hot_tags(self._row(ma={'cross_days': 0},
                                           flow={'main': {'d5': 5.0}, 'streak_main': 4,
                                                 'divergence': True, 'provisional': True}))
        self.assertIsInstance(tags, list, "reasons/tags 一律 list (lessons #56)")
        self.assertLessEqual(len(tags), 4)
        self.assertEqual(tags[0], 'MA5今日金叉')


class ScanHotBoardsTest(unittest.TestCase):
    """端到端: 全市场快照 → 门槛 → 榜单 (所有外网调用全部 mock)."""

    def _scan(self, market, zt=None, rt=None, bars=None, flows=None, now=NOW_FINAL):
        rt, bars, flows = rt or {}, bars or {}, flows or {}
        with mock.patch.object(run_all, 'fetch_push2ex_pool', return_value=(zt, '20261216')), \
                mock.patch.object(run_all, 'fetch_realtime',
                                  side_effect=lambda codes: {c: rt[c] for c in codes if c in rt}), \
                mock.patch.object(run_all, 'fetch_em_flow_history',
                                  side_effect=lambda c: flows.get(c, [])), \
                mock.patch.object(run_all, 'fetch_sina_kline',
                                  side_effect=lambda c: bars.get(c, [])):
            return run_all.scan_hot_boards('20261216', market=market, now=now)

    def _good(self, code='600001', **kw):
        """一只所有门槛都过的票: 现价=序列最后值, 量比 1.5, 无涨停."""
        closes = _series()
        row = _mkt(code=code, price=closes[-1], **kw)
        return row, _rt(code=code, price=closes[-1], pct=kw.get('pct', 3.0)), _bars(closes[:-1])

    def test_universe_unavailable_returns_empty_board(self):
        hb = self._scan({})
        self.assertEqual(hb['bull_start_top5'], [])
        self.assertEqual(hb['meta']['reason'], 'universe_unavailable')
        self.assertEqual(hb['meta']['degraded_reasons'], ['universe_unavailable'])
        self.assertNotIn('small_cap_yaogu_top5', hb, "旧字段已下线")

    def test_ztpool_missing_is_partial(self):
        row, rt, bars = self._good()
        hb = self._scan({row['code']: row}, zt=[], rt={row['code']: rt},
                        bars={row['code']: bars})
        self.assertTrue(hb['meta']['partial'])
        self.assertIn('ztpool_unavailable', hb['meta']['degraded_reasons'])
        self.assertEqual(len(hb['bull_start_top5']), 1, "涨停池缺失仍出榜, 只标不完整")

    def test_limit_up_exclusion_three_judgments(self):
        """三判各自独立生效: ① p>=ztp ② 腾讯 sealed ③ ∈ZTPool."""
        a, ra, ba = self._good(code='600001')      # ① 现价 = 腾讯涨停价
        ra['limit_up'] = ra['price']
        b, rb, bb = self._good(code='600002')      # ② 腾讯 sealed
        rb['sealed'] = True
        c, rc, bc = self._good(code='600003')      # ③ 在 ZTPool (p<ztp, 未封板)
        ok, ro, bo = self._good(code='600004')     # 干净票
        market = {r['code']: r for r in (a, b, c, ok)}
        zt = [{'c': '600003', 'p': int(rc['price'] * 1000), 'ztp': int(rc['price'] * 1100)}]
        hb = self._scan(market, zt=zt,
                        rt={r['code']: r for r in (ra, rb, rc, ro)},
                        bars={row['code']: bar for row, bar in
                              ((a, ba), (b, bb), (c, bc), (ok, bo))})
        self.assertEqual([r['code'] for r in hb['bull_start_top5']], ['600004'],
                         "三判任一命中都必须剔除")
        self.assertEqual(sorted(hb['meta']['zt_excluded_codes']),
                         ['600001', '600002', '600003'])
        detail = hb['meta']['zt_excluded_detail']
        self.assertEqual(detail['p_gte_ztp'], 1)
        self.assertEqual(detail['sealed'], 1)
        self.assertEqual(detail['in_ztpool'], 1)

    def test_pool_price_ge_ztp_excluded(self):
        row, rt, bars = self._good()
        zt = [{'c': row['code'], 'p': 11000, 'ztp': 11000}]   # 池内 p>=ztp (单位厘)
        hb = self._scan({row['code']: row}, zt=zt, rt={row['code']: rt},
                        bars={row['code']: bars})
        self.assertEqual(hb['bull_start_top5'], [])
        self.assertEqual(hb['meta']['zt_excluded_detail']['p_gte_ztp'], 1)

    def test_base_thresholds(self):
        keep, rk, bk = self._good(code='600009')
        rows = [keep]
        rts = {keep['code']: rk}
        brs = {keep['code']: bk}
        for i, kw in enumerate(({'pct': 9.6}, {'pct': -0.1}, {'turnover': 2.9},
                                {'amount': 1.4}, {'mv': 120.0}, {'mv': 10.0})):
            code = f'60001{i}'
            row, rt, bars = self._good(code=code, **kw)
            rows.append(row); rts[code] = rt; brs[code] = bars
        hb = self._scan({r['code']: r for r in rows}, zt=[], rt=rts, bars=brs)
        self.assertEqual([r['code'] for r in hb['bull_start_top5']], ['600009'],
                         "9.6%/-0.1%/换手2.9/成交1.4亿/市值120亿/10亿 全部必须被拦下")
        f = hb['meta']['funnel']
        self.assertEqual((f['universe'], f['mainboard'], f['non_st']), (7, 7, 7))

    def test_vol_ratio_gate_uses_tencent_field(self):
        low, rl, bl = self._good(code='600001')
        rl['vol_ratio'] = 1.49
        ok, ro, bo = self._good(code='600002')
        ro['vol_ratio'] = 1.5
        hb = self._scan({low['code']: low, ok['code']: ok}, zt=[],
                        rt={low['code']: rl, ok['code']: ro},
                        bars={low['code']: bl, ok['code']: bo})
        self.assertEqual([r['code'] for r in hb['bull_start_top5']], ['600002'])
        self.assertEqual(hb['bull_start_top5'][0]['vol_ratio'], 1.5, "B5: 量比硬门槛 1.5")

    def test_vol_ratio_missing_is_not_zero(self):
        row, rt, bars = self._good()
        rt['vol_ratio'] = None
        hb = self._scan({row['code']: row}, zt=[], rt={row['code']: rt},
                        bars={row['code']: bars})
        self.assertEqual(hb['bull_start_top5'], [], "量比拿不到 → 不上榜, 不按 0 猜")
        self.assertEqual(hb['meta']['vol_ratio_unknown_codes'], [row['code']])

    def test_no_chase_rejection(self):
        """防追高: 近 5 日涨幅 >15% 必须剔除 (多头条件本身成立)."""
        closes = _series(flat=57, steps=(0.03, 0.03), today_mult=1.09)
        ok_ma, ma = run_all._hot_ma_block(closes)
        self.assertTrue(ok_ma, f"样本应满足多头条件: {ma}")
        self.assertGreater(ma['r5'], run_all.HOT_MAX_R5_PCT)
        row = _mkt(code='600005', price=closes[-1], pct=8.0)
        hb = self._scan({row['code']: row}, zt=[],
                        rt={row['code']: _rt(price=closes[-1], pct=8.0)},
                        bars={row['code']: _bars(closes[:-1])})
        self.assertEqual(hb['bull_start_top5'], [])
        self.assertEqual(hb['meta']['no_chase_rejected_codes'], ['600005'])
        self.assertEqual(hb['meta']['funnel']['ma_bull'], 1)
        self.assertEqual(hb['meta']['funnel']['no_chase'], 0)

    def test_no_chase_r20_rejection(self):
        """B6: 近 20 日涨幅上限必须与 r5/dist 同时生效 (阈值收紧验证参与)."""
        row, rt, bars = self._good(code='600010')
        with mock.patch.object(run_all, 'HOT_MAX_R20_PCT', 1.0):
            hb = self._scan({row['code']: row}, zt=[], rt={row['code']: rt},
                            bars={row['code']: bars})
        self.assertEqual(hb['bull_start_top5'], [])
        self.assertEqual(hb['meta']['no_chase_rejected_codes'], ['600010'])
        self.assertEqual(hb['meta']['funnel']['ma_bull'], 1)

    def test_no_chase_dist_ma20_rejection(self):
        """防追高: 距 MA20 超上限必须剔除 (阈值收紧到 1% 验证该条件真的参与)."""
        row, rt, bars = self._good(code='600006')
        with mock.patch.object(run_all, 'HOT_MAX_DIST_MA20_PCT', 1.0):
            hb = self._scan({row['code']: row}, zt=[], rt={row['code']: rt},
                            bars={row['code']: bars})
        self.assertEqual(hb['bull_start_top5'], [])
        self.assertIn('600006', hb['meta']['no_chase_rejected_codes'])
        self.assertEqual(hb['meta']['funnel']['ma_bull'], 1)

    def test_first_start_rejects_recent_limit_up(self):
        """首次启动: 近 5 日有涨停 (非今日) 必须剔除."""
        closes = [10.0] * 57 + [11.0, 11.055, 11.055]
        ok_ma, ma = run_all._hot_ma_block(closes)
        self.assertTrue(ok_ma, f"样本应满足多头条件: {ma}")
        self.assertEqual(run_all._hot_zt_count(closes, 5), 1)
        row = _mkt(code='600007', price=closes[-1], pct=0.5)
        hb = self._scan({row['code']: row}, zt=[],
                        rt={row['code']: _rt(price=closes[-1], pct=0.5)},
                        bars={row['code']: _bars(closes[:-1])})
        self.assertEqual(hb['bull_start_top5'], [])
        self.assertEqual(hb['meta']['zt5_rejected_codes'], ['600007'])
        self.assertEqual(hb['meta']['funnel']['zt5_zero'], 0)

    def test_insufficient_kline_not_listed(self):
        row = _mkt(code='600008')
        hb = self._scan({row['code']: row}, zt=[], rt={row['code']: _rt()},
                        bars={row['code']: _bars([10.0] * 10)})
        self.assertEqual(hb['bull_start_top5'], [])
        self.assertEqual(hb['meta']['insufficient_bars_codes'], ['600008'])

    def test_mv_fallback_and_missing(self):
        closes = _series()
        a = _mkt(code='600001', price=closes[-1], mv=None)
        b = _mkt(code='600002', price=closes[-1], mv=None)
        hb = self._scan({a['code']: a, b['code']: b}, zt=[],
                        rt={'600001': _rt(price=closes[-1], total_mv=60.0),
                            '600002': _rt(price=closes[-1], total_mv=0)},
                        bars={'600001': _bars(closes[:-1]), '600002': _bars(closes[:-1])})
        self.assertEqual([r['code'] for r in hb['bull_start_top5']], ['600001'],
                         "总市值缺失回退腾讯 f[45]; 两边都没有 → 不上榜")
        self.assertEqual(hb['meta']['mv_unknown_codes'], ['600002'])

    def test_flow_failure_null_without_fake_data(self):
        row, rt, bars = self._good()
        hb = self._scan({row['code']: row}, zt=[], rt={row['code']: rt},
                        bars={row['code']: bars})
        r = hb['bull_start_top5'][0]
        self.assertIsNone(r['flow'], "资金流失败必须 null, 不能补 0")
        self.assertIn(row['code'], hb['meta']['flow_failed_codes'])
        self.assertTrue(hb['meta']['flow_degraded'])
        self.assertGreater(r['score'], 0, "资金流缺失不扣分, 仍可上榜")

    def test_shortfall_when_fewer_than_five(self):
        row, rt, bars = self._good()
        hb = self._scan({row['code']: row}, zt=[], rt={row['code']: rt},
                        bars={row['code']: bars})
        self.assertEqual(len(hb['bull_start_top5']), 1)
        self.assertEqual(hb['meta']['shortfall'], run_all.HOT_TOP_N - 1,
                         "不足 5 只如实少, 不凑数")

    def test_deterministic_order_and_rank(self):
        market, rts, brs = {}, {}, {}
        closes = _series()
        for i in range(1, 8):
            code = f'60000{i}'
            market[code] = _mkt(code=code, price=closes[-1], name=f'测试{i}')
            rts[code] = _rt(price=closes[-1])
            brs[code] = _bars(closes[:-1])
        first = self._scan(market, zt=[], rt=rts, bars=brs)['bull_start_top5']
        second = self._scan(market, zt=[], rt=rts, bars=brs)['bull_start_top5']
        self.assertEqual([r['code'] for r in first], [r['code'] for r in second],
                         "同一输入两次顺序必须一致")
        self.assertEqual(len(first), run_all.HOT_TOP_N)
        self.assertEqual([r['rank'] for r in first], [1, 2, 3, 4, 5])

    def test_json_contract_keys(self):
        row, rt, bars = self._good()
        hb = self._scan({row['code']: row}, zt=[], rt={row['code']: rt},
                        bars={row['code']: bars},
                        flows={row['code']: _flow_rows()})
        for key in ('asof', 'session', 'unit', 'caliber', 'bull_start_top5', 'meta'):
            self.assertIn(key, hb)
        self.assertNotIn('small_cap_yaogu_top5', hb)
        self.assertNotIn('strong_yaogu_top6', hb)
        meta = hb['meta']
        for key in ('universe', 'funnel', 'zt_excluded_codes', 'zt_excluded_detail',
                    'zt5_rejected_codes', 'no_chase_rejected_codes',
                    'flow_failed_codes', 'kline_failed_codes', 'insufficient_bars_codes'):
            self.assertIn(key, meta)
        self.assertEqual(set(meta['funnel']), set(run_all.HOT_FUNNEL_KEYS))
        self.assertEqual(hb['caliber'].get('mv_basis'), 'total', "妖股榜市值口径必须为总市值")
        r = hb['bull_start_top5'][0]
        for key in ('rank', 'code', 'name', 'price', 'pct', 'total_mv', 'turnover',
                    'amount', 'vol_ratio', 'ma', 'shape', 'zt5', 'zt10', 'flow', 'score', 'tags'):
            self.assertIn(key, r)
        self.assertIsInstance(r['tags'], list)
        self.assertEqual(r['zt5'], 0, "入榜票必须近 5 日无涨停")
        self.assertIn('cross_days', r['ma'])
        self.assertGreaterEqual(r['vol_ratio'], run_all.HOT_MIN_VOL_RATIO)

    def test_session_preview_marks_flow_provisional(self):
        row, rt, bars = self._good()
        hb = self._scan({row['code']: row}, zt=[], rt={row['code']: rt},
                        bars={row['code']: bars},
                        flows={row['code']: _flow_rows(end=TODAY)}, now=NOW_PREVIEW)
        self.assertEqual(hb['session'], 'preview')
        self.assertTrue(hb['bull_start_top5'][0]['flow']['provisional'])

    def test_after_close_session_is_final(self):
        row, rt, bars = self._good()
        hb = self._scan({row['code']: row}, zt=[], rt={row['code']: rt},
                        bars={row['code']: bars})
        self.assertEqual(hb['session'], 'final')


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
        for key in ('bull_start_top5', 'meta'):
            self.assertIn(key, hb)
        self.assertNotIn('small_cap_yaogu_top5', hb, "旧字段已下线")
        for row in hb['bull_start_top5']:
            self.assertRegex(row['code'], r'^(600|601|603|605|000|001|002|003)',
                             f"榜单出现非主板票: {row}")
            self.assertIsInstance(row['tags'], list)
            self.assertNotIn('ST', row['name'])
            self.assertIsNotNone(row['total_mv'])
            self.assertLessEqual(row['total_mv'], run_all.HOT_MV_MAX_YI)
            self.assertEqual(row['zt5'], 0, "榜单必须满足首次启动 (近 5 日无涨停)")
            self.assertGreaterEqual(row['vol_ratio'], run_all.HOT_MIN_VOL_RATIO)


class FrontendContractTest(unittest.TestCase):
    """前端只渲一张榜 (全市场主板 · 多头刚启动)."""

    def setUp(self):
        self.html = (ROOT / 'pages' / 'index.html').read_text(encoding='utf-8')

    def test_single_board_field(self):
        self.assertIn('bull_start_top5', self.html)
        self.assertNotIn('small_cap_yaogu_top5', self.html, "前端不应再引用旧字段")
        self.assertNotIn('strong_yaogu_top6', self.html)
        self.assertIn('全市场主板多头刚启动', self.html)
        self.assertIn('启动分', self.html, "打分改名后前端表头必须同步 (妖股分 → 启动分)")
        self.assertNotIn('妖股分', self.html)

    def test_limit_up_exclusion_visible(self):
        self.assertIn('涨停剔除 ${zt} 只', self.html)

    def test_ma_and_vol_ratio_columns(self):
        self.assertIn('量比', self.html)
        self.assertIn('MA状态', self.html)

    def test_refresh_button_backend_then_static(self):
        # 2027-01-01: 后端地址改由 apiUrl() 拼 (支持静态站 ?api= 指向自建后端), 路径本身不变
        self.assertIn("apiUrl('/api/dashboard?t='+Date.now())", self.html)
        self.assertIn("fetch('./run_all_result.json?t='+Date.now()", self.html)
        self.assertIn("cache:'no-store'", self.html)
        self.assertIn('数据生成于', self.html)
        self.assertIn('后端未更新，请稍后重试', self.html)


if __name__ == '__main__':
    unittest.main()
