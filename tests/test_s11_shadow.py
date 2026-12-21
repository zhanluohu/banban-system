"""s11 提前埋伏影子版回归 (lessons #59).

覆盖:
  - 影子语义: 不推送 / 不进权重导出 / 不参与仓位与新开仓预算 / 冰点期不截断
  - 池硬门槛: 主板 / 首板前(zttj.ct=0) / 流通市值≤100亿 / 当日未封板 / 涨1~9.5% / 换手≥5% / 成交≥1亿 / 板块共振
  - 异常隔离: 接口异常 / zttj 缺失 → 输出 [] + 日志, 不影响其他策略
  - 与 s8/s9 同票时让位
  - D+1 挂单档位 (gap 分派) + 止损公式
  - 12 环注册表自检 (run_all.py --check-registry 同源)
"""
import inspect
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import backtest  # noqa: E402
import run_all  # noqa: E402


def _qs_row(code='600001', name='测试股份', zdp=3.0, hs=8.0, amount=2e8,
            price=10.0, ztp=11.0, hybk='电力', lb=1.8, zttj_ct=0, zttj_days=0):
    """东财 QSPool 原始行: p/ztp 单位是厘, amount 单位是元; zttj=涨停统计."""
    return {'c': code, 'n': name, 'zdp': zdp, 'hs': hs, 'amount': amount,
            'p': int(round(price * 1000)), 'ztp': int(round(ztp * 1000)),
            'hybk': hybk, 'lb': lb, 'zttj': {'days': zttj_days, 'ct': zttj_ct}}


def _rt_row(code='600001', pct=3.0, float_mv=50.0, sealed=False,
            touched=False, price=10.0, vol_ratio=1.8):
    """fetch_realtime 风格快照: float_mv 单位亿元, price 单位元, vol_ratio=腾讯 f[49]."""
    return {'name': '测试股份', 'code': code, 'price': price, 'prev': 9.7,
            'open': 9.8, 'high': 10.2, 'low': 9.6, 'pct': pct,
            'buy_power': 2.0, 'gap_up': 1.0, 'amp': 6.0, 'vol_yi': 2.0,
            'float_mv': float_mv, 'limit_up': 11.0, 'vol_ratio': vol_ratio,
            'sealed': sealed, 'touched_high': touched}


ZT_LIST = [
    {'代码': '600900', '名称': '龙头一', '行业': '电力'},
    {'代码': '600901', '名称': '龙头二', '行业': '电力'},
]


class ScanPreAmbushTest(unittest.TestCase):
    def _scan(self, qs_rows, rt_map=None, dedupe=(), zt_list=None, top_n=6):
        rt = rt_map if rt_map is not None else {'600001': _rt_row()}
        with mock.patch.object(run_all, 'fetch_push2ex_pool', return_value=(qs_rows, '20261216')), \
                mock.patch.object(run_all, 'fetch_realtime', return_value=rt):
            return run_all.scan_pre_ambush('20261216', top_n=top_n,
                                           dedupe_codes=dedupe,
                                           zt_list=ZT_LIST if zt_list is None else zt_list)

    def test_outputs_list_score_and_plan(self):
        out = self._scan([_qs_row()])
        self.assertEqual(len(out), 1)
        row = out[0]
        self.assertEqual(row['code'], '600001')
        self.assertEqual(row['to'], 8.0, "换手字段统一为 to (不再输出 hs)")
        self.assertEqual(row['mv_basis'], 'float')
        self.assertNotIn('hs', row)
        self.assertNotIn('lb', row)
        self.assertIsInstance(row['reasons'], list, "reasons 必须是 list (lessons #56)")
        self.assertIsInstance(row['score'], int)
        # 基础10 + 板块2只涨停10 + 低吸10 + 换手10 + 成交10 + 量比10 = 60
        self.assertEqual(row['score'], 60)
        # D+1 五档: P=10 → L1/L2/L3 = 9.7/9.5/9.3, M1/M2 = 10.35/10.7 (各 1.2%, 满配 6%)
        # 止损: 负档 max(成本×0.93, 0.905P) = 9.05; 正档 max(成本×0.95, 0.99P) = 9.9 / 10.17
        plan = row['plan']
        self.assertEqual(plan['ladder_version'], 'v4-5tier')
        self.assertEqual(plan['p'], 10.0)
        self.assertEqual(plan['levels'],
                         {'L1': 9.7, 'L2': 9.5, 'L3': 9.3, 'M1': 10.35, 'M2': 10.7})
        self.assertEqual(plan['size_pct'],
                         {'L1': 1.2, 'L2': 1.2, 'L3': 1.2, 'M1': 1.2, 'M2': 1.2})
        self.assertEqual(plan['stops'],
                         {'L1': 9.05, 'L2': 9.05, 'L3': 9.05, 'M1': 9.9, 'M2': 10.17})
        self.assertEqual(plan['tp_pct'],
                         {'L1': 8.0, 'L2': 8.0, 'L3': 8.0, 'M1': 5.0, 'M2': 5.0})
        self.assertEqual(plan['skipped'], [])
        self.assertEqual(sum(plan['size_pct'].values()), 6.0, "五档满配必须是 6% (铁律3)")

    def test_mainboard_hard_filter(self):
        self.assertEqual(self._scan([_qs_row(code='300001')], {'300001': _rt_row('300001')}), [])
        self.assertEqual(self._scan([_qs_row(code='688001')], {'688001': _rt_row('688001')}), [])

    def test_pct_range_1_to_9_5(self):
        self.assertEqual(self._scan([_qs_row(zdp=0.9)]), [])
        self.assertEqual(self._scan([_qs_row(zdp=9.6)]), [])
        # 池内 3% 但实时已冲到 9.8% → 二次确认剔除
        self.assertEqual(self._scan([_qs_row()], {'600001': _rt_row(pct=9.8)}), [])

    def test_turnover_and_amount_floor(self):
        self.assertEqual(self._scan([_qs_row(hs=4.9)]), [])
        self.assertEqual(self._scan([_qs_row(amount=0.99e8)]), [])

    def test_sealed_today_excluded(self):
        # 池内价格已到涨停价 = 当日封板
        self.assertEqual(self._scan([_qs_row(price=11.0, ztp=11.0)], {}), [])
        # 实时 sealed=True 再兜一层
        self.assertEqual(self._scan([_qs_row()], {'600001': _rt_row(sealed=True)}), [])

    def test_float_market_cap_floor_100yi(self):
        self.assertEqual(self._scan([_qs_row()], {'600001': _rt_row(float_mv=100.0)}).__len__(), 1)
        self.assertEqual(self._scan([_qs_row()], {'600001': _rt_row(float_mv=101.0)}), [])
        self.assertEqual(self._scan([_qs_row()], {'600001': _rt_row(float_mv=0)}), [])

    def test_sector_resonance_required(self):
        # 银行今日没有涨停 → 不共振
        self.assertEqual(self._scan([_qs_row(hybk='银行')]), [])

    def test_first_board_only_excludes_recent_limit_up(self):
        """首板启动前: zttj.ct>=1 = 已连板/近几日涨停过 → 剔除 (lessons #60)."""
        self.assertEqual(self._scan([_qs_row(zttj_ct=2, zttj_days=3)]), [], "3天2板不是首板前")
        self.assertEqual(self._scan([_qs_row(zttj_ct=1, zttj_days=2)]), [], "近2日涨停过也不埋伏")
        self.assertEqual(len(self._scan([_qs_row(zttj_ct=0, zttj_days=0)])), 1, "无近期涨停保留")

    def test_missing_zttj_fail_closed(self):
        """zttj 缺失无法判定首板 → 剔除 + 日志, 不猜."""
        row = _qs_row()
        row.pop('zttj')
        with self.assertLogs('banban', level='WARNING') as cm:
            out = self._scan([row])
        self.assertEqual(out, [])
        self.assertTrue(any('zttj' in line for line in cm.output))

    def test_exception_isolation_returns_empty(self):
        """接口异常不冒泡: s11 返回 [] + 日志 + runtime_issues, 其他策略不受影响 (lessons #51 同类)."""
        before = len(run_all.RUNTIME_ISSUES)
        with mock.patch.object(run_all, 'fetch_push2ex_pool',
                               side_effect=RuntimeError('qspool down')):
            with self.assertLogs('banban', level='WARNING') as cm:
                out = run_all.scan_pre_ambush('20261216')
        self.assertEqual(out, [])
        self.assertTrue(any('s11' in line for line in cm.output))
        new = run_all.RUNTIME_ISSUES[before:]
        self.assertTrue(any(i['scope'] == 's11' and i['category'] == 'exception' for i in new),
                        "异常隔离必须写 record_issue, 不静默")
        src = inspect.getsource(run_all)
        self.assertNotRegex(src, r'(?m)^\s*except\s*:', "run_all.py 不得再有裸 except:")
        self.assertIn('def record_issue(', src)

    def test_gives_way_to_s8_s9(self):
        self.assertEqual(self._scan([_qs_row()], dedupe=('600001',)), [])

    def test_top_n_cap(self):
        rows, rt = [], {}
        for i in range(8):
            code = f'6000{i:02d}'
            rows.append(_qs_row(code=code, name=f'测试{i}'))
            rt[code] = _rt_row(code=code)
        self.assertEqual(len(self._scan(rows, rt, top_n=6)), 6, "影子名单上限 6 只")

    def test_plan_uses_next_day_limit_not_d_day_limit(self):
        """边界保护必须用 D+1 涨跌停 (P0×1.10), 不能用腾讯 f47 的 D 日涨停价."""
        rt = _rt_row(price=10.0)
        rt['limit_up'] = 10.70          # D 日涨停价 = 10.70; 旧实现会据此误跳 M2=10.70
        out = self._scan([_qs_row(price=10.0, ztp=11.0)], {'600001': rt})
        self.assertEqual(len(out), 1)
        self.assertIn('M2', out[0]['plan']['levels'], "D+1 涨停价=11.00, M2=10.70 不该被跳")
        self.assertEqual(out[0]['plan']['p0_date'], '20261216')

    def test_vol_ratio_comes_from_tencent_not_qspool_lb(self):
        """量比只认腾讯 f[49]: 池内 lb=9.9 不能当量比 (lessons #65)."""
        out = self._scan([_qs_row(lb=9.9)], {'600001': _rt_row(vol_ratio=1.1)})
        self.assertEqual(out[0]['vol_ratio'], 1.1, "输出量比字段 vol_ratio 必须是 f[49]")
        self.assertNotIn('量比', ' '.join(out[0]['reasons']), "1.1 只够中档, 不该出量比理由")
        self.assertEqual(out[0]['score'], 55, "基础10+板块10+低吸10+换手10+成交10+量比中档5")

    def test_missing_vol_ratio_is_none_not_pool_lb(self):
        out = self._scan([_qs_row(lb=9.9)], {'600001': _rt_row(vol_ratio=None)})
        self.assertIsNone(out[0]['vol_ratio'], "腾讯量比缺失写 None, 不拿 QSPool lb 顶替")
        self.assertEqual(out[0]['score'], 50, "量比未知不加分, 也不扣分")

    def test_cross_day_vol_ratio_not_mixed(self):
        """跨日池的 f49 是 D+1 盘中口径 → 不得当 D 信号量比."""
        rt = {'600001': _rt_row(vol_ratio=3.0)}
        with mock.patch.object(run_all, 'fetch_push2ex_pool',
                               return_value=([_qs_row(lb=9.9)], '20261216')), \
                mock.patch.object(run_all, 'fetch_realtime', return_value=rt):
            out = run_all.scan_pre_ambush('20261217', zt_list=ZT_LIST)
        self.assertIsNone(out[0]['vol_ratio'], "跨日时量比口径不可比 → None")
        self.assertEqual(out[0]['score'], 50)

    def test_cross_day_p0_uses_pool_close_not_next_day_realtime(self):
        """跨日请求今天但池 qdate 是昨天: P0 必须取池内 D 收盘, 不用次日盘中实时价."""
        rt = {'600001': _rt_row(price=12.0, pct=9.0)}   # 次日盘中价 (错误基准)
        with mock.patch.object(run_all, 'fetch_push2ex_pool',
                               return_value=([_qs_row(price=10.0)], '20261216')), \
                mock.patch.object(run_all, 'fetch_realtime', return_value=rt):
            out = run_all.scan_pre_ambush('20261217', zt_list=ZT_LIST)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]['plan']['p'], 10.0, "P0 必须取 20261216 收盘, 不是次日 12.00")
        self.assertEqual(out[0]['plan']['p0_date'], '20261216')
        self.assertEqual(out[0]['pct'], 3.0, "跨日时涨幅口径也必须用池内 D 值")


class FetchRealtimeMarketCapTest(unittest.TestCase):
    """腾讯 qt 字段口径: f44=流通市值, f45=总市值 (lessons #60)."""

    def test_total_mv_uses_f45(self):
        fields = [''] * 88
        fields[0], fields[1], fields[2] = '1', '测试股份', '600001'
        fields[3], fields[4], fields[5] = '10.00', '9.50', '9.60'
        fields[6], fields[7], fields[8] = '1000', '600', '400'
        fields[33], fields[34] = '10.20', '9.40'
        fields[37] = '12345'      # 成交额(万)
        fields[44] = '228.91'     # 流通市值(亿)
        fields[45] = '294.54'     # 总市值(亿)
        fields[47] = '10.45'
        raw = ('v_sh600001="' + '~'.join(fields) + '";').encode('gbk')

        class _Resp:
            def read(self):
                return raw

        with mock.patch.object(run_all.urllib.request, 'urlopen', return_value=_Resp()):
            rt = run_all.fetch_realtime(['600001'])
        self.assertEqual(rt['600001']['float_mv'], 228.91, "float_mv 必须取 f44 流通市值")
        self.assertEqual(rt['600001']['total_mv'], 294.54, "total_mv 必须取 f45 总市值, 不是 f44 流通市值")


class BuyPlanSpecTest(unittest.TestCase):
    """D+1 五档挂单 / 正负档止损 (spec docs/SPEC-s11-五档埋伏-v4.md §4/§6/§9)."""

    def test_gap_dispatch(self):
        self.assertEqual(run_all.s11_buy_levels(-5.1), [], "gap<-5% 当日放弃")
        self.assertEqual(run_all.s11_buy_levels(-5.0), ['L1', 'L2', 'L3', 'M1', 'M2'])
        self.assertEqual(run_all.s11_buy_levels(0), ['L1', 'L2', 'L3', 'M1', 'M2'])
        self.assertEqual(run_all.s11_buy_levels(2.9), ['L1', 'L2', 'L3', 'M1', 'M2'])
        self.assertEqual(run_all.s11_buy_levels(3.0), ['M1', 'M2'], "+3~+7% 只挂正档")
        self.assertEqual(run_all.s11_buy_levels(6.9), ['M1', 'M2'])
        self.assertEqual(run_all.s11_buy_levels(7.0), [], "≥+7% 不挂")

    def test_stop_is_max_of_cost_and_floor(self):
        # 负档: 成本 9.5, P=10 → max(8.835, 9.05) = 9.05
        self.assertEqual(run_all.s11_stop_price(9.50, 10.0, 'L2'), 9.05)
        # 正档: max(成本×0.95, 0.99P) → M1 9.90 / M2 10.17
        self.assertEqual(run_all.s11_stop_price(10.35, 10.0, 'M1'), 9.90)
        self.assertEqual(run_all.s11_stop_price(10.70, 10.0, 'M2'), 10.17)
        # 正档成本高时按成本×0.95 (仍严于铁律2 的 -7%)
        self.assertEqual(run_all.s11_stop_price(12.00, 10.0, 'M1'), 11.40)

    def test_price_rounds_half_up(self):
        # 银行家舍入会把 10.165 算成 10.16, 必须 ROUND_HALF_UP
        self.assertEqual(run_all.s11_price(10.165), 10.17)
        self.assertEqual(run_all.s11_price(10.345), 10.35)

    def test_plan_matches_spec_example(self):
        plan = run_all.s11_build_plan(12.34)
        self.assertEqual(plan['levels'],
                         {'L1': 11.97, 'L2': 11.72, 'L3': 11.48, 'M1': 12.77, 'M2': 13.20})
        self.assertEqual(plan['stops'],
                         {'L1': 11.17, 'L2': 11.17, 'L3': 11.17, 'M1': 12.22, 'M2': 12.54})
        self.assertEqual(plan['skipped'], [])

    def test_plan_skips_levels_near_limit(self):
        # M2 = 1.07P 贴近涨停价 (1.10P×0.995) → 不出现在 levels, 记 skipped
        plan = run_all.s11_build_plan(10.0, limit_up=10.78)   # 10.78*0.995=10.726 < 10.70? 否
        self.assertIn('M2', plan['levels'])
        plan2 = run_all.s11_build_plan(10.0, limit_up=10.70)  # 10.70*0.995=10.647 ≤ 10.70 → 跳过
        self.assertNotIn('M2', plan2['levels'])
        self.assertEqual(plan2['skipped'], [{'tier': 'M2', 'reason': 'near_limit_up'}])



class ShadowSemanticsTest(unittest.TestCase):
    def test_manifest_marks_s11_shadow_and_no_push(self):
        with (ROOT / 'strategy_manifest.json').open(encoding='utf-8') as f:
            m = json.load(f)
        s11 = next(s for s in m['strategies'] if s['short'] == 's11')
        self.assertTrue(s11.get('shadow'), "s11 必须标记 shadow=true")
        self.assertFalse(s11.get('push'), "影子策略不推送")
        self.assertIn('影子', s11['front']['name'], "前端卡片必须标注影子")

    def test_push_keys_exclude_s11(self):
        self.assertNotIn('s11_pre_ambush', run_all.PUSH_KEYS)

    def test_position_module_untouched(self):
        """仓位只看 s1/s3/s5 + phase, s11 不参与总仓与新开仓预算."""
        src = inspect.getsource(run_all._calc_position)
        self.assertNotIn('s11', src)
        src_run = inspect.getsource(run_all.run)
        self.assertIn('_calc_position(sent, s1, s3, s5)', src_run)
        self.assertEqual(run_all.RULES['参数']['单日新开上限'], 18)

    def test_ice_degrade_skips_shadow(self):
        src = inspect.getsource(run_all.run)
        self.assertIn("BY_SHORT[short].get('shadow')", src, "冰点截断必须跳过影子策略")

    def test_weights_export_excludes_shadow(self):
        archive = [('2026-12-16.json', {
            'date': '2026-12-16',
            'sentiment': {'phase': '回暖期', 'phase_version': 'v2-fullmarket'},
            's1': [{'code': '600001', 'score': 80, 'd1_gain': 2.0, 'd3_gain': 1.0, 'd5_gain': 0.5}],
            's11': [{'code': '600002', 'score': 60, 'd1_gain': 3.0, 'd3_gain': 2.0, 'd5_gain': 1.0}],
        })]
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.object(backtest, 'load_valid_archives',
                                   return_value=(archive, [])):
                weights = backtest.export_weights(history_path=td,
                                                  out_path=os.path.join(td, 'w.json'))
        self.assertIn('s1', weights)
        self.assertNotIn('s11', weights, "影子策略不得进入权重导出")

    def test_frontend_has_shadow_card(self):
        html = (ROOT / 'pages' / 'index.html').read_text(encoding='utf-8')
        block = html.split('const STRATS = [', 1)[1].split('];', 1)[0]
        self.assertIn("key:'s11_pre_ambush'", block)
        # 卡片文案不再手写: 影子标记由 manifest 派生 (meta.shadow → 「影子·不占仓位」标签)
        self.assertIn('meta.shadow', html)
        with (ROOT / 'strategy_manifest.json').open(encoding='utf-8') as f:
            mf = json.load(f)
        s11 = next(s for s in mf['strategies'] if s['short'] == 's11')
        self.assertTrue(s11.get('shadow'), "manifest 必须标 s11 为影子")
        self.assertIn('影子·观察期', s11['front']['name'])

    def test_registry_check_passes(self):
        """12 环接线自检: manifest / RULES / backtest / start.sh / 前端 一致."""
        self.assertEqual(run_all.check_registry(), 0)

    def test_artifact_shape(self):
        with (ROOT / 'run_all_result.json').open(encoding='utf-8') as f:
            data = json.load(f)
        rows = data.get('s11_pre_ambush')
        self.assertIsInstance(rows, list, "JSON 必须有 s11_pre_ambush 列表")
        self.assertLessEqual(len(rows), 6, "影子名单不超过 6 只")
        for row in rows:
            self.assertRegex(row['code'], r'^(600|601|603|605|000|001|002|003)',
                             f"s11 出现非主板票: {row}")
            self.assertGreaterEqual(row['pct'], 1)
            self.assertLessEqual(row['pct'], 9.5)
            self.assertIsInstance(row['reasons'], list)


if __name__ == '__main__':
    unittest.main()
