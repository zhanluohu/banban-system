#!/usr/bin/env python3
"""合成组合统计 — 从 backtest_history 报告 JSON 复算「同日同票去重 / 等权 / 已扣成本」口径.

为什么单独成脚本: 合成组合不是任何单策略的输出, 报告原先只有逐策略表 → 对外引用的
合成数字 (n / 胜率 / 均值) 无法在仓库里复算. 本脚本是唯一聚合实现, 并负责把结果写回
报告 md 的「合成组合」段 (带 `<!-- synth:begin/end -->` 标记, 可重复执行覆盖更新).

口径 (全部从报告 meta 读, 不写死):
  - 出场: meta.exit_rule = legal_t1 的 `exits.legal` (合法 T+1: 入场后第一个交易日收盘)
  - 成本: meta.cost_pct (逐笔扣双边, 复现用同一份系数)
  - 去重: key = (date, code); 同键保留 meta.strategies 顺序里最先出现的策略那笔
  - 权重: 等权, 每笔 1 份 (不做策略/资金加权)
  - 胜率/中位/P10/跌破 -7%/跌停: 复用 backtest_history.stats_for, 与逐策略表同一实现

用法:
  python3 tools/backtest_synth.py --json backtest_out/hb_20251208_20261218.json
  python3 tools/backtest_synth.py --json ... --write     # 同时写回同名 .md 报告
"""
import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOLS = os.path.join(ROOT, 'tools')
for _p in (ROOT, TOOLS):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from backtest_history import stats_for, LEGAL_EXIT_KEY  # noqa: E402
from equity_stats import equity_stats  # noqa: E402

BEGIN = '<!-- synth:begin (tools/backtest_synth.py 生成, 勿手改) -->'
END = '<!-- synth:end -->'
DEDUPE_RULE = ('key = (date, code)；同键保留 meta.strategies 顺序中最先出现的策略那笔 '
               '(各策略入场/出场价相同则收益一致, 仅 s6 为 D 收盘入场)')
EXIT_KEY_CHOICES = ('legal', 'disc_tp3', 'disc_tp5')
EXIT_KEY_LABELS = {
    'disc_tp3': '卖出纪律 TP3/SL10/D10（诊断口径，非合法 T+1）',
    'disc_tp5': '卖出纪律 TP5/SL10/D10（诊断口径，非合法 T+1）',
}


def markers_for(exit_key):
    """md 写回标记: legal 沿用原 synth:begin/end; 纪律路径用独立标记不覆盖 legal 段."""
    if exit_key == LEGAL_EXIT_KEY:
        return BEGIN, END
    return (f'<!-- synth:{exit_key}:begin (tools/backtest_synth.py 生成, 勿手改) -->',
            f'<!-- synth:{exit_key}:end -->')


def load_report(path):
    with open(path, encoding='utf-8') as f:
        return json.load(f)


def collect_ledger(payload, exit_key=LEGAL_EXIT_KEY):
    """逐笔台账: [(date, code, ret, ld, strategy)], 保持 meta.strategies 顺序.

    exit_key 默认 legal (合法 T+1); 可选 disc_tp3 / disc_tp5 取纪律路径诊断出场.
    """
    strategies = payload['meta']['strategies']
    ledger = []
    for short in strategies:
        for tr in payload['trades'].get(short) or []:
            leg = (tr.get('exits') or {}).get(exit_key) or {}
            if leg.get('status') != 'ok' or leg.get('ret') is None:
                continue
            ledger.append({'date': tr.get('date'), 'code': tr.get('code'),
                           'ret': float(leg['ret']), 'ld': leg.get('ld'),
                           'strategy': short})
    return ledger


def dedupe(ledger):
    """同日同票去重: 先出现者保留; 返回 (kept, dropped)."""
    kept, dropped, seen = [], [], {}
    for row in ledger:
        key = (row['date'], row['code'])
        if key in seen:
            dropped.append(row)
            continue
        seen[key] = row
        kept.append(row)
    return kept, dropped


def synth_stats(payload, exit_key=LEGAL_EXIT_KEY):
    if exit_key not in EXIT_KEY_CHOICES:
        raise ValueError(f'未知 exit_key: {exit_key!r}; 可选 {EXIT_KEY_CHOICES}')
    meta = payload['meta']
    cost = float(meta.get('cost_pct') or 0.0)
    ledger = collect_ledger(payload, exit_key)
    kept, dropped = dedupe(ledger)
    trades = [{'exits': {exit_key: {'status': 'ok', 'ret': r['ret'], 'ld': r['ld']}}}
              for r in kept]
    st = stats_for(trades, exit_key, cost=cost)
    per_strategy = {}
    for short in meta['strategies']:
        per_strategy[short] = {
            'ledger': sum(1 for r in ledger if r['strategy'] == short),
            'kept': sum(1 for r in kept if r['strategy'] == short),
        }
    stats_map = payload.get('stats') or {}
    neg = [s for s in meta['strategies']
           if ((stats_map.get(s) or {}).get(exit_key) or {}).get('mean') is not None
           and stats_map[s][exit_key]['mean'] < 0]
    dates = sorted({r['date'] for r in kept})
    # 组合权益曲线（最大回撤/夏普/连亏）: 逐笔已扣成本后按日等权复利, 见 tools/equity_stats.py
    eq = equity_stats([(r['date'], r['ret'] - cost) for r in kept])
    return {
        'window': {'start': meta.get('start'), 'end': meta.get('end'),
                   'sample_start': dates[0] if dates else None,
                   'sample_end': dates[-1] if dates else None,
                   'trading_days': meta.get('trading_days')},
        'exit_rule': meta.get('exit_rule'),
        'exit_key': exit_key,
        'fill_check': meta.get('fill_check'),
        'no_fill_total': meta.get('no_fill_total'),
        'cost_pct': cost,
        'ledger_n': len(ledger),
        'dedup_n': len(kept),
        'dropped_n': len(dropped),
        'stats': st,
        'equity': eq,
        'per_strategy': per_strategy,
        'negative_strategies': neg,
        'strategies_total': len(meta['strategies']),
    }


def _line(label, value):
    return f'| {label} | {value} |'


def render_section(res, report_name=None):
    st = res['stats']
    w = res['window']
    exit_key = res.get('exit_key', LEGAL_EXIT_KEY)
    begin, end = markers_for(exit_key)
    if exit_key == LEGAL_EXIT_KEY:
        head = '## 合成组合（同日同票去重 / 等权 / 已扣成本）'
        cmd = (f'python3 tools/backtest_synth.py --json {report_name or "<报告>.json"}' if report_name
               else 'python3 tools/backtest_synth.py --json <报告>.json')
        exit_desc = f"`{res['exit_rule']}`（合法 T+1：入场后第一个交易日收盘）"
    else:
        label = EXIT_KEY_LABELS.get(exit_key, exit_key)
        head = f'## 合成组合 — {label}（同日同票去重 / 等权 / 已扣成本）'
        cmd = ((f'python3 tools/backtest_synth.py --json {report_name or "<报告>.json"}'
                f' --exit-key {exit_key}') if report_name
               else f'python3 tools/backtest_synth.py --json <报告>.json --exit-key {exit_key}')
        exit_desc = (f"`{res['exit_rule']}` 报告 + 逐笔 `exits.{exit_key}`（{label}）；"
                     '不改合法 T+1 主口径')
    lines = [begin, '', head, '',
             f'由 `tools/backtest_synth.py` 从报告同名 JSON 复算'
             + (f'（本段对应 `{report_name}`）' if report_name else '') + '，'
             '不手工填数：',
             '',
             '```bash',
             cmd,
             '```', '',
             '| 项 | 值 |', '|---|---|']
    lines += [
        _line('样本窗口', f"{w['start']} ~ {w['end']}（{w['trading_days']} 个可用交易日）"),
        _line('样本起止（去重后）', f"{w['sample_start']} ~ {w['sample_end']}"),
        _line('出场口径', exit_desc),
        _line('可成交性闸门', f"`fill_check={res['fill_check']}`"
              + (f"，no_fill {res['no_fill_total']} 笔已剔" if res['no_fill_total'] else '')),
        _line('逐笔样本', res['ledger_n']),
        _line('去重后 n', f"{res['dedup_n']}（去掉重复 {res['dropped_n']} 笔）"),
        _line('去重规则', DEDUPE_RULE),
        _line('权重', '等权，每笔 1 份（不做策略加权/资金加权）'),
        _line('成本', f"逐笔扣双边 {res['cost_pct']}%（取报告 `meta.cost_pct`）"),
        _line('胜率', f"{st.get('win_rate')}%"),
        _line('均值 / 中位', f"{st.get('mean')}% / {st.get('median')}%"),
        _line('P10', f"{st.get('p10')}%"),
        _line('跌破 -7% / 跌停', f"{st.get('dd7')}% / {st.get('limit_down')}%"),
        _line('净负策略', f"{len(res['negative_strategies'])}/{res['strategies_total']}"
              f"（{', '.join(res['negative_strategies']) or '无'}）"),
    ]
    eq = res.get('equity') or {}

    def _n(v, suffix=''):
        return '—' if v is None else f'{v}{suffix}'

    lines += [
        _line('累计净值 / 总收益', f"{_n(eq.get('equity_end'))} / {_n(eq.get('total_return_pct'), '%')}"
              f"（{eq.get('daily_days') or 0} 个交易日）"),
        _line('**最大回撤 MDD**', f"**{_n(eq.get('mdd_pct'), '%')}**"
              + (f"（{eq.get('mdd_peak_date')} → {eq.get('mdd_trough_date')}，"
                 f"{eq.get('mdd_days')} 个交易日，"
                 f"{'已收复' if eq.get('mdd_recovered') else '未收复'}）"
                 if eq.get('mdd_pct') is not None else '')),
        _line('年化收益 / 卡玛', f"{_n(eq.get('annual_return_pct'), '%')} / {_n(eq.get('calmar'))}"),
        _line('夏普（年化，rf=0）', _n(eq.get('sharpe'))),
        _line('最坏单日 / 最长连亏', f"{_n(eq.get('worst_day_pct'), '%')} / {eq.get('loss_streak') or 0} 日"),
        _line('曲线口径', '日等权（当日全部成交各 1 份、已扣成本）复利；'
              '**未叠加仓位/情绪闸门/单票上限**，是横向比较用的理论曲线，不是实盘资金曲线'
              '（实现：`tools/equity_stats.py`）'),
    ]
    lines += ['', '| 策略 | 逐笔 | 去重后保留 |', '|---|---|---|']
    for short, v in res['per_strategy'].items():
        lines.append(f"| {short} | {v['ledger']} | {v['kept']} |")
    lines += ['', end]
    return '\n'.join(lines)


def write_into_md(md_path, section, begin=BEGIN, end=END):
    """写回 md: 仅替换 begin/end 标记之间段落, 重复执行幂等; 默认 legal 标记."""
    if os.path.exists(md_path):
        with open(md_path, encoding='utf-8') as f:
            text = f.read()
    else:
        text = ''
    if begin in text and end in text:
        pre = text.split(begin)[0].rstrip('\n')
        post = text.split(end, 1)[1].lstrip('\n')
        text = f'{pre}\n\n{section}\n\n{post}'.rstrip('\n') + '\n'
    else:
        text = (text.rstrip('\n') + '\n\n' + section + '\n') if text else section + '\n'
    with open(md_path, 'w', encoding='utf-8') as f:
        f.write(text)


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors='replace')
        except Exception:
            pass
    ap = argparse.ArgumentParser(description='合成组合统计（同日同票去重/等权/扣成本）')
    ap.add_argument('--json', required=True, help='backtest_history 报告 JSON 路径')
    ap.add_argument('--write', action='store_true', help='把合成段写回同名 .md 报告')
    ap.add_argument('--md', help='指定要写入的 md 路径（默认同名 .md）')
    ap.add_argument('--exit-key', choices=list(EXIT_KEY_CHOICES), default=LEGAL_EXIT_KEY,
                    help='出场口径: legal=合法 T+1 (默认); disc_tp3/disc_tp5=卖出纪律诊断路径 '
                         '(仍要求报告 meta.exit_rule=legal_t1, 写入独立标记段)')
    args = ap.parse_args(argv)

    payload = load_report(args.json)
    if payload['meta'].get('exit_rule') != 'legal_t1':
        raise SystemExit(f"❌ 报告出场口径是 {payload['meta'].get('exit_rule')!r}, "
                         '本脚本只认 legal_t1 (合法 T+1)')
    exit_key = getattr(args, 'exit_key', LEGAL_EXIT_KEY) or LEGAL_EXIT_KEY
    res = synth_stats(payload, exit_key=exit_key)
    report_name = os.path.basename(args.json)
    section = render_section(res, report_name)
    print(section)
    if args.write:
        md_path = args.md or (os.path.splitext(args.json)[0] + '.md')
        begin, end = markers_for(exit_key)
        write_into_md(md_path, section, begin=begin, end=end)
        print(f"\n📄 已写入 {md_path}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
