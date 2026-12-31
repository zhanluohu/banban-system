#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""分时确认 —— 用户体系 9:30~10:00 黄金窗口的最后一道人工动作自动化:

    "剩余的直接看分时：放量直线拉升、回踩不破分时均线 → 买入"

三项独立检查 (缺数据一律 unknown, 不按通过/不通过猜):
  ① 站上分时均价线 : 收盘在 VWAP 之上, 且最近 3 根的最低价没跌破 VWAP 容差
                      (VWAP = Σ(典型价 × 量)/Σ量, 分时图那条黄线的近似)
  ② 放量拉升      : 最近拉升窗口内出现 单根涨幅 ≥ surge_pct 且量能 ≥ 前均量 × vol_mult
  ③ 尾盘不漏      : 最后收盘离当日最高的回撤 ≤ fade_pct (排除冲高回落/放量出货)

结论:
  通过   = 三项全过 (可以按计划价挂单)
  观察   = 站在均价线上但没放量 / 量够但涨得不干脆 → 等回踩不破再动手
  不合格 = 跌破均价线 或 冲高回落超限 → 今天不追这只
  未知   = 分钟数据取不到或当日 bar 太少

用法:
  python3 strategies/minute_confirm.py 600000
  python3 strategies/minute_confirm.py 600000 --scale 5 --json
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import minute_kline as mk

DEFAULT = {
    'scale': 5,            # 5 分钟 bar: 一线游资看分时的粒度
    'datalen': 96,         # 约 2 个交易日
    'min_bars': 6,         # 当日不足 6 根 (30 分钟) 不判
    'pullback_tol_pct': 0.5,   # 回踩允许跌破 VWAP 0.5%
    'surge_pct': 2.0,      # 单根拉升 ≥2% 才算直线拉升
    'vol_mult': 1.5,       # 该根量 ≥ 前 5 根均量 × 1.5
    'fade_pct': 3.0,       # 收盘距当日最高回撤 >3% = 冲高回落
    'lookback': 6,         # 拉升窗口: 最近 6 根
}


def _session_bars(bars):
    """只留最后一个交易日的 bar (分钟 K 的 day 是区间结束时间)。"""
    if not bars:
        return []
    day = str(bars[-1].get('day') or '')[:10]
    return [b for b in bars if str(b.get('day') or '')[:10] == day]


def _vwap(bars):
    amt = vol = 0.0
    for b in bars:
        v = float(b.get('volume') or 0)
        tp = (float(b.get('high') or 0) + float(b.get('low') or 0) + float(b.get('close') or 0)) / 3
        if v > 0 and tp > 0:
            amt += tp * v
            vol += v
    return amt / vol if vol > 0 else None


def confirm(code, cfg=None, use_cache=True):
    """返回 {'status': 通过|观察|不合格|未知, 'checks': [...], 'metrics': {...}, 'detail': str}"""
    c = dict(DEFAULT)
    c.update(cfg or {})
    out = {'code': str(code), 'status': '未知', 'checks': [], 'metrics': {},
           'detail': '', 'scale': c['scale'],
           'basis': f"{c['scale']} 分钟 K (新浪), VWAP=Σ(典型价×量)/Σ量; 盘后为当日完整分时"}
    try:
        bars = mk.fetch_minute_kline(code, scale=c['scale'], datalen=c['datalen'],
                                     use_cache=use_cache)
    except (ValueError, OSError, TypeError) as e:
        out['detail'] = f'分钟数据取不到: {type(e).__name__}: {e}'
        return out
    tb = _session_bars(bars)
    if len(tb) < int(c['min_bars']):
        out['detail'] = f'当日分钟 bar 只有 {len(tb)} 根 (<{c["min_bars"]}) → 不判'
        return out

    vwap = _vwap(tb)
    closes = [float(b['close']) for b in tb]
    lows = [float(b.get('low') or b['close']) for b in tb]
    highs = [float(b.get('high') or b['close']) for b in tb]
    vols = [float(b.get('volume') or 0) for b in tb]
    last = closes[-1]
    out['metrics'] = {'vwap': round(vwap, 3) if vwap else None, 'last': last,
                      'high': max(highs), 'bars': len(tb),
                      'day': str(tb[-1].get('day') or '')[:10]}

    # ① 站上分时均价线 + 回踩不破
    if not vwap:
        out['checks'].append({'key': '站上均价线', 'pass': None, 'note': 'VWAP 算不出 (量为 0)'})
    else:
        tol = vwap * (1 - float(c['pullback_tol_pct']) / 100)
        above = last >= vwap
        hold = min(lows[-3:]) >= tol
        out['checks'].append({
            'key': '站上均价线', 'pass': bool(above and hold),
            'note': f"现价 {last:.2f} vs 均价 {vwap:.2f} ({(last / vwap - 1) * 100:+.2f}%), "
                    f"近3根最低 {min(lows[-3:]):.2f} {'未破' if hold else '跌破容差'}"})

    # ② 放量直线拉升
    lb = int(c['lookback'])
    best_pct, best_ratio, hit_note = None, None, None
    for i in range(max(1, len(tb) - lb), len(tb)):
        prev = closes[i - 1]
        if prev <= 0:
            continue
        pct = (closes[i] / prev - 1) * 100
        seg = vols[max(0, i - 5):i]
        base = sum(seg) / len(seg) if seg else 0
        ratio = (vols[i] / base) if base > 0 else None
        if best_pct is None or pct > best_pct:
            best_pct, best_ratio = pct, ratio
        if pct >= float(c['surge_pct']) and ratio is not None and ratio >= float(c['vol_mult']):
            hit_note = (f"第 {i + 1} 根 +{pct:.2f}% 量比 {ratio:.2f} "
                        f"(≥{c['surge_pct']}% 且 ≥{c['vol_mult']}×)")
            break
    if hit_note:
        out['checks'].append({'key': '放量拉升', 'pass': True, 'note': hit_note})
    elif best_pct is None:
        out['checks'].append({'key': '放量拉升', 'pass': None, 'note': '近 %d 根无可用样本' % lb})
    else:
        out['checks'].append({
            'key': '放量拉升', 'pass': False,
            'note': f"近 {lb} 根最强单根 +{best_pct:.2f}% / 量比 "
                    f"{'—' if best_ratio is None else f'{best_ratio:.2f}'} "
                    f"(门槛 ≥{c['surge_pct']}% 且 ≥{c['vol_mult']}×)"})

    # ③ 尾盘不漏 (冲高回落)
    hi = max(highs)
    fade = (hi - last) / hi * 100 if hi > 0 else None
    if fade is None:
        out['checks'].append({'key': '收盘不漏', 'pass': None, 'note': '无当日最高价'})
    else:
        out['checks'].append({
            'key': '收盘不漏', 'pass': fade <= float(c['fade_pct']),
            'note': f"当日最高 {hi:.2f} → 现价 {last:.2f}, 回撤 {fade:.2f}% "
                    f"(超 {c['fade_pct']}% 才算冲高回落)"})

    states = [x['pass'] for x in out['checks']]
    above_ok = states[0]
    surge_ok = states[1]
    fade_ok = states[2]
    if above_ok is False or fade_ok is False:
        out['status'] = '不合格'
        out['detail'] = ('跌破分时均价线 → 承接没了' if above_ok is False
                         else '冲高回落超限 → 有人在高位出货')
    elif above_ok is True and surge_ok is True and fade_ok is True:
        out['status'] = '通过'
        out['detail'] = '站上均价线 + 放量直线拉升 + 收盘不漏 → 可按计划价挂单'
    else:
        out['status'] = '观察'
        out['detail'] = ('站在均价线上但没看到放量拉升 → 等回踩不破均价线再动手'
                         if not surge_ok else '形态偏弱, 先观察')
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description='分时确认: 放量拉升 / 回踩不破均价线 / 收盘不漏')
    ap.add_argument('code')
    ap.add_argument('--scale', type=int, default=DEFAULT['scale'])
    ap.add_argument('--no-cache', action='store_true')
    ap.add_argument('--json', action='store_true')
    a = ap.parse_args(argv)
    r = confirm(a.code, {'scale': a.scale}, use_cache=not a.no_cache)
    if a.json:
        print(json.dumps(r, ensure_ascii=False, indent=2))
        return 0
    print(f"\n🧭 {r['code']} 分时确认: {r['status']} — {r['detail']}")
    for c in r['checks']:
        mark = '✅' if c['pass'] is True else ('❌' if c['pass'] is False else '·')
        print(f"   {mark} {c['key']}: {c['note']}")
    print(f"   口径: {r['basis']}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
