#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""大盘情绪总闸 (总开关) —— 先判"今天能不能出手", 再谈选哪只。

为什么要有总开关:
  子策略再准, 在冰点/退潮日也会集体失效 (炸板率高 + 连板萎缩 + 昨日涨停今天大跌 =
  谁买谁被埋)。所以把"能不能出手"抽成一道最高优先级的闸门: 不满足直接 0 仓,
  不是把候选砍几个了事。

三个冰点条件 (各自独立计数):
  A 炸板率高   : 真实炸板率 ≥ cfg['炸板率高位%']
  B 连板萎缩   : 最高板 ≤ 2, 或比上一交易日掉了 ≥ cfg['连板萎缩阈值'] 板
  C 亏钱效应   : 昨日涨停股今日溢价均值 ≤ cfg['亏钱效应阈值%'] (缺行情 → 不计命中, 只标缺失)

判级 (命中越多越保守):
  命中 ≥ 冰点命中数(2) 或 原情绪闸门已判冰点 → halt  : 全部策略暂停, 空仓不推票
  命中 == 1            或 炸板率 ≥ 震荡线(61)       → reduce: 只留最高分 1 只
  其余                                          → open  : 放开, 最多 3 只

主线校验:
  个股所属板块当日涨停家数 ≥ 4 才算主线; 独立冷门个股直接剔除 (由调用方执行)。

口径纪律: 缺数据不猜 —— 行情缺失只标 missing 不当作"没有亏钱效应", 也不当作命中。
"""

MAINLINE_MIN_ZT = 4          # 板块当日涨停家数下限 (>=4 = 主线)

CFG_DEFAULT = {
    '炸板率高位%': 67.0,      # A: 真实炸板率高位
    '炸板率震荡%': 61.0,      # >= 此值 至少降级为 reduce
    '连板萎缩阈值': 2,         # B: 最高板比上一交易日掉 >= 2 板
    '连板萎缩上限': 2,         # B: 或 最高板 <= 2
    '亏钱效应阈值%': -3.0,     # C: 昨日涨停今日溢价均值 <= -3%
    '冰点命中数': 2,           # 命中几条判冰点
    '震荡候选上限': 1,         # reduce 时最多出几只
    '放开候选上限': 3,         # open 时最多出几只
}

DECISION_LABEL = {
    'halt': '⛔ 空仓 (总开关: 冰点)',
    'reduce': '⚠️ 降级 (总开关: 只留最高分)',
    'open': '✅ 放开 (总开关: 可出手)',
}


def _num(v, default=None):
    try:
        if v is None or v == '':
            return default
        return float(v)
    except (TypeError, ValueError):
        return default


def loss_effect(rt_map):
    """亏钱效应 = 昨日涨停股今日涨幅均值 (打板圈最常用的赚钱/亏钱效应代理)。

    rt_map: {code: fetch_realtime 行}, 必须含 pct。缺 pct 的票跳过并计数,
    一只都没有 → missing=True (不当 0, 不当命中)。
    """
    vals, missing = [], 0
    for _code, q in (rt_map or {}).items():
        pct = _num((q or {}).get('pct'))
        if pct is None:
            missing += 1
            continue
        vals.append(pct)
    if not vals:
        return {'avg_pct': None, 'median_pct': None, 'n': 0, 'missing_n': missing,
                'missing': True, 'verdict': '无数据 (不计命中)',
                'basis': '昨日涨停股今日涨幅均值; 实时行情缺失 → 不参与判定'}
    vals.sort()
    avg = sum(vals) / len(vals)
    med = vals[len(vals) // 2] if len(vals) % 2 else (vals[len(vals) // 2 - 1] + vals[len(vals) // 2]) / 2
    up = sum(1 for v in vals if v > 0) / len(vals) * 100
    if avg <= -3:
        verdict = '亏钱效应 (昨日涨停今日大跌)'
    elif avg < 0:
        verdict = '偏弱 (昨日涨停今日小亏)'
    elif avg < 3:
        verdict = '中性 (昨日涨停今日小赚)'
    else:
        verdict = '赚钱效应 (昨日涨停今日溢价高)'
    return {'avg_pct': round(avg, 2), 'median_pct': round(med, 2), 'n': len(vals),
            'win_rate': round(up, 1), 'missing_n': missing, 'missing': False,
            'verdict': verdict,
            'basis': ('昨日涨停股今日涨幅均值 (等权, 取自实时行情: 盘中=当时涨幅, 盘后=当日收盘涨幅); '
                      '中位数剔除极端值参考')}


def mainline(industry, sector_counts, min_zt=MAINLINE_MIN_ZT):
    """主线校验: 个股所属板块当日涨停家数 ≥ min_zt 才算主线。"""
    ind = industry or ''
    n = int((sector_counts or {}).get(ind, 0)) if ind else 0
    return {'industry': ind, 'zt_count': n, 'min_zt': int(min_zt),
            'is_mainline': bool(ind) and n >= int(min_zt),
            'basis': f'同板块今日涨停 {n} 只 (门槛 ≥{min_zt} 只才算主线)'}


def sentiment_score(blow_up, max_board):
    """情绪分 0~100 (日志归因用): 100 − 真实炸板率 + 最高板×2, 截断 0~100。

    只用两个已有字段, 口径固定, 便于日后复盘时跨日比较。
    """
    b = _num(blow_up)
    m = _num(max_board)
    if b is None and m is None:
        return None
    s = 100.0 - (b or 0) + min(m or 0, 7) * 2
    return round(max(0.0, min(100.0, s)), 1)


def mainline_score(zt_count):
    """主线得分 0~100: 同板块涨停 6 只 = 满分, 4 只 = 67。"""
    n = _num(zt_count, 0) or 0
    return round(max(0.0, min(100.0, n * 100.0 / 6.0)), 1)


def build(sent, rt_d1=None, prev_sent=None, cfg=None):
    """总开关判定。

    sent      : run_all.resolve_sentiment 的输出 (真实炸板率/最高板/涨停家数/strategies_on)
    rt_d1     : 昨日涨停池的实时行情 {code: {..., 'pct': x}} → 算亏钱效应
    prev_sent : 上一交易日 sentiment (判连板萎缩); 缺则只用"最高板≤2"
    返回 dict: decision(halt/reduce/open) / top_n / metrics / checks / reasons / basis
    """
    c = dict(CFG_DEFAULT)
    c.update({k: v for k, v in (cfg or {}).items() if v is not None})
    sent = sent or {}

    blow = _num(sent.get('blow_up_true_rate'), _num(sent.get('blow_up_rate')))
    max_board = _num(sent.get('max_board'), _num(sent.get('max_lianban')))
    limit_up = _num(sent.get('limit_up_count'))
    prev_board = _num((prev_sent or {}).get('max_board'), _num((prev_sent or {}).get('max_lianban')))
    le = loss_effect(rt_d1)

    checks = []

    # A 炸板率高
    if blow is None:
        checks.append({'key': 'A', 'name': '炸板率高', 'hit': False, 'value': None,
                       'note': '真实炸板率缺失 → 不计命中 (不猜)'})
    else:
        a_hit = blow >= c['炸板率高位%']
        checks.append({'key': 'A', 'name': '炸板率高', 'hit': a_hit, 'value': blow,
                       'note': f'真实炸板率 {blow:.1f}% (阈值 ≥{c["炸板率高位%"]:g}%)'})

    # B 连板萎缩
    if max_board is None:
        checks.append({'key': 'B', 'name': '连板萎缩', 'hit': False, 'value': None,
                       'note': '最高板缺失 → 不计命中 (不猜)'})
    else:
        drop = (prev_board - max_board) if prev_board is not None else None
        b_hit = (max_board <= c['连板萎缩上限']) or (drop is not None and drop >= c['连板萎缩阈值'])
        checks.append({'key': 'B', 'name': '连板萎缩', 'hit': b_hit, 'value': max_board,
                       'note': (f'最高板 {max_board:g}'
                                + (f' / 上一交易日 {prev_board:g} (掉 {drop:g} 板)' if drop is not None
                                   else ' (无上一交易日最高板 → 只看 ≤2)'))})

    # C 亏钱效应
    if le['missing']:
        checks.append({'key': 'C', 'name': '亏钱效应', 'hit': False, 'value': None,
                       'note': '昨日涨停今日溢价无行情 → 不计命中 (不猜)'})
    else:
        c_hit = le['avg_pct'] is not None and le['avg_pct'] <= c['亏钱效应阈值%']
        checks.append({'key': 'C', 'name': '亏钱效应', 'hit': c_hit, 'value': le['avg_pct'],
                       'note': f'昨日涨停今日溢价均值 {le["avg_pct"]:+.2f}% '
                               f'(n={le["n"]}, 阈值 ≤{c["亏钱效应阈值%"]:g}%)'})

    hits = sum(1 for x in checks if x['hit'])
    reasons = []
    sent_off = sent.get('strategies_on') is False
    if sent_off:
        reasons.append('原情绪闸门已判冰点/退潮 (strategies_on=False)')
    if hits >= int(c['冰点命中数']):
        reasons.append(f'总开关命中 {hits} 条冰点条件 (≥{c["冰点命中数"]})')
    if sent_off or hits >= int(c['冰点命中数']):
        decision, top_n = 'halt', 0
    elif hits >= 1 or (blow is not None and blow >= c['炸板率震荡%']):
        decision = 'reduce'
        top_n = int(c['震荡候选上限'])
        if hits >= 1:
            reasons.append(f'命中 {hits} 条冰点条件 → 降级')
        if blow is not None and blow >= c['炸板率震荡%']:
            reasons.append(f'真实炸板率 {blow:.1f}% ≥{c["炸板率震荡%"]:g}% → 震荡降级')
    else:
        decision = 'open'
        top_n = int(c['放开候选上限'])
        if blow is not None:
            reasons.append(f'真实炸板率 {blow:.1f}% <{c["炸板率震荡%"]:g}% 且 3 条冰点条件均未命中 → 放开')

    metrics = {
        'max_board': None if max_board is None else int(max_board),
        'prev_max_board': None if prev_board is None else int(prev_board),
        'limit_up_count': None if limit_up is None else int(limit_up),
        'blow_up_true_rate': blow,
        'loss_effect_avg_pct': le['avg_pct'],
        'loss_effect_n': le['n'],
        'loss_effect_win_rate': le.get('win_rate'),
        'lianban_count': sent.get('lianban_count'),
        'phase': sent.get('phase'),
    }
    return {
        'decision': decision, 'level': decision, 'label': DECISION_LABEL.get(decision, decision),
        'top_n': top_n, 'hits': hits, 'thresholds': c,
        'metrics': metrics, 'loss_effect': le, 'checks': checks,
        'reasons': reasons or ['无命中 → 放开'],
        'mainline': {'min_zt': MAINLINE_MIN_ZT, 'required': True,
                     'rule': f'个股所属板块当日涨停 ≥{MAINLINE_MIN_ZT} 只才算主线, 冷门独立个股直接剔除'},
        'sentiment_score': sentiment_score(blow, max_board),
        'score_basis': '情绪分 = 100 − 真实炸板率 + min(最高板,7)×2, 截断 0~100',
        'basis': ('总开关: 炸板率(高) / 连板(萎缩) / 亏钱效应(昨日涨停今日溢价) 三条独立计数; '
                  '命中≥2 或原闸门冰点 → 全部策略暂停空仓; 命中1 或 炸板率≥震荡线 → 只留最高分 1 只; '
                  '全部未命中 → 放开最多 3 只。缺数据的条件不计命中, 只标缺失。'),
    }
