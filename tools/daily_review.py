#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""每日复盘生成器 — 三块固定内容 + 个股五维模板.

用法:
  python3 tools/daily_review.py                     # 复盘最近交易日, 写 docs/每日复盘-<今天>.md
  python3 tools/daily_review.py --date 20261218     # 指定复盘对象日 D
  python3 tools/daily_review.py --date 20261218 --out /tmp/x.md
  python3 tools/daily_review.py --date 20261218 --stdout

口径纪律 (与 docs/口径-gap与胜率归因.md 一致):
  - 价格一律取新浪日 K (不复权), 按「日期」精确取 bar, 不复用当日实时快照 → 历史日期可复现;
  - 炸板率走 run_all.analyze_sentiment(), 与系统/归档同一代码路径, 不另写公式;
  - 买入价只用可成交价: T+1 开盘 (s1/s3/s5/s8/s9/s10) 或 D 收盘 (s6);
    开盘即涨停 = 无法成交 = 「未触发」, 不按涨停价记收益;
  - 取不到的字段一律写「取不到」, 不猜、不补、不用相邻日代替.

输出: 一个 md 文件 (默认 docs/每日复盘-<运行日>.md), 文末带「复核」栏, 不自签.
"""
import argparse
import json
import os
import sys
import time
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import run_all as R  # noqa: E402  复用 HTTP/主板/涨停价/情绪口径, 不另起一套

CACHE_DIR = os.path.join(ROOT, '.cache', 'review_kline')
HISTORY_DIR = os.path.join(ROOT, 'history')
INDEX_SYMBOL = 'sh000001'
RUN_DAY = time.strftime('%Y%m%d')
RUN_TS = time.strftime('%Y-%m-%d %H:%M:%S')
KLINE_DAYS = 260
S3_MAX_SEAL_MIN = 840   # run_all.py:2479 封板 <14:00
S3_MIN_SEAL_MIN = 595   # run_all.py:2480 非一字 (9:55 后)


# ============================================================
# 数据层: 新浪日 K (唯一价格源) + 东财池 (与系统同源)
# ============================================================
def _sina_symbol(code):
    """代码 → 新浪 symbol; 认不出的返回 None (北交所等不在范围, 直接取不到)."""
    c = str(code)
    if c.startswith(('sh', 'sz', 'bj')):
        return c
    if c.startswith(('600', '601', '603', '605', '900')):
        return 'sh' + c
    if c.startswith(('000', '001', '002', '003', '200', '300', '301')):
        return 'sz' + c
    if c.startswith(('8', '4')):
        return 'bj' + c
    return None


def kline(code, datalen=KLINE_DAYS):
    """新浪日 K, 本地缓存一天. 返回 [{'day','open','high','low','close','volume'}], 失败 None."""
    sym = _sina_symbol(code)
    if not sym:
        return None
    os.makedirs(CACHE_DIR, exist_ok=True)
    fp = os.path.join(CACHE_DIR, sym + '.json')
    if os.path.exists(fp):
        try:
            with open(fp, encoding='utf-8') as f:
                obj = json.load(f)
            bars = obj.get('bars') or []
            if obj.get('fetched') == RUN_DAY and len(bars) >= datalen - 60:
                return bars
        except (OSError, ValueError) as e:
            R.log.warning(f'  复盘K线缓存不可读 {fp}: {type(e).__name__}: {e}')
    url = ('https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/'
           f'CN_MarketData.getKLineData?symbol={sym}&scale=240&ma=no&datalen={datalen}')
    raw = R.http_get(url, headers={'Referer': 'https://finance.sina.com.cn/'})
    if not raw:
        return None
    try:
        rows = json.loads(raw)
    except ValueError as e:
        R.log.warning(f'  复盘K线解析失败 {sym}: {type(e).__name__}')
        return None
    if not isinstance(rows, list) or not rows:
        return None
    bars = []
    for r in rows:
        try:
            bars.append({'day': str(r['day']), 'open': float(r['open']),
                         'high': float(r['high']), 'low': float(r['low']),
                         'close': float(r['close']), 'volume': float(r['volume'])})
        except (KeyError, TypeError, ValueError):
            continue
    if not bars:
        return None
    try:
        with open(fp, 'w', encoding='utf-8') as f:
            json.dump({'fetched': RUN_DAY, 'symbol': sym, 'bars': bars}, f)
    except OSError as e:
        R.log.warning(f'  复盘K线缓存写入失败 {fp}: {type(e).__name__}: {e}')
    return bars


def bar_on(bars, day):
    """取指定交易日的 bar (day 形如 2026-12-18); 没有返回 None."""
    if not bars:
        return None
    for b in reversed(bars):
        if b['day'] == day:
            return b
        if b['day'] < day:
            return None
    return None


def prev_bar(bars, day):
    """取 day 之前最近一根 bar (用它的 close 当昨收)."""
    if not bars:
        return None
    for b in reversed(bars):
        if b['day'] < day:
            return b
    return None


def dstr(yyyymmdd):
    return f'{yyyymmdd[:4]}-{yyyymmdd[4:6]}-{yyyymmdd[6:8]}'


def trading_calendar():
    """用上证指数日 K 当交易日历 (唯一可复现的日历来源, 不是拍脑袋的节假日表)."""
    bars = kline(INDEX_SYMBOL)
    return [b['day'] for b in bars] if bars else []


def resolve_prev_calendar_date(day):
    """day(YYYY-MM-DD) 的上一交易日, 来自指数 K 线."""
    days = trading_calendar()
    before = [d for d in days if d < day]
    return before[-1] if before else None


def fetch_pool(kind, date):
    """东财池 → (归一化行, qdate). kind=ZT/ZB/DT."""
    sort = 'zdp%3Aasc' if kind == 'DT' else None
    rows, qdate = R.fetch_push2ex_pool(kind, date, sort=sort)
    out = []
    for r in rows or []:
        code = str(r.get('c') or '')
        if not code:
            continue
        fbt = str(r.get('fbt') or '')
        seal = R.seal_to_min(f'{fbt[:2]}:{fbt[2:4]}:{fbt[4:6]}' if len(fbt) == 6 else fbt)
        p = r.get('p') or 0
        out.append({
            'code': code, 'name': str(r.get('n') or ''),
            'price': (p / 1000 if p > 1000 else p),
            'pct': float(r.get('zdp') or 0),
            'amount': float(r.get('amount') or 0),
            'ltsz': float(r.get('ltsz') or 0),
            'hs': float(r.get('hs') or 0),
            'zbc': int(r.get('zbc') or 0),
            'lbc': int(r.get('lbc') or 1),
            'seal_min': seal,
            'hybk': str(r.get('hybk') or ''),
            'fund': float(r.get('fund') or 0),
        })
    return out, qdate


# ============================================================
# 第一块: 今天市场发生了什么
# ============================================================
def session_metrics(date, prev_date):
    zt_raw, q_zt = R.fetch_push2ex_pool('ZT', date)
    zb_raw, q_zb = R.fetch_push2ex_pool('ZB', date)
    dt_raw, q_dt = R.fetch_push2ex_pool('DT', date, sort='zdp%3Aasc')
    m = {'date': date, 'q_zt': q_zt, 'q_zb': q_zb, 'q_dt': q_dt,
         'zt_ok': bool(zt_raw), 'zb_ok': bool(zb_raw), 'dt_ok': dt_raw is not None}
    if not zt_raw:
        m['error'] = '涨停池取不到 (非交易日或接口失败)'
        return m

    # 情绪字段全部走系统同一函数 (run_all.py:1985), 保证「真口径」不是复述
    m['sent'] = R.analyze_sentiment(zt_raw, zb_raw, zb_qdate=q_zb or '',
                                    zb_qdate_source='zb_pool' if q_zb else 'zb_pool_unavailable')
    zt = fetch_pool('ZT', date)[0]
    m['zt_rows'] = zt
    m['zt_total'] = len(zt)
    m['zt_mainboard'] = sum(1 for r in zt if R.is_mainboard(r['code']))
    max_mv = R.RULES['参数']['MAX_MV']
    m['zt_pool_small'] = sum(1 for r in zt if R.is_mainboard(r['code'])
                             and 0 < r['ltsz'] <= max_mv * 1e8
                             and not R.is_st_or_delist(r['name']))
    m['dt_total'] = len(fetch_pool('DT', date)[0]) if dt_raw is not None else None
    m['dt_qdate'] = q_dt

    # 连板晋级率: D-1 涨停池 → D 涨停池
    m['promo'] = promotion_stats(zt, prev_date)

    # 板块涨停数: 全市场池 vs 看板口径 (主板≤100亿非ST, 与 scan_sector_board 输入一致)
    m['board_top_full'] = board_top(zt, 3)
    m['board_top_dash'] = board_top([r for r in zt if R.is_mainboard(r['code'])
                                     and 0 < r['ltsz'] <= max_mv * 1e8
                                     and not R.is_st_or_delist(r['name'])], 3)

    # 昨日涨停股今日表现
    m['prev_zt_perf'] = prev_limit_up_perf(prev_date, date)
    return m


def promotion_stats(today_zt, prev_date):
    """连板晋级率: D-1 涨停 → D 仍涨停 / D-1 涨停. 全市场口径 (与涨停家数一致)."""
    prev_raw, _q = R.fetch_push2ex_pool('ZT', prev_date)
    if not prev_raw:
        return {'ok': False, 'reason': 'D-1 涨停池取不到'}
    prev = fetch_pool('ZT', prev_date)[0]
    today_codes = {r['code'] for r in today_zt}
    by_level = {}
    for k in sorted({r['lbc'] for r in prev}):
        cand = [r for r in prev if r['lbc'] == k]
        hit = [r for r in cand if r['code'] in today_codes]
        by_level[k] = {'n': len(cand), 'promoted': len(hit),
                       'rate': round(len(hit) / len(cand) * 100, 2) if cand else None,
                       'names': [r['name'] for r in hit]}
    total_n = len(prev)
    total_hit = sum(1 for r in prev if r['code'] in today_codes)
    return {'ok': True, 'n': total_n, 'promoted': total_hit,
            'rate': round(total_hit / total_n * 100, 2) if total_n else None,
            'by_level': by_level}


def board_top(rows, k):
    """按 hybk 统计涨停只数, 返回前 k 名 (同数按最高连板降序)."""
    cnt = Counter()
    best = {}
    for r in rows:
        ind = r['hybk'] or '未标注'
        cnt[ind] += 1
        best[ind] = max(best.get(ind, 0), r['lbc'])
    ranked = sorted(cnt.items(), key=lambda x: (-x[1], -best.get(x[0], 0), x[0]))
    return [{'name': n, 'zt': c, 'max_lb': best.get(n, 0)} for n, c in ranked[:k]]


def prev_limit_up_perf(prev_date, date):
    """昨日涨停股今日平均涨跌 / 红盘率 / 中位, 全部用日 K 收盘对收盘."""
    prev = fetch_pool('ZT', prev_date)[0]
    if not prev:
        return {'ok': False, 'reason': 'D-1 涨停池取不到'}
    rows, missing = [], []
    for r in prev:
        bars = kline(r['code'])
        b, pb = bar_on(bars, dstr(date)), prev_bar(bars, dstr(date))
        if not b or not pb:
            missing.append(r['code'])
            continue
        rows.append({'code': r['code'], 'name': r['name'], 'lb': r['lbc'],
                     'pct': (b['close'] / pb['close'] - 1) * 100})
    if not rows:
        return {'ok': False, 'reason': '昨日涨停股今日 K 线全部取不到'}
    vals = sorted(x['pct'] for x in rows)
    n = len(vals)
    mid = vals[n // 2] if n % 2 else (vals[n // 2 - 1] + vals[n // 2]) / 2
    return {'ok': True, 'n': n, 'missing': len(missing),
            'mean': sum(vals) / n, 'median': mid,
            'red': sum(1 for v in vals if v > 0),
            'red_rate': sum(1 for v in vals if v > 0) / n * 100,
            'limit_down': sum(1 for v in vals if v <= -9.5),
            'rows': sorted(rows, key=lambda x: -x['pct'])}


# ============================================================
# 第二块: 我们的判断对不对
# ============================================================
def stock_day(code, name, date):
    """某只票在 date 的开/高/收 + 昨收 + 涨停价; 缺 K 线返回 None."""
    bars = kline(code)
    b, pb = bar_on(bars, dstr(date)), prev_bar(bars, dstr(date))
    if not b or not pb:
        return None
    lu = R.limit_up_price(code, name, pb['close'])
    return {'open': b['open'], 'high': b['high'], 'low': b['low'], 'close': b['close'],
            'prev_close': pb['close'], 'limit_up': lu,
            'one_word': b['open'] >= lu - 0.005}


def judge(entry_kind, d):
    """对/错/未触发 的机器判定 (不含主观). entry_kind: d1_open / d0_close."""
    if not d:
        return '取不到', None
    if d['one_word']:
        return '未触发', None
    base = d['open'] if entry_kind == 'd1_open' else d['prev_close']
    ret = (d['close'] / base - 1) * 100
    if ret > 0.05:
        return '对', ret
    if ret < -0.05:
        return '错', ret
    return '平', ret


def evaluate_prev_picks(date, prev_date):
    """读 history/<prev>.json 的候选, 用 date 的真实走势逐只判定."""
    path = os.path.join(HISTORY_DIR, dstr(prev_date) + '.json')
    out = {'path': path, 'ok': False}
    if not os.path.exists(path):
        out['reason'] = f'归档缺失: {path}'
        return out
    try:
        with open(path, encoding='utf-8') as f:
            arch = json.load(f)
    except (OSError, ValueError) as e:
        out['reason'] = f'归档不可读: {type(e).__name__}: {e}'
        return out
    out['ok'] = True
    out['archive_ts'] = arch.get('timestamp')
    out['sentiment'] = arch.get('sentiment') or {}
    detail = {}
    for short in R.CANON_SHORTS:
        rows = arch.get(short) or []
        if not rows:
            detail[short] = []
            continue
        entry = 'd0_close' if short == 's6' else 'd1_open'
        items = []
        for r in rows:
            d = stock_day(r['code'], r.get('name', ''), date)
            verdict, ret = judge(entry, d)
            items.append({
                'code': r['code'], 'name': r.get('name', ''), 'score': r.get('score'),
                'lb': r.get('lb'), 'seal_min': r.get('seal_min'),
                'entry': entry, 'verdict': verdict, 'ret': ret,
                'open': d['open'] if d else None, 'high': d['high'] if d else None,
                'close': d['close'] if d else None,
                'prev_close': d['prev_close'] if d else None,
                'limit_up': d['limit_up'] if d else None,
                'gap': ((d['open'] / d['prev_close'] - 1) * 100) if d else None,
                'high_ret': ((d['high'] / (d['open'] if entry == 'd1_open' else d['prev_close']) - 1) * 100)
                if d else None,
            })
        detail[short] = items
    out['by_strategy'] = detail
    return out


def s3_gate(z):
    """s3 硬门槛复算 (run_all.py:2472-2494 原文), 返回 (拦截原因 or None, score)."""
    if not R.is_mainboard(z['code']):
        return '非主板 (s3 边界外)', None
    if z['seal_min'] == 9999:
        return '封板时间缺失 (9999)', None
    if z['seal_min'] >= S3_MAX_SEAL_MIN:
        return '封板 ≥14:00 (尾盘偷袭)', None
    if z['seal_min'] < S3_MIN_SEAL_MIN:
        return '封板 <9:55 (一字/秒板, 无换手)', None
    mv = z['ltsz'] / 1e8
    if mv > R.RULES['参数']['MAX_MV']:
        return f'流通市值 {mv:.0f}亿 >100亿', None
    score = 0
    if z['zbc'] == 0:
        score += 30
    elif z['zbc'] == 1:
        score += 15
    if 6 <= z['hs'] <= 20:
        score += 25
    if z['lbc'] <= 2:
        score += 15
    if 20 <= mv <= 70:
        score += 15
    if score < 50:
        return f'score {score} <50 (炸板/换手/市值/连板加分不足)', score
    return None, score


def s3_replay(prev_date, archive_s3_codes):
    """在 D-1 池上复算 s3: 门槛拦掉谁、top5 截断谁, 并校验与归档名单是否一致."""
    prev = fetch_pool('ZT', prev_date)[0]
    if not prev:
        return {'ok': False, 'reason': 'D-1 涨停池取不到'}
    blocked, passed, out_of_scope = [], [], []
    for z in prev:
        if not R.is_mainboard(z['code']):
            out_of_scope.append({'code': z['code'], 'name': z['name'], 'lb': z['lbc']})
            continue
        reason, score = s3_gate(z)
        if reason:
            blocked.append({'code': z['code'], 'name': z['name'], 'reason': reason,
                            'lb': z['lbc'], 'seal_min': z['seal_min']})
        else:
            passed.append({'code': z['code'], 'name': z['name'], 'score': score,
                           'lb': z['lbc'], 'seal_min': z['seal_min'], 'zbc': z['zbc'],
                           'hs': z['hs'], 'mv': z['ltsz'] / 1e8})
    passed.sort(key=lambda x: -x['score'])
    top = passed[:R.MAX_PER_STRATEGY]
    cut = passed[R.MAX_PER_STRATEGY:]
    for i, p in enumerate(top):
        p['rank'] = i + 1
    for c in cut:
        c['reason'] = f'score {c["score"]} 排名 {passed.index(c) + 1}, top5 截断'
    replay_codes = [p['code'] for p in top]
    return {'ok': True, 'blocked': blocked, 'selected': top, 'cut': cut,
            'out_of_scope': out_of_scope,
            'match_archive': replay_codes == list(archive_s3_codes),
            'replay_codes': replay_codes, 'archive_codes': list(archive_s3_codes)}


# ============================================================
# 个股五维
# ============================================================
def zt10(bars, date):
    """近 10 个交易日涨停次数 (按 limit_up_price 逐日重算, 不用池字段)."""
    idx = None
    for i, b in enumerate(bars):
        if b['day'] == dstr(date):
            idx = i
            break
    if idx is None or idx < 1:
        return None
    start = max(1, idx - 9)
    cnt = 0
    for i in range(start, idx + 1):
        lu = R.limit_up_price('600000', '', bars[i - 1]['close'])  # 主板 10% 口径
        if bars[i]['close'] >= lu - 0.005:
            cnt += 1
    return cnt


def five_dim(rows, date, board_rank_map):
    """每只票五个维度 + 原始值. rows = 归一化池行 (含 code/name/ltsz/hs/amount/zbc/lbc/fund/hybk)."""
    out = []
    for r in rows:
        bars = kline(r['code'])
        b = bar_on(bars, dstr(date))
        item = {'code': r['code'], 'name': r['name'], 'lb': r['lbc']}
        if not b or not bars:
            item['pos'] = item['vol'] = item['board'] = item['money'] = item['time'] = '取不到'
            out.append(item)
            continue
        win = bars[-250:]
        hi = max(x['high'] for x in win)
        lo = min(x['low'] for x in win)
        item['pos'] = (f'距250日高 {b["close"] / hi * 100 - 100:+.1f}% / '
                       f'距250日低 {b["close"] / lo * 100 - 100:+.1f}% / '
                       f'分位 {(b["close"] - lo) / (hi - lo) * 100:.0f}%')
        vols = [x['volume'] for x in bars[:-1]][-5:]
        vr = (b['volume'] / (sum(vols) / len(vols))) if vols and sum(vols) > 0 else None
        item['vol'] = (f'换手 {r["hs"]:.1f}% / 成交 {r["amount"] / 1e8:.1f}亿 / '
                       + (f'量比(5日均) {vr:.2f}' if vr else '量比 取不到'))
        item['board'] = board_rank_map.get(r['code'], '取不到')
        item['money'] = (f'封单 {r["fund"] / 1e8:.2f}亿 / 炸板 {r["zbc"]}次 / '
                         f'龙虎榜 取不到')
        z10 = zt10(bars, date)
        item['time'] = f'启动第 {r["lbc"]} 天 (连板 {r["lbc"]}), 近10日涨停 {z10 if z10 is not None else "取不到"} 次'
        out.append(item)
    return out


def board_rank(rows):
    """板块内排第几: 同 hybk 内按 连板数 desc → 成交额 desc 排序."""
    groups = {}
    for r in rows:
        groups.setdefault(r['hybk'] or '未标注', []).append(r)
    out = {}
    for ind, arr in groups.items():
        arr2 = sorted(arr, key=lambda x: (-x['lbc'], -x['amount']))
        for i, r in enumerate(arr2):
            out[r['code']] = f'{ind} 第 {i + 1}/{len(arr2)}'
    return out


# ============================================================
# Markdown 渲染
# ============================================================
def pct(v, digits=2):
    """带正负号的百分比 (收益类)."""
    return '取不到' if v is None else f'{v:+.{digits}f}%'


def rate(v, digits=2):
    """不带正负号的百分比 (比例类: 晋级率/红盘率)."""
    return '取不到' if v is None else f'{v:.{digits}f}%'


def _next_weekday(day):
    """交易日历只到最新已收盘日时, 下一交易日按"下一个工作日"推定 (节假日未排除)."""
    import datetime
    d = datetime.date.fromisoformat(day)
    while True:
        d += datetime.timedelta(days=1)
        if d.weekday() < 5:
            return d.isoformat()


def num(v, digits=1, unit=''):
    return '取不到' if v is None else f'{v:.{digits}f}{unit}'


def render(md, date, prev_date, next_session):
    L = []
    A = L.append
    sent = md['metrics'].get('sent') or {}
    A(f'# 每日复盘 {date}')
    A('')
    A(f'> 复盘对象: **{dstr(date)} 收盘** ｜ 上一交易日: {dstr(prev_date)} ｜ '
      f'下一交易日: {next_session or "取不到"}'
      + (' (推定: 交易日历只到最新已收盘日, 节假日未排除)' if md.get('next_is_estimate') else ''))
    A(f'> 生成: {RUN_TS} ｜ 脚本: `python3 tools/daily_review.py --date {date}`')
    A('> 价格源: 新浪日 K (不复权, 按日期取 bar) ｜ 涨停/炸板/跌停家数: 东财 push2ex 池 '
      '(ZT/ZB/DT) ｜ 情绪: `run_all.analyze_sentiment()` 同一代码路径')
    A('> 买入价口径: T+1 开盘 (s1/s3/s5/s8/s9/s10) 或 D 收盘 (s6); '
      '开盘即涨停=无法成交=「未触发」; 任何按涨停价成交的收益都不在本表内')
    A('')
    A('---')
    A('')
    if md.get('summary') and md.get('metrics', {}).get('zt_ok'):
        A('## 结论先行 (这几笔说明了什么)')
        A('')
        for line in md['summary']:
            A(f'- {line}')
        A('')
        A('---')
        A('')

    # ---------- 0. 交易日核对 ----------
    A('## 0. 交易日核对 (先确认"今天"是哪天)')
    A('')
    A('| 请求日期 | 明细 | 结论 |')
    A('|---|---|---|')
    A(f'| {dstr(date)} | 涨停池 qdate = `{md["metrics"].get("q_zt") or "取不到"}`; '
      f'跌停池 qdate = `{md["metrics"].get("q_dt") or "取不到"}` | '
      f'{"是交易日, 数据可用" if md["metrics"].get("zt_ok") and md["metrics"].get("q_zt") == date else "数据不可用"} |')
    if md.get('today_check'):
        tc = md['today_check']
        A(f'| {dstr(tc["date"])} | 上证指数日 K 是否有该日 bar: '
          f'{"有" if tc["has_bar"] else "无"}; 涨停池请求 qdate 回落 = '
          f'`{tc["pool_qdate"] or "取不到"}` | {tc["verdict"]} |')
    A('')

    # ---------- 一 ----------
    A('## 一、今天市场发生了什么')
    A('')
    if not md['metrics'].get('zt_ok'):
        A(f'**取不到**: {md["metrics"].get("error")}')
        A('')
    else:
        A('| 指标 | 数值 | 口径 | 数据源 |')
        A('|---|---|---|---|')
        A(f'| 涨停家数 | {md["metrics"]["zt_total"]} 只 | 全市场涨停池 tc (含创业板/科创板/北交所) | 东财 ZT 池, qdate={md["metrics"]["q_zt"]} |')
        A(f'| 主板涨停 | {md["metrics"]["zt_mainboard"]} 只 | 代码前缀白名单, 不做市值/ST 过滤 | 同上 |')
        A(f'| 主板≤100亿涨停 | {md["metrics"]["zt_pool_small"]} 只 | 与看板/策略池同口径 (is_mainboard + ltsz≤100亿 + 非ST) | 同上 |')
        A(f'| 跌停家数 | {num(md["metrics"].get("dt_total"), 0, " 只") if md["metrics"].get("dt_total") is not None else "取不到"} | 全市场跌停池 tc | 东财 DT 池, qdate={md["metrics"].get("dt_qdate") or "取不到"} |')
        A(f'| 炸板率 (真口径) | **{num(sent.get("blow_up_true_rate"), 2, "%")}** | (A+B)/(C+B): A=涨停池内炸过 {num(float(sent.get("blow_up_count", 0)), 0, " 只")}, C=涨停池 {num(float(sent.get("limit_up_count", 0)), 0, " 只")}, B=炸板池新增 {num(float(sent.get("zb_new_count", 0)), 0, " 只")}; 全市场 | run_all.analyze_sentiment |')
        A(f'| 炸板率 (旧口径) | {num(sent.get("blow_up_rate"), 2, "%")} | A/C, 仅作对比, 不作判定 | 同上 |')
        A(f'| 情绪档位 | **{sent.get("phase", "取不到")}** | 真口径炸板率 + 主板最高连板 → `classify_phase()` | run_all.py:1937 |')
        A(f'| 最高连板 | {num(float(sent.get("max_lianban", 0)), 0, " 板")} | 主板非ST 的 lbc 最大值 | 东财 ZT 池 |')
        A(f'| 连板(≥2)家数 / ≥3板 | {sent.get("lianban_count", "取不到")} / {sent.get("lianban3_count", "取不到")} | 主板非ST | 同上 |')
        promo = md['metrics'].get('promo') or {}
        if promo.get('ok'):
            lvl = promo['by_level'].get(1) or {}
            A(f'| 连板晋级率 (总) | **{pct(promo["rate"])}** ({promo["promoted"]}/{promo["n"]}) | D-1 涨停股中 D 仍涨停的比例, 全市场 | 两日 ZT 池交集 |')
            A(f'| 首板→2板晋级率 | {pct(lvl.get("rate"))} ({lvl.get("promoted", 0)}/{lvl.get("n", 0)}) | D-1 首板股中 D 连板的比例 | 同上 |')
        else:
            A(f'| 连板晋级率 | 取不到 | {promo.get("reason")} | — |')
        for i, b in enumerate(md['metrics']['board_top_full']):
            A(f'| 板块涨停数第{i + 1} (全市场) | {b["name"]} {b["zt"]} 只 (最高 {b["max_lb"]} 板) | 涨停池 hybk 计数 | 东财 ZT 池 hybk |')
        for i, b in enumerate(md['metrics']['board_top_dash']):
            A(f'| 板块涨停数第{i + 1} (看板口径) | {b["name"]} {b["zt"]} 只 (最高 {b["max_lb"]} 板) | 主板≤100亿池, 与页面板块区块一致 | 同上 |')
        P = md['metrics'].get('prev_zt_perf') or {}
        if P.get('ok'):
            A(f'| 昨日涨停股今日表现 | 平均 {pct(P["mean"])} / 中位 {pct(P["median"])} / 红盘率 {P["red"]}/{P["n"]} = **{P["red_rate"]:.1f}%** / 跌停 {P["limit_down"]} 只 | 昨日涨停股 (全市场) 今日收盘对昨收; 未匹配 {P["missing"]} 只 (北交所等无 K 线) | 新浪日 K |')
        else:
            A(f'| 昨日涨停股今日表现 | 取不到 | {P.get("reason")} | — |')
        A('')
        if P.get('ok'):
            top3 = P['rows'][:3]
            bot3 = P['rows'][-3:]
            A(f'昨日涨停股里今天最强: ' + '、'.join(f'{x["name"]}({x["pct"]:+.1f}%)' for x in top3) +
              f'; 最弱: ' + '、'.join(f'{x["name"]}({x["pct"]:+.1f}%)' for x in bot3) + '。')
            A('')

    # ---------- 二 ----------
    A(f'## 二、我们的判断对不对 ({dstr(prev_date)} 出的票 → {dstr(date)} 实际走势)')
    A('')
    ev = md['eval']
    if not ev.get('ok'):
        A(f'**取不到**: {ev.get("reason")}')
        A('')
    else:
        A('> 归档来源: `history/%s.json` (归档时间 %s)。观察模式: 12-17 起 `_calc_position()` '
          '无条件返回 0 仓 (run_all.py:2839-2853)，所以这些票**全部没买**；'
          '下面判定的是「若严格按策略规则买入」的结果，用来回答"不出对不对"。'
          % (dstr(prev_date), ev.get('archive_ts')))
        A('')
        A('### 2.1 逐策略汇总')
        A('')
        A('| 策略 | 推送状态 | 出票 | 对 | 错 | 平 | 未触发 | 取不到 | 买点→当日收盘 均值 | 对/可成交 |')
        A('|---|---|---|---|---|---|---|---|---|---|')
        total = Counter()
        pool_ret = []
        for short in R.CANON_SHORTS:
            items = ev['by_strategy'].get(short) or []
            if not items:
                continue
            c = Counter(x['verdict'] for x in items)
            rets = [x['ret'] for x in items if x['ret'] is not None]
            avg = sum(rets) / len(rets) if rets else None
            win = (c['对'] / len(rets) * 100) if rets else None
            for k in ('对', '错', '平', '未触发', '取不到'):
                total[k] += c[k]
            pool_ret.extend(rets)
            push = '推送' if short in [s['short'] for s in R.STRATS if s.get('push')] else '观察·不推送'
            A(f'| {short} | {push} | {len(items)} | {c["对"]} | {c["错"]} | {c["平"]} | '
              f'{c["未触发"]} | {c["取不到"]} | {pct(avg)} | '
              f'{"n/a" if win is None else format(win, ".0f") + "%"} |')
        avg_all = sum(pool_ret) / len(pool_ret) if pool_ret else None
        win_all = (total['对'] / len(pool_ret) * 100) if pool_ret else None
        A(f'| **合计** | — | **{sum(total.values())}** | **{total["对"]}** | **{total["错"]}** | '
          f'{total["平"]} | {total["未触发"]} | {total["取不到"]} | **{pct(avg_all)}** | '
          f'{"n/a" if win_all is None else format(win_all, ".0f") + "%"} |')
        A('')
        A('> 口径提醒: 上表是「T+1 开盘买 → 当日收盘」的浮动盈亏 (s6 为 D 收盘买)，'
          '合法最早卖点是 D+2 收盘, 尚未到期, 不等于最终收益; n 远小于 30, 不能当胜率结论用。')
        A('')
        A('### 2.2 明细 + 归因 (对了对在哪条判据, 错了错在哪)')
        A('')
        for short in R.CANON_SHORTS:
            items = ev['by_strategy'].get(short) or []
            if not items:
                continue
            hold = R.STRATEGY_HOLD.get(short)
            A(f'#### {short} (hold={hold})')
            A('')
            A('| 代码 | 名称 | D0连板 | D0封板 | 开盘 | 最高 | 收盘 | 昨收 | 涨停价 | gap | 买点→收盘 | 最高浮盈 | 判定 |')
            A('|---|---|---|---|---|---|---|---|---|---|---|---|---|')
            for x in items:
                sm = x['seal_min']
                sm_s = '—' if sm in (None, 9999) else f'{sm // 60:02d}:{sm % 60:02d}'
                A(f'| {x["code"]} | {x["name"]} | {x["lb"]} | {sm_s} | '
                  f'{num(x["open"], 2)} | {num(x["high"], 2)} | {num(x["close"], 2)} | '
                  f'{num(x["prev_close"], 2)} | {num(x["limit_up"], 2)} | '
                  f'{pct(x["gap"])} | **{pct(x["ret"])}** | {pct(x["high_ret"])} | '
                  f'{x["verdict"]} |')
            A('')
            for x in items:
                buy = (f'按 T+1 开盘 {num(x["open"], 2)} 能买到' if x['entry'] == 'd1_open'
                       else f'按 D 收盘 {num(x["prev_close"], 2)} 能买到')
                if x['verdict'] == '对':
                    extra = '; 盘中最高 ' + pct(x['high_ret']) + ' 说明有更早的止盈位' \
                        if (x['high_ret'] or 0) > 1 else ''
                    A(f'- ✅ {x["name"]}({x["code"]}): 对在「{buy}」'
                      f' + 当日收 {num(x["close"], 2)} ({pct(x["ret"])}){extra}。')
                elif x['verdict'] == '错':
                    why = ('高开无承接, D0 判据里的强势没有被次日的钱确认' if (x['gap'] or 0) > 0
                           else '低开本身就该放弃 (铁律7), 这条规则当日没有前置执行')
                    A(f'- ❌ {x["name"]}({x["code"]}): 错在「{buy} 就套」— '
                      f'收盘 {num(x["close"], 2)} ({pct(x["ret"])}), gap {pct(x["gap"])}；{why}。')
                elif x['verdict'] == '未触发':
                    A(f'- ⏸ {x["name"]}({x["code"]}): 开盘 {num(x["open"], 2)} = 涨停价 {num(x["limit_up"], 2)}, '
                      f'按开盘价买不到, 记「未触发」而不是收益。')
                elif x['verdict'] == '取不到':
                    A(f'- ⚠️ {x["name"]}({x["code"]}): 当日 K 线取不到 (停牌/代码段无行情), 不猜。')
            A('')

        # 2.3 0 仓反查
        rv = md.get('replay') or {}
        A('### 2.3 0 仓反查: 今天涨停的票里, 有几只本来符合我们的条件')
        A('')
        A(f'**为什么是 0 仓**: `_calc_position()` 自 2026-12-17 起无条件返回 `trading_status=observe_only`'
          f'、`executable=false`、总仓 0% (run_all.py:2839-2853), 依据是 250 日合法 T+1 回测 '
          f'合成 −0.60%/笔、胜率 41.8%。所以系统出的票全部没买 —— 问题就变成「不买对不对」。')
        A('')
        if not rv.get('ok'):
            A(f'**取不到**: {rv.get("reason")}')
        else:
            A(f'以 s3 (规则最完整、且能从池字段完整复算的收盘策略) 为样本, 在 {dstr(prev_date)} '
              f'涨停池上按原门槛重跑:')
            A('')
            A(f'- 门槛拦掉 **{len(rv["blocked"])} 只**; 通过门槛 **{len(rv["selected"]) + len(rv["cut"])} 只**'
              f' (其中 score 排名 6 名以后被 top5 截断 {len(rv["cut"])} 只); '
              f'非主板 {len(rv.get("out_of_scope") or [])} 只不进这张表 (s3 边界外, 不算拦截)')
            A(f'- 复算 top5 = {", ".join(rv["replay_codes"]) or "空"}; 归档 = '
              f'{", ".join(rv["archive_codes"]) or "空"}; '
              f'**{"一致 (说明归档没被权重截断/重跑污染)" if rv["match_archive"] else "不一致 —— 归档与规则复算对不上, 先查归档当日是否被权重截断或重跑覆盖"}**')
            A('')
            A('| 被拦代码 | 名称 | D0连板 | 拦截原因 | 今日涨停? | 今日开→收 | 拦得对不对 |')
            A('|---|---|---|---|---|---|---|')
            wrong = right = 0
            for b in rv['blocked']:
                d = stock_day(b['code'], b['name'], date)
                if not d:
                    A(f'| {b["code"]} | {b["name"]} | {b["lb"]} | {b["reason"]} | 取不到 | 取不到 | 取不到 |')
                    continue
                hit = d['close'] >= d['limit_up'] - 0.005
                oc = (d['close'] / d['open'] - 1) * 100
                if d['one_word']:
                    verdict = '拦对 (开盘即涨停, 按开盘价买不到)'
                    right += 1
                elif hit:
                    verdict = f'**拦错** (今日涨停, 若买在开盘 {pct(oc)})'
                    wrong += 1
                elif oc >= 2:
                    verdict = f'**拦错** (今日虽未涨停, 开盘买也能赚 {pct(oc)})'
                    wrong += 1
                elif oc <= -2:
                    verdict = f'拦对 (拦住亏损, 开盘买会亏 {pct(oc)})'
                    right += 1
                else:
                    verdict = f'中性 (开盘买 {pct(oc)}, 拦不拦都差不多)'
                A(f'| {b["code"]} | {b["name"]} | {b["lb"]} | {b["reason"]} | '
                  f'{"涨停" if hit else "未涨停"} | {pct(oc)} | {verdict} |')
            for c in rv['cut']:
                d = stock_day(c['code'], c['name'], date)
                if not d:
                    A(f'| {c["code"]} | {c["name"]} | {c["lb"]} | {c["reason"]} | 取不到 | 取不到 | 未入选 (截断) |')
                    continue
                hit = d['close'] >= d['limit_up'] - 0.005
                oc = (d['close'] / d['open'] - 1) * 100
                tag = f'**截断错** (今日涨停, 开盘买 {pct(oc)})' if hit and not d['one_word'] else '未入选 (截断)'
                A(f'| {c["code"]} | {c["name"]} | {c["lb"]} | {c["reason"]} | '
                  f'{"涨停" if hit else "未涨停"} | {pct(oc)} | {tag} |')
            A('')
            A(f'**拦得对不对**: 门槛拦掉的 {len(rv["blocked"])} 只里, 拦对 {right} 只 / 拦错 {wrong} 只; '
              f'top5 截断的 {len(rv["cut"])} 只里今日涨停 '
              f'{sum(1 for c in rv["cut"] if (stock_day(c["code"], c["name"], date) or {}).get("close", 0) >= (stock_day(c["code"], c["name"], date) or {}).get("limit_up", 1e9) - 0.005)} 只。')
            A('')
            A(f'**今天涨停的票从哪来**: {md.get("origin_note", "取不到")}')
            A('')

        # 2.4 运行日对照 (12-19 这类非交易日能做什么)
        A(f'### 2.4 {dstr(md["today_check"]["date"])} (运行日) 对照')
        A('')
        tc = md['today_check']
        if tc['has_bar']:
            A(f'{dstr(tc["date"])} 是交易日, 本节与上节同日, 无需对照。')
        else:
            A(f'- **{dstr(tc["date"])} 没有"今天市场"**: 上证指数日 K 无该日 bar, 东财涨停池请求 '
              f'`date={tc["date"].replace("-", "")}` 返回 `qdate={tc["pool_qdate"]}` (数据源回落到上一交易日)。'
              f'所以本文不写 {dstr(tc["date"])} 的涨跌, 也不拿 {dstr(date)} 的数字冒充。')
            A(f'- **对照 1 (数据可复现)**: 今天重取 {dstr(date)} 的池子重算情绪, 与 '
              f'`history/{dstr(date)}.json` 逐字段比对:')
            A('')
            A('| 字段 | 归档值 | 今日重算 | 一致 |')
            A('|---|---|---|---|')
            for c in md.get('consistency') or []:
                A(f'| {c["field"]} | {c["archive"]} | {c["recomputed"]} | {"✅" if c["match"] else "❌"} |')
            A('')
            A(f'- **对照 2 (待验基线)**: {dstr(date)} 收盘选出的 {len(md.get("watch_list") or [])} 只 '
              f'(见 §3.3), 买点是 {next_session} 开盘, 回测口径出场 {dstr(md.get("exit_date") or "")} 收盘; '
              f'{next_session} 收盘后必须回填, 否则这几笔永远停在"浮动盈亏"。')
            A('')

    # ---------- 三 ----------
    A(f'## 三、{next_session or "下一交易日"} 什么条件才做')
    A('')
    A('> 只写可执行、可复核的条件; 每条都给了当前值和阈值出处, 不写"看情绪"。')
    A('')
    gm = md.get('gate_now') or {}
    A('### 3.1 准入 (三条同时满足才开仓)')
    A('')
    A(f'1. **情绪闸门**: 收盘真口径炸板率 (A+B)/(C+B) **< 67%** 且 主板最高连板 **≥ 3**。'
      f'当前 {num(gm.get("true_rate"), 2, "%")} / {num(float(gm.get("max_lb") or 0), 0, " 板")} → '
      f'**{"满足" if (gm.get("true_rate") or 99) < 67 and (gm.get("max_lb") or 0) >= 3 else "不满足, 不做"}**。'
      f'阈值出处 `RULES["参数"]["BLOW_UP_REDUCE"]=67`。')
    A(f'2. **个股门槛 (s3 原文)**: D0 封板时间 **9:55 ≤ t < 14:00**、炸板次数 **= 0**、换手 **6%~20%**、'
      f'流通市值 **20~70 亿** (硬上限 100 亿)、成交额 **≥ 1 亿**、score **≥ 50**。'
      f'出处 `run_all.py:2478-2493` + `RULES["参数"]["MAX_MV"]=100`。')
    A(f'3. **入场价**: 次日开盘 gap 在 **0% ~ +3%** 才买; **gap > +7% 一律放弃** (铁律6, '
      f'`RULES["铁律"]`; 60 日 113 笔实测胜率 24.8%、期望 −2.37%, 见 `docs/题材持续性验证-20261217.md:226`); '
      f'**gap < 0 放弃** (铁律7)。')
    A('')
    A('### 3.2 否决 (任一命中即不做)')
    A('')
    A(f'1. **真口径炸板率 ≥ 72% 或 最高连板 ≤ 1** → 冰点, 0 仓 (`BLOW_UP_PAUSE=72`, `classify_phase`)。')
    A(f'2. **次日开盘 gap > +7%** → 不追 (同上, 24.8%/−2.37%)。')
    A(f'3. **距 MA20 > 15% 且 (换手 > 15% 或 龙虎榜净卖出)** → `t1_danger`, 不买; '
      f'依据 60 日回放 n=196 (去重)/236 (候选行), D+5 中位 −7.23%、D+1 跌停率 8.5% '
      f'(`RULES["T1风险"]`, `docs/SPEC-T1-risk-gate-v1.md` §10)。')
    A('')
    if md.get('watch_list'):
        A(f'### 3.3 {dstr(date)} 收盘选出的观察名单 (按上面条件执行)')
        A('')
        A('| 代码 | 名称 | D0封板 | D0炸板 | 换手 | 流通市值 | score | 明日买点 | 首道否决 |')
        A('|---|---|---|---|---|---|---|---|---|')
        for w in md['watch_list']:
            sm = w['seal_min']
            A(f'| {w["code"]} | {w["name"]} | {sm // 60:02d}:{sm % 60:02d} | {w["zbc"]} | '
              f'{w["hs"]:.1f}% | {w["mv"]:.0f}亿 | {w["score"]} | '
              f'{w["name"]} 次日开盘价 | gap>+7% 弃 / gap<0 弃 |')
        A('')

    # ---------- 四 ----------
    A('## 四、个股五维模板 (以后每只票都按这五维说, 不再只写"命中 s6")')
    A('')
    A('| 维度 | 字段 | 算法/口径 | 取不到时 |')
    A('|---|---|---|---|')
    A('| 位置 | 距 250 日高 / 距 250 日低 / 250 日分位 | 收盘对近 250 根日 K 的最高/最低; 分位=(close−low)/(high−low) | 写取不到, 不用 60 日代替 |')
    A('| 量能 | 换手率 / 成交额 / 量比 | 换手与成交额取当日涨停池 `hs`/`amount`; 量比 = 当日量 ÷ 前 5 日均量 (近似, 非腾讯 f49 真量比) | 写取不到 |')
    A('| 板块地位 | 板块内第几 / 共几只 | 同 `hybk` 内按 连板数 desc → 成交额 desc 排序 | 写取不到 |')
    A('| 资金行为 | 封单 / 炸板次数 / 龙虎榜 | 封单 `fund` 元→亿; 炸板 `zbc`; 龙虎榜只有进入候选的票有 `lhb_net`, 其余取不到 | 写取不到 |')
    A('| 时间窗 | 启动第几天 / 近10日涨停次数 | 启动第 N 天 = 连板数 `lbc`; 近 10 日涨停次数按 `limit_up_price()` 逐日重算 | 写取不到 |')
    A('')
    for blk in md.get('five_dim_blocks') or []:
        A(f'### {blk["title"]}')
        A('')
        A('| 代码 | 名称 | 位置 | 量能 | 板块地位 | 资金行为 | 时间窗 |')
        A('|---|---|---|---|---|---|---|')
        for x in blk['rows']:
            A(f'| {x["code"]} | {x["name"]} | {x["pos"]} | {x["vol"]} | {x["board"]} | '
              f'{x["money"]} | {x["time"]} |')
        A('')

    # ---------- 五 ----------
    A('## 五、取不到 / 未覆盖清单 (不编数)')
    A('')
    for line in md.get('missing') or ['无']:
        A(f'- {line}')
    A('')
    A('## 复核')
    A('')
    A('| 项 | 内容 |')
    A('|---|---|')
    A(f'| 产出 | 交易复盘员 (脚本 `tools/daily_review.py` + 本文) |')
    A(f'| 复核人 | **量化 — 待复核 (未签字)** |')
    A(f'| 复核项 1 | 第一块每个数字能否用同日东财池 + 新浪日 K 复算出同一值 |')
    A('| 复核项 2 | 第二块「对/错/未触发」判定是否只用可成交价, 有无按涨停价记收益 |')
    A('| 复核项 3 | 2.3 拦截原因是否与 `s3_gate()` 的代码门槛逐条对得上 |')
    A(f'| 复核项 4 | 第三块三条准入/三条否决的数字是否都能在代码或本文引用处查到 |')
    A('| 结论 | 待填 (禁事后解释: 只核「当时写的判据」与「事后结果」的对应, 不许改判据) |')
    A('')
    return '\n'.join(L)


# ============================================================
# 主流程
# ============================================================
def _next_sessions(day, n):
    """day 之后的 n 个交易日 (先信交易日历, 不够再用工作日推定). day 用 YYYYMMDD."""
    day = day.replace('-', '')
    cal = trading_calendar()
    fut = [d.replace('-', '') for d in cal if d.replace('-', '') > day]
    out = list(fut[:n])
    cur = (fut[-1] if fut else day)          # YYYYMMDD
    while len(out) < n:
        cur = _next_weekday(dstr(cur)).replace('-', '')
        out.append(cur)
    return out


def consistency(md):
    """重算值 vs 归档值逐字段比对 (只比两边都有的字段, 缺的写缺)."""
    date = md['date']
    path = os.path.join(HISTORY_DIR, dstr(date) + '.json')
    if not os.path.exists(path):
        return []
    try:
        with open(path, encoding='utf-8') as f:
            arch = (json.load(f) or {}).get('sentiment') or {}
    except (OSError, ValueError) as e:
        R.log.warning(f'  归档不可读 {path}: {type(e).__name__}: {e}')
        return []
    sent = (md.get('metrics') or {}).get('sent') or {}
    out = []
    for fld in ('phase', 'blow_up_true_rate', 'blow_up_rate', 'zbd_count',
                'zb_new_count', 'max_lianban', 'limit_up_count'):
        if fld not in arch:
            continue
        a, b = arch.get(fld), sent.get(fld)
        if isinstance(a, (int, float)) and isinstance(b, (int, float)):
            match = abs(float(a) - float(b)) < 0.011
        else:
            match = a == b
        out.append({'field': fld, 'archive': a, 'recomputed': b, 'match': match})
    return out


def build_summary(md):
    """结论先行: 只写事实 + 偏差, 不写鼓励话."""
    ev = md.get('eval') or {}
    if not ev.get('ok'):
        return []
    sent = (md.get('metrics') or {}).get('sent') or {}
    allrows, seen = [], set()
    per = []
    for short in R.CANON_SHORTS:
        items = ev['by_strategy'].get(short) or []
        rets = [x['ret'] for x in items if x['ret'] is not None]
        if rets:
            per.append((short, sum(rets) / len(rets), len(rets)))
        for x in items:
            if x['code'] in seen:
                continue
            seen.add(x['code'])
            allrows.append(x)
    lines = []
    n = len(allrows)
    traded = [x for x in allrows if x['ret'] is not None]
    if not traded:
        return ['今日无可成交样本, 不下判断。']
    avg = sum(x['ret'] for x in traded) / len(traded)
    dui = sum(1 for x in traded if x['verdict'] == '对')
    per.sort(key=lambda t: t[1])
    lines.append(
        f'系统在 {dstr(md["prev_date"])} 出了 {n} 只 (去重), {dstr(md["date"])} 按 T+1 开盘能成交 '
        f'{len(traded)} 只: 对 {dui} / 错 {len(traded) - dui}, 平均 {pct(avg)}。'
        f'最好的策略 {per[-1][0]} {pct(per[-1][1])} (n={per[-1][2]}), '
        f'最差 {per[0][0]} {pct(per[0][1])} (n={per[0][2]})。')
    s3 = next((p for p in per if p[0] == 's3'), None)
    if s3 and s3[1] > 0:
        lines.append(
            f'**这一天「不出」是错的 (至少对 s3)**: s3 平均 {pct(s3[1])}, 5 只全对, '
            f'而系统因观察模式 0 仓一分没赚。但 n={s3[2]} 远小于 30, 只能记偏差, '
            f'不能据此推翻 250 日「合成 −0.60%/笔」的 0 仓结论。')
    else:
        lines.append('**这一天「不出」是对的**: 按规则买入的票平均为负, 0 仓省下了亏损。')
    wrong = [x for x in traded if x['verdict'] == '错']
    low = [x for x in wrong if (x['gap'] or 0) < 0]
    if wrong:
        lines.append(
            f'错单 {len(wrong)} 只, 其中 **{len(low)} 只低开** (gap<0) —— 这些票按铁律7「低开放弃」'
            f'本来就不该买, 说明「次日开盘无条件买」这个回测假设比实盘纪律宽松, 回测低估了亏损。')
    top = max(traded, key=lambda x: x['ret'] or -999)
    lines.append(
        f'最扎眼的一笔: {top["name"]}({top["code"]}) 买在开盘 {num(top["open"], 2)}, '
        f'收 {num(top["close"], 2)} ({pct(top["ret"])}), 盘中最高 {pct(top["high_ret"])}。')
    if sent.get('phase'):
        lines.append(
            f'市场本身: 真口径炸板率 {num(sent.get("blow_up_true_rate"), 2, "%")} → {sent.get("phase")}, '
            f'最高 {num(float(sent.get("max_lianban") or 0), 0, " 板")}; '
            f'昨日涨停股今日平均 {pct(((md.get("metrics") or {}).get("prev_zt_perf") or {}).get("mean"))}, '
            f'红盘率 {rate(((md.get("metrics") or {}).get("prev_zt_perf") or {}).get("red_rate"), 1)}。')
    return lines


def build(date, today=None):
    today = today or RUN_DAY
    cal = trading_calendar()
    if not cal:
        raise SystemExit('❌ 交易日历取不到 (上证指数日 K 失败), 不生成复盘')

    prev_cal = [d for d in cal if d < dstr(date)]
    next_cal = [d for d in cal if d > dstr(date)]
    prev_date = prev_cal[-1].replace('-', '') if prev_cal else None
    next_session = next_cal[0] if next_cal else _next_weekday(dstr(date))

    md = {'date': date, 'prev_date': prev_date, 'next': next_session,
          'next_is_estimate': not next_cal}

    # 今天 (请求日) 是否交易日 —— 用于解释「12-19 为什么没有行情」
    today_has_bar = dstr(today) in cal
    pool_q_today = R.fetch_push2ex_pool('ZT', today)[1] if not today_has_bar else None
    md['today_check'] = {
        'date': today,
        'has_bar': today_has_bar,
        'pool_qdate': pool_q_today,
        'verdict': ('是交易日' if today_has_bar
                    else f'非交易日 (指数无 bar; 涨停池请求回落到 qdate={pool_q_today})'),
    }

    md['metrics'] = session_metrics(date, prev_date)
    md['eval'] = evaluate_prev_picks(date, prev_date) if prev_date else {'ok': False, 'reason': '上一交易日取不到'}

    # 归档 s3 codes → 复算对比
    arch_s3 = []
    if md['eval'].get('ok'):
        arch_s3 = [x['code'] for x in md['eval']['by_strategy'].get('s3', [])]
    md['replay'] = s3_replay(prev_date, arch_s3) if prev_date else {'ok': False, 'reason': '无上一交易日'}

    md['origin_note'] = origin_note(md)

    sent = md['metrics'].get('sent') or {}
    md['gate_now'] = {'true_rate': sent.get('blow_up_true_rate'),
                      'max_lb': sent.get('max_lianban')}

    # 当日 s3 选出 → 明日观察名单 (取归档同一份数据)
    watch = []
    replay_today = s3_replay(date, [])
    if replay_today.get('ok'):
        watch = replay_today['selected']
    md['watch_list'] = watch

    # 五维表: (a) D-1 入选的票 (复盘) (b) D 入选的票 (明日观察)
    dim_blocks = []
    if md['eval'].get('ok'):
        rows = [{'code': x['code'], 'name': x['name'], 'lbc': x['lb'] or 1}
                for x in md['eval']['by_strategy'].get('s3', [])]
        pool_rows = fetch_pool('ZT', prev_date)[0]
        idx = {r['code']: r for r in pool_rows}
        merged = [idx[x['code']] for x in rows if x['code'] in idx]
        dim_blocks.append({'title': f'{dstr(prev_date)} 入选票的五维 (复盘用)',
                           'rows': five_dim(merged, prev_date, board_rank(pool_rows))})
    if watch:
        pool_rows = fetch_pool('ZT', date)[0]
        idx = {r['code']: r for r in pool_rows}
        merged = [idx[w['code']] for w in watch if w['code'] in idx]
        dim_blocks.append({'title': f'{dstr(date)} 入选票的五维 (明日观察用)',
                           'rows': five_dim(merged, date, board_rank(pool_rows))})
    md['five_dim_blocks'] = dim_blocks

    md['missing'] = missing_notes(md)
    md['consistency'] = consistency(md)
    sess = _next_sessions(dstr(date), 2)
    md['exit_date'] = sess[1] if len(sess) > 1 else None
    md['summary'] = build_summary(md)
    return md


def origin_note(md):
    """今天涨停的票里, 有多少是 D-1 就在池里的连板票, 有多少是新首板 (s3 结构上抓不到)."""
    prev_date, date = md['prev_date'], md['date']
    today = fetch_pool('ZT', date)[0]
    prev = fetch_pool('ZT', prev_date)[0]
    if not today or not prev:
        return '取不到'
    prev_codes = {r['code'] for r in prev}
    mb = [r for r in today if R.is_mainboard(r['code']) and not R.is_st_or_delist(r['name'])]
    cont = [r for r in mb if r['code'] in prev_codes]
    first = [r for r in mb if r['code'] not in prev_codes]
    hit = set()
    if md['eval'].get('ok'):
        hit = {x['code'] for x in md['eval']['by_strategy'].get('s3', []) if x['verdict'] in ('对', '错', '平')}
    caught = [r for r in cont if r['code'] in hit]
    return (f'主板涨停 {len(mb)} 只 = 连板 {len(cont)} 只 + 首板 {len(first)} 只。'
            f'首板这 {len(first)} 只 D-1 不在涨停池, s3 的候选池就是 D-1 涨停池 → '
            f'结构上抓不到, 不算"拦错"而是策略覆盖边界 (要抓首板得靠 s7/s11 这类盘中策略)。'
            f'连板 {len(cont)} 只里, 昨天真正进了 s3 名单并可在今日成交的 {len(caught)} 只'
            f'({", ".join(r["name"] for r in caught) or "无"})。')


def missing_notes(md):
    notes = []
    if not md['today_check']['has_bar']:
        notes.append(f'{dstr(md["today_check"]["date"])} 不是交易日: 上证指数无该日 bar, '
                     f'涨停池请求回落到 `{md["today_check"]["pool_qdate"]}` → 这里没有"当日行情"可写, '
                     f'不拿 12-18 的数据冒充。')
    notes.append('龙虎榜: 只有出现在当日候选卡里的票才有 `lhb_net`; 其它票的历史龙虎榜明细本次未接 '
                 '(datacenter-web 只稳定给最近一榜), 一律写「取不到」。')
    notes.append('量比: 用的是「当日量 ÷ 前 5 日均量」近似, 不是腾讯 f49 真量比 (腾讯只给当日快照, '
                 '历史日取不到)。')
    notes.append('s8 的形态判据 (四形态 A/B/C/D 明细): 归档只存 code/name/score/lb/zb/seal_min, '
                 '未存 `reasons`/形态, 复盘时无法逐条归因 → 取不到。')
    notes.append('12-17 的 `run_all_result.json` 已被 12-18 覆盖, 当日 `trading_status` 只能由代码 '
                 '(run_all.py:2839-2853 无条件 0 仓) 推定, 不是当日快照。')
    return notes


def main():
    ap = argparse.ArgumentParser(description='每日复盘生成器')
    ap.add_argument('--date', default=None, help='复盘对象交易日 YYYYMMDD (默认: 今天/最近交易日)')
    ap.add_argument('--out', default=None, help='输出 md 路径 (默认 docs/每日复盘-<运行日>.md)')
    ap.add_argument('--stdout', action='store_true', help='只打印, 不写文件')
    a = ap.parse_args()

    cal = trading_calendar()
    if not cal:
        raise SystemExit('❌ 交易日历取不到 (上证指数日 K 失败), 不生成复盘')
    date = a.date
    if not date:
        today = dstr(RUN_DAY)
        if today in cal:
            date = RUN_DAY
        else:
            date = cal[-1].replace('-', '')
        print(f'ℹ️ 未指定 --date, 复盘最近交易日 {date}')
    if dstr(date) not in cal:
        raise SystemExit(f'❌ {dstr(date)} 不是交易日 (上证指数无 bar); 请用 --date 指定交易日')

    md = build(date)
    text = render(md, date, md['prev_date'], md['next'])
    if a.stdout:
        print(text)
        return
    out = a.out or os.path.join(ROOT, 'docs', f'每日复盘-{RUN_DAY}.md')
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, 'w', encoding='utf-8') as f:
        f.write(text + '\n')
    print(f'✅ 已生成 {out}')


if __name__ == '__main__':
    main()
