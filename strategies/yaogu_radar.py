#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""妖股雷达 —— 把所有已接入的数据接口汇总成一个榜单，只回答一件事：谁最像妖。

接入的接口（各自只贡献自己那一维，缺哪个就标哪个缺失，不臆造）：
  ① 涨停池 (东财 ZTPool)   连板数 / 炸板次数 / 首封时间 / 封单 / 行业
  ② 实时行情 (腾讯 gtimg)  最新价 / 换手 / 流通市值
  ③ 日线 (新浪 K 线)       60 日涨幅 / 距 250 日高点 / 量能
  ④ 资金 (东财主力)        主力净流入（缺 → 0 分，不猜）
  ⑤ 公告排雷             立案/处罚/退市/风险提示（高危直接剔出雷达）
  ⑥ 择龙三维 + 题材周期    龙一/龙二/跟风、L1~L4 阶段

妖气值（0~100）：
  连板高度 55 分权重最高（妖股的本质是连续涨停）
  + 封板强度（首封早、零炸板）
  + 换手（有换手才有接力）
  + 低位（R60 低、离前高远）
  + 题材共振（家数多）
  + 资金（主力净流入）
  − 高位/退潮/风险/盘子不匹配

输出动作只有三档：可打 / 只观察 / 避开。
纪律：这是"像不像妖"的排序，不是买入指令；冰点期雷达照扫，但仓位恒 0。
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

VETO_STAGE = ('L4',)
WARN_STAGE = ('L3',)


def _f(v, d=0.0):
    try:
        if v is None or v == '':
            return d
        return float(v)
    except (TypeError, ValueError):
        return d


def _r60_dist(bars, price):
    if not bars or len(bars) < 25:
        return None, None
    closes = [_f(b.get('close')) for b in bars if _f(b.get('close')) > 0]
    highs = [_f(b.get('high') or b.get('close')) for b in bars]
    if len(closes) < 25:
        return None, None
    r60 = (closes[-1] / closes[-61] - 1) * 100 if len(closes) >= 61 else (closes[-1] / closes[0] - 1) * 100
    hi = max(highs[-250:]) if highs else 0
    dist = (hi - (price or closes[-1])) / hi * 100 if hi > 0 else None
    return round(r60, 1), None if dist is None else round(dist, 1)


def score_one(z, bars, dragon, risk, fund, price):
    lb = int(_f(z.get('连板数'), 1))
    zbc = int(_f(z.get('炸板次数')))
    to = _f(z.get('换手率'))
    mv = _f(z.get('流通市值')) / 1e8
    seal = _f(z.get('今日封单'))
    seal_pct = seal / (mv * 1e8) * 100 if mv > 0 and seal > 0 else None
    r60, dist = _r60_dist(bars, price)
    stage = str(((dragon or {}).get('stage')) or '')
    zt_n = int(_f((dragon or {}).get('zt_count')))
    ni = (fund or {}).get('net_inflow_yi')
    rl = str((risk or {}).get('level') or '')

    s = 0.0
    detail = []
    # 连板高度（妖股核心）
    s += {1: 10, 2: 25, 3: 40, 4: 50}.get(lb, 55)
    detail.append(f'{lb}板')
    # 封板强度
    t = str(z.get('首次封板时间') or '').replace(':', '')
    if len(t) >= 4 and t[:4].isdigit():
        mins = int(t[:2]) * 60 + int(t[2:4]) - (9 * 60 + 30)
        if mins <= 0:
            s += 15
        elif mins <= 30:
            s += 12
        elif mins <= 120:
            s += 6
        else:
            s -= 4
    if zbc == 0:
        s += 10
    elif zbc == 1:
        s -= 8
    else:
        s -= 18
    # 换手
    if 8 <= to <= 25:
        s += 10
    elif to < 3:
        s -= 8
    elif to > 35:
        s -= 10
    # 位置
    if r60 is not None:
        if r60 < 15:
            s += 10
        elif r60 > 60:
            s -= 12
    if dist is not None and dist < 10:
        s -= 6
    # 题材共振
    if zt_n >= 5:
        s += 8
    elif zt_n and zt_n <= 2:
        s -= 6
    # 资金
    if ni is not None:
        if ni > 0.3:
            s += 8
        elif ni < -0.3:
            s -= 8
    # 盘子
    if 20 <= mv <= 80:
        s += 5
    elif mv < 15 or mv > 200:
        s -= 8
    # 阶段
    if stage.startswith('L1'):
        s += 5
    elif stage.startswith('L2'):
        s += 8
    elif stage.startswith('L3'):
        s -= 5
    elif stage.startswith('L4'):
        s -= 15
    # 风险
    if rl == '注意':
        s -= 5

    s = max(0.0, min(100.0, round(s, 1)))

    sources = ['涨停池']
    if price:
        sources.append('实时')
    if bars:
        sources.append('日K')
    sources.append('资金' if ni is not None else '资金缺失')
    sources.append('公告' + ('高危' if rl == '高危' else '注意' if rl == '注意' else '正常'))
    if dragon:
        sources.append('择龙')

    if stage.startswith(VETO_STAGE) or rl == '高危':
        action = '避开'
    elif s >= 65 and not stage.startswith(WARN_STAGE):
        action = '可打'
    elif s >= 50:
        action = '只观察'
    else:
        action = '避开'

    return {'code': str(z.get('代码')), 'name': z.get('名称'), 'industry': z.get('行业'),
            'lb': lb, 'zbc': zbc, 'turnover': round(to, 1), 'mv_yi': round(mv, 1),
            'seal_pct': None if seal_pct is None else round(seal_pct, 2),
            'r60': r60, 'dist_high': dist,
            'role': (dragon or {}).get('role'), 'total': (dragon or {}).get('total'),
            'stage': stage, 'zt_count': zt_n or None,
            'net_inflow_yi': ni, 'risk_level': rl,
            'score': s, 'action': action,
            'detail': ' · '.join(detail), 'sources': sources}


def build(zt, kline_fn=None, dragon_map=None, risk_map=None, fund_map=None,
          rt_map=None, sent=None, max_n=8):
    dragon_map = dragon_map or {}
    risk_map = risk_map or {}
    fund_map = fund_map or {}
    rt_map = rt_map or {}
    rows = []
    for z in zt or []:
        code = str(z.get('代码') or '').strip()
        if not code:
            continue
        bars = None
        if kline_fn:
            try:
                bars = kline_fn(code)
            except (OSError, ValueError, TypeError, KeyError, IndexError, RuntimeError):
                bars = None
        price = (rt_map.get(code) or {}).get('price') or _f(z.get('最新价'))
        rows.append(score_one(z, bars, dragon_map.get(code), risk_map.get(code),
                              fund_map.get(code), price))
    rows.sort(key=lambda x: -x['score'])
    # 冰点纪律: 炸板率 ≥50% 时雷达只做观察, 不允许出现"可打" (与 0 仓铁律一致)
    br = (sent or {}).get('blow_up_true_rate')
    if br is not None and br >= 50:
        for r in rows:
            if r['action'] == '可打':
                r['action'] = '只观察(冰点)'
    return {
        'date': (sent or {}).get('date'),
        'blow_up_true_rate': (sent or {}).get('blow_up_true_rate'),
        'rows': rows[:max_n],
        'total_scanned': len(rows),
        'basis': ('妖气值 = 连板高度(最高55) + 封板强度 + 换手 + 低位(R60/距前高) + 题材共振 '
                  '+ 主力资金 + 盘子适配 + 题材阶段(L1/L2加分 L3/L4扣分) − 风险；'
                  '接口: 涨停池/实时/日K/主力资金/公告排雷/择龙/题材周期；缺数据不加分, 不臆造。'),
    }


def main(argv):
    import run_all as R
    date = argv[1] if len(argv) > 1 else None
    zt, meta = R.scan_today_limit_up(date=date, with_meta=True) if date else R.scan_today_limit_up(with_meta=True)
    sent = R.sentiment_caliber(date or meta.get('qdate')) if hasattr(R, 'sentiment_caliber') else {}
    res = build(zt, kline_fn=lambda c: R.fetch_sina_kline(c, 250), sent=sent)
    print(f"妖股雷达 · {res.get('date')} · 扫 {res['total_scanned']} 只")
    for r in res['rows']:
        print(f"  {r['score']:>5} {r['action']} {r['code']}{r['name']} {r['industry']} "
              f"{r['lb']}板 炸{r['zbc']} 换手{r['turnover']}% {r['stage']}")


if __name__ == '__main__':
    main(sys.argv)
