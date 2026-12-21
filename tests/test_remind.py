# -*- coding: utf-8 -*-
"""盘中买入提醒 tools/remind.py (lessons #87).

守这些事:
  1. 窗口 A: 开盘 0~3% 且价格在区间 → 可买; 高开>5% / 低开>2% → 放弃
  2. 窗口 B: 当日 ≤7% 且站上 MA20 且价格在区间 → 可买
  3. 无实时价 / ATR 缺失 → 观望, 不猜
  4. 统计口径: 可买数量按状态字段数, 不按理由文字
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tools import remind as RM  # noqa: E402


def _row(a=(8.0, 8.3), b=(7.8, 8.4), ma20=7.3):
    return {'code': '600001', 'name': '甲', 'ref_price': 8.0,
            'entry': {'a': {'low': a[0], 'high': a[1]},
                      'b': {'low': b[0], 'high': b[1]}},
            'plan': {'target_pct': 11.0, 'target_price': 8.9, 'stop_pct': 5.0,
                     'stop_price': 7.6, 'hold_days': 3},
            'risk_parity_pos_pct': 20.0,
            'safe_line': {'ma20': ma20}}


def test_窗口A正常区间可买():
    st, why = RM.judge(_row(), {'price': 8.1, 'gap_up': 1.2}, 'a')
    assert st == '可买' and '8.1' in why

def test_窗口A高开放弃():
    assert RM.judge(_row(), {'price': 8.6, 'gap_up': 6.0}, 'a')[0] == '放弃'
    assert RM.judge(_row(), {'price': 7.7, 'gap_up': -3.0}, 'a')[0] == '放弃'

def test_窗口A无开盘价观望():
    assert RM.judge(_row(), {'price': 8.1}, 'a')[0] == '观望'

def test_窗口B跌破MA20放弃():
    assert RM.judge(_row(), {'price': 7.2, 'pct': -9.0}, 'b')[0] == '放弃'
    ok = RM.judge(_row(), {'price': 8.1, 'pct': 2.0}, 'b')
    assert ok[0] == '可买'

def test_窗口B涨太多不追():
    assert RM.judge(_row(), {'price': 8.1, 'pct': 8.5}, 'b')[0] == '放弃'

def test_无实时价观望():
    assert RM.judge(_row(), {}, 'a')[0] == '观望'


def test_统计按状态而不是理由():
    row = _row()
    js = [(row, '可买', 'x'), (row, '放弃', 'y')]
    text = RM.build_text({'rows': [row]}, 'a', js, '2026-12-21 09:30')
    assert '可买 1 只' in text


def test_清单说不买就不许提醒可买():
    row = _row()
    row['verdict'] = '不买 (已跌破 MA20)'
    assert RM.judge(row, {'price': 8.1, 'gap_up': 1.0}, 'a')[0] == '放弃'


def test_等回踩的票追高只观望不放弃():
    row = _row(a=(7.3, 7.52))
    row['verdict'] = '等回踩 MA20 (乖离偏大)'
    st, why = RM.judge(row, {'price': 8.1, 'gap_up': 1.0}, 'a')
    assert st == '观望' and '回踩' in why
    assert RM.judge(row, {'price': 7.4, 'gap_up': 1.0}, 'a')[0] == '可买'


def test_飞书报文用text且去markdown():
    body = RM.build_payload('https://open.feishu.cn/open-apis/bot/v2/hook/xxx',
                            '## 标题\n**可买 1 只**\n- 甲 8.1', title='买入提醒')
    assert body['msg_type'] == 'text'
    txt = body['content']['text']
    assert '买入提醒' in txt and '**' not in txt and '##' not in txt
    assert '· 甲 8.1' in txt


def test_飞书签名可复现():
    body = RM.build_payload('https://open.feishu.cn/open-apis/bot/v2/hook/x', 'hi',
                            feishu_secret='sec', ts=1700000000)
    assert body['timestamp'] == '1700000000'
    assert body['sign'] == RM.feishu_sign('sec', '1700000000')
    assert len(body['sign']) > 10


def test_企微报文保持markdown():
    body = RM.build_payload('https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=x', '## t')
    assert body['msgtype'] == 'markdown' and body['markdown']['content'] == '## t'


def test_serverchan报文():
    body = RM.build_payload('https://sctapi.ftqq.com/SCTKEY.send', '**x**', title='买入提醒')
    assert body['title'] == '买入提醒' and body['desp'] == '**x**'
