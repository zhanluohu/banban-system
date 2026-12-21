# -*- coding: utf-8 -*-
"""个股分析(千股千面)前端闸门: 每只票要有具体价位 + 自己的五项明细。

守三件事:
  1. 后端每条候选都带 price_plan (参考价/止损价/目标价/持有天数) —— 见 test_price_plan.py
  2. 前端把 price_plan 渲染成「元」, 不是只给百分比
  3. 每只票有自己的明细块 (题材/资金/成交/概率/波动/风险), 且无数据时不出空块
"""
import os
import re
import shutil
import subprocess
import sys

PAGE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'pages', 'index.html')
SMOKE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'stock_detail_smoke.js')


def _page():
    with open(PAGE, encoding='utf-8') as f:
        return f.read()


def test_页面引用price_plan并渲染元单位价位():
    html = _page()
    assert 'it.price_plan' in html or 'price_plan &&' in html
    assert 'px-stop' in html and 'px-tg' in html
    assert '参考 <b class="px-ref">' in html


def test_存在个股明细函数且被交易计划调用():
    html = _page()
    assert re.search(r'function _renderStockDetail\(it\)', html)
    # 必须真的被 _renderTradePlan 调用, 否则等于没写
    seg = html.split('function _renderTradePlan(it){')[1].split('function renderRow')[0]
    assert '_renderStockDetail(it)' in seg


def test_明细字段覆盖五项():
    html = _page()
    body = html.split('function _renderStockDetail(it){')[1].split('function renderRow')[0]
    for key in ('sector_resonance', 'capital_flow', 'entry_plan', 'trade_viability', 'risk'):
        assert key in body, key


def test_node渲染冒烟():
    node = shutil.which('node')
    if not node:
        import pytest
        pytest.skip('node 不在 PATH')
    r = subprocess.run([node, SMOKE, PAGE], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert 'FAIL' not in r.stdout
