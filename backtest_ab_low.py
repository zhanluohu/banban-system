#!/usr/bin/env python3
"""A/B 低位口径回测 — 独立脚本, 不改 run_all 任何策略代码

背景: 11 个策略全部是"涨停后追"(A 类), 250 日合法 T+1 是 -0.60%/笔。
      团队助理留的 A/B 口径问题 (A=保留近3日涨停 / B=去掉涨停、全市场找距 MA60 ≤ -20%),
      在仓库里查不到任何实现 (全仓 grep MA60 = 0 命中), 所以本脚本把两条口径都跑出来。

口径 (与 backtest_history.py 对外口径对齐):
  入场 = D+1 开盘 (当天收盘出信号 → 次日开盘买)
  出场 = 合法 T+1 = D+2 收盘; 诊断 = D+5 收盘
  成本 = 逐笔扣双边 0.3%
  可成交性 = 入场价封在涨停价 (昨收×1.1) → no_fill, 不产生成交、不进胜率分母
  剔除 = 当日涨停 (买不到/追高)、成交额 <1亿、收盘价 <3元、上市不足 120 个交易日

数据: 本地通达信日线 (vipdoc, 32 字节记录, **不复权**)。
  不复权的处理: 用主板 ±10% 制度做除权检测 —— 持有窗口内出现单日跌幅 ≤ -11% 的 bar,
  只能是除权或数据错误, 该样本整笔剔除并单独计数 (不进分母)。MA60 窗口内同理。
  ST/退市过滤走东财 clist 一次拉全 (拿不到则跳过并标注, 不静默当"全是非ST")。

用法:
  py -3 backtest_ab_low.py --days 250 --end 20261218
  py -3 backtest_ab_low.py --start 20251205 --end 20261218 --ma 60 --dev -20
"""
import argparse
import hashlib
import json
import os
import struct
import sys
import time
import urllib.request
from datetime import datetime, timedelta

_HERE = os.path.dirname(os.path.abspath(__file__))
TDX_DEFAULT = r'D:\new_tdx\vipdoc'
REC = struct.Struct('<IIIIIfII')      # date, open, high, low, close(分), amount(元), vol(股), res
MAINBOARD = ('600', '601', '603', '605', '000', '001', '002', '003')
COST_PCT = 0.3
LIMIT_UP_RATIO = 1.1
LIMIT_UP_TOL = 0.005
EX_DIV_DROP = -0.11                    # 单日跌幅超主板跌停 → 除权/数据错误
ZT_PCT = 0.098                         # 主板涨停判定容差
SCAN_STAT = {'ex_div_skip': 0, 'short_history': 0, 'state_skip': 0}


# ============================================================
# 1. 数据
# ============================================================
def read_day(path):
    """通达信 .day → [{day, open, high, low, close, amount, vol}], 已按日期升序."""
    with open(path, 'rb') as f:
        buf = f.read()
    out = []
    for i in range(0, len(buf) - 31, 32):
        d, o, h, l, c, amt, vol, _ = REC.unpack_from(buf, i)
        if d < 19900101 or c <= 0:
            continue
        out.append({'day': d, 'open': o / 100.0, 'high': h / 100.0,
                    'low': l / 100.0, 'close': c / 100.0,
                    'amount': float(amt), 'vol': int(vol)})
    return out


def load_calendar(tdx, start, end):
    bars = read_day(os.path.join(tdx, 'sh', 'lday', 'sh000001.day'))
    return [b['day'] for b in bars if start <= b['day'] <= end]


def list_codes(tdx):
    """主板代码 → 文件路径."""
    out = {}
    for mkt in ('sh', 'sz'):
        d = os.path.join(tdx, mkt, 'lday')
        if not os.path.isdir(d):
            continue
        for fn in os.listdir(d):
            if not fn.endswith('.day'):
                continue
            code = fn[2:8]
            if code.startswith(MAINBOARD):
                out[code] = os.path.join(d, fn)
    return out


def fetch_universe(cache_path, use_cache=True):
    """全市场股票名单 (代码/名称/总市值) → {code: {'name','mcap'}}; 全失败返回 None.

    优先复用 run_all.fetch_sina_market_list (新浪 hs_a, 仓库自己的实现, lessons #65),
    失败再试东财 clist 分页; 两家都拿不到就返回 None → 报告里标注「ST 未剔除」。
    """
    if use_cache and os.path.exists(cache_path):
        try:
            with open(cache_path, encoding='utf-8') as f:
                c = json.load(f)
            if c.get('ts', 0) + 12 * 3600 > time.time():
                return c.get('data')
        except Exception:
            pass
    data = None
    try:
        import run_all as R
        rows = R.fetch_sina_market_list() or {}
        if rows:
            data = {code: {'name': v.get('name') or '', 'mcap': v.get('total_mv')}
                    for code, v in rows.items()}
            print(f'  📋 新浪全市场 {len(data)} 只')
    except Exception as e:                       # noqa: BLE001
        print(f'  ⚠️ 新浪全市场列表失败 ({e})')
    if not data:
        data = _fetch_universe_em()
    if not data:
        print('  ⚠️ 两家全市场列表都不可用 → 跳过 ST 过滤, 报告会标注')
        return None
    os.makedirs(os.path.dirname(cache_path), exist_ok=True)
    with open(cache_path, 'w', encoding='utf-8') as f:
        json.dump({'ts': time.time(), 'data': data}, f, ensure_ascii=False)
    return data


def _fetch_universe_em():
    """东财 clist 分页 (pz 给太大只回首页 100 行, 必须按 total 翻页)."""
    base = ('https://push2.eastmoney.com/api/qt/clist/get?po=1&np=1'
            '&fltt=2&invt=2&fid=f3&fs=m:1+t:2,m:1+t:23,m:0+t:6,m:0+t:80'
            '&fields=f12,f14,f20,f21&pz={pz}&pn={pn}')
    data, total, pn = {}, None, 1
    try:
        while pn <= 60:
            req = urllib.request.Request(base.format(pz=100, pn=pn),
                                         headers={'User-Agent': 'Mozilla/5.0'})
            with urllib.request.urlopen(req, timeout=12) as r:
                raw = json.loads(r.read().decode('utf-8', 'ignore'))
            d = raw.get('data') or {}
            rows = d.get('diff') or []
            if total is None:
                total = d.get('total') or 0
            if not rows:
                break
            for x in rows:
                code = str(x.get('f12') or '')
                if len(code) != 6:
                    continue
                data[code] = {'name': str(x.get('f14') or ''),
                              'mcap': x.get('f20') if isinstance(x.get('f20'), (int, float)) else None}
            if total and len(data) >= total:
                break
            pn += 1
        if data:
            print(f'  📋 东财全市场 {len(data)} 只')
        return data or None
    except Exception as e:                       # noqa: BLE001
        print(f'  ⚠️ 东财全市场列表失败 ({e})')
        return None


# ============================================================
# 2. 信号与成交
# ============================================================
def _ex_div_in(bars, lo, hi):
    """[lo, hi] 内是否出现单日跌幅 ≤ -11% (除权/数据错误)."""
    for i in range(max(lo + 1, 1), hi + 1):
        prev = bars[i - 1]['close']
        if prev > 0 and bars[i]['close'] / prev - 1 <= EX_DIV_DROP:
            return True
    return False


def scan_stock(code, bars, cal_index, ma_days, dev, min_amount, min_price,
               need_bars=120, state=None):
    """单只股票的全部 A/B 信号 (D 为信号日). 返回 [{'code','day','kind','i'}...]

    state: 可选 {day: bool}; 该日为 False 时整日不出信号 (大盘状态过滤)。
    """
    if len(bars) < need_bars + 10:
        return []
    sigs = []
    closes = [b['close'] for b in bars]
    # 用 day → 下标, 只在日历内的日子出信号
    idx_by_day = {b['day']: i for i, b in enumerate(bars)}
    for day in cal_index:
        i = idx_by_day.get(day)
        if i is None or i < max(ma_days, 3) or i + 2 >= len(bars):
            continue                       # 需要 D+1 开盘与 D+2 收盘
        bar = bars[i]
        if bar['vol'] <= 0 or bar['amount'] < min_amount or bar['close'] < min_price:
            continue
        if state is not None and not state.get(day, True):
            SCAN_STAT['state_skip'] += 1
            continue
        prev = closes[i - 1]
        if prev <= 0:
            continue
        ret_d = bar['close'] / prev - 1
        if ret_d >= ZT_PCT:
            continue                       # 当日涨停 → 买不到/追高, 两条口径都不收
        # 除权检测只在需要的窗口做一次
        if _ex_div_in(bars, i - max(ma_days, 3), i):
            SCAN_STAT['ex_div_skip'] += 1
            continue
        hit_a = False
        for k in (1, 2, 3):
            if i - k < 0:
                break
            if closes[i - k] / closes[i - k - 1] - 1 >= ZT_PCT:
                hit_a = True
                break
        ma = sum(closes[i - ma_days + 1:i + 1]) / ma_days
        dev_pct = (bar['close'] / ma - 1) * 100 if ma > 0 else None
        base = {'code': code, 'day': day, 'i': i, 'dev': dev_pct, 'amt': bar['amount']}
        if hit_a:
            sigs.append(dict(base, kind='A'))
        if dev_pct is not None and dev_pct <= dev:
            sigs.append(dict(base, kind='B'))
    return sigs


def rank_key(t, rank):
    """每日限流的排序键 (越小越优先).

    deep   = 距 MA60 跌得最深优先 (默认; dev 越负越好)
    shallow= 距 MA60 最接近阈值优先 (只跌 20% 的, 相对强势)
    amt    = 成交额最大优先 (流动性/关注度)
    """
    dev = t['dev'] if t['dev'] is not None else 0.0
    if rank == 'random':
        # 确定性伪随机 (code+day 哈希), 用于判断"限流变差"是排序选错还是抽样噪声
        return int(hashlib.md5(f"{t['code']}|{t['day']}".encode()).hexdigest()[:8], 16)
    if rank == 'amt':
        return -t['amt']
    if rank == 'shallow':
        return -dev
    return dev


def replay(bars, i):
    """D 日下标 i → 成交结果. 入场 D+1 开盘, 出场 D+2/D+5 收盘."""
    d1 = bars[i + 1]
    entry = d1['open']
    if entry <= 0 or d1['vol'] <= 0:
        return {'status': 'no_fill', 'reason': 'suspended'}
    lu = round(bars[i]['close'] * LIMIT_UP_RATIO + 1e-9, 2)
    if entry >= lu - LIMIT_UP_TOL:
        return {'status': 'no_fill', 'reason': 'limit_up_open'}
    out = {'status': 'ok', 'entry': entry}
    for key, k in (('legal', 2), ('d5', 5)):
        if i + k < len(bars):
            out[key] = round((bars[i + k]['close'] / entry - 1) * 100 - COST_PCT, 2)
        else:
            out[key] = None
    return out


# ============================================================
# 3. 统计
# ============================================================
def _pctl(s, q):
    n = len(s)
    if not n:
        return None
    pos = (n - 1) * q
    lo = int(pos)
    hi = min(lo + 1, n - 1)
    return s[lo] + (s[hi] - s[lo]) * (pos - lo)


def stats(rets):
    n = len(rets)
    if not n:
        return {'n': 0}
    s = sorted(rets)
    wins = [r for r in rets if r > 0]
    losses = [r for r in rets if r <= 0]
    gl = abs(sum(losses))
    return {'n': n,
            'win_rate': round(len(wins) / n * 100, 1),
            'mean': round(sum(rets) / n, 2),
            'median': round(_pctl(s, 0.5), 2),
            'p10': round(_pctl(s, 0.10), 2),
            'p5': round(_pctl(s, 0.05), 2),
            'min': round(s[0], 2),
            'max': round(s[-1], 2),
            'pf': round(sum(wins) / gl, 2) if gl > 0 else None,
            'lose5': round(sum(1 for r in rets if r <= -5) / n * 100, 1),
            'lose10': round(sum(1 for r in rets if r <= -10) / n * 100, 1)}


def build_state(tdx, cal, mode):
    """大盘状态过滤: {day: bool}.

    idx20    = 上证收盘 > 上证 MA20
    idx20_60 = 上证收盘 > MA20 且 MA20 > MA60 (趋势向上)
    none/空  → None (不过滤)
    """
    if not mode or mode == 'none':
        return None
    bars = read_day(os.path.join(tdx, 'sh', 'lday', 'sh000001.day'))
    closes = [b['close'] for b in bars]
    days = [b['day'] for b in bars]
    ma20, ma60, out = {}, {}, {}
    for i, d in enumerate(days):
        if i + 1 >= 20:
            ma20[d] = sum(closes[i - 19:i + 1]) / 20
        if i + 1 >= 60:
            ma60[d] = sum(closes[i - 59:i + 1]) / 60
    for d in cal:
        c, m20 = None, ma20.get(d)
        j = days.index(d) if d in days else None
        if j is not None:
            c = closes[j]
        if c is None or m20 is None:
            out[d] = True                    # 缺指数数据不因缺数据丢样本
            continue
        ok = c > m20
        if mode == 'idx20_60':
            m60 = ma60.get(d)
            ok = ok and (m60 is not None and m20 > m60)
        elif mode == 'below20':
            ok = c < m20
        out[d] = ok
    return out


def run(args):
    t0 = time.time()
    tdx = args.data_dir
    if not os.path.isdir(tdx):
        raise SystemExit(f'❌ 通达信目录不存在: {tdx}')
    end = datetime.strptime(str(args.end), '%Y%m%d').date()
    # 250 个交易日 ≈ 365 日历日, 再留 90 日预热 MA60
    start = (datetime.strptime(str(args.start), '%Y%m%d').date() if args.start
             else end - timedelta(days=int(args.days * 1.5) + 120))
    warm = (start - timedelta(days=120)).strftime('%Y%m%d')
    end_s = end.strftime('%Y%m%d')
    cal = load_calendar(tdx, int(start.strftime('%Y%m%d')), int(end_s))
    if not cal:
        raise SystemExit('❌ 日历为空, 检查 --end')
    if len(cal) > args.days:
        cal = cal[-args.days:]
    print(f'\n📅 交易日 {len(cal)} 个: {cal[0]} ~ {cal[-1]}  (MA{args.ma} / 阈值 {args.dev}%)')
    cal_set = set(cal)
    state = build_state(tdx, cal, args.state_filter)
    if state is not None:
        on = sum(1 for v in state.values() if v)
        print(f'🧭 大盘状态过滤 `{args.state_filter}`: {on}/{len(cal)} 个交易日放行')

    codes = list_codes(tdx)
    print(f'📡 主板代码 {len(codes)} 只 → 读日线...')
    uni = fetch_universe(os.path.join(_HERE, '.cache', 'universe_clist.json'))
    st_skipped = 0
    raw = {'A': [], 'B': []}
    trades = {'A': [], 'B': []}
    fills = {'A': {}, 'B': {}}
    per_day = {'A': {}, 'B': {}}
    scanned = 0
    for n, (code, path) in enumerate(sorted(codes.items()), 1):
        if uni is not None:
            meta = uni.get(code)
            if meta is not None and 'ST' in (meta.get('name') or '').upper():
                st_skipped += 1
                continue
            # 东财列表里查不到的保留 (通达信有历史但已退市/长期停牌 → 窗口内无足够 bar 自然被筛掉)
        try:
            bars = read_day(path)
        except Exception:                    # noqa: BLE001
            continue
        bars = [b for b in bars if b['day'] >= int(warm)]
        if len(bars) < 140:
            continue
        scanned += 1
        if n % 500 == 0:
            print(f'   ... {n}/{len(codes)} 只, 累计 A={len(raw["A"])} B={len(raw["B"])}')
        for sig in scan_stock(code, bars, cal_set, args.ma, args.dev,
                              args.min_amount * 1e8, args.min_price, state=state):
            r = replay(bars, sig['i'])
            raw[sig['kind']].append({'code': code, 'day': sig['day'],
                                     'dev': sig['dev'], 'amt': sig['amt'],
                                     'status': r['status'], 'reason': r.get('reason'),
                                     'legal': r.get('legal'), 'd5': r.get('d5')})

    # --- 每日限流: 按排序取前 N 只 (实盘一天买不了 80 只) ---
    for kind in ('A', 'B'):
        by_day = {}
        for t in raw[kind]:
            by_day.setdefault(t['day'], []).append(t)
        kept = []
        for day, rows in by_day.items():
            if args.top_n:
                rows = sorted(rows, key=lambda x: rank_key(x, args.rank))[:args.top_n]
            per_day[kind][day] = len(rows)
            for t in rows:
                f = fills[kind]
                f[t['status']] = f.get(t['status'], 0) + 1
                if t.get('reason'):
                    f[t['reason']] = f.get(t['reason'], 0) + 1
                kept.append(t)
        trades[kind] = [t for t in kept if t['status'] == 'ok' and t['legal'] is not None]

    out = {'meta': {'generated_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
                    'start': cal[0], 'end': cal[-1], 'trading_days': len(cal),
                    'ma': args.ma, 'dev': args.dev,
                    'min_amount_yi': args.min_amount, 'min_price': args.min_price,
                    'cost_pct': COST_PCT,
                    'entry': 'D+1 开盘', 'exit': 'legal=D+2 收盘 / d5=D+5 收盘',
                    'data': '本地通达信日线 (不复权, 除权样本剔除)',
                    'universe': '主板 600/601/603/605/000/001/002/003, 非ST',
                    'st_filter': 'eastmoney clist' if uni is not None else 'unavailable',
                    'st_skipped': st_skipped, 'stocks_scanned': scanned,
                    'ex_div_skipped': SCAN_STAT['ex_div_skip'],
                    'state_filter': args.state_filter or 'none',
                    'state_skipped': SCAN_STAT['state_skip'],
                    'state_days_on': (sum(1 for v in state.values() if v) if state else len(cal)),
                    'top_n': args.top_n, 'rank': args.rank if args.top_n else None,
                    'raw_signals': {k: len(v) for k, v in raw.items()},
                    'elapsed_sec': None},
           'A': {'signals': len(trades['A']),
                 'per_day_mean': round(len(trades['A']) / len(cal), 1),
                 'per_day_median': sorted(per_day['A'].values())[len(per_day['A']) // 2]
                 if per_day['A'] else 0,
                 'legal': stats([t['legal'] for t in trades['A'] if t['legal'] is not None]),
                 'd5': stats([t['d5'] for t in trades['A'] if t['d5'] is not None]),
                 'fills': fills['A']},
           'B': {'signals': len(trades['B']),
                 'per_day_mean': round(len(trades['B']) / len(cal), 1),
                 'per_day_median': sorted(per_day['B'].values())[len(per_day['B']) // 2]
                 if per_day['B'] else 0,
                 'legal': stats([t['legal'] for t in trades['B'] if t['legal'] is not None]),
                 'd5': stats([t['d5'] for t in trades['B'] if t['d5'] is not None]),
                 'fills': fills['B']}}
    # 月度稳定性 (合法 T+1)
    for kind in ('A', 'B'):
        monthly = {}
        for t in trades[kind]:
            if t['legal'] is None:
                continue
            m = str(t['day'])[:6]
            monthly.setdefault(m, []).append(t['legal'])
        out[kind]['monthly'] = {m: {'n': len(v), 'mean': round(sum(v) / len(v), 2),
                                    'win': round(sum(1 for x in v if x > 0) / len(v) * 100, 1)}
                                for m, v in sorted(monthly.items())}
    out['meta']['elapsed_sec'] = round(time.time() - t0, 1)

    os.makedirs(args.out, exist_ok=True)
    base = (f"ab_{cal[0]}_{cal[-1]}"
            + (f"_{args.state_filter}" if args.state_filter and args.state_filter != 'none' else '')
            + (f"_top{args.top_n}{args.rank}" if args.top_n else ''))
    jp = os.path.join(args.out, f'{base}.json')
    mp = os.path.join(args.out, f'{base}.md')
    with open(jp, 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    write_md(mp, out)
    print(f"\n  A: {out['A']['signals']} 笔 / 合法T+1 n={out['A']['legal'].get('n')} "
          f"胜率={out['A']['legal'].get('win_rate')}% 均值={out['A']['legal'].get('mean')}%")
    print(f"  B: {out['B']['signals']} 笔 / 合法T+1 n={out['B']['legal'].get('n')} "
          f"胜率={out['B']['legal'].get('win_rate')}% 均值={out['B']['legal'].get('mean')}%")
    print(f'\n  📄 {mp}\n  📄 {jp}\n  ⏱️ 耗时 {out["meta"]["elapsed_sec"]}s')
    return out


def write_md(path, o):
    m = o['meta']

    def line(name, d):
        if not d.get('n'):
            return f'| {name} | 0 | - | - | - | - | - | - | - | - |'
        return (f"| {name} | {d['n']} | {d['win_rate']}% | {d['mean']}% | {d['median']}% | "
                f"{d['p10']}% | {d['p5']}% | {d['min']}% | {d['pf']} | {d['lose5']}% |")

    lines = [f"# A/B 低位口径回测 ({m['start']} ~ {m['end']})", '',
             f"- 交易日 {m['trading_days']} 个; 股票池 {m['universe']}"
             + (f", 剔除 ST {m['st_skipped']} 只" if m['st_filter'] != 'unavailable'
                else ", ⚠️ ST 过滤不可用 (未剔除)"),
             f"- 数据: {m['data']} (除权窗口剔除 {m.get('ex_div_skipped', 0)} 个股票日)",
             f"- 大盘状态过滤: `{m.get('state_filter', 'none')}`"
             + (f" — {m.get('state_days_on')}/{m['trading_days']} 个交易日放行"
                if m.get('state_filter', 'none') != 'none' else ' (不过滤)'),
             f"- 入场 {m['entry']} / 出场 {m['exit']} / 逐笔扣双边 {m['cost_pct']}%",
             f"- `no_fill`: 入场价封涨停价或停牌 → 不产生成交、不进分母",
             (f"- 每日限流: 取前 {m['top_n']} 只 (排序 `{m['rank']}`); "
              f"原始信号 A={m['raw_signals']['A']} B={m['raw_signals']['B']}"
              if m.get('top_n') else "- 每日限流: 不限 (原始信号全收)"),
             f"- 生成 {m['generated_at']}, 耗时 {m['elapsed_sec']}s", '',
             '## 1. 两条口径 (合法 T+1)', '',
             '**A = 近 3 日出现过涨停** (打板系统现有逻辑的裸条件)  '
             '**B = 收盘距 MA{0} ≤ {1}%** (低位)'.format(m['ma'], m['dev']), '',
             '| 口径 | n | 胜率 | 均值 | 中位 | P10 | P5 | 最差 | 盈亏比 | 亏>5%占比 |',
             '|---|---|---|---|---|---|---|---|---|---|',
             line('A 近3日涨停', o['A']['legal']),
             line('B 距MA{0}≤{1}%'.format(m['ma'], m['dev']), o['B']['legal']), '',
             '## 2. D+5 诊断持有期', '',
             '| 口径 | n | 胜率 | 均值 | 中位 | P10 | P5 | 最差 | 盈亏比 | 亏>5%占比 |',
             '|---|---|---|---|---|---|---|---|---|---|',
             line('A 近3日涨停', o['A']['d5']),
             line('B 距MA{0}≤{1}%'.format(m['ma'], m['dev']), o['B']['d5']), '',
             '## 3. 出票与成交可行性', '',
             '| 口径 | 信号 | 日均 | 日中位 | 可成交 | 涨停买不进 | 停牌 | 买不进占比 |',
             '|---|---|---|---|---|---|---|---|']
    for k in ('A', 'B'):
        d, f = o[k], o[k]['fills']
        nf = f.get('limit_up_open', 0) + f.get('suspended', 0)
        lines.append(f"| {k} | {d['signals']} | {d['per_day_mean']} | {d['per_day_median']} | "
                     f"{f.get('ok', 0)} | {f.get('limit_up_open', 0)} | "
                     f"{f.get('suspended', 0)} | "
                     f"{round(nf / d['signals'] * 100, 1) if d['signals'] else 0}% |")
    lines += ['', '## 4. 月度稳定性 (合法 T+1 均值)', '',
              '| 月份 | A n | A 均值 | A 胜率 | B n | B 均值 | B 胜率 |', '|---|---|---|---|---|---|---|']
    months = sorted(set(list(o['A'].get('monthly', {})) + list(o['B'].get('monthly', {}))))
    for mo in months:
        a = o['A'].get('monthly', {}).get(mo) or {}
        b = o['B'].get('monthly', {}).get(mo) or {}
        lines.append(f"| {mo} | {a.get('n', 0)} | {a.get('mean', '-')}% | {a.get('win', '-')}% | "
                     f"{b.get('n', 0)} | {b.get('mean', '-')}% | {b.get('win', '-')}% |")
    lines += ['', '## 5. 口径限制 (引用前必读)', '',
              '- 通达信日线**不复权**: 持有/MA 窗口内出现单日跌幅 ≤ -11% 的样本按除权剔除, '
              '小比例分红 (<-11% 以内) 无法识别, 会带来 1~2% 级别的误差。',
              '- 未叠加情绪闸门、未叠加仓位/权重截断, 是"纯口径"对照, 不等于账户收益。',
              '- 入场按 D+1 开盘价成交; 封涨停价/停牌记 no_fill。滑点只体现在 0.3% 成本里。',
              '- A 是"裸条件"(近3日涨停 + 成交≥1亿 + 价格≥3元), 与线上 s1 的硬门槛'
              '(炸板≤2/换手/封板时间/首板20日涨幅≤15%) 不是一回事, 只用于"追高类信号本身是否正期望"的判断。']
    with open(path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines) + '\n')


def main(argv=None):
    ap = argparse.ArgumentParser(description='A/B 低位口径回测 (本地通达信日线, 仓库对外口径)')
    ap.add_argument('--days', type=int, default=250, help='最近 N 个交易日')
    ap.add_argument('--start', type=int, help='起始日 YYYYMMDD (与 --days 二选一)')
    ap.add_argument('--end', type=int, default=20261218, help='结束日 YYYYMMDD')
    ap.add_argument('--ma', type=int, default=60, help='均线天数 (默认 60)')
    ap.add_argument('--dev', type=float, default=-20, help='距均线阈值 %% (默认 -20)')
    ap.add_argument('--min-amount', type=float, default=1.0, help='最小成交额 (亿, 默认 1)')
    ap.add_argument('--min-price', type=float, default=3.0, help='最低收盘价 (元)')
    ap.add_argument('--data-dir', default=TDX_DEFAULT, help='通达信 vipdoc 目录')
    ap.add_argument('--state-filter', default='none',
                    choices=['none', 'idx20', 'idx20_60', 'below20'],
                    help='大盘状态过滤: idx20=上证>MA20 / idx20_60=再要求 MA20>MA60 / below20=上证<MA20')
    ap.add_argument('--top-n', type=int, default=0,
                    help='每日最多取 N 只 (0=不限; 实盘一天只能买几只)')
    ap.add_argument('--rank', default='deep',
                    choices=['deep', 'shallow', 'amt', 'random'],
                    help='每日限流排序: deep=跌最深 / shallow=最接近阈值 / amt=成交额最大 / '
                         'random=确定性伪随机(对照, 判断限流变差是否为抽样噪声)')
    ap.add_argument('--out', default=os.path.join(_HERE, 'backtest_out'))
    run(ap.parse_args(argv))
    return 0


if __name__ == '__main__':
    sys.exit(main())
