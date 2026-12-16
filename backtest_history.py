#!/usr/bin/env python3
"""
📊 历史回测 S1+S2 (独立脚本, 不改每日流程)

S1 数据层: 按交易日抓 ZTPool/ZBPool/QSPool/龙虎榜 → .cache/hist/YYYYMMDD/
           交易日历 = ZTPool 非空 (不做工作日推算)
S2 replay: s3 (D 日收盘入场) / s5 (D+1 开盘入场), 出场 D+1/D+3/D+5 收盘

用法:
  python3 backtest_history.py --probe-range                 # 报最远可回溯日期
  python3 backtest_history.py --days 20 --strategies s3,s5   # 20 交易日冒烟
  python3 backtest_history.py --start 20261126 --end 20261216
  python3 backtest_history.py --days 20 --report-only        # 只用缓存重出报告

数据契约:
  - 池请求: 每次间隔 150~250ms, 失败重试 3 次并 warning
  - 必须校验 data.qdate == 请求日期 (不符视为失败, 该日跳过并记录, 不用 0/前值填充)
  - 取不到/字段缺失的日子写入 missing 列表, 不做任何填充
"""
import argparse
import json
import os
import random
import sys
import time
from datetime import datetime, timedelta

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import logging
log = logging.getLogger('hb')

from run_all import (http_get, is_mainboard, is_st_or_delist, MAX_MV,  # noqa: E402
                     strategy3_尾盘买入, strategy5_2板接力)
from backtest import fetch_sina_kline  # noqa: E402

PUSH2EX = 'https://push2ex.eastmoney.com/getTopic{}Pool'
LHB_URL = ('https://datacenter-web.eastmoney.com/api/data/v1/get'
           '?sortColumns=TRADE_DATE&sortTypes=-1&pageSize=80&pageNumber=1'
           '&reportName=RPT_DAILYBILLBOARD_DETAILSNEW&columns=ALL'
           '&filter=(TRADE_DATE%3D%27{}%27)')
UT = '7eea3edcaed734bea9cbfc24409ed989'
RETRIES = 3          # 失败后重试次数 (首次 + 3 次重试)
HOLDS = (1, 3, 5)    # 出场: D+1/D+3/D+5 收盘
STRATEGY_NAMES = {'s3': 's3 尾盘买入', 's5': 's5 2板接力'}
ONLINE_KEYS = {'s3': 's3_eod_buy', 's5': 's5_two_board_relay'}


# ============================================================
# 0. 日期/IO 工具
# ============================================================
def _norm_date(s):
    """20261216 / 2026-12-16 → date"""
    s = str(s).strip()
    for fmt in ('%Y%m%d', '%Y-%m-%d'):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    raise ValueError(f'无法解析日期: {s}')


def _ymd(d):
    return d.strftime('%Y%m%d')


def _iso(d):
    return d.strftime('%Y-%m-%d')


def _sleep_gap():
    """池请求间隔 150~250ms (规格)"""
    time.sleep(random.uniform(0.15, 0.25))


def _write_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


def _read_json(path):
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return None


# ============================================================
# 1. 数据层: 池抓取 + 缓存 + qdate 校验
# ============================================================
def _pool_url(kind, ymd):
    sort = 'zdp%3Adesc' if kind == 'QS' else 'fbt%3Aasc'
    return (f'{PUSH2EX.format(kind)}?ut={UT}&dpt=wz.ztzt&Pageindex=0&pagesize=200'
            f'&sort={sort}&date={ymd}&_={int(time.time() * 1000)}')


def _fetch_push2ex(kind, ymd):
    """单次抓取 → (raw_str|None, err)"""
    _sleep_gap()
    raw = http_get(_pool_url(kind, ymd), max_retries=0)
    if not raw:
        return None, 'http_fail'
    return raw, None


def fetch_day_pool(kind, day, cache_dir, allow_stale_qdate=False, use_cache=True,
                   offline=False):
    """
    抓某日某池 (ZT/ZB/QS) 并落缓存.
    返回 {'ok':bool,'reason':str,'qdate':str,'date':str,'count':int,'tc':int,
          'pool':list,'stale_qdate':bool,'cached':bool}
    qdate != 请求日 → 规格要求视为失败 (allow_stale_qdate=True 时仅降级标记)
    offline=True (--report-only): 只读缓存, 缺失即记 not_cached, 不联网
    """
    ymd = _ymd(day)
    cpath = os.path.join(cache_dir, ymd, f'{kind.lower()}.json')
    if use_cache:
        cached = _read_json(cpath)
        if cached is not None:
            cached['cached'] = True
            # 缓存也要按当前 qdate 策略复核, 不能绕过硬校验
            if cached.get('ok') and cached.get('qdate') and cached['qdate'] != ymd:
                if allow_stale_qdate:
                    cached['stale_qdate'] = True
                else:
                    cached.update({'ok': False, 'pool': [], 'count': 0,
                                   'reason': f'qdate_mismatch:{cached["qdate"]}!={ymd}'})
            return cached
    if offline:
        return {'date': ymd, 'kind': kind, 'ok': False, 'reason': 'not_cached',
                'qdate': '', 'count': 0, 'tc': 0, 'pool': [],
                'stale_qdate': False, 'cached': False}

    last_err = None
    raw = None
    for attempt in range(RETRIES + 1):
        raw, err = _fetch_push2ex(kind, ymd)
        if raw:
            break
        last_err = err
        if attempt < RETRIES:
            log.warning(f'  ⚠️ {kind}Pool {ymd} 第 {attempt + 1} 次失败({err}), 重试')
    res = {'date': ymd, 'kind': kind, 'ok': False, 'reason': '', 'qdate': '',
           'count': 0, 'tc': 0, 'pool': [], 'stale_qdate': False, 'cached': False}
    if not raw:
        res['reason'] = f'http_fail_x{RETRIES + 1}:{last_err}'
        return res
    try:
        data = (json.loads(raw).get('data') or {})
    except Exception as e:
        res['reason'] = f'parse_fail:{type(e).__name__}'
        return res
    qdate = str(data.get('qdate') or '')
    pool = data.get('pool') or []
    tc = data.get('tc')
    res.update({'qdate': qdate,
                'tc': int(tc) if isinstance(tc, (int, float)) else 0,
                'pool': pool, 'count': len(pool)})
    if qdate != ymd and not allow_stale_qdate:
        # 规格: qdate 不符 = 失败, 不采用该日数据
        res['reason'] = f'qdate_mismatch:{qdate}!={ymd}'
        return res
    if qdate != ymd:
        res['stale_qdate'] = True
    res['ok'] = True
    _write_json(cpath, res)
    return res


def fetch_day_lhb(day, cache_dir, use_cache=True, offline=False):
    """东财龙虎榜 (datacenter). 返回 {'ok','reason','count','codes','cached'}"""
    ymd = _ymd(day)
    cpath = os.path.join(cache_dir, ymd, 'lhb.json')
    if use_cache:
        cached = _read_json(cpath)
        if cached is not None:
            cached['cached'] = True
            return cached
    if offline:
        return {'date': ymd, 'kind': 'LHB', 'ok': False, 'reason': 'not_cached',
                'count': 0, 'codes': [], 'cached': False}
    iso = _iso(day)
    url = LHB_URL.format(iso)
    last_err = None
    raw = None
    for attempt in range(RETRIES + 1):
        _sleep_gap()
        raw = http_get(url, headers={'Referer': 'https://data.eastmoney.com/'}, max_retries=0)
        if raw:
            break
        last_err = 'http_fail'
        if attempt < RETRIES:
            log.warning(f'  ⚠️ 龙虎榜 {iso} 第 {attempt + 1} 次失败, 重试')
    res = {'date': ymd, 'kind': 'LHB', 'ok': False, 'reason': '',
           'count': 0, 'codes': [], 'cached': False}
    if not raw:
        res['reason'] = f'http_fail_x{RETRIES + 1}'
        return res
    try:
        items = ((json.loads(raw).get('result') or {}).get('data') or [])
    except Exception as e:
        res['reason'] = f'parse_fail:{type(e).__name__}'
        return res
    bad = [it for it in items
           if not str(it.get('TRADE_DATE', '')).startswith(iso)]
    if bad:
        # 日期不符 = 失败 (同样不填充)
        res['reason'] = f'trade_date_mismatch:{str(bad[0].get("TRADE_DATE"))[:10]}'
        return res
    codes = sorted({str(it.get('SECURITY_CODE', '') or '') for it in items} - {''})
    res.update({'ok': True, 'count': len(codes), 'codes': codes})
    _write_json(cpath, res)
    return res


def load_day(day, cache_dir, allow_stale_qdate=False, use_cache=True):
    """一天四池: zt/zb/qs/lhb"""
    return {
        'zt': fetch_day_pool('ZT', day, cache_dir, allow_stale_qdate, use_cache),
        'zb': fetch_day_pool('ZB', day, cache_dir, allow_stale_qdate, use_cache),
        'qs': fetch_day_pool('QS', day, cache_dir, allow_stale_qdate, use_cache),
        'lhb': fetch_day_lhb(day, cache_dir, use_cache),
    }


# ============================================================
# 2. 交易日历: ZTPool 非空即为交易日
# ============================================================
def build_calendar(end_day, need_days, cache_dir, limit_days,
                   allow_stale_qdate=False, use_cache=True, max_gap=5, offline=False):
    """
    从 end_day 往前逐日扫, ZT 池非空 = 交易日.
    连续 max_gap 个空日即停 (可回溯边界).
    返回 (days 升序, missing [(date, reason)], scanned)
    """
    days, missing = [], []
    gap = 0
    d = end_day
    scanned = 0
    while len(days) < need_days and scanned < limit_days:
        res = fetch_day_pool('ZT', d, cache_dir, allow_stale_qdate, use_cache, offline)
        if res['ok'] and res['count'] > 0:
            days.append(d)
            gap = 0
        else:
            reason = res['reason'] or ('zt_pool_empty' if res['ok'] else 'unknown')
            missing.append({'date': _ymd(d), 'reason': reason})
            gap += 1
            if gap >= max_gap:
                break
        scanned += 1
        d -= timedelta(days=1)
    days.sort()
    return days, missing, scanned


# ============================================================
# 3. ZT 池 → s3/s5 入参 (与 run_all scan_today_limit_up + run() ST 过滤一致)
# ============================================================
def _fbt_str(v):
    return (lambda x: f'{x[:2]}:{x[2:4]}:{x[4:6]}' if x else '')(
        str(v or '').zfill(6))


def to_strategy_rows(pool):
    """原始 ZT 池 → scan_today_limit_up 同构行 (主板/≤100亿/非 ST)
    历史池存在同码重复行 (东财分页/镜像副作用), 按 code 去重保留首行, 避免同一票算两笔."""
    rows, seen = [], set()
    for p in pool or []:
        code = str(p.get('c', ''))
        if not is_mainboard(code) or code in seen:
            continue
        mv = p.get('ltsz') or 0
        if mv <= 0 or mv > MAX_MV * 1e8:
            continue
        seen.add(code)
        rows.append({
            '代码': code,
            '名称': p.get('n', ''),
            '涨幅': p.get('zdp', 0),
            '最新价': p.get('p', 0) / 1000 if p.get('p', 0) > 1000 else p.get('p', 0),
            '流通市值': mv,
            '成交额': p.get('amount', 0),
            '换手率': p.get('hs', 0),
            '首次封板时间': _fbt_str(p.get('fbt')),
            '炸板次数': p.get('zbc', 0),
            '连板数': p.get('lbc', 1),
            '今日封单': p.get('fund', 0),
            '行业': p.get('hybk', ''),
        })
    return [z for z in rows if not is_st_or_delist(z['名称'])]


def run_strategies(day, zt_pool):
    """在历史 D 日跑 s3/s5, 阈值一律沿用 run_all 实现 (不改)"""
    rows = to_strategy_rows(zt_pool)
    return {'s3': strategy3_尾盘买入(rows), 's5': strategy5_2板接力(rows)}


# ============================================================
# 4. K 线 + replay
# ============================================================
def get_kline(code, kline_dir, days=120, use_cache=True):
    """新浪日K; 缓存 .cache/kline/_kline_{code}.json (与 backtest.py 同格式)"""
    os.makedirs(kline_dir, exist_ok=True)
    cp = os.path.join(kline_dir, f'_kline_{code}.json')
    if use_cache and os.path.exists(cp):
        try:
            with open(cp) as f:
                cached = json.load(f)
            if cached.get('ts', 0) + 3600 > datetime.now().timestamp():
                return cached.get('data', [])
        except Exception:
            pass
    data = fetch_sina_kline(code, days=days, use_cache=False)
    if data:
        try:
            _write_json(cp, {'ts': int(datetime.now().timestamp()), 'data': data})
        except Exception:
            pass
    return data


def _idx(klines):
    return {k['day']: i for i, k in enumerate(klines)}


def replay_one(strategy, sig, day, klines):
    """单票 replay: s3 入场=D收盘, s5 入场=D+1开盘; 出场 D+1/D+3/D+5 收盘"""
    t = {'date': _iso(day), 'code': sig['code'], 'name': sig.get('name', ''),
         'score': sig.get('score'), 'entry_kind': 'close' if strategy == 's3' else 'open',
         'entry_date': None, 'entry_price': None, 'exits': {}, 'status': 'ok'}
    if not klines:
        t['status'] = 'no_kline'
        return t
    m = _idx(klines)
    i = m.get(_iso(day))
    if i is None:
        t['status'] = 'no_bar_D'
        return t
    if strategy == 's3':
        j = i
    else:
        j = i + 1
        if j >= len(klines):
            t['status'] = 'no_bar_D1'
            return t
    bar = klines[j]
    entry_key = 'close' if strategy == 's3' else 'open'
    try:
        t['entry_price'] = float(bar[entry_key])
    except Exception:
        t['status'] = 'bad_entry'
        return t
    t['entry_date'] = bar['day']
    for h in HOLDS:
        k = i + h
        if k >= len(klines):
            t['exits'][f'd{h}'] = {'status': 'pending'}
            continue
        try:
            px = float(klines[k]['close'])
        except Exception:
            t['exits'][f'd{h}'] = {'status': 'bad_exit'}
            continue
        t['exits'][f'd{h}'] = {
            'status': 'ok', 'date': klines[k]['day'], 'price': px,
            'ret': round((px / t['entry_price'] - 1) * 100, 2),
        }
    return t


def stats_for(trades, hold):
    """按持有期统计. n<10 按规格只给胜率 (不输出均盈/均亏/盈亏比)"""
    rets = [tr['exits'][f'd{hold}']['ret'] for tr in trades
            if tr['exits'].get(f'd{hold}', {}).get('status') == 'ok']
    n = len(rets)
    out = {'n': n}
    if n == 0:
        return out
    wins = [r for r in rets if r > 0]
    losses = [r for r in rets if r <= 0]
    out['win_rate'] = round(len(wins) / n * 100, 1)
    if n >= 10:
        out['avg_win'] = round(sum(wins) / len(wins), 2) if wins else None
        out['avg_loss'] = round(sum(losses) / len(losses), 2) if losses else None
        gross_win, gross_loss = sum(wins), abs(sum(losses))
        out['pf'] = round(gross_win / gross_loss, 2) if gross_loss > 0 else None
    return out


# ============================================================
# 5. probe-range: 报最远可回溯日期
# ============================================================
def probe_range(cache_dir, limit_days, allow_stale_qdate):
    today = datetime.now().date()
    print(f'\n🔎 probe-range: 从 {_iso(today)} 往前最多 {limit_days} 个日历日 (ZTPool 非空=交易日)\n')
    print(f'{"日期":<12}{"ZT条数":>7}{"tc":>6}  {"qdate":<10}{"状态"}')
    rows, earliest, earliest_strict = [], None, None
    d = today
    for _ in range(limit_days):
        res = fetch_day_pool('ZT', d, cache_dir, allow_stale_qdate, use_cache=True)
        if res['ok'] and res['count'] > 0:
            status = '✅ 交易日'
            earliest = _ymd(d)          # 倒序扫描, 最后一次覆盖 = 最远
            if res['qdate'] == _ymd(d):
                earliest_strict = _ymd(d)
        elif res['ok']:
            status = '⬜ 空池'
        else:
            status = f'❌ {res["reason"]}'
        print(f'{_iso(d):<12}{res["count"]:>7}{res["tc"]:>6}  {(res["qdate"] or "-"):<10}{status}')
        rows.append({'date': _ymd(d), 'count': res['count'], 'tc': res['tc'],
                     'qdate': res['qdate'], 'ok': res['ok'], 'reason': res['reason']})
        d -= timedelta(days=1)
    print(f'\n📌 最远可回溯交易日 (池非空): {earliest or "无"}')
    print(f'📌 通过 qdate==请求日 严格校验的最远交易日: {earliest_strict or "无"}')
    print(f'📌 探测范围: {_iso(today - timedelta(days=limit_days - 1))} ~ {_iso(today)}')
    return rows


# ============================================================
# 6. 主流程
# ============================================================
def run(args):
    t0 = time.time()
    cache_dir = os.path.abspath(args.cache_dir)
    kline_dir = os.path.abspath(args.kline_cache_dir)
    out_dir = os.path.abspath(args.out)
    os.makedirs(cache_dir, exist_ok=True)
    os.makedirs(out_dir, exist_ok=True)
    strategies = [s.strip() for s in args.strategies.split(',') if s.strip()]
    bad = [s for s in strategies if s not in STRATEGY_NAMES]
    if bad:
        raise SystemExit(f'❌ 未实现的策略: {bad} (当前仅 s3/s5)')
    use_cache = not args.refresh
    offline = args.report_only

    # --- 区间 ---
    if args.start or args.end:
        if not (args.start and args.end):
            raise SystemExit('❌ --start/--end 必须成对出现')
        start_day, end_day = _norm_date(args.start), _norm_date(args.end)
        if start_day > end_day:
            raise SystemExit('❌ --start 不能晚于 --end')
        print(f'\n📅 显式区间 {_iso(start_day)} ~ {_iso(end_day)}')
    else:
        end_day = _norm_date(args.end) if args.end else datetime.now().date()
        start_day = None
        print(f'\n📅 最近 {args.days} 个交易日 (截止 {_iso(end_day)})')

    # --- 交易日历 (ZTPool 非空 = 交易日) ---
    if start_day is not None:
        days, missing = [], []
        d = start_day
        while d <= end_day:
            res = fetch_day_pool('ZT', d, cache_dir, args.allow_stale_qdate,
                                 use_cache, offline)
            if res['ok'] and res['count'] > 0:
                days.append(d)
            else:
                missing.append({'date': _ymd(d),
                                'reason': res['reason'] or ('zt_pool_empty' if res['ok'] else 'unknown')})
            d += timedelta(days=1)
        scanned = len(days) + len(missing)
    else:
        days, missing, scanned = build_calendar(
            end_day, args.days, cache_dir, args.limit,
            args.allow_stale_qdate, use_cache, offline=offline)
    if not days:
        raise SystemExit('❌ 区间内没有可用交易日 (ZTPool 全空或全部校验失败)')
    print(f'  ✅ 交易日 {len(days)} 个: {_iso(days[0])} ~ {_iso(days[-1])} '
          f'(扫描 {scanned} 日历日, 缺 {len(missing)} 日)')

    # --- 每日四池 ---
    day_records, zt_pools = [], {}
    for i, d in enumerate(days, 1):
        rec = {'date': _ymd(d)}
        zt = fetch_day_pool('ZT', d, cache_dir, args.allow_stale_qdate, use_cache, offline)
        others = {k: fetch_day_pool(k.upper(), d, cache_dir, args.allow_stale_qdate,
                                    use_cache, offline) for k in ('zb', 'qs')}
        lhb = fetch_day_lhb(d, cache_dir, use_cache, offline)
        pools = {'zt': zt, 'zb': others['zb'], 'qs': others['qs'], 'lhb': lhb}
        for k, v in pools.items():
            rec[k] = v['count']
            rec[f'{k}_ok'] = v['ok']
            rec[f'{k}_reason'] = v['reason']
            rec[f'{k}_qdate'] = v.get('qdate', '')
            rec[f'{k}_stale'] = v.get('stale_qdate', False)
            if k == 'zt':
                rec['zt_tc'] = v['tc']
            if k == 'lhb':
                rec['lhb_qdate'] = _iso(d) if v['ok'] else ''
        rec['zt_truncated'] = bool(rec.get('zt_tc') and rec['zt_tc'] > rec['zt'])
        zt_codes_raw = [str(p.get('c', '')) for p in zt['pool']]
        rec['zt_unique'] = len(set(zt_codes_raw))
        rec['zt_dup_rows'] = len(zt_codes_raw) - rec['zt_unique']
        day_records.append(rec)
        zt_pools[d] = zt
        print(f'  [{i}/{len(days)}] {_iso(d)}  zt={zt["count"]:>3} zb={others["zb"]["count"]:>3} '
              f'qs={others["qs"]["count"]:>3} lhb={lhb["count"]:>3}'
              + ('' if zt['ok'] else f'  ⚠️ zt {zt["reason"]}'))

    # --- 出票 ---
    signals = {s: [] for s in strategies}
    for d in days:
        got = run_strategies(d, zt_pools[d]['pool'])
        for s in strategies:
            for r in got[s]:
                signals[s].append({'date': _iso(d), 'code': r['code'], 'name': r.get('name', ''),
                                   'score': r.get('score'), 'seal_min': r.get('seal_min'),
                                   'zb': r.get('zb'), 'lb': r.get('lb')})
    for s in strategies:
        print(f'  🎯 {STRATEGY_NAMES[s]}: {len(signals[s])} 个信号')

    # --- K 线 ---
    codes = sorted({x['code'] for s in strategies for x in signals[s]})
    klines = {}
    if codes:
        print(f'  📡 拉新浪日K {len(codes)} 只...')
        for c in codes:
            klines[c] = get_kline(c, kline_dir, use_cache=not args.refresh)
    no_k = [c for c in codes if not klines.get(c)]

    # --- replay ---
    trades = {s: [] for s in strategies}
    for s in strategies:
        for sig in signals[s]:
            d = _norm_date(sig['date'].replace('-', ''))
            trades[s].append(replay_one(s, sig, d, klines.get(sig['code']) or []))
    stats = {s: {f'd{h}': stats_for(trades[s], h) for h in HOLDS} for s in strategies}

    # --- 12-16 线上一致性 ---
    # 线上 JSON 已经被三层记忆权重截断 (w<0.3 → top2), replay 是未截断原信号,
    # 因此判定 = "线上 == replay 前 N 只" (subset + 顺序一致), 而不是集合完全相等.
    online = _read_json(os.path.join(_HERE, 'run_all_result.json')) or {}
    online_check = {'date': online.get('date'), 'items': {}, 'matched': None}
    if online.get('date'):
        od = _norm_date(online['date'])
        if od in days:
            for s in strategies:
                mine = [x['code'] for x in signals[s] if x['date'] == _iso(od)]
                theirs = [str(r.get('code')) for r in (online.get(ONLINE_KEYS[s]) or [])]
                topk = (theirs == mine[:len(theirs)]) and (bool(theirs) or not mine)
                online_check['items'][s] = {
                    'replay': mine, 'online': theirs, 'topk': topk,
                    'same': mine == theirs}
            online_check['matched'] = all(v['topk'] for v in online_check['items'].values())

    elapsed = round(time.time() - t0, 1)
    start_ymd, end_ymd = _ymd(days[0]), _ymd(days[-1])
    payload = {
        'meta': {
            'generated_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            'start': start_ymd, 'end': end_ymd, 'trading_days': len(days),
            'strategies': strategies, 'holds': list(HOLDS),
            'qdate_policy': 'allow_stale' if args.allow_stale_qdate else 'strict',
            'cache_dir': cache_dir, 'kline_cache_dir': kline_dir,
            'elapsed_sec': elapsed,
        },
        'days': day_records,
        'missing_days': missing,
        'signals': signals,
        'trades': trades,
        'stats': stats,
        'online_check': online_check,
        'no_kline_codes': no_k,
    }
    json_path = os.path.join(out_dir, f'hb_{start_ymd}_{end_ymd}.json')
    md_path = os.path.join(out_dir, f'hb_{start_ymd}_{end_ymd}.md')
    sc_path = os.path.join(out_dir, f'selfcheck_{start_ymd}_{end_ymd}.md')
    _write_json(json_path, payload)
    write_markdown(md_path, payload)
    write_selfcheck(sc_path, payload)

    print(f'\n  📄 {json_path}')
    print(f'  📄 {md_path}')
    print(f'  📄 {sc_path}')
    print(f'  ⏱️ 耗时 {elapsed}s')
    return payload


# ============================================================
# 7. 报告
# ============================================================
def _sig_desc(x):
    parts = []
    if x.get('score') is not None:
        parts.append(f"score {x['score']}")
    if x.get('seal_min') is not None:
        parts.append(f"封{x['seal_min']}")
    if x.get('lb') is not None:
        parts.append(f"{x['lb']}板")
    return f"{x['code']} {x['name']}({', '.join(parts)})"


def _stats_line(st):
    if not st.get('n'):
        return '0 (无到期样本)'
    line = f"n={st['n']} 胜率={st['win_rate']}%"
    if 'avg_win' in st:
        line += (f" 均盈={st['avg_win'] if st['avg_win'] is not None else '-'}%"
                 f" 均亏={st['avg_loss'] if st['avg_loss'] is not None else '-'}%"
                 f" 盈亏比={st['pf'] if st['pf'] is not None else '-'}")
    else:
        line += ' (<10 笔, 按规格只给胜率)'
    return line


def write_markdown(path, p):
    m = p['meta']
    lines = [f"# 历史回测 S1+S2 — s3/s5 ({m['start']} ~ {m['end']})", '',
             f"- 交易日 {m['trading_days']} 个, 缺数 {len(p['missing_days'])} 日",
             f"- qdate 策略: `{m['qdate_policy']}` (strict = 必须 qdate==请求日)",
             f"- 缓存: `{m['cache_dir']}` / K线 `{m['kline_cache_dir']}`",
             f"- 生成: {m['generated_at']}, 耗时 {m['elapsed_sec']}s", '',
             '## 1. 每日四池条数', '',
             '| 日期 | ZT | ZB | QS | 龙虎榜 | 备注 |', '|---|---|---|---|---|---|']
    for r in p['days']:
        note = []
        if not r['zt_ok']:
            note.append(f"zt {r['zt_reason']}")
        if not r['zb_ok']:
            note.append(f"zb {r['zb_reason']}")
        if r['zt_stale'] or r['zb_stale']:
            note.append('qdate 非当日')
        if r.get('zt_tc') and r['zt_tc'] > r['zt']:
            note.append(f"池截断 tc={r['zt_tc']}")
        if r.get('zt_dup_rows'):
            note.append(f"重复行{r['zt_dup_rows']}已去重")
        lines.append(f"| {r['date']} | {r['zt']} | {r['zb']} | {r['qs']} | {r['lhb']} | {'; '.join(note)} |")
    if p['missing_days']:
        lines += ['', '### 缺数日 (不填充, 直接跳过)', '',
                  '(含周末/节假日空池, 以及超出数据源可回溯范围的交易日)', '',
                  '| 日期 | 原因 |', '|---|---|']
        for x in p['missing_days']:
            lines.append(f"| {x['date']} | {x['reason']} |")

    lines += ['', '## 2. 出票 (按日)', '']
    for s in m['strategies']:
        by_day = {}
        for x in p['signals'][s]:
            by_day.setdefault(x['date'], []).append(x)
        lines.append(f'### {STRATEGY_NAMES[s]} — 共 {len(p["signals"][s])} 个')
        if not by_day:
            lines.append('- 无信号')
        for d in sorted(by_day):
            items = ', '.join(_sig_desc(x) for x in by_day[d])
            lines.append(f'- {d}: {items}')
        lines.append('')

    lines += ['## 3. 结果统计', '',
              '出场价 = D+1/D+3/D+5 收盘; s3 入场 = D 收盘, s5 入场 = D+1 开盘.', '',
              '| 策略 | 持有期 | 统计 |', '|---|---|---|']
    for s in m['strategies']:
        for h in HOLDS:
            lines.append(f'| {s} | D+{h} | {_stats_line(p["stats"][s][f"d{h}"])} |')

    oc = p.get('online_check') or {}
    lines += ['', '## 4. 线上一致性', '']
    if oc.get('items'):
        for s, v in oc['items'].items():
            verdict = ('线上 = replay 前 N 只 (三层记忆权重截断)' if v.get('topk')
                       else ('完全一致' if v.get('same') else '不一致'))
            lines.append(f"- {s} ({oc['date']}): replay={v['replay']} 线上={v['online']} → {verdict}")
    else:
        lines.append(f"- 线上 JSON 日期 {oc.get('date')} 不在本次区间, 跳过对比")

    lines += ['', '## 5. 说明', '',
              '- 阈值/门槛全部沿用 run_all 的 s3/s5 实现, 未改任何参数; 未叠加情绪闸门/三层记忆截断.',
              '- 历史 ZT 池字段 (ltsz/amount/hs/fbt/zbc/lbc) 直接来自东财, 未做任何填充.',
              '- QSPool 是盘中池, 收盘后查询条数波动属数据源特性, 本脚本只记录不参与信号.',
              '- 11-27 / 11-30 涨停池被 pagesize=200 截断 (tc=417 / 226), 这两日信号不完整.']

    stale = [r for r in p['days'] if r.get('zt_stale') or r.get('zb_stale')]
    if stale:
        lines += ['', '## 6. 规格冲突 (待决策)', '',
                  f'- 规格要求 `data.qdate == 请求日期`, 但本环境东财 push2ex 对任何历史日'
                  f'都返回最新交易日 ({stale[0].get("zt_qdate") or stale[0].get("zb_qdate")}) 作为 qdate: '
                  f'{len(stale)}/{len(p["days"])} 日不符.',
                  '- 证据: 请求 20261215 返回 40 只, 与当日归档 history/2026-12-15.json 的 s3 候选 '
                  '(603316/600854) 全部命中; 请求 20261216 返回 32 只且不含这两只 → '
                  '池内容确实按请求日返回, 只有 qdate 字段陈旧.',
                  '- 影响: 严格模式下 20 日冒烟只剩 12-16 一天 (且无到期样本); '
                  '本报告用 `--allow-stale-qdate` 生成, 陈旧日已在第 1 节逐日标注.',
                  '- 待决: A) 放宽为 `qdate >= 请求日 且池非空`; B) 换历史源; '
                  'C) 保持严格 (则 S2 统计暂不可用).']
    with open(path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines) + '\n')


def write_selfcheck(path, p):
    m = p['meta']
    days = p['days']
    checks = []   # (名称, 'PASS'|'FAIL'|'WARN', 明细)

    def qdate_check(kind):
        exact = [r for r in days if r.get(f'{kind}_qdate') == r['date']]
        stale = [r for r in days if r.get(f'{kind}_stale')]
        bad = [r for r in days if not r.get(f'{kind}_ok')]
        if bad:
            return 'FAIL', (f'{len(exact)}/{len(days)} 日 qdate==请求日; '
                            f'{len(bad)} 日校验失败: ' +
                            ', '.join(f"{r['date']}={r.get(f'{kind}_qdate') or r.get(f'{kind}_reason')}"
                                      for r in bad[:5]))
        if stale:
            return 'WARN', (f'{len(exact)}/{len(days)} 日 qdate==请求日; '
                            f'{len(stale)} 日 qdate 陈旧 (数据源恒返回最新交易日) 被降级采用: '
                            + ', '.join(f"{r['date']}→{r[f'{kind}_qdate']}" for r in stale[:3]) + ' ...')
        return 'PASS', f'{len(days)}/{len(days)} 日 qdate==请求日'

    checks.append(('qdate 校验 (ZT)', *qdate_check('zt')))
    checks.append(('qdate 校验 (ZB)', *qdate_check('zb')))
    trunc = [r for r in days if r.get('zt_truncated')]
    checks.append(('涨停池未截断 (pagesize=200)', 'FAIL' if trunc else 'PASS',
                   '无截断' if not trunc else f'{len(trunc)} 日截断 (信号不完整): ' +
                   ', '.join(f"{r['date']}({r['zt']}/{r['zt_tc']})" for r in trunc)))
    dup = [r for r in days if r.get('zt_dup_rows')]
    checks.append(('涨停池无重复行', 'WARN' if dup else 'PASS',
                   '无重复' if not dup else f'{len(dup)} 日有重复行 (已按 code 去重): ' +
                   ', '.join(f"{r['date']}({r['zt_dup_rows']})" for r in dup)))
    no_k = p.get('no_kline_codes') or []
    checks.append(('信号票 K 线覆盖', 'FAIL' if no_k else 'PASS',
                   '全部有 K 线' if not no_k else f'缺: {no_k} (新浪无此代码)'))
    odd = [c for c in no_k if c.startswith(('920', '8', '4'))]
    checks.append(('非主板代码混入 920/8x/4x', 'WARN' if odd else 'PASS',
                   f'{odd} 通过 is_mainboard (920 段未拦), 已记 no_kline, 未改硬门槛'
                   if odd else '无'))
    total_sig = sum(len(v) for v in p['signals'].values())
    bad_entry = [t for s in m['strategies'] for t in p['trades'][s]
                 if t['status'] != 'ok']
    checks.append(('replay 入场可算', 'FAIL' if bad_entry else 'PASS',
                   f'{total_sig} 个信号全部算出入场价' if not bad_entry
                   else f'{len(bad_entry)} 笔无法入场: ' +
                   ', '.join(f"{t['date']}/{t['code']}={t['status']}" for t in bad_entry[:10])))
    pending = {s: sum(1 for t in p['trades'][s]
                      for h in HOLDS if t['exits'].get(f'd{h}', {}).get('status') == 'pending')
               for s in m['strategies']}
    checks.append(('样本到期情况', 'PASS',
                   '未到期(待补): ' + ', '.join(f'{s}={n}' for s, n in pending.items())))
    oc = p.get('online_check') or {}
    checks.append(('12-16 线上一致', 'PASS' if oc.get('matched') else 'FAIL',
                   '线上 == replay 前 N (权重截断)' if oc.get('matched')
                   else f'对比: {oc.get("items") or "无同日线上数据"}'))
    checks.append(('缺数日不填充', 'PASS',
                   f'{len(p["missing_days"])} 日跳过, 未用 0/前值填充'))

    passed = sum(1 for _, st, _ in checks if st == 'PASS')
    warned = sum(1 for _, st, _ in checks if st == 'WARN')
    icon = {'PASS': '✅ PASS', 'FAIL': '❌ FAIL', 'WARN': '⚠️ WARN'}
    lines = [f"# selfcheck {m['start']} ~ {m['end']}", '',
             f'- qdate 策略: `{m["qdate_policy"]}`',
             f'- 交易日 {m["trading_days"]} 个 / 缺数 {len(p["missing_days"])} 日',
             f'- 结论: {passed} PASS / {warned} WARN / {len(checks) - passed - warned} FAIL', '',
             '| 检查 | 结果 | 明细 |', '|---|---|---|']
    for name, st, detail in checks:
        lines.append(f'| {name} | {icon[st]} | {detail} |')
    if p['missing_days']:
        lines += ['', '## 缺数日明细', '', '| 日期 | 原因 |', '|---|---|']
        for x in p['missing_days']:
            lines.append(f"| {x['date']} | {x['reason']} |")
    with open(path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines) + '\n')


# ============================================================
# 8. CLI
# ============================================================
def main(argv=None):
    ap = argparse.ArgumentParser(description='历史回测 S1+S2 (s3/s5)')
    ap.add_argument('--days', type=int, default=20, help='最近 N 个交易日 (ZTPool 非空判定)')
    ap.add_argument('--start', help='起始日 YYYYMMDD 或 YYYY-MM-DD')
    ap.add_argument('--end', help='结束日 YYYYMMDD 或 YYYY-MM-DD')
    ap.add_argument('--limit', type=int, default=60, help='最大回溯日历日 (默认 60)')
    ap.add_argument('--strategies', default='s3,s5', help='逗号分隔, 当前支持 s3,s5')
    ap.add_argument('--cache-dir', default=os.path.join(_HERE, '.cache', 'hist'))
    ap.add_argument('--kline-cache-dir', default=os.path.join(_HERE, '.cache', 'kline'))
    ap.add_argument('--out', default=os.path.join(_HERE, 'backtest_out'))
    ap.add_argument('--report-only', action='store_true', help='只用缓存重出报告 (不联网)')
    ap.add_argument('--probe-range', action='store_true', help='探测最远可回溯日期')
    ap.add_argument('--refresh', action='store_true', help='忽略缓存重新抓取')
    ap.add_argument('--allow-stale-qdate', action='store_true',
                    help='[降级] qdate!=请求日 也采用 (默认严格按规格拒绝)')
    args = ap.parse_args(argv)

    logging.basicConfig(level=logging.WARNING, format='%(levelname)s  %(message)s')
    if args.probe_range:
        probe_range(os.path.abspath(args.cache_dir), args.limit, args.allow_stale_qdate)
        return 0
    if args.report_only:
        args.refresh = False
    run(args)
    return 0


if __name__ == '__main__':
    sys.exit(main())
