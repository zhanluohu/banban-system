#!/usr/bin/env python3
"""组合净值曲线 — 从 history/ 归档的 d1_gain 每天复利, 算 MDD / 夏普 / 卡玛.

为什么单独成脚本: backtest_history 跑历史回测要连网络、耗几分钟, 日更链路不跑它 →
「最大回撤」永远只有人手动跑时才出现 (2026-12-21 之前就是这样)。本脚本只读仓库里
已归档的 history/*.json, 不联网、秒级完成, 因此可以挂进 start.sh 的收盘链路。

口径（全部显式写进产出 md, 不靠记忆）:
  - 逐笔收益 = 归档行的 d1_gain（D0 收盘 → D+1 收盘, 毛收益）− 双边成本 COST_PCT
  - 同一天同一只票只算一次 (key = date+code), 按 manifest 策略顺序取第一笔, 与 backtest_synth 同口径
  - 只算非影子策略; d1_gain 缺失的行直接跳过 (不按 0 计)
  - 每日组合收益 = 当天所有笔等权平均; 当天无样本 → 该日不进曲线 (不当 0 收益)
  - 复利: 净值 = Π(1 + 日收益/100)

用法:
  python3 tools/equity_from_history.py                       # 写 backtest_out/equity_curve.md
  python3 tools/equity_from_history.py --out /tmp/x.md --cost-pct 0
"""
import argparse
import json
import os
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOLS = os.path.join(ROOT, 'tools')
if TOOLS not in sys.path:
    sys.path.insert(0, TOOLS)

from equity_stats import equity_stats  # noqa: E402

COST_PCT = 0.3          # 对外口径: 双边成本 0.3%（与 backtest_history.COST_PCT 一致）
GAIN_FIELD = 'd1_gain'
MIN_DAYS_FOR_RATIO = 20  # 交易日 <20 时不出年化/夏普/卡玛: 2 天折年能算出 1000%, 是噪声


def load_manifest(path=None):
    """策略顺序 + 影子标记, 全部来自 strategy_manifest.json（不写死）。"""
    path = path or os.path.join(ROOT, 'strategy_manifest.json')
    with open(path, encoding='utf-8') as f:
        m = json.load(f)
    strats = sorted(m['strategies'], key=lambda s: s['order'])
    return ([s['short'] for s in strats],
            {s['short']: s.get('key') or s['short'] for s in strats},
            {s['short'] for s in strats if s.get('shadow')})


def iter_archives(history_dir=None):
    """history/*.json, 跳过 _re 备份 / _kline 缓存 / legacy 子目录."""
    history_dir = history_dir or os.path.join(ROOT, 'history')
    if not os.path.isdir(history_dir):
        return []
    out = []
    for name in sorted(os.listdir(history_dir)):
        if not name.endswith('.json'):
            continue
        if '_re' in name or '_kline' in name:
            continue
        out.append(os.path.join(history_dir, name))
    return out


def collect_pairs(files, order=None, keymap=None, shadow=None, cost_pct=COST_PCT):
    """归档文件 → (逐笔 [(date, net_gain)], 去重笔数, 跳过笔数)."""
    order = order or []
    keymap = keymap or {}
    shadow = shadow or set()
    rank = {s: i for i, s in enumerate(order)}
    rows, seen, skipped = [], set(), 0
    for fp in files:
        try:
            with open(fp, encoding='utf-8') as f:
                d = json.load(f)
        except (OSError, ValueError):
            continue
        date = str(d.get('date') or os.path.splitext(os.path.basename(fp))[0])
        date = f'{date[:4]}-{date[4:6]}-{date[6:]}' if len(date) == 8 and date.isdigit() else date
        cand = []
        for short, full in keymap.items():
            if short in shadow:
                continue
            for row in (d.get(full) or d.get(short) or []):
                if not isinstance(row, dict):
                    continue
                g = row.get(GAIN_FIELD)
                if isinstance(g, bool) or not isinstance(g, (int, float)):
                    continue
                cand.append((rank.get(short, 99), row.get('code'), float(g)))
        for _r, code, gain in sorted(cand, key=lambda x: x[0]):
            if not code or (date, code) in seen:
                skipped += 1
                continue
            seen.add((date, code))
            rows.append((date, round(gain - cost_pct, 4)))
    rows.sort(key=lambda x: x[0])
    return rows, len(rows), skipped


def build_markdown(stats, daily, cost_pct, files_n):
    def v(x, suffix='', dash='—'):
        return dash if x is None else f'{x}{suffix}'

    enough = stats['daily_days'] >= MIN_DAYS_FOR_RATIO
    note = '' if enough else (f'> ⚠️ 只有 {stats["daily_days"]} 个交易日 (<{MIN_DAYS_FOR_RATIO})，'
                              '年化收益 / 夏普 / 卡玛不出（折年会把几天放大成几百%, 属噪声）')
    lines = [
        '# 组合净值曲线（归档 d1_gain 复利）',
        '',
        f'> 生成: {datetime.now().strftime("%Y-%m-%d %H:%M")} ｜ 归档 {files_n} 份 ｜ 双边成本 {cost_pct:g}%',
        '> 口径: 逐笔 = 归档 `d1_gain`（D0 收盘 → D+1 收盘，毛收益）− 成本；',
        '> 同日同票去重取 manifest 顺序第一笔；只算非影子策略；缺失不按 0 计；',
        '> 每日组合收益 = 当天各笔等权平均；当天无样本不进曲线。',
        '',
    ]
    if note:
        lines += [note, '']
    lines += [
        '| 指标 | 值 |',
        '|---|---|',
        f'| 交易笔数 | {stats["daily_n"]} |',
        f'| 有样本交易日 | {stats["daily_days"]} |',
        f'| 累计收益 | {v(stats["total_return_pct"], "%")} |',
        f'| 净值终值 | {v(stats["equity_end"])} |',
        f'| 最大回撤 | {v(stats["mdd_pct"], "%")} |',
        f'| 回撤区间 | {v(stats["mdd_peak_date"])} → {v(stats["mdd_trough_date"])} |',
        f'| 回撤天数 | {stats["mdd_days"]} |',
        f'| 已收复前高 | {v(stats["mdd_recovered"])} |',
        f'| 年化夏普 | {v(stats["sharpe"]) if enough else "样本不足"} |',
        f'| 卡玛 | {v(stats["calmar"]) if enough else "样本不足"} |',
        f'| 年化收益 | {v(stats["annual_return_pct"], "%") if enough else "样本不足"} |',
        f'| 最差/最好单日 | {v(stats["worst_day_pct"], "%")} / {v(stats["best_day_pct"], "%")} |',
        f'| 最长连亏 | {stats["loss_streak"]} 天 |',
        '',
        '<details><summary>每日明细</summary>',
        '',
        '| 日期 | 组合收益% | 笔数 | 净值 |',
        '|---|---|---|---|',
    ]
    eq = 1.0
    for date, pct, n in daily:
        eq *= (1 + pct / 100.0)
        lines.append(f'| {date} | {pct:+.2f} | {n} | {eq:.4f} |')
    lines += ['', '</details>', '']
    return '\n'.join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description='从 history 归档算组合净值 / MDD / 夏普')
    ap.add_argument('--history', default=None, help='归档目录 (默认仓库 history/)')
    ap.add_argument('--out', default=os.path.join(ROOT, 'backtest_out', 'equity_curve.md'))
    ap.add_argument('--cost-pct', type=float, default=COST_PCT, help='逐笔双边成本%%, 默认 0.3')
    ap.add_argument('--quiet', action='store_true')
    a = ap.parse_args(argv)

    if a.history is None and not os.path.isdir(os.path.join(ROOT, 'history')):
        print('  ℹ️ 没有 history/ 目录, 跳过净值曲线')
        return 0

    order, keymap, shadow = load_manifest()
    files = iter_archives(a.history)
    pairs, n, skipped = collect_pairs(files, order, keymap, shadow, a.cost_pct)
    stats = equity_stats(pairs)
    if not pairs or stats['daily_days'] < 2:
        print(f'  ℹ️ 可用回填样本不足 (n={n}, 交易日={stats["daily_days"]}) → 暂不出净值曲线')
        return 0

    os.makedirs(os.path.dirname(a.out) or '.', exist_ok=True)
    from equity_stats import daily_returns
    md = build_markdown(stats, daily_returns(pairs), a.cost_pct, len(files))
    with open(a.out, 'w', encoding='utf-8') as f:
        f.write(md)
    if not a.quiet:
        print(f'  📉 组合净值: {stats["daily_days"]} 个交易日 / {stats["daily_n"]} 笔'
              f' (去重跳过 {skipped}) → 累计 {stats["total_return_pct"]}%'
              f' | MDD {stats["mdd_pct"]}% | 夏普 {stats["sharpe"]} | 卡玛 {stats["calmar"]}')
        print(f'  ✅ 已写入 {os.path.relpath(a.out, ROOT)}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
