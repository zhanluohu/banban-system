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
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from backtest_history import stats_for, LEGAL_EXIT_KEY  # noqa: E402

BEGIN = '<!-- synth:begin (tools/backtest_synth.py 生成, 勿手改) -->'
END = '<!-- synth:end -->'
DEDUPE_RULE = ('key = (date, code)；同键保留 meta.strategies 顺序中最先出现的策略那笔 '
               '(各策略入场/出场价相同则收益一致, 仅 s6 为 D 收盘入场)')


def load_report(path):
    with open(path, encoding='utf-8') as f:
        return json.load(f)


def collect_ledger(payload):
    """逐笔台账: [(date, code, ret, ld, strategy)], 保持 meta.strategies 顺序."""
    strategies = payload['meta']['strategies']
    ledger = []
    for short in strategies:
        for tr in payload['trades'].get(short) or []:
            leg = (tr.get('exits') or {}).get(LEGAL_EXIT_KEY) or {}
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


def synth_stats(payload):
    meta = payload['meta']
    cost = float(meta.get('cost_pct') or 0.0)
    ledger = collect_ledger(payload)
    kept, dropped = dedupe(ledger)
    trades = [{'exits': {LEGAL_EXIT_KEY: {'status': 'ok', 'ret': r['ret'], 'ld': r['ld']}}}
              for r in kept]
    st = stats_for(trades, LEGAL_EXIT_KEY, cost=cost)
    per_strategy = {}
    for short in meta['strategies']:
        per_strategy[short] = {
            'ledger': sum(1 for r in ledger if r['strategy'] == short),
            'kept': sum(1 for r in kept if r['strategy'] == short),
        }
    neg = [s for s in meta['strategies']
           if ((payload['stats'].get(s) or {}).get(LEGAL_EXIT_KEY) or {}).get('mean') is not None
           and payload['stats'][s][LEGAL_EXIT_KEY]['mean'] < 0]
    dates = sorted({r['date'] for r in kept})
    return {
        'window': {'start': meta.get('start'), 'end': meta.get('end'),
                   'sample_start': dates[0] if dates else None,
                   'sample_end': dates[-1] if dates else None,
                   'trading_days': meta.get('trading_days')},
        'exit_rule': meta.get('exit_rule'),
        'fill_check': meta.get('fill_check'),
        'no_fill_total': meta.get('no_fill_total'),
        'cost_pct': cost,
        'ledger_n': len(ledger),
        'dedup_n': len(kept),
        'dropped_n': len(dropped),
        'stats': st,
        'per_strategy': per_strategy,
        'negative_strategies': neg,
        'strategies_total': len(meta['strategies']),
    }


def _line(label, value):
    return f'| {label} | {value} |'


def render_section(res, report_name=None):
    st = res['stats']
    w = res['window']
    head = '## 合成组合（同日同票去重 / 等权 / 已扣成本）'
    lines = [BEGIN, '', head, '',
             f'由 `tools/backtest_synth.py` 从报告同名 JSON 复算'
             + (f'（本段对应 `{report_name}`）' if report_name else '') + '，'
             '不手工填数：',
             '',
             '```bash',
             f'python3 tools/backtest_synth.py --json {report_name or "<报告>.json"}' if report_name
             else 'python3 tools/backtest_synth.py --json <报告>.json',
             '```', '',
             '| 项 | 值 |', '|---|---|']
    lines += [
        _line('样本窗口', f"{w['start']} ~ {w['end']}（{w['trading_days']} 个可用交易日）"),
        _line('样本起止（去重后）', f"{w['sample_start']} ~ {w['sample_end']}"),
        _line('出场口径', f"`{res['exit_rule']}`（合法 T+1：入场后第一个交易日收盘）"),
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
    lines += ['', '| 策略 | 逐笔 | 去重后保留 |', '|---|---|---|']
    for short, v in res['per_strategy'].items():
        lines.append(f"| {short} | {v['ledger']} | {v['kept']} |")
    lines += ['', END]
    return '\n'.join(lines)


def write_into_md(md_path, section):
    if os.path.exists(md_path):
        with open(md_path, encoding='utf-8') as f:
            text = f.read()
    else:
        text = ''
    if BEGIN in text and END in text:
        pre = text.split(BEGIN)[0].rstrip('\n')
        post = text.split(END, 1)[1].lstrip('\n')
        text = f'{pre}\n\n{section}\n\n{post}'.rstrip('\n') + '\n'
    else:
        text = (text.rstrip('\n') + '\n\n' + section + '\n') if text else section + '\n'
    with open(md_path, 'w', encoding='utf-8') as f:
        f.write(text)


def main(argv=None):
    ap = argparse.ArgumentParser(description='合成组合统计（同日同票去重/等权/扣成本）')
    ap.add_argument('--json', required=True, help='backtest_history 报告 JSON 路径')
    ap.add_argument('--write', action='store_true', help='把合成段写回同名 .md 报告')
    ap.add_argument('--md', help='指定要写入的 md 路径（默认同名 .md）')
    args = ap.parse_args(argv)

    payload = load_report(args.json)
    if payload['meta'].get('exit_rule') != 'legal_t1':
        raise SystemExit(f"❌ 报告出场口径是 {payload['meta'].get('exit_rule')!r}, "
                         '本脚本只认 legal_t1 (合法 T+1)')
    res = synth_stats(payload)
    report_name = os.path.basename(args.json)
    section = render_section(res, report_name)
    print(section)
    if args.write:
        md_path = args.md or (os.path.splitext(args.json)[0] + '.md')
        write_into_md(md_path, section)
        print(f"\n📄 已写入 {md_path}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
