#!/usr/bin/env python3
"""构建 entry_plan 校准文件 strategy_calibration.json (docs/输出契约-持有与预期收益-v1.md §7).

数据源只认仓库已有的「合法 T+1」口径:
  - 首选 backtest_out/hb_*.json 的 trades[].exits (逐笔 ret, 已可算 P10/中位/P90)
  - 回退 backtest_out/hb_*.md 的 §3 结果统计表 (策略级 legal/d3/d5; 报告没有 P90 → 写 null)
两者都是 backtest_history.py 的合法 T+1: 可执行入场价、逐笔扣 0.3%、no_fill 不进分母.

本工具只读回测产物, 不改 RULES/阈值/策略判定, 不联网.

用法:
  python3 tools/build_entry_plan_calibration.py                     # 自动找最新的 hb_*.json/.md
  python3 tools/build_entry_plan_calibration.py --report backtest_out/hb_20251208_20261218.md
  python3 tools/build_entry_plan_calibration.py --input backtest_out/hb_20251208_20261218.json
"""
import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import run_all as R  # noqa: E402  (只用分类/口径辅助, 不触发任何抓取)
from backtest_history import _pctl  # noqa: E402  (与线上统计同一分位数算法)

OUT_DEFAULT = ROOT / 'strategy_calibration.json'
HORIZONS = ('legal', 'd3', 'd5')
REPORT_LABELS = {'合法T+1': 'legal', 'D+3诊断': 'd3', 'D+5诊断': 'd5'}
REPORT_KEYS = {'n': 'n', '胜率': 'win_rate', '均值': 'mean', '中位': 'median',
               'P10': 'p10', '跌破-7%': 'dd7', '跌停': 'limit_down'}
EXCLUSION_RULE = 'entry_price >= limit_up(prev_close) - 0.005'
# 字段语义参考 (只借鉴设计, 未复制代码): 许可证与借鉴点写进产物, 便于审计
REFERENCES = [
    {'repo': 'mementum/backtrader', 'license': 'GPL-3.0',
     'borrowed': 'Trade.barlen / pnlcomm → hold_days 与逐笔扣费净收益口径 (仅语义)'},
    {'repo': 'microsoft/qlib', 'license': 'MIT',
     'borrowed': 'TopkDropoutStrategy.hold_thresh → hold_days.min 最短持有语义 (本系统只展示)'},
    {'repo': 'vnpy/vnpy', 'license': 'MIT',
     'borrowed': 'OrderData/TradeData/PositionData 分离 + stop_supported → 计划价与成交/挂单分离'},
]


def _rel(path):
    try:
        return str(Path(path).resolve().relative_to(ROOT))
    except ValueError:
        return str(path)


def _stats(rets, ld_flags=None, rng=None):
    """与 backtest_history.stats_for 同口径的统计块 (多算 P90)."""
    n = len(rets)
    if not n:
        return {'n': 0, 'p10': None, 'median': None, 'p90': None, 'mean': None,
                'win_rate': None, 'dd7': None, 'limit_down': None}
    s = sorted(rets)
    ld_rows = [x for x in (ld_flags or []) if x is not None]
    return {
        'n': n,
        'p10': round(_pctl(s, 0.10), 2),
        'median': round(_pctl(s, 0.50), 2),
        'p90': round(_pctl(s, 0.90), 2),
        'mean': round(sum(rets) / n, 2),
        'win_rate': round(sum(1 for r in rets if r > 0) / n * 100, 1),
        'dd7': round(sum(1 for r in rets if r <= -7) / n * 100, 1),
        'limit_down': round(sum(1 for x in ld_rows if x) / len(ld_rows) * 100, 1)
                      if ld_rows else None,
    }


def _cohort(entry_type, short, per_horizon, rng):
    n = (per_horizon.get('legal') or {}).get('n') or 0
    out = {'entry_type': entry_type, 'strategy': short, 'n': n,
           'sample_range': rng}
    out.update(per_horizon)
    return out


def build_from_json(path, cost_default=0.3):
    """逐笔 trades → cohort 统计 (有 lb 时按入场类型细分, 没有则只到策略级)."""
    with open(path, encoding='utf-8') as f:
        payload = json.load(f)
    meta = payload.get('meta') or {}
    cost = float(meta.get('cost_pct', cost_default))
    rng = '%s-%s' % (meta.get('start'), meta.get('end'))
    trades = payload.get('trades') or {}
    signals = payload.get('signals') or {}
    sig_idx = {short: {(s.get('date'), s.get('code')): s for s in (rows or [])}
               for short, rows in signals.items()}
    cohorts = {}
    for short, rows in trades.items():
        buckets = {}
        for tr in rows or []:
            if tr.get('status') != 'ok':
                continue
            exits = tr.get('exits') or {}
            sig = sig_idx.get(short, {}).get((tr.get('date'), tr.get('code'))) or {}
            lb = sig.get('lb') if isinstance(sig.get('lb'), int) else None
            vr = sig.get('vol_ratio') if isinstance(sig.get('vol_ratio'), (int, float)) else None
            entry_type = R.classify_entry_type(short, lb, vr) if lb is not None else None
            keys = ['*:%s' % short]
            if entry_type:
                keys += ['%s:%s' % (entry_type, short), '%s:*' % entry_type]
            for key in keys:
                b = buckets.setdefault(key, {h: [] for h in HORIZONS})
                for h in HORIZONS:
                    ex = exits.get(h) or {}
                    if ex.get('status') == 'ok' and ex.get('ret') is not None:
                        b[h].append((float(ex['ret']) - cost, ex.get('ld')))
        for key, b in buckets.items():
            per = {h: _stats([v for v, _ in b[h]], [ld for _, ld in b[h]]) for h in HORIZONS}
            if not per['legal']['n'] and not per['d3']['n']:
                continue
            if key.endswith(':*'):
                et, strat = key[:-2], None
            elif key.startswith('*:'):
                et, strat = None, key[2:]
            else:
                et, strat = key.split(':', 1)
            cohorts[key] = _cohort(et, strat, per, rng)
    caliber = {
        'entry': 'legal_t1', 'cost_pct': cost,
        'fill_check': meta.get('fill_check'),
        'no_fill_excluded': True, 'exclusion_rule': EXCLUSION_RULE,
        'horizons': list(HORIZONS),
        'entry_kind': meta.get('entry'),
        'source': 'trades[].exits (逐笔 ret 已扣成本)',
    }
    return cohorts, caliber, rng


def build_from_report(path):
    """解析报告 §3 结果统计表 (策略级 legal/d3/d5; 报告没有 P90 → null)."""
    text = Path(path).read_text(encoding='utf-8')
    rng = None
    m = re.search(r'\((\d{8})\s*~\s*(\d{8})\)', text)
    if m:
        rng = '%s-%s' % (m.group(1), m.group(2))
    fill = re.search(r'fill_check=(PASS|OFF)', text)
    rows = {}
    table_re = re.compile(r'^\|\s*(s\d+)\s*\|\s*(合法T\+1|D\+3诊断|D\+5诊断)\s*\|\s*(.+?)\s*\|\s*$')
    kv_re = re.compile(r'([^\s=]+)=(-?\d+(?:\.\d+)?)%?')
    for line in text.splitlines():
        hit = table_re.match(line.strip())
        if not hit:
            continue
        short, label, body = hit.group(1), hit.group(2), hit.group(3)
        horizon = REPORT_LABELS[label]
        stats = dict.fromkeys(REPORT_KEYS.values())
        for key, val in kv_re.findall(body):
            field = REPORT_KEYS.get(key)
            if not field:
                continue
            stats[field] = int(float(val)) if field == 'n' else round(float(val), 2)
        stats['p90'] = None          # 报告未输出 P90, 不估算
        rows.setdefault(short, {})[horizon] = stats
    cohorts = {}
    for short, per in rows.items():
        per = {h: per.get(h) or {'n': 0, 'p10': None, 'median': None, 'p90': None,
                                 'mean': None, 'win_rate': None, 'dd7': None,
                                 'limit_down': None} for h in HORIZONS}
        cohorts['*:%s' % short] = _cohort(None, short, per, rng)
    caliber = {
        'entry': 'legal_t1', 'cost_pct': 0.3,
        'fill_check': fill.group(1) if fill else None,
        'no_fill_excluded': True, 'exclusion_rule': EXCLUSION_RULE,
        'horizons': list(HORIZONS),
        'source': '报告 §3 结果统计表 (策略级 legal/d3/d5)',
        'p90_note': '源报告未输出 P90; 用 hb_*.json 重建可补 (本工具 --input)',
    }
    return cohorts, caliber, rng


def _pick_latest(pattern):
    """按「截止日最新 + 区间最长」挑回测产物; 文件名前缀是起始日, 不能直接按字母序."""
    best = None
    for path in (ROOT / 'backtest_out').glob(pattern):
        m = re.match(r'hb_(\d{8})_(\d{8})\.(?:json|md)$', path.name)
        if not m:
            continue
        span = (datetime.strptime(m.group(2), '%Y%m%d')
                - datetime.strptime(m.group(1), '%Y%m%d')).days
        score = (m.group(2), span)
        if best is None or score > best[0]:
            best = (score, path)
    return best[1] if best else None


def build(input_path=None, report_path=None):
    if input_path:
        cohorts, caliber, rng = build_from_json(input_path)
        source_file, source_report = _rel(input_path), None
    elif report_path:
        cohorts, caliber, rng = build_from_report(report_path)
        source_file, source_report = None, _rel(report_path)
    else:
        latest_json = _pick_latest('hb_*.json')
        if latest_json:
            cohorts, caliber, rng = build_from_json(latest_json)
            source_file, source_report = _rel(latest_json), None
        else:
            latest_md = _pick_latest('hb_*.md')
            if not latest_md:
                raise SystemExit('❌ backtest_out/ 下没有 hb_*.json 或 hb_*.md, 无法构建校准')
            cohorts, caliber, rng = build_from_report(latest_md)
            source_file, source_report = None, _rel(latest_md)
    return {
        'version': R.ENTRY_PLAN_CAL_VERSION,
        'built_at': datetime.now().strftime('%Y-%m-%d'),
        'source_file': source_file,
        'source_report': source_report,
        'range': rng,
        'caliber': caliber,
        'references': REFERENCES,
        'cohorts': cohorts,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description='构建 entry_plan 校准文件 (只读合法 T+1 回测产物)')
    ap.add_argument('--input', help='backtest_out/hb_*.json (逐笔, 有 P90)')
    ap.add_argument('--report', help='backtest_out/hb_*.md (策略级, 无 P90)')
    ap.add_argument('--out', default=str(OUT_DEFAULT), help='输出路径')
    args = ap.parse_args(argv)
    doc = build(args.input, args.report)
    Path(args.out).write_text(json.dumps(doc, ensure_ascii=False, indent=2) + '\n',
                              encoding='utf-8')
    print('✅ 已写入 %s' % _rel(args.out))
    print('   来源: %s' % (doc['source_file'] or doc['source_report']))
    print('   区间: %s · cohorts: %d · 成本: %s%%' % (
        doc['range'], len(doc['cohorts']), doc['caliber']['cost_pct']))
    if doc['caliber'].get('p90_note'):
        print('   ⚠️ %s' % doc['caliber']['p90_note'])
    return 0


if __name__ == '__main__':
    sys.exit(main())
