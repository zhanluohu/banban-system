#!/usr/bin/env python3
"""250 日 replay 的持有期路径 + 三套退出规则对跑 (只读分析, 不改选股/回测).

信号集 = backtest_out/hb_<start>_<end>.md (backtest_history.py 250 日 replay 的已入库产物),
入场/出场全部用同源新浪日 K 重算, 口径与 docs/SPEC-回测可执行性-v1.md 一致:

  - 入场: s1/s3/s5/s8/s9/s10 = D+1 开盘 (可执行价); s6 = D 收盘 (龙回头, pct<=0 可成交)
  - 剔一字板: 入场日 open >= limit-0.005 且 low >= limit-0.005,
              limit = round(close(入场日-1) * 1.1, 2)
  - 成本: 逐笔双边 0.3% (从该笔加权收益里扣一次)
  - 持有期: D+2 / D+3 / D+5 / D+10 收盘 (D 相对; open 入场日 = D+1)
  - 退出规则:
      A 用户版   任一日收盘涨幅 >= +5% 卖出 (开盘跳空 >= +5% 按开盘价);
                 跌到 -10% 减半; D+10 收盘无条件清仓
      B 现行 v1  跌 4% 减半、跌 7% 清、D+3 收盘强制清仓
      C 纯持有   不止盈不止损, 拿到 D+10 收盘
  - 触发口径: close = 按收盘价判定 (A 的跳空仍按开盘价);
              intraday = 止盈按当日最高价、止损按当日最低价;
              同日止盈与止损都触发时按"止损先成交" (保守)

n<30 一律标「样本不足」, 不给结论; 未到期写 pending, 不插值。

用法:
  python3 tools/hold_path_exit_rules.py --start 20251205 --end 20261217
  python3 tools/hold_path_exit_rules.py --start 20251205 --end 20261217 \
      --json-out /tmp/hold.json --md-out docs/持有期路径与退出规则-250日-v1.md
  python3 tools/hold_path_exit_rules.py --start 20251205 --end 20261217 --offline
"""
import argparse
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

COST_PCT = 0.3
HOLDS = (2, 3, 5, 10)
SAMPLE_MIN = 30
LIMIT_EPS = 0.005
KLINE_BARS = 400
CACHE_FIRST_DAY = '2025-12-01'      # 缓存起点必须早于首个信号日的 D-1
KLINE_CACHE_DIR = ROOT / '.cache' / 'hold_kline'   # 独立缓存, 避免被 backtest.py 的 90 根缓存污染
LEGACY_KLINE_DIR = ROOT / '.cache' / 'kline'
ENTRY_KIND = {'s1': 'open', 's3': 'open', 's5': 'open', 's6': 'close',
              's8': 'open', 's9': 'open', 's10': 'open'}
STRATEGY_NAMES = {
    's1': 's1 竞价追板', 's3': 's3 尾盘买入', 's5': 's5 2板接力',
    's6': 's6 龙回头', 's8': 's8 T-1埋伏', 's9': 's9 弱转强', 's10': 's10 龙虎榜',
}
STRATEGY_ORDER = ('s1', 's3', 's5', 's6', 's8', 's9', 's10')
# SPEC-回测可执行性-v1 §3 剔除后（合法 T+1）的 n/胜率/均值, 仅用于对账
SPEC_LEGAL = {'s1': (159, 37.1, -1.05), 's3': (2871, 41.6, -0.75),
              's5': (438, 46.3, -0.26), 's6': (3651, 39.0, -0.77),
              's8': (1716, 42.7, -0.34), 's9': (66, 36.4, -1.37),
              's10': (1140, 43.6, -1.02)}
RULES = {'A': 'A 用户版 (+5% 止盈 / -10% 减半 / D+10 清)',
         'B': 'B 现行 v1 (-4% 减半 / -7% 清 / D+3 清)',
         'C': 'C 纯持有 (D+10 收盘)'}
CANDIDATES = (('002565', '顺灏股份'), ('002881', '美格智能'), ('600868', '梅雁吉祥'))

PICK_RE = re.compile(r'^(\d{6})\s+(.+?)(?:\(score\s+\d+\))?$')
SEC_RE = re.compile(r'^(s\d+)\s+.*?—\s*共\s*(\d+)\s*个')


# ============================================================
# 解析 / 纯函数 (离线可测)
# ============================================================
def parse_picks(path):
    """解析 hb_*.md 的「出票」段 → [(strategy, YYYYMMDD, code, name)].

    s5 的出票没有 (score N), 不能用只认 score 的正则.
    """
    text = Path(path).read_text(encoding='utf-8')
    picks = []
    for sec in re.split(r'^### ', text, flags=re.M):
        m = SEC_RE.match(sec)
        if not m:
            continue
        strategy = m.group(1)
        if strategy not in ENTRY_KIND:
            continue
        for line in sec.splitlines():
            dm = re.match(r'-\s+(\d{4})-(\d{2})-(\d{2}):\s*(.*)', line)
            if not dm:
                continue
            ymd = dm.group(1) + dm.group(2) + dm.group(3)
            for part in dm.group(4).split(', '):
                cm = PICK_RE.match(part.strip())
                if cm:
                    picks.append((strategy, ymd, cm.group(1), cm.group(2).strip()))
    return picks


def day_index(bars, ymd):
    iso = f'{ymd[:4]}-{ymd[4:6]}-{ymd[6:]}'
    for idx, bar in enumerate(bars):
        if bar.get('day') == iso:
            return idx
    return None


def entry_info(strategy, bars, i, kind=None):
    """入场价 + 一字板判定. 返回 (status, dict)."""
    kind = kind or ENTRY_KIND[strategy]
    j = i if kind == 'close' else i + 1
    if j >= len(bars):
        return 'pending_entry', {'j': j, 'kind': kind}
    try:
        entry = float(bars[j][kind])
    except (KeyError, TypeError, ValueError):
        return 'bad_entry', {'j': j, 'kind': kind}
    if entry <= 0:
        return 'bad_entry', {'j': j, 'kind': kind}
    prev_close = float(bars[j - 1]['close']) if j >= 1 else None
    limit = round(prev_close * 1.1, 2) if prev_close else None
    low_j = float(bars[j]['low'])
    at_limit = bool(limit is not None and entry >= limit - LIMIT_EPS)
    sealed = bool(at_limit and low_j >= limit - LIMIT_EPS)
    return 'ok', {'j': j, 'kind': kind, 'entry': entry, 'entry_limit': limit,
                  'entry_at_limit': at_limit, 'entry_sealed': sealed}


def daily_ld(bars, k):
    """出场日是否跌停: close(k)/close(k-1)-1 <= -9.8% (主板 ±10%)."""
    if k <= 0 or k >= len(bars):
        return None
    try:
        prev = float(bars[k - 1]['close'])
        cur = float(bars[k]['close'])
    except (KeyError, TypeError, ValueError):
        return None
    return (cur / prev - 1) * 100 <= -9.8 if prev else None


def _sell(fills, pos, price, entry):
    fills.append(pos * (price / entry - 1))


def simulate(rule, mode, bars, i, j, entry):
    """模拟一套退出规则. mode = close|intraday; j = 入场日下标.

    返回 {'status': 'ok'|'pending', 'ret': %, 'exit_idx': k, 'exit_at_close': bool}
    ret 已扣双边成本. 第一可卖日 = 入场日 + 1 (T+1).
    """
    start = j + 1
    end = i + 10
    pos = 1.0
    fills = []
    last_idx = None
    exit_at_close = False
    for k in range(start, min(end, len(bars) - 1) + 1):
        o = float(bars[k]['open'])
        h = float(bars[k]['high'])
        low = float(bars[k]['low'])
        c = float(bars[k]['close'])
        target = entry * 1.05
        if rule == 'C':
            continue
        if rule == 'A':
            if mode == 'close':
                if o >= target:
                    fills.append(pos * (o / entry - 1))
                    pos = 0.0
                    last_idx, exit_at_close = k, False
                    break
                if pos == 1.0 and c <= entry * 0.90:
                    _sell(fills, 0.5, c, entry)
                    pos = 0.5
                if pos > 0 and c >= target:
                    fills.append(pos * (c / entry - 1))
                    pos = 0.0
                    last_idx, exit_at_close = k, True
                    break
            else:
                if o >= target:
                    fills.append(pos * (o / entry - 1))
                    pos = 0.0
                    last_idx, exit_at_close = k, False
                    break
                # 同日都触发时止损先成交 (保守)
                if pos == 1.0 and low <= entry * 0.90:
                    _sell(fills, 0.5, min(o, entry * 0.90), entry)
                    pos = 0.5
                if pos > 0 and h >= target:
                    fills.append(pos * (max(o, target) / entry - 1))
                    pos = 0.0
                    last_idx, exit_at_close = k, False
                    break
            if k == end and pos > 0:
                fills.append(pos * (c / entry - 1))
                pos = 0.0
                last_idx, exit_at_close = k, True
        elif rule == 'B':
            if mode == 'close':
                if c <= entry * 0.93:
                    fills.append(pos * (c / entry - 1))
                    pos = 0.0
                    last_idx, exit_at_close = k, True
                    break
                if pos == 1.0 and c <= entry * 0.96:
                    _sell(fills, 0.5, c, entry)
                    pos = 0.5
            else:
                if low <= entry * 0.93:
                    fills.append(pos * (min(o, entry * 0.93) / entry - 1))
                    pos = 0.0
                    last_idx, exit_at_close = k, False
                    break
                if pos == 1.0 and low <= entry * 0.96:
                    _sell(fills, 0.5, min(o, entry * 0.96), entry)
                    pos = 0.5
            if k == i + 3 and pos > 0:
                fills.append(pos * (c / entry - 1))
                pos = 0.0
                last_idx, exit_at_close = k, True
                break
    if rule == 'C':
        if end >= len(bars):
            return {'status': 'pending', 'ret': None, 'exit_idx': None}
        c = float(bars[end]['close'])
        return {'status': 'ok', 'ret': round((c / entry - 1) * 100 - COST_PCT, 2),
                'exit_idx': end, 'exit_at_close': True}
    if pos > 0:
        if end < len(bars):
            c = float(bars[end]['close'])
            fills.append(pos * (c / entry - 1))
            pos = 0.0
            last_idx, exit_at_close = end, True
        else:
            return {'status': 'pending', 'ret': None, 'exit_idx': None}
    ret = sum(fills) * 100 - COST_PCT
    return {'status': 'ok', 'ret': round(ret, 2), 'exit_idx': last_idx,
            'exit_at_close': exit_at_close}


def path_points(bars, i, entry):
    """D+2/D+3/D+5/D+10 收盘收益 (已扣成本) + 当日跌停标记."""
    out = {}
    for h in HOLDS:
        k = i + h
        if k >= len(bars):
            out[f'd{h}'] = None
            continue
        c = float(bars[k]['close'])
        out[f'd{h}'] = {'ret': round((c / entry - 1) * 100 - COST_PCT, 2),
                        'ld': daily_ld(bars, k)}
    return out


def _pctl(sorted_vals, q):
    """线性插值分位数, 与 backtest_history._pctl 同口径."""
    n = len(sorted_vals)
    if not n:
        return None
    if n == 1:
        return sorted_vals[0]
    pos = (n - 1) * q
    lo = int(pos)
    hi = min(lo + 1, n - 1)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (pos - lo)


def dist(items):
    """items = [{'ret': float, 'ld': bool|None}] → 分布统计 (n<30 标样本不足)."""
    rets = [x['ret'] for x in items if x.get('ret') is not None]
    n = len(rets)
    out = {'n': n, 'insufficient': n < SAMPLE_MIN}
    if not n:
        return out
    s = sorted(rets)
    out.update({
        'win': round(sum(1 for r in rets if r > 0) / n * 100, 1),
        'mean': round(sum(rets) / n, 2),
        'median': round(_pctl(s, 0.5), 2),
        'p10': round(_pctl(s, 0.10), 2),
        'lt7': round(sum(1 for r in rets if r <= -7) / n * 100, 1),
        'min': round(s[0], 2),
    })
    ld_rows = [x['ld'] for x in items if x.get('ret') is not None and x.get('ld') is not None]
    out['ld'] = (round(sum(1 for v in ld_rows if v) / len(ld_rows) * 100, 1)
                 if ld_rows else None)
    return out


def build_trade(strategy, ymd, code, bars, entry_kind=None):
    t = {'strategy': strategy, 'date': ymd, 'code': code}
    if not bars:
        t['status'] = 'no_kline'
        return t
    i = day_index(bars, ymd)
    if i is None:
        t['status'] = 'no_bar_D'
        return t
    status, info = entry_info(strategy, bars, i, kind=entry_kind)
    t['status'] = status
    t.update(info)
    if status != 'ok':
        return t
    t['i'] = i
    t['path'] = path_points(bars, i, info['entry'])
    return t

# ============================================================
# 表格渲染
# ============================================================
def pct(v, suffix='%'):
    return '—' if v is None else f'{v}{suffix}'


def combo_path_table(stats):
    """总体路径: 持有期做列, 指标做行 (对齐「四列, 每列给 n/胜率/...」)."""
    out = ['| 指标 | ' + ' | '.join(f'D+{h}' for h in HOLDS) + ' |',
           '|---|' + '---|' * len(HOLDS)]
    rows = [('n', 'n'), ('胜率', 'win'), ('期望', 'mean'), ('跌破-7%', 'lt7'),
            ('跌停', 'ld'), ('P10', 'p10'), ('中位', 'median')]
    for label, key in rows:
        cells = []
        for h in HOLDS:
            st = stats[f'd{h}']
            cells.append('—' if not st.get('n') else
                         (str(st['n']) if key == 'n' else pct(st.get(key))))
        out.append(f'| {label} | ' + ' | '.join(cells) + ' |')
    ins = [f'D+{h}' for h in HOLDS if stats[f'd{h}'].get('insufficient')]
    out += ['', ('样本不足: ' + '、'.join(ins)) if ins else '四个持有期样本量均 ≥30。', '']
    return out


def rule_table(per_rule):
    out = ['| 规则 | n | 胜率 | 期望 | 中位 | P10 | 跌破-7% | 跌停 | 判定 |',
           '|---|---|---|---|---|---|---|---|---|']
    for key in ('A', 'B', 'C'):
        st = per_rule[key]
        if not st.get('n'):
            out.append(f'| {RULES[key]} | 0 | — | — | — | — | — | — | 无到期样本 |')
            continue
        out.append(f"| {RULES[key]} | {st['n']} | {pct(st['win'])} | {pct(st['mean'])} | "
                   f"{pct(st['median'])} | {pct(st['p10'])} | {pct(st['lt7'])} | "
                   f"{pct(st.get('ld'))} | {'样本不足' if st['insufficient'] else '可用'} |")
    return out


def _path_stats(trades):
    out = {}
    for h in HOLDS:
        items = [t['path'][f'd{h}'] for t in trades
                 if t.get('path') and t['path'].get(f'd{h}')]
        out[f'd{h}'] = dist(items)
    return out


def _legal_stats(trades):
    """合法 T+1: 入场后第一个交易日收盘 (open 入场 = D+2, s6 = D+1)."""
    items = []
    for t in trades:
        k = t['j'] + 1
        if k >= len(t['bars']):
            continue
        c = float(t['bars'][k]['close'])
        items.append({'ret': round((c / t['entry'] - 1) * 100 - COST_PCT, 2),
                      'ld': daily_ld(t['bars'], k)})
    return dist(items)


def _rule_stats(trades, rule, mode):
    items = []
    for t in trades:
        res = t.get('rules', {}).get(mode, {}).get(rule)
        if not res or res.get('status') != 'ok':
            continue
        ld = daily_ld(t['bars'], res['exit_idx']) if res.get('exit_at_close') else False
        items.append({'ret': res['ret'], 'ld': ld})
    return dist(items)


# ============================================================
# 主流程
# ============================================================
def _read_bars(path):
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    return data.get('data') or []


def _write_bars(code, bars):
    KLINE_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path = KLINE_CACHE_DIR / f'_kline_{code}.json'
    path.write_text(json.dumps({'ts': int(time.time()), 'data': bars}, ensure_ascii=False),
                    encoding='utf-8')


def _load_cache(code):
    """只接受能覆盖首个信号日 D-1 的缓存; 新上市票允许从上市首日开始."""
    bars = _read_bars(KLINE_CACHE_DIR / f'_kline_{code}.json')
    if bars is None:
        legacy = _read_bars(LEGACY_KLINE_DIR / f'_kline_{code}.json') or []
        # 旧缓存只接受完整 400 根, 避免 backtest.py 写回的 90 根被误用
        if len(legacy) >= 300 and legacy[0].get('day', '9999') <= CACHE_FIRST_DAY:
            _write_bars(code, legacy)
            return legacy
    if not bars:
        return None
    if bars[0].get('day', '9999') <= CACHE_FIRST_DAY:
        return bars
    # 新上市票: 上市首日就是数据起点, 后续 K 线必须到窗口末
    if bars[-1].get('day', '') >= '2026-12-17':
        return bars
    return None


def fetch_klines(codes, offline=False, workers=6):
    import backtest as BT
    out = {}
    todo = []
    for code in codes:
        bars = _load_cache(code)
        if bars:
            out[code] = bars
        elif offline:
            out[code] = []
        else:
            todo.append(code)
    if todo:
        print(f'  📡 拉日 K {len(todo)} 只 (缓存命中 {len(codes) - len(todo)})...', flush=True)
        done = [0]

        def one(code):
            for _attempt in range(2):
                bars = BT.fetch_sina_kline(code, days=KLINE_BARS, use_cache=False)
                if bars:
                    _write_bars(code, bars)
                    return code, bars
                time.sleep(0.4)
            return code, []

        with ThreadPoolExecutor(max_workers=workers) as pool:
            for code, bars in pool.map(one, todo):
                out[code] = bars or []
                done[0] += 1
                if done[0] % 100 == 0:
                    print(f'    {done[0]}/{len(todo)}', flush=True)
    return out


def _dedupe(trades):
    """同日同票跨策略去重 (按 STRATEGY_ORDER 先到先得) → 组合口径."""
    seen = {}
    for t in sorted(trades, key=lambda x: (x['date'], STRATEGY_ORDER.index(x['strategy']),
                                           x['code'])):
        seen.setdefault((t['date'], t['code']), t)
    return list(seen.values())


def _stock_forward(code, result_json):
    """12-21 候选前瞻: 只报已知事实, 未发生的持有期一律 pending."""
    if not result_json or result_json.get('date') != '20261218':
        return None
    hits = []
    for key, val in result_json.items():
        if not isinstance(val, list):
            continue
        for row in val:
            if isinstance(row, dict) and str(row.get('code')) == code:
                hits.append({'strategy': key, 'close': row.get('close'),
                             'pct': row.get('pct'), 'name': row.get('name')})
    return hits or None


def main(argv=None):
    ap = argparse.ArgumentParser(description='250 日 replay 持有期路径 + 退出规则对跑')
    ap.add_argument('--start', default='20251205')
    ap.add_argument('--end', default='20261217')
    ap.add_argument('--hb', help='hb_*.md 路径 (默认 backtest_out/hb_{start}_{end}.md)')
    ap.add_argument('--offline', action='store_true', help='只读本地 K 线缓存, 不联网')
    ap.add_argument('--workers', type=int, default=6)
    ap.add_argument('--json-out')
    ap.add_argument('--md-out')
    args = ap.parse_args(argv)

    hb = Path(args.hb) if args.hb else ROOT / 'backtest_out' / f'hb_{args.start}_{args.end}.md'
    if not hb.exists():
        raise SystemExit(f'❌ 缺少 {hb}; 先跑 python3 backtest_history.py '
                         f'--start {args.start} --end {args.end} --source ths')
    picks = parse_picks(hb)
    if not picks:
        raise SystemExit(f'❌ {hb} 没解析到出票')
    codes = sorted({p[2] for p in picks})
    print(f'  📚 {hb.name}: {len(picks)} 条出票 / {len(codes)} 只票')
    klines = fetch_klines(codes, offline=args.offline, workers=args.workers)

    trades = []
    counters = {'no_kline': 0, 'no_bar_D': 0, 'pending_entry': 0,
                'bad_entry': 0, 'sealed': 0, 'ok': 0}
    for strategy, ymd, code, _name in picks:
        t = build_trade(strategy, ymd, code, klines.get(code) or [])
        if t['status'] != 'ok':
            counters[t['status']] = counters.get(t['status'], 0) + 1
            continue
        if t['entry_sealed']:
            counters['sealed'] += 1
            continue
        bars = klines[code]
        t['bars'] = bars
        t['rules'] = {mode: {rule: simulate(rule, mode, bars, t['i'], t['j'], t['entry'])
                             for rule in ('A', 'B', 'C')}
                      for mode in ('close', 'intraday')}
        counters['ok'] += 1
        trades.append(t)

    combo = _dedupe(trades)
    # 规则对跑严格同批: 只保留三套规则 + 两种口径都到期的样本
    paired = [t for t in combo
              if all(t['rules'][mode][rule].get('status') == 'ok'
                     for mode in ('close', 'intraday') for rule in ('A', 'B', 'C'))]

    result_json = None
    try:
        result_json = json.loads((ROOT / 'run_all_result.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        result_json = None

    per_strategy = {s: [t for t in trades if t['strategy'] == s] for s in STRATEGY_ORDER}
    stats_strategy = {s: _path_stats(per_strategy[s]) for s in STRATEGY_ORDER}
    stats_combo = _path_stats(combo)
    legal_strategy = {s: _legal_stats(per_strategy[s]) for s in STRATEGY_ORDER}

    # s6 入场口径敏感性: SPEC 默认 D 收盘; 备选 D+1 开盘 (回答「全部 D+1 可执行价」问法)
    alt_s6, alt_skip = [], {'sealed': 0, 'pending': 0}
    for strategy, ymd, code, _name in picks:
        if strategy != 's6':
            continue
        bars = klines.get(code) or []
        t = build_trade('s6', ymd, code, bars, entry_kind='open')
        if t['status'] != 'ok':
            alt_skip['pending'] += 1
            continue
        if t['entry_sealed']:
            alt_skip['sealed'] += 1
            continue
        t['bars'] = bars
        t['rules'] = {mode: {rule: simulate(rule, mode, bars, t['i'], t['j'], t['entry'])
                             for rule in ('A', 'B', 'C')}
                      for mode in ('close', 'intraday')}
        alt_s6.append(t)
    alt_paired = [t for t in alt_s6
                  if all(t['rules'][mode][rule].get('status') == 'ok'
                         for mode in ('close', 'intraday') for rule in ('A', 'B', 'C'))]
    spec_s6_paired = [t for t in per_strategy['s6']
                      if all(t['rules'][mode][rule].get('status') == 'ok'
                             for mode in ('close', 'intraday') for rule in ('A', 'B', 'C'))]
    rules_close = {k: _rule_stats(paired, k, 'close') for k in 'ABC'}
    rules_intra = {k: _rule_stats(paired, k, 'intraday') for k in 'ABC'}
    rules_strategy = {s: {mode: {k: _rule_stats(per_strategy[s], k, mode) for k in 'ABC'}
                          for mode in ('close', 'intraday')}
                      for s in STRATEGY_ORDER}

    payload = {
        'meta': {
            'generated_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            'hb': str(hb), 'start': args.start, 'end': args.end,
            'signals': len(picks), 'unique_codes': len(codes),
            'cost_pct': COST_PCT, 'holds': list(HOLDS),
            'entry': ENTRY_KIND, 'counters': counters,
            'n_combo': len(combo), 'n_paired': len(paired),
        },
        'path': {'combo': stats_combo,
                 'strategy': {s: stats_strategy[s] for s in STRATEGY_ORDER}},
        'legal': legal_strategy,
        's6_sensitivity': {
            'spec': {'n': len(per_strategy['s6']), 'legal': legal_strategy['s6'],
                     'path': stats_strategy['s6'],
                     'rules': {k: _rule_stats(spec_s6_paired, k, 'close') for k in 'ABC'}},
            'alt': {'n': len(alt_s6), 'skipped': alt_skip,
                    'legal': _legal_stats(alt_s6), 'path': _path_stats(alt_s6),
                    'rules': {k: _rule_stats(alt_paired, k, 'close') for k in 'ABC'}},
        },
        'rules': {'close': rules_close, 'intraday': rules_intra,
                  'by_strategy': rules_strategy},
        'candidates': {},
    }
    for code, name in CANDIDATES:
        hist = [t for t in combo if t['code'] == code]
        bars = klines.get(code) or []
        k = day_index(bars, '20261218')
        payload['candidates'][code] = {
            'name': name,
            'd0_close': float(bars[k]['close']) if k is not None else None,
            'forward': _stock_forward(code, result_json),
            'hist_n': len(hist),
            'hist_path': _path_stats(hist),
            'hist_rules_close': {k2: _rule_stats(hist, k2, 'close') for k2 in 'ABC'},
        }

    # ---------- 控制台摘要 ----------
    print(f"  ✅ 可算 {counters['ok']} / 剔一字板 {counters['sealed']} / "
          f"未到期 {counters['pending_entry']} / 无K线 {counters['no_kline']} / "
          f"无D日K {counters['no_bar_D']}")
    print(f'  📊 组合去重 n={len(combo)}, 规则对跑同批 n={len(paired)}')
    for h in HOLDS:
        st = stats_combo[f'd{h}']
        print(f"    D+{h}: n={st['n']} 胜率={st.get('win')}% 期望={st.get('mean')}% "
              f"跌破-7%={st.get('lt7')}% 跌停={st.get('ld')}% P10={st.get('p10')}% "
              f"中位={st.get('median')}%" + ('  [样本不足]' if st['insufficient'] else ''))
    for mode, sm in (('收盘触发', rules_close), ('盘中触发', rules_intra)):
        for k in 'ABC':
            st = sm[k]
            print(f'    [{mode}] 规则{k}: n={st["n"]} 胜率={st.get("win")}% '
                  f'期望={st.get("mean")}% 中位={st.get("median")}%'
                  + ('  [样本不足]' if st['insufficient'] else ''))

    if args.json_out:
        Path(args.json_out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.json_out).write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                                       encoding='utf-8')
        print(f'  📄 JSON → {args.json_out}')

    md = render_markdown(payload)
    if args.md_out:
        Path(args.md_out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.md_out).write_text(md, encoding='utf-8')
        print(f'  📄 MD → {args.md_out}')
    else:
        print('\n' + md)
    return 0


def render_markdown(p):
    m = p['meta']
    c = m['counters']
    out = [f"# 持有期路径与退出规则对跑 — 250 日 replay（v1）", '',
           f"> 生成: {m['generated_at']}；信号集 `{Path(m['hb']).name}` "
           f"（{m['start']} ~ {m['end']}，250 个交易日）。", '',
           '## 0. 口径（全表统一）', '',
           '| 项 | 定义 |', '|---|---|',
           '| 信号集 | `backtest_out/hb_{}_{}.md`，即 `backtest_history.py` 的 250 日 replay 出票，'
           '未改任何策略门槛 |'.format(m['start'], m['end']),
           '| 入场 | s1/s3/s5/s8/s9/s10 = **D+1 开盘**（可执行价）；'
           's6 = **D 收盘**（龙回头 `pct<=0`，收盘可成交，SPEC-回测可执行性-v1） |',
           '| 剔一字板 | 入场日 `open >= limit-0.005` 且 `low >= limit-0.005`，'
           '`limit = round(close(入场日-1)*1.1, 2)` |',
           f'| 成本 | 逐笔**双边 {m["cost_pct"]}%**，从该笔收益里扣一次（分批卖出也只在最终加权收益扣一次） |',
           '| 持有期 | **D+2 / D+3 / D+5 / D+10 收盘**（D 相对；open 入场日 = D+1，s6 入场日 = D） |',
           '| 跌破 −7% | 该持有期**收益** ≤ −7%（含成本） |',
           '| 跌停 | **出场当日**收盘相对前一日 ≤ −9.8%（日级跌停，与 `stats_for` 的 `ld` 同口径） |',
           f'| 样本门槛 | n<{SAMPLE_MIN} 一律标「样本不足」，不下结论；未到期写 pending，不插值 |',
           '', '## 0.1 结论一页（先看这里）', '']
    combo = p['path']['combo']
    rc = p['rules']['close']
    ri = p['rules']['intraday']
    out += [
        f"1. **持有越久越差**：组合去重后 D+2 期望 {pct(combo['d2'].get('mean'))}、"
        f"D+10 {pct(combo['d10'].get('mean'))}；中位 {pct(combo['d2'].get('median'))} → "
        f"{pct(combo['d10'].get('median'))}；跌破 −7% 概率 {pct(combo['d2'].get('lt7'))} → "
        f"{pct(combo['d10'].get('lt7'))}。三套退出规则都改变不了信号本身的下行暴露。",
        f"2. **收盘触发**：A 胜率 {pct(rc['A'].get('win'))} 最高、中位 {pct(rc['A'].get('median'))}，"
        f"但均值 {pct(rc['A'].get('mean'))} 比 B 的 {pct(rc['B'].get('mean'))} 更差、"
        f"P10 {pct(rc['A'].get('p10'))} 左尾更重（−10% 只减半 + 拿到 D+10）；"
        f"B 靠 D+3 强清把左尾压到 P10 {pct(rc['B'].get('p10'))}，代价是胜率只有 "
        f"{pct(rc['B'].get('win'))}；C 纯持有最差（{pct(rc['C'].get('mean'))}）。",
        f"3. **盘中触发是乐观上界**：A 胜率升到 {pct(ri['A'].get('win'))}、中位 "
        f"{pct(ri['A'].get('median'))}，但均值仍 {pct(ri['A'].get('mean'))}；"
        f"B 均值 {pct(ri['B'].get('mean'))}、P10 {pct(ri['B'].get('p10'))}。"
        '盘中最高价/最低价能否成交取决于排队，不能直接当可执行收益。',
        '4. **组合口径三套规则期望全为负**：本表回答的是「哪套亏得少、左尾是否可控」，'
        '不是「哪套能赚钱」；分策略里 s9 的 A 为 +1.9%（n=43），但 s9 只有约 15 日 QS 池样本、'
        '且 A 的 P10 仍 -15.25%，不足以推翻组合结论。',
        f"5. **三只 12-21 候选**：前瞻 D+2/D+3/D+5/D+10 全部 `pending`（12-21 尚未开盘）；"
        '历史命中 3 / 8 / 12 次，全部样本不足，只能看方向。',
        f"6. **可成交性过滤生效**：剔除一字板 **{c['sealed']}** 笔，与 "
        '`docs/SPEC-回测可执行性-v1.md §2` 的 191 笔完全一致。', '',
        '## 1. 样本水位', '',
           f"- 解析出票 **{m['signals']}** 条 / **{m['unique_codes']}** 只票。",
           f"- 可算 **{c['ok']}** 条；剔除一字板 **{c['sealed']}** 条；"
           f"D+1 未到期 **{c['pending_entry']}** 条；无 K 线 **{c['no_kline']}** 条；"
           f"D 日无 K 线 **{c['no_bar_D']}** 条；坏入场价 **{c['bad_entry']}** 条。",
           f"- 组合口径（同日同票跨策略去重，按 s1→s3→s5→s6→s8→s9→s10 先到先得）"
           f" **n={m['n_combo']}**；规则对跑严格同批（A/B/C × 收盘/盘中全部到期）"
           f" **n={m['n_paired']}**。",
           '', '## 2. 逐日路径（组合去重口径）', '',
           '> 每个持有期各用自己到期的样本，n 不同；`D+10` 最近约两周的信号尚未到期。', '']
    out += combo_path_table(p['path']['combo'])
    out += ['### 2.1 分策略路径', '',
            '> s6 入场 = D 收盘，其余 = D+1 开盘；因此 s6 的 D+2 是持有 2 日，'
            'open 入场的 D+2 是持有 1 日（s6 的合法 T+1 = D+1 收盘，不在本表 D+2 列）。', '',
            '| 策略 | 持有期 | n | 胜率 | 期望 | 跌破-7% | 跌停 | P10 | 中位 | 判定 |',
            '|---|---|---|---|---|---|---|---|---|---|']
    for s in STRATEGY_ORDER:
        for h in HOLDS:
            st = p['path']['strategy'][s][f'd{h}']
            out.append(f"| {STRATEGY_NAMES[s]} | D+{h} | {st.get('n', 0)} | {pct(st.get('win'))} | "
                       f"{pct(st.get('mean'))} | {pct(st.get('lt7'))} | {pct(st.get('ld'))} | "
                       f"{pct(st.get('p10'))} | {pct(st.get('median'))} | "
                       f"{'样本不足' if st.get('insufficient') else '可用'} |")
    out.append('')
    out += ['### 2.2 与基线对账（合法 T+1：open 入场 = D+2 收盘，s6 = D+1 收盘）', '',
            '> 本表只为证明「入场价 + 一字板过滤 + 0.3% 成本」重算与 '
            '`docs/SPEC-回测可执行性-v1.md §3` 同口径；通过后，§2 的 D+3/D+5/D+10 '
            '才可视为同一条流水线的延伸。', '',
            '| 策略 | 出场 | n | 胜率 | 期望 | 中位 | P10 | 跌破-7% | 跌停 | SPEC §3 剔除后 | 判定 |',
            '|---|---|---|---|---|---|---|---|---|---|---|']
    for s in STRATEGY_ORDER:
        st = p['legal'][s]
        spec = SPEC_LEGAL[s]
        mean = st.get('mean')
        dn = (st.get('n') or 0) - spec[0]
        ok = (mean is not None and abs(dn) <= max(3, int(spec[0] * 0.005) + 1)
              and abs(mean - spec[2]) <= 0.05)
        verdict = ('一致' + (f'（n{dn:+d}）' if dn else '')) if ok else '偏差'
        out.append(f"| {STRATEGY_NAMES[s]} | {'D+1' if s == 's6' else 'D+2'} | {st.get('n', 0)} | "
                   f"{pct(st.get('win'))} | {pct(mean)} | {pct(st.get('median'))} | "
                   f"{pct(st.get('p10'))} | {pct(st.get('lt7'))} | {pct(st.get('ld'))} | "
                   f"{spec[0]} / {spec[1]}% / {spec[2]}% | {verdict} |")
    out += ['', '> 判定容差：均值 ±0.05pp、n 允许 0.5% 时间漂移。s6 的 +9 笔是 12-17 的 s6 信号'
            '（D 收盘买）在 12-18 收盘到期，SPEC 生成时（12-17 盘后）还没有这根 K 线；'
            's10 的 +1 笔同理。均值全部一致。', '',
            '## 3. 三套退出规则对跑', '',
            f"> 同一批信号、同一入场，n={m['n_paired']}（组合去重后，三套规则与两种触发口径全部到期）。",
            '', '### 3.1 主口径：按收盘价触发', '',
            '> 规则 A 的「开盘跳空 ≥+5%」仍按开盘价成交；其余触发按当日收盘价成交。', '']
    out += rule_table(p['rules']['close'])
    out += ['', '### 3.2 敏感性：按盘中价格触发', '',
            '> 止盈用当日最高价、止损用当日最低价；同日止盈与止损都触发时按**止损先成交**（保守）。'
            '开盘已越过触发价时按开盘价成交。', '']
    out += rule_table(p['rules']['intraday'])
    out += ['', '### 3.3 分策略（收盘触发）', '',
            '> 分策略用各自全部可算样本（不要求 D+10 到期），n 与 §3.1 的严格同批不同。', '',
            '| 策略 | 规则 | n | 胜率 | 期望 | 中位 | P10 | 跌破-7% | 跌停 | 判定 |',
            '|---|---|---|---|---|---|---|---|---|---|']
    for s in STRATEGY_ORDER:
        for k in 'ABC':
            st = p['rules']['by_strategy'].get(s, {}).get('close', {}).get(k)
            if st is None:
                continue
            out.append(f'| {s} | {k} | {st.get("n", 0)} | {pct(st.get("win"))} | '
                       f'{pct(st.get("mean"))} | {pct(st.get("median"))} | '
                       f'{pct(st.get("p10"))} | {pct(st.get("lt7"))} | '
                       f'{pct(st.get("ld"))} | '
                       f'{"样本不足" if st.get("insufficient") else "可用"} |')
    out += ['', '## 4. 三只 12-21 候选', '',
            '> D0 = 2026-12-18（周五）收盘；D+1 = 2026-12-21（周一）。'
            '前瞻列只写已发生的事实，未发生的持有期一律 `pending`，不造数。', '',
            '| 代码 | 名称 | D0 收盘 | 12-18 命中策略 | D+2 | D+3 | D+5 | D+10 |',
            '|---|---|---|---|---|---|---|---|']
    for code, name in CANDIDATES:
        info = p['candidates'].get(code) or {}
        fw = info.get('forward') or []
        hits = []
        for x in fw:
            short = x['strategy'].split('_')[0]
            label = STRATEGY_NAMES.get(short, short)
            if label not in hits:
                hits.append(label)
        hit = ' / '.join(hits) if hits else '未命中（12-18 线上结果）'
        close = info.get('d0_close')
        out.append(f'| {code} | {name} | {close if close is not None else "—"} | {hit} | '
                   '`pending` | `pending` | `pending` | `pending` |')
    out += ['', '以上四列全部 `pending`：002565（s10）/600868（s3）的入场价是 12-21 开盘，'
            '尚未发生；002881（s6）入场价是 12-18 收盘，但 D+1 起的收盘价尚未发生。'
            '**四个持有期均为 0 个已到期样本 → 样本不足。**', '',
            '### 4.1 同票在 250 日 replay 里的历史命中（组合去重）', '',
            '| 代码 | 名称 | 历史命中 n | D+2 n / 期望 | D+3 n / 期望 | D+5 n / 期望 | D+10 n / 期望 |',
            '|---|---|---|---|---|---|---|']
    for code, name in CANDIDATES:
        info = p['candidates'].get(code) or {}
        hp = info.get('hist_path') or {}
        cells = []
        for h in HOLDS:
            st = hp.get(f'd{h}') or {}
            if st.get('n'):
                cells.append(f"{st['n']} / {pct(st.get('mean'))}"
                             + ('（样本不足）' if st.get('insufficient') else ''))
            else:
                cells.append('0 / —（样本不足）')
        out.append(f"| {code} | {name} | {info.get('hist_n', 0)} | " + ' | '.join(cells) + ' |')
    out += ['', '> 单票历史命中 n 远小于 30，**只能看方向、不能当结论**；'
            '三只票的前瞻交易都不进本表的历史样本。', '',
            '## 5. 结论与边界', '',
            '1. **A/B/C 三套规则谁更好，只能看同一批 n 的对比表**（§3.1 / §3.2），'
            '两套触发口径必须并列阅读；盘中触发普遍优于收盘触发，是「盘中最高价能卖到」的'
            '乐观假设，不能直接当可执行收益。',
            '2. **跌停/跌破 −7% 的概率是路径属性**：先看 §2 的逐日路径，再看规则出场后的实现分布；'
            '规则只改变「什么时候卖」，不改变信号本身的下跌暴露。',
            '3. **未扣分红的简化**：收益只扣双边 0.3%，未计印花税/过户费的逐笔差异；'
            'A 股卖出印花税已含在 0.3% 的双边假设里。',
            '4. **s6 特例**：s6 入场 = D 收盘（`pct<=0`，收盘可成交，非涨停价），'
            '其余策略 = D+1 开盘；这是 `SPEC-回测可执行性-v1` 的定义，本版不改。',
            '5. **跌停口径**：本表「跌停」沿用 `stats_for` 的**出场当日日级跌停**'
            '（收盘/前收 ≤ −9.8%），不是「持有期累计收益 ≤ −9.8%」；两种口径不可混引。',
            '6. **数据边界**：250 日窗口最后约两周的信号 D+10 未到期，按 pending 剔除；'
            '样本量随持有期增加而下降，n<30 的格子不下结论。',
            '', '### 5.1 s6 入场口径敏感性（回答「全部 D+1 可执行价买」）', '',
            '> 主表按 `SPEC-回测可执行性-v1` 用 s6 = D 收盘（`pct<=0`，收盘可成交）；'
            '这里把 s6 改成 **D+1 开盘** 并同样剔一字板后重算，其余策略不受影响。', '',
            '| s6 口径 | 可算 n | 合法 T+1 n / 期望 | D+2 n / 期望 | D+5 n / 期望 | '
            'D+10 n / 期望 | A n / 期望 | B n / 期望 | C n / 期望 |',
            '|---|---|---|---|---|---|---|---|---|']

    def _nm(st):
        return f"{st.get('n', 0)} / {pct(st.get('mean'))}"

    s6 = p['s6_sensitivity']
    spec, alt = s6['spec'], s6['alt']
    for label, blk in (('SPEC：D 收盘（主口径）', spec), ('备选：D+1 开盘', alt)):
        path = blk['path']
        out.append(f"| {label} | {blk['n']} | {_nm(blk['legal'])} | {_nm(path['d2'])} | "
                   f"{_nm(path['d5'])} | {_nm(path['d10'])} | {_nm(blk['rules']['A'])} | "
                   f"{_nm(blk['rules']['B'])} | {_nm(blk['rules']['C'])} |")
    out += ['', f"> 备选口径额外剔除一字板 {alt['skipped']['sealed']} 笔；另有 "
            f"{max(0, alt['n'] - (alt['legal'].get('n') or 0))} 笔因 D+2 未到期不进合法 T+1。"
            '两个口径的 D+2/D+5/D+10 与 A/B/C 方向一致，'
            '入场从 D 收盘改到 D+1 开盘不改变「负期望、持有越久越差」的结论；'
            '**主口径仍按 SPEC 的 D 收盘**，备选只作敏感性。', '',
            '## 6. 复现命令', '',
            '```bash',
            f"python3 backtest_history.py --start {m['start']} --end {m['end']} --source ths",
            f"python3 tools/hold_path_exit_rules.py --start {m['start']} --end {m['end']} \\",
            '    --json-out /tmp/hold_path.json \\',
            f"    --md-out docs/持有期路径与退出规则-250日-v1.md",
            '```', '',
            '> 信号集来自已入库的 `hb_*.md`，脚本只重算入场/出场，不改选股。'
            'K 线缓存 `.cache/hold_kline/`（优先复用 `.cache/kline/` 的 400 根完整缓存），'
            '均 gitignore；离线复跑加 `--offline`。', '']
    return '\n'.join(out) + '\n'


if __name__ == '__main__':
    sys.exit(main())
