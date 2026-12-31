#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AI 辅助择龙 —— 新题材内「容量 / 浮筹干净度 / 控盘度」三维打分 + 动量衰竭止盈。

解决的问题：同一题材一天冒出 5~10 只涨停，买哪只？
  · 容量    : 流通市值 + 成交额 + 换手 → 太大拉不动、太小出不来
  · 浮筹    : R60 + 距 250 日高点回撤 + 近 60 日天量阴线 + 60 日累计换手 → 前期筹码洗干净没有
  · 控盘    : 首封时间 + 炸板次数 + 封单占流通比 + 连板高度 → 主力到底控不控得住
  · 角色    : 同题材 total 第一 = 龙一，第二 = 龙二，市值最大 = 中军，其余 = 跟风
止盈不用固定百分比：先按"理解力档位"（题材级别 → 目标高度）定大方向，
再用"动量衰竭信号"（断板 / 炸板 / 封单骤减 / 换手过热 / 量能萎缩 / 题材退潮）决定减仓还是清仓。

口径纪律：
  · 缺数据不打 0 分，用中性分 50 并在 detail 里标 missing，绝不臆造。
  · 本模块只输出证据与角色，不输出买入指令。
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

MIN_MEMBERS = 3      # 同题材涨停 >=3 才值得择龙（1~2 只属于孤板/小共振，不做题材内比较）
MAX_MEMBERS = 5      # 每个题材最多比较 5 只（按连板+封单预筛，控制 K 线取数）
NEUTRAL = 50.0       # 缺数据中性分


def _f(v, d=0.0):
    try:
        if v is None or v == '':
            return d
        return float(v)
    except (TypeError, ValueError):
        return d


def _band(x, bands, default=NEUTRAL):
    """bands: [(上限, 分数)] 升序匹配，x <= 上限则取该分。"""
    if x is None:
        return default
    for cap, sc in bands:
        if x <= cap:
            return float(sc)
    return float(bands[-1][1]) if bands else default


def _seal_minutes(t):
    """'09:25:00' / '092500' → 距 09:30 的分钟数（负数=竞价直接封）。"""
    s = str(t or '').replace(':', '')
    if len(s) < 4 or not s[:4].isdigit():
        return None
    h, m = int(s[:2]), int(s[2:4])
    return (h * 60 + m) - (9 * 60 + 30)


# ---------------- 三维打分 ----------------

def score_capacity(mv_yi, amount_yi, turnover):
    """容量：这只票的盘子和流动性，适不适合打板资金进出。"""
    if mv_yi <= 0:
        return {'score': NEUTRAL, 'label': '缺数据',
                'detail': '流通市值缺失 → 中性分', 'missing': True}
    # 流通市值：30~80 亿最好做；<15 亿拉不动也出不来；>200 亿打板资金抬不动
    if 30 <= mv_yi <= 80:
        mv_s = 100.0
    elif 20 <= mv_yi < 30 or 80 < mv_yi <= 120:
        mv_s = 75.0
    elif 15 <= mv_yi < 20 or 120 < mv_yi <= 200:
        mv_s = 45.0
    elif mv_yi < 15:
        mv_s = 20.0
    else:
        mv_s = 15.0
    # 成交额：3~15 亿是打板活跃区间；<1.5 亿流动性差，>25 亿筹码太散
    if amount_yi <= 0:
        amt_s = NEUTRAL
    else:
        amt_s = _band(amount_yi, [(1.5, 30), (3, 70), (15, 100), (25, 70), (10 ** 9, 40)])
    # 换手：5~18% 健康换手；>30% 浮筹太散，<2% 没人接力
    if turnover <= 0:
        to_s = NEUTRAL
    elif 5 <= turnover <= 18:
        to_s = 100.0
    elif 3 <= turnover < 5 or 18 < turnover <= 25:
        to_s = 70.0
    elif turnover > 30:
        to_s = 25.0
    elif turnover < 2:
        to_s = 35.0
    else:
        to_s = 55.0

    score = 0.5 * mv_s + 0.3 * amt_s + 0.2 * to_s
    if mv_yi < 15:
        label = '盘子过小'
    elif mv_yi > 200:
        label = '盘子过大'
    elif turnover > 30:
        label = '换手过热'
    elif score >= 80:
        label = '容量舒适'
    elif score >= 60:
        label = '容量可用'
    else:
        label = '容量偏弱'
    return {'score': round(score, 1), 'label': label, 'missing': False,
            'detail': f'流通{mv_yi:.1f}亿({mv_s:.0f}) · 成交{amount_yi:.1f}亿({amt_s:.0f}) · '
                      f'换手{turnover:.1f}%({to_s:.0f})'}


def score_chip(bars, mv_yi, price):
    """浮筹：前期套牢盘/获利盘洗得干不干净。需要日线。"""
    if not bars or len(bars) < 25:
        return {'score': NEUTRAL, 'label': 'K线不足', 'detail': '日线不足 25 根 → 中性分', 'missing': True}
    closes = [_f(b.get('close')) for b in bars if _f(b.get('close')) > 0]
    highs = [_f(b.get('high') or b.get('close')) for b in bars]
    vols = [_f(b.get('volume') or b.get('vol')) for b in bars]
    if len(closes) < 25:
        return {'score': NEUTRAL, 'label': 'K线不足', 'detail': '有效收盘不足 25 根 → 中性分', 'missing': True}

    # ① R60：60 日涨幅越低，上方获利盘越少
    if len(closes) >= 61:
        r60 = (closes[-1] / closes[-61] - 1) * 100
    else:
        r60 = (closes[-1] / closes[0] - 1) * 100
    r60_s = _band(r60, [(-10, 100), (10, 90), (25, 75), (40, 45), (10 ** 6, 10)])

    # ② 距 250 日高点回撤：低位新题材最干净
    look = highs[-250:] if len(highs) >= 250 else highs
    hi = max(look) if look else 0
    dist = (hi - closes[-1]) / hi * 100 if hi > 0 else None
    if dist is None:
        dist_s = NEUTRAL
    else:
        dist_s = _band(dist, [(10, 15), (20, 45), (35, 75), (10 ** 6, 100)])

    # ③ 近 60 日天量阴线：放巨量还收跌 = 有人在高位派发，浮筹不干净
    seg = bars[-60:]
    sv = [_f(b.get('volume') or b.get('vol')) for b in seg]
    avg20 = sum(sv[-20:]) / max(1, len(sv[-20:]))
    big_red = 0
    for b, v in zip(seg, sv):
        c, o = _f(b.get('close')), _f(b.get('open') or b.get('close'))
        if avg20 > 0 and v > 1.8 * avg20 and c < o:
            big_red += 1
    big_red_s = _band(big_red, [(0, 100), (1, 60), (2, 20), (10 ** 6, 10)])

    # ④ 60 日累计换手：换手越透，浮筹越散
    cum_to = None
    if mv_yi > 0 and price > 0:
        float_shares = mv_yi * 1e8 / price
        cum_to = sum(sv) / float_shares * 100 if float_shares > 0 else None
        if cum_to is not None and cum_to < 20:      # 新浪 volume 单位容差（手/股）
            cum_to *= 100
    if cum_to is None:
        cum_to_s = NEUTRAL
    else:
        cum_to_s = _band(cum_to, [(200, 100), (300, 70), (450, 40), (10 ** 9, 15)])

    score = 0.3 * r60_s + 0.25 * dist_s + 0.25 * big_red_s + 0.2 * cum_to_s
    label = ('浮筹干净' if score >= 80 else '浮筹尚可' if score >= 60 else '浮筹偏脏')
    return {'score': round(score, 1), 'label': label, 'missing': False,
            'detail': f'R60 {r60:+.1f}%({r60_s:.0f}) · 距250日高 {dist if dist is None else round(dist, 1)}%'
                      f'({dist_s:.0f}) · 天量阴线{big_red}次({big_red_s:.0f}) · '
                      f'60日累计换手{("—" if cum_to is None else f"{cum_to:.0f}%")}({cum_to_s:.0f})',
            'r60': round(r60, 2), 'dist_high': None if dist is None else round(dist, 2)}


def score_control(row):
    """控盘：主力当天到底控不控得住盘。"""
    t = _seal_minutes(row.get('首次封板时间'))
    if t is None:
        t_s = NEUTRAL
    elif t <= 0:
        t_s = 100.0          # 竞价/开盘直接封
    elif t <= 30:
        t_s = 95.0
    elif t <= 60:
        t_s = 85.0
    elif t <= 120:
        t_s = 70.0
    elif t <= 210:
        t_s = 50.0
    elif t <= 300:
        t_s = 35.0
    else:
        t_s = 20.0           # 尾盘才封

    zbc = int(_f(row.get('炸板次数')))
    zbc_s = 100.0 if zbc == 0 else 60.0 if zbc == 1 else 30.0 if zbc == 2 else 0.0

    mv = _f(row.get('流通市值'))
    seal = _f(row.get('今日封单'))
    seal_pct = seal / mv * 100 if mv > 0 and seal > 0 else None
    if seal_pct is None:
        seal_s = NEUTRAL
    else:
        seal_s = _band(seal_pct, [(0.3, 35), (0.8, 60), (1.5, 80), (2.5, 100), (10 ** 6, 100)])

    lb = int(_f(row.get('连板数'), 1))
    lb_s = 85.0 if lb <= 1 else 100.0 if lb == 2 else 90.0 if lb == 3 else 70.0 if lb == 4 else 40.0

    score = 0.3 * t_s + 0.25 * zbc_s + 0.3 * seal_s + 0.15 * lb_s
    label = ('控盘强' if score >= 80 else '控盘尚可' if score >= 60 else '控盘偏弱')
    return {'score': round(score, 1), 'label': label, 'missing': False,
            'detail': f'首封{row.get("首次封板时间") or "-"}({t_s:.0f}) · 炸板{zbc}次({zbc_s:.0f}) · '
                      f'封单占流通{("—" if seal_pct is None else f"{seal_pct:.2f}%")}({seal_s:.0f}) · '
                      f'{lb}板({lb_s:.0f})',
            'seal_pct': None if seal_pct is None else round(seal_pct, 2)}


# ---------------- 题材级别 / 止盈 ----------------

def theme_level(zt_count, max_board):
    """理解力档位：题材级别用「同题材涨停家数 + 最高连板」代理。"""
    if zt_count >= 8 and max_board >= 3:
        return {'level': 'L3', 'target_height': '5~7板',
                'exit_rule': '5板后：炸板/断板清仓；封单跌破昨日一半或换手>30% 先减半'}
    if zt_count >= 5 or max_board >= 2:
        return {'level': 'L2', 'target_height': '3~5板',
                'exit_rule': '第3板放量不封减半；断板清仓；同题材涨停家数腰斩即退'}
    return {'level': 'L1', 'target_height': '1~3板',
            'exit_rule': '次日冲高不封即走；不给第二次机会'}


def exhaustion_signals(row, prev_row, bars, theme_zt_today, theme_zt_prev):
    """动量衰竭：不猜顶部，只认信号。返回信号列表 + 建议动作。"""
    sigs = []
    lb = int(_f(row.get('连板数'), 1))
    zbc = int(_f(row.get('炸板次数')))
    to = _f(row.get('换手率'))
    seal = _f(row.get('今日封单'))
    if zbc >= 2:
        sigs.append(f'炸板{zbc}次')
    if to > 30:
        sigs.append(f'换手{to:.0f}%过热')
    if prev_row:
        prev_seal = _f(prev_row.get('今日封单'))
        if prev_seal > 0 and seal > 0 and seal < prev_seal * 0.5:
            sigs.append('封单较昨日缩水过半')
        if lb <= int(_f(prev_row.get('连板数'), 1)):
            sigs.append('高度不再提升')
    if theme_zt_prev and theme_zt_today < theme_zt_prev * 0.5:
        sigs.append(f'题材退潮(涨停 {theme_zt_prev}→{theme_zt_today})')
    if bars and len(bars) >= 2:
        last, prevb = bars[-1], bars[-2]
        lv, pv = _f(last.get('volume') or last.get('vol')), _f(prevb.get('volume') or prevb.get('vol'))
        lc, pc = _f(last.get('close')), _f(prevb.get('close'))
        if pv > 0 and lv > 0 and lv < pv * 0.6 and lc < pc:
            sigs.append('缩量收阴(量能萎缩)')
    if lb >= 5:
        sigs.append(f'{lb}板高位')
    if len(sigs) >= 2:
        action = '清仓'
    elif len(sigs) == 1:
        action = '减半'
    else:
        action = '持有'
    return {'signals': sigs, 'action': action}


# ---------------- 题材内排序 ----------------

def rank_theme(theme, rows, bars_map):
    members = []
    for r in rows:
        mv = _f(r.get('流通市值')) / 1e8
        cap = score_capacity(mv, _f(r.get('成交额')) / 1e8, _f(r.get('换手率')))
        chip = score_chip(bars_map.get(str(r.get('代码'))), mv, _f(r.get('最新价')))
        ctl = score_control(r)
        total = 0.35 * cap['score'] + 0.33 * chip['score'] + 0.32 * ctl['score']
        members.append({
            'code': str(r.get('代码')), 'name': r.get('名称'), 'total': round(total, 1),
            'board': int(_f(r.get('连板数'), 1)), 'mv_yi': round(mv, 1),
            'capacity': cap, 'chip': chip, 'control': ctl,
            'seal_pct': ctl.get('seal_pct'),
            'turnover': round(_f(r.get('换手率')), 1),
            'zbc': int(_f(r.get('炸板次数'))),
        })
    members.sort(key=lambda x: (-x['total'], -x['board']))
    # 角色：第一名龙一；第二名龙二；市值最大（且不是龙一）中军；其余跟风
    for i, m in enumerate(members):
        m['role'] = '龙一' if i == 0 else '龙二' if i == 1 else '跟风'
    if members:
        big = max(members, key=lambda x: x['mv_yi'])
        if big['role'] == '跟风':
            big['role'] = '中军'
    max_lb = max([m['board'] for m in members], default=1)
    lv = theme_level(len(rows), max_lb)
    return {'theme': theme, 'zt_count': len(rows), 'max_board': max_lb,
            'level': lv['level'], 'target_height': lv['target_height'], 'exit_rule': lv['exit_rule'],
            'members': members}


def build(zt_rows, kline_fn=None, date=None, min_members=MIN_MEMBERS, max_members=MAX_MEMBERS):
    """对每个「同题材涨停 >= min_members」的题材做择龙。kline_fn(code) → bars。"""
    from collections import defaultdict
    groups = defaultdict(list)
    for r in zt_rows or []:
        th = str(r.get('行业') or '').strip()
        code = str(r.get('代码') or '').strip()
        if not th or not code:
            continue
        groups[th].append(r)

    themes, scores = [], {}
    for th, rows in groups.items():
        if len(rows) < min_members:
            continue
        # 全量打分: 让竞价池/买入清单里同题材的每只票都能拿到分, 不只前 5 只
        bars_map = {}
        for r in rows:
            if kline_fn is None:
                break
            try:
                bars_map[str(r.get('代码'))] = kline_fn(str(r.get('代码')))
            except (OSError, ValueError, TypeError, KeyError, IndexError, RuntimeError):
                bars_map[str(r.get('代码'))] = None
        t = rank_theme(th, rows, bars_map)
        # 位置 × 情绪 × 周期: 这个题材到底在低位启动/中位接龙/高位出货/退潮
        try:
            from strategies import regime as _rg
        except ImportError:      # 脚本直跑 (__package__ 为空)
            import regime as _rg  # type: ignore
        t['regime'] = _rg.classify(t, t['members'])
        for m in t['members']:
            scores[m['code']] = {
                'role': m['role'], 'total': m['total'],
                'capacity': m['capacity']['score'], 'chip': m['chip']['score'],
                'control': m['control']['score'], 'theme': th, 'zt_count': t['zt_count'],
                'level': t['level'], 'target_height': t['target_height'],
                'exit_rule': t['exit_rule'], 'stage': t['regime']['stage'],
                'buy_point': t['regime']['buy_point'], 'sell_point': t['regime']['sell_point'],
            }
        t['members'] = t['members'][:max_members]
        themes.append(t)
    themes.sort(key=lambda t: (-t['zt_count'], -t['members'][0]['total'] if t['members'] else 0))
    return {
        'date': date,
        'basis': ('三维打分：容量 35%（流通市值/成交额/换手）+ 浮筹 33%（R60/距250日高回撤/天量阴线/'
                  '60日累计换手）+ 控盘 32%（首封时间/炸板/封单占流通/连板高度）；'
                  '止盈 = 理解力档位(L1/L2/L3) + 动量衰竭信号，不用固定百分比。缺数据打中性分 50，不臆造。'),
        'scores': scores,
        'themes': themes,
    }


def _default_kline(code):
    import run_all
    return run_all.fetch_sina_kline(code, 250)


def main(argv):
    date = argv[1] if len(argv) > 1 else None
    import run_all
    zt = run_all.scan_today_limit_up(date) if date else run_all.scan_today_limit_up()
    res = build(zt, kline_fn=_default_kline, date=date)
    print(f"🐉 AI 择龙 · {res.get('date') or '最新'} · {len(res['themes'])} 个题材")
    for t in res['themes']:
        print(f"\n【{t['theme']}】{t['zt_count']}只涨停 · 最高{t['max_board']}板 · "
              f"档位 {t['level']} → 目标 {t['target_height']}")
        print(f"  止盈: {t['exit_rule']}")
        for m in t['members']:
            print(f"  {m['role']} {m['code']} {m['name']} 总分{m['total']} "
                  f"(容量{m['capacity']['score']} 浮筹{m['chip']['score']} 控盘{m['control']['score']})")
            print(f"       {m['capacity']['detail']}")
            print(f"       {m['chip']['detail']}")
            print(f"       {m['control']['detail']}")
    if os.environ.get('DRAGON_JSON'):
        print(json.dumps(res, ensure_ascii=False, indent=1))
    return res


if __name__ == '__main__':
    main(sys.argv)
