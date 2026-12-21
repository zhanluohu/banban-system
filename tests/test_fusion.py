# -*- coding: utf-8 -*-
"""融合榜 (build_fusion) 口径锁.

定位: 只读视图 — 不改任何单策略门槛/排序/仓位/权重, 不进 counts/权重/回测 (lessons #82).
本文件锁住:
  1) 归一化: 同一策略内当日最高强度 = 1.0, 其余按比例
  2) 共识加成: 每多命中一个策略 +0.15, 第一个命中不加
  3) 权重来源: strategy_weights.json 的现行值; 缺失按 0.5 兜底 (不猜 0)
  4) 排除项: s11 影子 + s7 盘中信号不进融合
  5) 不改入参 (纯读), top_n 截断且 rank 连续
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import run_all  # noqa: E402


def _row(code, name='', score=None, **kw):
    r = {'code': code, 'name': name or code, 'reasons': [f'{code}-r1']}
    if score is not None:
        r['score'] = score
    r.update(kw)
    return r


def _weights(w=None, phase='震荡期'):
    return {short: {phase: {1: {'weight': w if w is not None else 0.5, 'samples': 0}}}
            for short in run_all.CANON_SHORTS}


class FusionTest(unittest.TestCase):
    def test_single_strategy_normalized_to_weight(self):
        sv = {'s3': [_row('001311', score=80), _row('603293', score=40)]}
        f = run_all.build_fusion(sv, _weights(0.6), '震荡期')
        by = {r['code']: r for r in f['rows']}
        # 80/80=1.0 × 0.6 ; 40/80=0.5 × 0.6 ; 单策略命中没有共识加成
        self.assertAlmostEqual(by['001311']['score'], 0.6, places=4)
        self.assertAlmostEqual(by['603293']['score'], 0.3, places=4)
        self.assertEqual(by['001311']['hits'], 1)

    def test_consensus_bonus_per_extra_strategy(self):
        sv = {'s2': [_row('000721', score=50)],
              's4': [_row('000721', score=50)],
              's8': [_row('000721', score=50)]}
        f = run_all.build_fusion(sv, _weights(0.5), '震荡期')
        top = f['rows'][0]
        self.assertEqual(top['hits'], 3)
        # 0.5×3 命中 + 0.15×(3-1)
        self.assertAlmostEqual(top['score'], 1.5 + 0.3, places=4)

    def test_consensus_beats_single_high_score(self):
        """两个中等分的共识票应排在单个高分票前面 — 这正是融合榜的意义."""
        sv = {'s2': [_row('AAA', score=50), _row('CONS', score=40)],
              's4': [_row('CONS', score=40)]}
        f = run_all.build_fusion(sv, _weights(0.5), '震荡期')
        self.assertEqual(f['rows'][0]['code'], 'CONS')
        self.assertGreater(f['rows'][0]['score'], f['rows'][1]['score'])

    def test_missing_weight_falls_back_to_half(self):
        sv = {'s6': [_row('002609', score=10)]}
        f = run_all.build_fusion(sv, {}, '震荡期')
        self.assertAlmostEqual(f['rows'][0]['score'], 0.5, places=4)

    def test_shadow_and_intraday_strategies_excluded(self):
        sv = {'s11': [_row('603091', score=35)],
              's7': [_row('600444', score=9)]}
        f = run_all.build_fusion(sv, _weights(0.5), '震荡期')
        self.assertEqual(f['rows'], [])
        self.assertEqual(f['source_counts'], {})

    def test_top_n_and_rank_are_contiguous(self):
        sv = {'s10': [_row(f'{i:06d}', score=100 - i) for i in range(9)]}
        f = run_all.build_fusion(sv, _weights(0.5), '震荡期', top_n=5)
        self.assertEqual(len(f['rows']), 5)
        self.assertEqual([r['rank'] for r in f['rows']], [1, 2, 3, 4, 5])

    def test_input_lists_not_mutated(self):
        rows = [_row('000635', score=65), _row('002609', score=65)]
        sv = {'s6': rows}
        before = [dict(r) for r in rows]
        run_all.build_fusion(sv, _weights(0.5), '震荡期')
        self.assertEqual(rows, before)

    def test_hit6_used_when_score_missing(self):
        """硬门槛策略 s5 的 score 是 None → 退回 hit/hit6, 再退回 1.0."""
        sv = {'s5': [{'code': '000888', 'name': '峨眉山Ａ', 'score': None, 'reasons': []}]}
        f = run_all.build_fusion(sv, _weights(0.4), '震荡期')
        self.assertAlmostEqual(f['rows'][0]['score'], 0.4, places=4)

    def test_empty_input(self):
        f = run_all.build_fusion({}, None, '震荡期')
        self.assertEqual(f['rows'], [])
        self.assertIn('basis', f)

    def test_wired_into_run_and_page(self):
        """接线检查: run() 要写 fusion 字段, 页面要渲染它 (否则又是「补了不生效」)."""
        import inspect
        self.assertIn("out['fusion']", inspect.getsource(run_all.run))
        html = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                'pages', 'index.html'), encoding='utf-8').read()
        self.assertIn('renderFusion(', html)
        self.assertIn("id=\"fusion\"", html)


class FrontPageScriptTest(unittest.TestCase):
    """页面 <script> 必须能过 JS 语法检查.

    2026-12-21 踩过一次: 插 renderFusion 时把 `function renderBoards(hb){` 这行覆盖掉了,
    Python 侧测试全绿、JSON 也对, 但整页 JS 直接 SyntaxError → 白屏。所以加这道闸门。
    node 不存在时跳过 (CI 用 ubuntu-latest, 自带 node)。
    """

    @staticmethod
    def _script():
        import re
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            'pages', 'index.html')
        html = open(path, encoding='utf-8').read()
        return "\n".join(re.findall(r'<script>(.*?)</script>', html, re.S))

    def test_script_parses(self):
        import shutil
        import subprocess
        import tempfile
        node = shutil.which('node')
        if not node:
            self.skipTest('node 不可用, 跳过 JS 语法检查')
        with tempfile.NamedTemporaryFile('w', suffix='.js', delete=False, encoding='utf-8') as f:
            f.write(self._script())
            tmp = f.name
        try:
            r = subprocess.run([node, '--check', tmp], capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 0, f'页面 JS 语法错误:\n{r.stderr[:800]}')
        finally:
            os.unlink(tmp)

    def test_render_boards_still_defined(self):
        """函数头被覆盖掉过一次; 用定义名兜底 (不依赖 node)."""
        src = self._script()
        for name in ('renderFusion', 'renderBoards', 'renderT1Risk', 'renderAll'):
            self.assertIn(f'function {name}(', src, f'{name} 定义丢失')


if __name__ == '__main__':
    unittest.main()

