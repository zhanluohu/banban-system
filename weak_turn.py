#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
weak_turn.py — 弱转强精选
今日 -5~+5% 且 D-1 强 (涨停 OR 涨≥3%) → 筛明日涨停候选
lessons #48: s2/s4 候选池写成今日涨停池 → 永远空 → 正确做法是 D-1 强 ∩ 今日弱
"""
import time, json
from run_all import (
    http_get, is_mainboard, is_st_or_delist, seal_to_min,
    scan_today_limit_up, fetch_realtime, fetch_push2ex_pool, RULES
)


def scan_weak_turn(d0=None, d1=None, top_n=5):
    """
    弱转强精选: 今日 -5~+5% + D-1 强 → 明日涨停候选
    
    Phase 1. 交叉池: (D-1 涨停池 ∪ D-1 涨≥3%) ∩ 今日 QSPool(-5~+5%)
    Phase 2. 硬门槛: 主板 + 市值≤100亿 + 换手≥3% + 今日没封过板
    Phase 3. 加分项: 成交额比 amount_ratio (缩量<0.85) + 绿盘 + 板块共振 + 首板
    Phase 4. 输出 top_n 带 score + reasons
    """
    MAX_MV = RULES['参数']['MAX_MV']
    if d0 is None: d0 = time.strftime('%Y%m%d')
    
    # === Phase 1: 建交叉池 ===
    
    # D-1 回溯 (跳过周末)
    if d1 is None:
        t = time.mktime(time.strptime(d0, '%Y%m%d'))
        for i in range(1, 10):
            d = time.strftime('%Y%m%d', time.localtime(t - i*86400))
            if scan_today_limit_up(d, allow_historical=True):
                d1 = d; break
        if d1 is None: return []
    
    # 1A. D-1 涨停池 (pagesize=500 按 tc 翻页拉全, 避免 >200 只被截断)
    d1_zt, _ = fetch_push2ex_pool('ZT', d1)
    # 1B. D-1 QSPool (涨≥3% 的活跃非涨停票)
    d1_qs, _ = fetch_push2ex_pool('QS', d1, sort='zdp%3Adesc')
    # 1C. 今日 QSPool (全量, 本地筛 -5~+5%)
    d0_qs, _ = fetch_push2ex_pool('QS', d0, sort='zdp%3Aasc')
    d1_zt, d1_qs, d0_qs = d1_zt or [], d1_qs or [], d0_qs or []
    
    # 1D. 今日涨停池 (板块共振用)
    d0_zt = scan_today_limit_up(d0)
    
    # 建映射
    d1_zt_map = {}  # code → {pct, ltsz, zbc, hs, lbc, name, hybk}
    for p in d1_zt:
        code = str(p.get('c',''))
        if not is_mainboard(code): continue
        if is_st_or_delist(p.get('n','')): continue
        d1_zt_map[code] = {
            'd1_pct': p.get('zdp', 0) or 0,
            'ltsz': p.get('ltsz', 0) or 0,
            'amount': p.get('amount', 0) or 0,
            'zbc': p.get('zbc', 0) or 0,
            'hs': p.get('hs', 0) or 0,
            'lbc': p.get('lbc', 1) or 1,
            'fbt': p.get('fbt', ''),        # D-1 首次封板 (HHmmss 整数, lessons #47)
            'name': p.get('n',''),
            'hybk': p.get('hybk',''),
        }
    
    d1_qs_strong = {}  # code → d1_pct (非涨停, 涨≥3%)
    for p in d1_qs:
        code = str(p.get('c',''))
        if not is_mainboard(code): continue
        if is_st_or_delist(p.get('n','')): continue
        pct = p.get('zdp', 0) or 0
        if pct >= 3 and code not in d1_zt_map:
            d1_qs_strong[code] = {
                'd1_pct': pct, 'hs': p.get('hs', 0) or 0,
                'amount': p.get('amount', 0) or 0,
                'hybk': p.get('hybk', ''),
            }
    
    d0_qs_map = {}  # code → {pct, ltsz, hs, name, amount}
    for p in d0_qs:
        code = str(p.get('c',''))
        if not is_mainboard(code): continue
        if is_st_or_delist(p.get('n','')): continue
        pct = p.get('zdp', 0) or 0
        if not (-5 <= pct <= 5): continue
        ltsz = p.get('ltsz', 0) or 0
        if ltsz <= 0 or ltsz > MAX_MV * 1e8: continue
        d0_qs_map[code] = {
            'name': p.get('n',''), 'd0_pct': pct,
            'ltsz': ltsz, 'hs': p.get('hs', 0) or 0,
            'amount': p.get('amount', 0) or 0,
        }
    
    # 板块共振表
    sector_map = {}
    for z in d0_zt:
        hb = z.get('行业') or z.get('hybk', '')
        if hb: sector_map[hb] = sector_map.get(hb, 0) + 1
    
    # 交叉 = (D-1涨停 ∪ D-1≥3%) ∩ 今日-5~+5%
    d1_strong = set(d1_zt_map.keys()) | set(d1_qs_strong.keys())
    cand_codes = list(d1_strong & set(d0_qs_map.keys()))
    if not cand_codes: return []
    
    # 今日实时行情二次确认
    rt = fetch_realtime(cand_codes)
    
    out = []
    for code in cand_codes:
        info0 = d0_qs_map[code]
        zt = d1_zt_map.get(code)
        q = rt.get(code, {})
        if not q: continue
        
        # === 硬门槛 ===
        # H1: 今日 pct ∈ [-5, +5] (QSPool 已筛, fetch_realtime 二次确认)
        pct_rt = q.get('pct', info0['d0_pct'])
        if not (-5 <= pct_rt <= 5): continue
        
        # H2: 今日没封过板 (sealed + touched_high 都 False)
        if q.get('sealed') or q.get('touched_high'): continue
        
        # H3: 换手 ≥ 3%
        # 换手取今日 QSPool 的 hs (东财口径; 输出字段统一为 to, 不再输出 hs).
        # 腾讯 fetch_realtime f38 为同一指标的另一来源, 本策略不混用两套口径.
        hs = info0['hs'] or 0
        if hs < 3: continue
        
        # H4: 市值已在 d0_qs_map 里筛过, 冗余但安全
        if info0['ltsz'] <= 0 or info0['ltsz'] > MAX_MV * 1e8: continue
        
        # === 加分项 ===
        score, reasons = 10, []
        hb = (zt['hybk'] if zt else d1_qs_strong.get(code, {}).get('hybk', '')) or ''
        # 成交额比 amount_ratio = 今日成交额 / D-1 成交额 (教训 #49: amp 代理缩量误判率 38%)
        d1_amt = (zt['amount'] if zt else d1_qs_strong.get(code, {}).get('amount', 0)) or 0
        amount_ratio = round(info0['amount'] / d1_amt, 2) if d1_amt else 1.0
        
        # W1: 缩量 (成交额比, 不再用振幅代理). amount_ratio<0.85=抛压出清
        if amount_ratio < 0.85: score += 20; reasons.append(f'缩量{amount_ratio:.2f}')
        elif amount_ratio < 1.0: score += 10
        elif amount_ratio > 1.5: score -= 10; reasons.append(f'放量{amount_ratio:.2f}')  # 放量滞涨=出货嫌疑
        
        # W2: 绿盘 (回踩更深, 反转弹性大)
        if pct_rt < 0: score += 15; reasons.append(f'绿盘{pct_rt:.1f}%')
        elif pct_rt < 2: score += 5  # 微红也可以
        
        # W3: D-1 是首板 (2板走 s5, 弱转强挑首板弹性大)
        if zt and zt['lbc'] == 1: score += 10; reasons.append('D-1首板')
        elif zt and zt['lbc'] >= 2: score -= 10; reasons.append(f'D-1{zt["lbc"]}板')  # 连板弱转强概率低
        
        # W4: 今日换手适中 3~12%
        if 3 <= hs <= 12: score += 10; reasons.append(f'换手{hs:.1f}%')
        
        # W5: 板块共振 (今日同板块 ≥ 2 只涨停)
        if hb and sector_map.get(hb, 0) >= 2:
            score += 15; reasons.append(f'{hb}板块共振')
        
        # 红旗: D-1 炸板 ≥ 2 次 (出货嫌疑, lessons #46)
        if zt and zt['zbc'] >= 2:
            score -= 20; reasons.append(f'D-1炸{zt["zbc"]}次')
        
        out.append({
            'code': code, 'name': info0['name'],
            'pct': round(pct_rt, 2),
            'd1_pct': round(zt['d1_pct'] if zt else d1_qs_strong[code]['d1_pct'], 2),
            'to': round(hs, 1),
            'mv': round(info0['ltsz'] / 1e8, 1),
            'mv_basis': 'float',
            'score': max(score, 1),
            'reasons': reasons[:3],
            'hybk': hb,
            'amount_ratio': amount_ratio,
            # 盘口原始值 (只补字段, 不改判定): D0 振幅/开盘涨幅/封住/触板
            'amp': q.get('amp'), 'gap_up': q.get('gap_up'),
            'sealed': q.get('sealed'), 'touched_high': q.get('touched_high'),
            # D-1 炸板/封板只来自 D-1 ZTPool; 只有 QSPool 涨≥3% 的票 → None (源头无)
            'd1_zb': (zt.get('zbc') if zt else None),
            'd1_seal_min': (seal_to_min(zt.get('fbt')) if zt else None),
        })
    
    out.sort(key=lambda x: (-x['score'], abs(x['pct'])))
    return out[:top_n]
