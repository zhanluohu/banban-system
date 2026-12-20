#!/usr/bin/env python3
"""构建「持有与预期收益」校准产物 strategy_calibration.json.

口径唯一来源 = backtest_history.py 的合法 T+1 成交记录:
  - 只统计 trades[].status == "ok" 且 exits[key].status == "ok" 且有 ret 的交易
    (no_fill / pending / no_kline 一律不进分母, 与回测报告同口径);
  - 逐笔扣 meta.cost_pct (默认 0.3%, 双边), 与 reports 的「已扣成本」一致;
  - 三个持有期: legal (合法 T+1 最早可卖点) / d3 / d5 (诊断持有期);
  - 分位数用 backtest_history._pctl (线性插值), 新增 p90.

cohort 阶梯 (run_all.py 运行时按同一顺序取第一个 n>=30):
  C1 `{entry_type}:{strategy}` 精确
  C2 `{entry_type}:*`          跨策略
  C3 `second_board:*`          二板族全样本 (降级子类 partial)
  C4 `*:{strategy}`            混合入场
本工具把四级全部算出来, 选哪级由 run_all 决定 (这里不做业务判断).

只读 hb_*.json, 只写 strategy_calibration.json; 不改任何阈值/RULES/策略;
不联网; 用回测产物里已快照的 lb / vol_ratio (缺失即 None, 不猜).

用法:
  python3 backtest_history.py --days 250 --limit 400 --source ths
  python3 tools/build_entry_plan_calibration.py \
      --input backtest_out/hb_20251208_20261218.json \
      --out strategy_calibration.json
"""
import argparse
import datetime
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from backtest_history import COST_PCT, LEGAL_EXIT_KEY, _pctl  # noqa: E402
import run_all  # noqa: E402  (复用唯一一份入场分类实现, 不复制阈值)

VERSION = 'entry-plan-cal-v1'
HORIZONS = (LEGAL_EXIT_KEY, 'd3', 'd5')
MIN_SAMPLE = run_all.ENTRY_MIN_SAMPLE
SECOND_BOARD_TYPES = ('second_board_shrink', 'second_board_unverified',
                      'second_board_expand')


def _stats(rets, lds):
    """一个 cohort × 一个 horizon 的统计; n=0 时除 n 外全 None (不写 0 冒充)."""
    n = len(rets)
    out = {'n': n, 'p10': None, 'median': None, 'p90': None, 'mean': None,
           'win_rate': None, 'dd7': None, 'limit_down': None}
    if not n:
        return out
    s = sorted(rets)
    out['p10'] = round(_pctl(s, 0.10), 2)
    out['median'] = round(_pctl(s, 0.50), 2)
    out['p90'] = round(_pctl(s, 0.90), 2)
    out['mean'] = round(sum(rets) / n, 2)
    out['win_rate'] = round(sum(1 for r in rets if r > 0) / n * 100, 1)
    out['dd7'] = round(sum(1 for r in rets if r <= -7) / n * 100, 1)
    known = [v for v in lds if v is not None]
    out['limit_down'] = (round(sum(1 for v in known if v) / len(known) * 100, 1)
                         if known else None)
    return out


def _collect(trades, cost):
    """trades → {(entry_type, strategy): {horizon: [rets], ...}} + 区间."""
    buckets = {}
    dates = []
    for strategy, rows in (trades or {}).items():
        for tr in rows:
            if tr.get('status') != 'ok':
                continue
            et, _label = run_all.classify_entry_type(
                strategy, tr.get('lb'), tr.get('vol_ratio'))
            slot = buckets.setdefault((et, strategy), {h: [] for h in HORIZONS})
            slot['ld'] = slot.get('ld') or {h: [] for h in HORIZONS}
            for h in HORIZONS:
                ex = (tr.get('exits') or {}).get(h) or {}
                if ex.get('status') != 'ok' or ex.get('ret') is None:
                    continue
                slot[h].append(float(ex['ret']) - cost)
                slot['ld'][h].append(ex.get('ld'))
            d = str(tr.get('date') or '')
            if len(d) == 8:
                dates.append(d)
    return buckets, (f'{min(dates)}-{max(dates)}' if dates else None)


def build(payload):
    meta = payload.get('meta') or {}
    cost = float(meta.get('cost_pct') if meta.get('cost_pct') is not None else COST_PCT)
    buckets, rng = _collect(payload.get('trades') or {}, cost)

    def merge(keys):
        """把若干 (entry_type, strategy) 桶合并成一个 cohort (ret 逐笔相加不重复)."""
        out = {h: [] for h in HORIZONS}
        out['ld'] = {h: [] for h in HORIZONS}
        for k in keys:
            slot = buckets[k]
            for h in HORIZONS:
                out[h].extend(slot[h])
                out['ld'][h].extend(slot['ld'][h])
        return out

    def pack(slot, entry_type, strategy, key):
        doc = {'key': key, 'entry_type': entry_type, 'strategy': strategy}
        for h in HORIZONS:
            doc[h] = _stats(slot[h], slot['ld'][h])
        doc['n'] = doc[LEGAL_EXIT_KEY]['n']
        if rng:
            doc['sample_range'] = rng
        return doc

    cohorts = {}
    by_strategy, by_type = {}, {}
    for (et, s) in buckets:
        cohorts[f'{et}:{s}'] = pack(buckets[(et, s)], et, s, f'{et}:{s}')
        by_type.setdefault(et, []).append((et, s))
        by_strategy.setdefault(s, []).append((et, s))
    for et, keys in by_type.items():
        cohorts[f'{et}:*'] = pack(merge(keys), et, None, f'{et}:*')
    for s, keys in by_strategy.items():
        cohorts[f'*:{s}'] = pack(merge(keys), None, s, f'*:{s}')
    sb_keys = [k for k in buckets if k[0] in SECOND_BOARD_TYPES]
    if sb_keys:
        cohorts['second_board:*'] = pack(merge(sb_keys), 'second_board', None,
                                         'second_board:*')

    return {
        'version': VERSION,
        'built_at': datetime.date.today().isoformat(),
        'source_file': meta.get('source_file') or '',
        'range': rng or (f"{meta.get('start')}-{meta.get('end')}"
                         if meta.get('start') else None),
        'caliber': {
            'entry': 'legal_t1',
            'entry_desc': meta.get('exit_rule_desc') or '',
            'cost_pct': cost,
            'no_fill_excluded': True,
            'exclusion_rule': 'entry_price >= limit_up(prev_close) - 0.005',
            'fill_check': meta.get('fill_check'),
            'horizons': list(HORIZONS),
            'min_sample': MIN_SAMPLE,
            'note': ('逐笔扣双边 cost_pct 后统计; no_fill 不进分母; '
                     'P10/中位/P90 用 backtest_history._pctl 线性插值'),
        },
        'cohorts': cohorts,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description='构建持有与预期收益校准产物')
    ap.add_argument('--input', default=os.path.join(ROOT, 'backtest_out',
                                                    'hb_20251208_20261218.json'),
                    help='backtest_history.py 产出的 hb_*.json')
    ap.add_argument('--out', default=os.path.join(ROOT, 'strategy_calibration.json'))
    args = ap.parse_args(argv)

    try:
        with open(args.input, encoding='utf-8') as f:
            payload = json.load(f)
    except (OSError, ValueError) as exc:
        print(f'❌ 读取回测产物失败 {args.input}: {exc}')
        return 1
    doc = build(payload)
    doc['source_file'] = os.path.relpath(os.path.abspath(args.input), ROOT)
    md = str(args.input).replace('.json', '.md')
    if os.path.exists(md):
        doc['source_report'] = os.path.relpath(os.path.abspath(md), ROOT)

    try:
        with open(args.out, 'w', encoding='utf-8') as f:
            json.dump(doc, f, ensure_ascii=False, indent=2)
    except OSError as exc:
        print(f'❌ 写校准产物失败 {args.out}: {exc}')
        return 1
    small = [k for k, v in doc['cohorts'].items() if v['n'] < MIN_SAMPLE]
    print(f"✅ 校准产物已写入 {args.out}: {len(doc['cohorts'])} 个 cohort "
          f"(n<{MIN_SAMPLE} 的 {len(small)} 个只作样本值)")
    print(f"   区间 {doc['range']} · 成本 {doc['caliber']['cost_pct']}% · "
          f"fill_check={doc['caliber'].get('fill_check')}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
