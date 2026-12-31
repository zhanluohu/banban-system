#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""每周日统计 — 用数据改参数 (用户体系第 4 条铁律)。

读 logs/picks_track.jsonl (每笔信号一行, 含被淘汰票) + logs/signal_log.jsonl (策略/情绪分/主线分),
输出: 胜率 / 平均收益 / 盈亏比 / 最大回撤 / 分策略 / 分淘汰原因 (误杀率)。

口径纪律 (与系统其它部分一致):
  · 只统计 next_pct 非 null 的行; 没回填的计入 pending, 不当 0 也不当亏
  · 收益 = D+1 当日涨幅 (百分数), 不减手续费 → 这是"信号质量"口径, 不是净值口径
  · 最大回撤按"每日等权持有一半仓"的近似: 逐日取当日所有票的平均 next_pct 复利累计

用法:
  python3 tools/trade_stats.py                 # 最近 7 天
  python3 tools/trade_stats.py --weeks 4
  python3 tools/trade_stats.py --since 20261201 --json
"""
import argparse
import glob
import json
import os
import sys
from collections import defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TRACK = os.path.join(ROOT, 'logs', 'picks_track.jsonl')
SIGNAL = os.path.join(ROOT, 'logs', 'signal_log.jsonl')
MISKILL_PCT = 5.0        # 被淘汰票次日涨 ≥5% → 记为一次误杀 (该拦的没拦住反了)


def _load_jsonl(path):
    rows = []
    if not os.path.exists(path):
        return rows
    with open(path, encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
    return rows


def _strategy_map(signal_rows):
    """(date, code) → 's8,s9' 形式的策略串 (signal_log 里每行一条信号)。"""
    out = {}
    for r in signal_rows:
        key = (str(r.get('date') or ''), str(r.get('code') or ''))
        s = r.get('strategies')
        if isinstance(s, list):
            s = ','.join(map(str, s))
        if key[1] and s:
            out[key] = str(s)
    return out


def _window(rows, weeks=None, since=None):
    if since:
        return [r for r in rows if str(r.get('date') or '') >= str(since)]
    if weeks:
        dates = sorted({str(r.get('date') or '') for r in rows if r.get('date')})
        keep = dates[-int(weeks):]
        ks = set(keep)
        return [r for r in rows if str(r.get('date') or '') in ks]
    dates = sorted({str(r.get('date') or '') for r in rows if r.get('date')})
    keep = set(dates[-7:])
    return [r for r in rows if str(r.get('date') or '') in keep]


def _agg(vals):
    n = len(vals)
    if not n:
        return {'n': 0}
    wins = [v for v in vals if v > 0]
    losses = [v for v in vals if v <= 0]
    avg_win = sum(wins) / len(wins) if wins else 0.0
    avg_loss = abs(sum(losses) / len(losses)) if losses else 0.0
    s = sorted(vals)
    med = s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2
    return {'n': n, 'win_rate': round(len(wins) / n * 100, 1),
            'avg_pct': round(sum(vals) / n, 2), 'median_pct': round(med, 2),
            'profit_loss_ratio': round(avg_win / avg_loss, 2) if avg_loss else None,
            'avg_win': round(avg_win, 2), 'avg_loss': round(-avg_loss, 2)}


def _max_drawdown(rows):
    """逐日等权 (当日所有票平均收益) 复利累计的最大回撤 %。"""
    by_date = defaultdict(list)
    for r in rows:
        by_date[str(r.get('date') or '')].append(float(r['next_pct']))
    nav, peak, mdd = 1.0, 1.0, 0.0
    curve = []
    for d in sorted(by_date):
        vals = by_date[d]
        nav *= (1 + (sum(vals) / len(vals)) / 100.0)
        peak = max(peak, nav)
        mdd = max(mdd, (peak - nav) / peak * 100)
        curve.append({'date': d, 'n': len(vals), 'nav': round(nav, 4)})
    return round(mdd, 2), curve


def stats(track_rows=None, signal_rows=None, weeks=None, since=None):
    track_rows = _load_jsonl(TRACK) if track_rows is None else track_rows
    signal_rows = _load_jsonl(SIGNAL) if signal_rows is None else signal_rows
    rows = _window(track_rows, weeks=weeks, since=since)
    smap = _strategy_map(signal_rows)
    picks = [r for r in rows if r.get('kind') == 'pick']
    blocked = [r for r in rows if r.get('kind') == 'blocked']
    p_filled = [r for r in picks if isinstance(r.get('next_pct'), (int, float))]
    b_filled = [r for r in blocked if isinstance(r.get('next_pct'), (int, float))]

    mdd, curve = _max_drawdown(p_filled) if p_filled else (None, [])
    out = {
        'window_rows': len(rows),
        'picks': dict(_agg([float(r['next_pct']) for r in p_filled]),
                      pending=len(picks) - len(p_filled),
                      max_drawdown_pct=mdd),
        'blocked': dict(_agg([float(r['next_pct']) for r in b_filled]),
                        pending=len(blocked) - len(b_filled)),
        'by_strategy': {}, 'by_block_level': {}, 'mis_kill': [],
        'nav_curve': curve,
        'caliber': 'D+1 当日涨幅 (未扣费用), 只统计已回填行',
    }
    # 分策略 (需要 signal_log 的 strategies 字段; 缺 → unknown 不并进分母)
    per = defaultdict(list)
    unknown = 0
    for r in p_filled:
        s = smap.get((str(r.get('date') or ''), str(r.get('code') or '')))
        if not s:
            unknown += 1
            continue
        for one in s.split(','):
            per[one.strip()].append(float(r['next_pct']))
    out['by_strategy'] = {k: _agg(v) for k, v in sorted(per.items())}
    out['by_strategy_unknown'] = unknown
    # 分淘汰原因: 平均涨幅高 = 该条规则在杀到好票 (误杀), 负 = 规则立功
    per_lv = defaultdict(list)
    for r in b_filled:
        per_lv[str(r.get('level') or '未知')].append(float(r['next_pct']))
    for k, v in sorted(per_lv.items()):
        a = _agg(v)
        a['mis_kill_rate'] = round(len([x for x in v if x >= MISKILL_PCT]) / len(v) * 100, 1)
        out['by_block_level'][k] = a
    out['mis_kill'] = [
        {'date': r.get('date'), 'code': r.get('code'), 'name': r.get('name'),
         'level': r.get('level'), 'next_pct': r.get('next_pct')}
        for r in sorted(b_filled, key=lambda x: -(x.get('next_pct') or 0))
        if (r.get('next_pct') or 0) >= MISKILL_PCT][:10]
    return out


def _print(s):
    p = s['picks']
    print(f"\n📊 交易统计 · 窗口内 {s['window_rows']} 行 · 口径: {s['caliber']}")
    if not p.get('n'):
        print(f"  出票: 0 笔可统计 (待回填 {p.get('pending')} 笔)")
    else:
        print(f"  出票 {p['n']} 笔 | 胜率 {p['win_rate']}% | 平均 {p['avg_pct']:+.2f}% | "
              f"中位 {p['median_pct']:+.2f}% | 盈亏比 {p['profit_loss_ratio']} | "
              f"最大回撤 {p['max_drawdown_pct']}% (待回填 {p['pending']})")
    b = s['blocked']
    if b.get('n'):
        print(f"  被淘汰 {b['n']} 只 | 平均次日 {b['avg_pct']:+.2f}% | 上涨占比 {b['win_rate']}% "
              f"(上涨占比高 = 规则可能在杀好票)")
    if s['by_strategy']:
        print('  分策略: ' + ' / '.join(
            f"{k} n={v['n']} 胜率{v['win_rate']}% 均{v['avg_pct']:+.2f}%"
            for k, v in s['by_strategy'].items()))
    if s['by_block_level']:
        print('  分淘汰原因 (均幅为正 = 该规则误杀):')
        for k, v in s['by_block_level'].items():
            print(f"    · {k}: n={v['n']} 均 {v['avg_pct']:+.2f}% 误杀率 {v['mis_kill_rate']}%")
    if s['mis_kill']:
        print('  误杀 Top (次日涨 ≥%.0f%%, 值得复核规则): ' % MISKILL_PCT + ' / '.join(
            f"{m['code']}{m['name']}({m['next_pct']:+.1f}%,{m['level']})" for m in s['mis_kill'][:5]))
    if not s['picks'].get('n') and not s['blocked'].get('n'):
        print('  提示: 没有任何已回填数据 → 先跑 run_all.py 生成信号, 次日再跑一次回填')


def main(argv=None):
    ap = argparse.ArgumentParser(description='每周日统计: 胜率/盈亏比/最大回撤/分策略/分淘汰原因')
    ap.add_argument('--weeks', type=int, default=None, help='统计最近 N 个有信号的交易日 (默认 7)')
    ap.add_argument('--since', default=None, help='起始日期 YYYYMMDD (优先于 --weeks)')
    ap.add_argument('--json', action='store_true')
    a = ap.parse_args(argv)
    s = stats(weeks=a.weeks, since=a.since)
    if a.json:
        print(json.dumps(s, ensure_ascii=False, indent=2))
    else:
        _print(s)
    return 0


if __name__ == '__main__':
    sys.exit(main())
