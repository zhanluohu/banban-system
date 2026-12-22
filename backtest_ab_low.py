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
  py -3 backtest_ab_low.py --days 1200 --end 20261218 \
      --limit-quantile 10 --limit-cooldown 5 --limit-industry --limit-max-per-day 3

诊断口径 (与 legal/d5 并存, 不改原有出场):
  disc_tp3 = 止盈 +3% / 止损 -10% / 最长持有 10 个交易日 (入场日 D+1 开盘起算, i+1..i+10)
  disc_tp5 = 止盈 +5% / 止损 -10% / 最长持有 10 个交易日
  逐日判定顺序 (跳空按开盘价, 同日双触止损优先):
    open <= entry*(1-sl) → open (sl_gap); open >= entry*(1+tp) → open (tp_gap);
    low <= entry*(1-sl) → 止损价 (sl); high >= entry*(1+tp) → 止盈价 (tp);
    第 10 根未触发 → 当日收盘 (time); i+10 越界且未提前触发 → pending (不计入统计)
  收益 (exit/entry-1) 仍在统计层扣 0.3% 成本; 不复权数据.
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
DISC_HOLD = 10                         # 纪律路径最长持有交易日数 (入场日起 i+1..i+10)
DISC_SL = 0.10                         # 纪律路径止损 -10%
DISC_TPS = (('disc_tp3', 0.03), ('disc_tp5', 0.05))
DISC_RULE_NOTE = '不复权数据、0.3% 成本、同日双触止损优先'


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
            data = {code: {'name': v.get('name') or '', 'mcap': v.get('total_mv'),
                               'industry': None}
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
            '&fields=f12,f14,f20,f21,f100&pz={pz}&pn={pn}')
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
                ind = x.get('f100')
                ind = ind.strip() if isinstance(ind, str) and ind.strip() not in ('', '-') else None
                data[code] = {'name': str(x.get('f14') or ''),
                              'mcap': x.get('f20') if isinstance(x.get('f20'), (int, float)) else None,
                              'industry': ind}
            if total and len(data) >= total:
                break
            pn += 1
        if data:
            print(f'  📋 东财全市场 {len(data)} 只')
        return data or None
    except Exception as e:                       # noqa: BLE001
        print(f'  ⚠️ 东财全市场列表失败 ({e})')
        return None


def _fetch_industry_em_f10():
    """东财 F10 行业分类兜底 (RPT_F10_BASIC_ORGINFO EM2016) → ({code: 一级-二级}, note).

    东财 clist f100 不可用时使用 (同属东财行业口径):
    例 600519 → '食品饮料-饮料-白酒' → 取前两级 '食品饮料-饮料'.
    """
    base = ('https://datacenter-web.eastmoney.com/api/data/v1/get?'
            'reportName=RPT_F10_BASIC_ORGINFO'
            '&columns=SECURITY_CODE,EM2016&pageNumber={pn}&pageSize=500'
            '&sortColumns=SECURITY_CODE&sortTypes=1')
    data, pages, pn = {}, None, 1
    try:
        while pn <= 60:
            req = urllib.request.Request(base.format(pn=pn),
                                         headers={'User-Agent': 'Mozilla/5.0'})
            with urllib.request.urlopen(req, timeout=12) as r:
                raw = json.loads(r.read().decode('utf-8', 'ignore'))
            res = raw.get('result') or {}
            rows = res.get('data') or []
            if pages is None:
                pages = int(res.get('pages') or 0)
            for x in rows:
                code = str(x.get('SECURITY_CODE') or '')
                em = str(x.get('EM2016') or '').strip()
                if len(code) != 6 or not em:
                    continue
                parts = [p for p in em.split('-') if p]
                data[code] = '-'.join(parts[:2]) if len(parts) >= 2 else parts[0]
            if not rows or (pages and pn >= pages):
                break
            pn += 1
    except Exception as e:                       # noqa: BLE001
        return None, f'东财 F10 行业不可用 ({e})'
    if not data:
        return None, '东财 F10 EM2016 为空'
    return data, f'东财 F10 EM2016 二级行业, {len(data)} 只'


def merge_industry_from_em(uni, cache_path=None):
    """给已有 universe 补东财行业字段 (只补已有代码, 不增删股票池).

    优先东财 clist f100; 失败回退东财 F10 EM2016 二级行业 (datacenter-web).
    返回 (ok, note). 网络/字段不可用不抛异常; 成功后回写 .cache/universe_clist.json。
    """
    notes = []
    em = _fetch_universe_em()
    if em:
        got = 0
        for code, v in em.items():
            ind = (v or {}).get('industry')
            if not ind:
                continue
            cur = uni.get(code)
            if cur is not None:
                cur['industry'] = ind
                got += 1
        if got:
            if cache_path:
                try:
                    os.makedirs(os.path.dirname(cache_path), exist_ok=True)
                    with open(cache_path, 'w', encoding='utf-8') as f:
                        json.dump({'ts': time.time(), 'data': uni}, f, ensure_ascii=False)
                except Exception:                # noqa: BLE001
                    pass
            return True, f'东财 clist f100, 覆盖 {got}/{len(uni)} 只'
        notes.append('东财 clist 无 f100 行业字段')
    else:
        notes.append('东财 clist 不可用')
    f10, note10 = _fetch_industry_em_f10()
    if f10:
        got = 0
        for code, ind in f10.items():
            cur = uni.get(code)
            if cur is not None and ind:
                cur['industry'] = ind
                got += 1
        if got:
            if cache_path:
                try:
                    os.makedirs(os.path.dirname(cache_path), exist_ok=True)
                    with open(cache_path, 'w', encoding='utf-8') as f:
                        json.dump({'ts': time.time(), 'data': uni}, f, ensure_ascii=False)
                except Exception:                # noqa: BLE001
                    pass
            return True, f'{note10}, 覆盖 {got}/{len(uni)} 只'
        notes.append('东财 F10 行业无匹配代码')
    else:
        notes.append(note10)
    return False, '; '.join(notes)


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
               need_bars=120, state=None, dev_hist=None):
    """单只股票的全部 A/B 信号 (D 为信号日). 返回 [{'code','day','kind','i'}...]

    state: 可选 {day: bool}; 该日为 False 时整日不出信号 (大盘状态过滤)。
    dev_hist: 可选 {day: [dev_pct...]}; 记录当日通过通用门槛股票的 dev 分布
              (供 --limit-quantile-basis market 使用, 与信号扫描同一次读盘完成)。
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
        if dev_hist is not None and dev_pct is not None:
            dev_hist.setdefault(day, []).append(dev_pct)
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


def simulate_discipline_exit(bars, i, entry, tp, sl=DISC_SL, hold=DISC_HOLD):
    """纪律卖出路径模拟: D+1 开盘入场 (存在 bars[i+1]), 持有 hold 根 bar (i+1 .. i+hold).

    逐日判定顺序 (跳空按开盘价、同日双触止损优先):
      a) open <= entry*(1-sl) → 以 open 成交, reason='sl_gap'
      b) open >= entry*(1+tp) → 以 open 成交, reason='tp_gap'
      c) low  <= entry*(1-sl) → 以止损价成交, reason='sl'
      d) high >= entry*(1+tp) → 以止盈价成交, reason='tp'
      e) 第 hold 根仍未触发 → 该日收盘平仓, reason='time'
    若 i+hold 超出数据范围且未提前触发 → status='pending' (不计入统计).

    路径字段 (按可用窗口统计, 不因提前离场截断; 日序号以入场日 D+1 为第 1 日):
      mfe10 = (max(high)/entry - 1)*100, mae10 = (min(low)/entry - 1)*100
      first_tp3_day / first_tp5_day / first_sl10_day; same_day_both (同日既触 +3% 又触 -10%).
    """
    j0 = i + 1
    n = len(bars)
    last = i + hold
    sl_px = entry * (1.0 - sl)
    tp_px = entry * (1.0 + tp)
    tp3_px = entry * 1.03
    tp5_px = entry * 1.05
    mfe_px = mae_px = None
    first_tp3 = first_tp5 = first_sl10 = None
    same_day_both = False
    exit_price = reason = exit_day = None
    for k in range(hold):
        idx = j0 + k
        if idx >= n:
            break
        b = bars[idx]
        op, hi, lo = b['open'], b['high'], b['low']
        if op <= 0 or hi <= 0 or lo <= 0:
            continue                       # 停牌/无效 bar (OHLC=0): 当日不可成交, 仍占窗口
        if mfe_px is None or hi > mfe_px:
            mfe_px = hi
        if mae_px is None or lo < mae_px:
            mae_px = lo
        tp3_hit = hi >= tp3_px
        tp5_hit = hi >= tp5_px
        sl10_hit = lo <= sl_px
        if first_tp3 is None and tp3_hit:
            first_tp3 = k + 1
        if first_tp5 is None and tp5_hit:
            first_tp5 = k + 1
        if first_sl10 is None and sl10_hit:
            first_sl10 = k + 1
        if tp3_hit and sl10_hit:
            same_day_both = True
        if exit_price is None:
            if op <= sl_px:
                exit_price, reason, exit_day = op, 'sl_gap', k + 1
            elif op >= tp_px:
                exit_price, reason, exit_day = op, 'tp_gap', k + 1
            elif lo <= sl_px:
                exit_price, reason, exit_day = sl_px, 'sl', k + 1
            elif hi >= tp_px:
                exit_price, reason, exit_day = tp_px, 'tp', k + 1
            elif idx == last:
                exit_price, reason, exit_day = b['close'], 'time', k + 1
    path = {'mfe10': round((mfe_px / entry - 1) * 100, 2) if mfe_px is not None else None,
            'mae10': round((mae_px / entry - 1) * 100, 2) if mae_px is not None else None,
            'first_tp3_day': first_tp3, 'first_tp5_day': first_tp5,
            'first_sl10_day': first_sl10, 'same_day_both': same_day_both}
    if exit_price is None:
        return dict(path, status='pending', reason=None, exit_day=None, gross=None)
    return dict(path, status='ok', reason=reason, exit_day=exit_day,
                gross=(exit_price / entry - 1) * 100)


def replay(bars, i):
    """D 日下标 i → 成交结果. 入场 D+1 开盘, 出场 D+2/D+5 收盘 + 纪律路径诊断."""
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
    for key, tp in DISC_TPS:
        sim = simulate_discipline_exit(bars, i, entry, tp)
        out[key] = round(sim['gross'] - COST_PCT, 2) if sim['status'] == 'ok' else None
        out[key + '_path'] = sim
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


def _num_summary(vals):
    """数值序列的 mean/median/p10 (None 自动剔除)."""
    vals = [v for v in vals if v is not None]
    if not vals:
        return None
    s = sorted(vals)
    return {'n': len(vals), 'mean': round(sum(vals) / len(vals), 2),
            'median': round(_pctl(s, 0.5), 2), 'p10': round(_pctl(s, 0.10), 2)}


def discipline_path_summary(trades):
    """纪律路径字段汇总: 离场原因/pending/mfe10/mae10/首次触及日/同日双触。

    仅含已成交样本 (status=ok, 与 trades 同源); 每个止盈口径单独统计 pending
    (i+10 越界且未提前触发的样本不计入统计)。
    """
    out = {}
    for label, key in (('tp3', 'disc_tp3'), ('tp5', 'disc_tp5')):
        valid = [t for t in trades if t.get(key) is not None]
        reasons = {}
        for t in valid:
            r = t.get('disc_reason_' + label)
            reasons[r] = reasons.get(r, 0) + 1
        n = len(valid)

        def _first_dist(field):
            if not n:
                return None
            vals = [t.get(field) for t in valid]
            touched = [v for v in vals if v is not None]
            return {'n': n,
                    'day1_pct': round(sum(1 for v in vals if v == 1) / n * 100, 1),
                    'le2_pct': round(sum(1 for v in vals if v is not None and v <= 2) / n * 100, 1),
                    'le5_pct': round(sum(1 for v in vals if v is not None and v <= 5) / n * 100, 1),
                    'le10_pct': round(len(touched) / n * 100, 1),
                    'mean_day': round(sum(touched) / len(touched), 2) if touched else None}

        both = sum(1 for t in valid if t.get('same_day_both'))
        out[label] = {
            'valid_n': n,
            'pending': sum(1 for t in trades if t.get(key) is None),
            'exit_reasons': reasons,
            'mfe10': _num_summary([t.get('mfe10') for t in valid]),
            'mae10': _num_summary([t.get('mae10') for t in valid]),
            'first_tp3_day': _first_dist('first_tp3_day'),
            'first_tp5_day': _first_dist('first_tp5_day'),
            'first_sl10_day': _first_dist('first_sl10_day'),
            'same_day_both': {'n': both, 'pct': round(both / n * 100, 1) if n else None},
        }
    return out


def apply_b_limits(raw_b, cal, quantile=0, quantile_basis='pool', cooldown=0,
                   industry_map=None, max_per_day=0, rank='deep', dev_hist=None):
    """B 类限流 (T1) 逐日筛选. 返回 (selected_rows, meta)。

    规则顺序 (逐交易日):
      1) 首次触发 + 冷却 (cooldown>0): 仅取当日新进入 B 池的票
         (前一交易日已在原始 B 池内则跳过), 且同一股票入选后 N 个交易日内不再入选;
      2) 相对超跌分位 (quantile>0): 仅保留 dev 位于当日最低 X% 分位以内的 B 候选.
         basis='pool'   = 当日 B 候选池内按 dev 升序的分位阈值 (T1 原文「B 池内按 dev 排名」);
         basis='market' = 当日全市场通过通用门槛股票 dev 分布的分位阈值 (dev_hist);
      3) 行业去重 (industry_map 非空): 当日同行业只保留 1 只 (按 rank, 默认 dev 最深优先);
         行业未知的候选不去重;
      4) 每日上限 (max_per_day>0): 按 rank 排序取前 M 只.
    全部关闭 (quantile=0, cooldown=0, industry_map 空, max_per_day=0) → 原样返回。
    """
    meta = {'quantile': quantile, 'quantile_basis': quantile_basis,
            'cooldown': cooldown, 'industry': bool(industry_map),
            'max_per_day': max_per_day, 'rank': rank,
            'industry_skipped': 0, 'industry_missing': 0,
            'daily_selected': {}}
    if not (quantile > 0 or cooldown > 0 or industry_map or max_per_day > 0):
        return list(raw_b), meta
    cal_pos = {d: k for k, d in enumerate(cal)}
    by_day, pool_days = {}, {}
    for r in raw_b:
        by_day.setdefault(r['day'], []).append(r)
        pool_days.setdefault(r['code'], set()).add(r['day'])
    days = sorted(by_day, key=lambda d: cal_pos.get(d, 10 ** 9))
    last_sel = {}
    selected = []
    for day in days:
        rows = list(by_day[day])
        pos = cal_pos.get(day)
        if cooldown > 0:
            prev_day = cal[pos - 1] if (pos is not None and pos > 0) else None
            kept = []
            for r in rows:
                if prev_day is not None and prev_day in pool_days.get(r['code'], ()):
                    continue                       # 非首次触发: 前一日已在 B 池
                last = last_sel.get(r['code'])
                if last is not None and pos is not None and pos - last <= cooldown:
                    continue                       # 冷却期内
                kept.append(r)
            rows = kept
        if quantile > 0 and rows:
            if quantile_basis == 'market':
                all_devs = (dev_hist or {}).get(day) or []
                if all_devs:
                    thr = _pctl(sorted(all_devs), quantile / 100.0)
                    rows = [r for r in rows if r.get('dev') is not None and r['dev'] <= thr]
            else:
                devs = [r['dev'] for r in rows if r.get('dev') is not None]
                if devs:
                    thr = _pctl(sorted(devs), quantile / 100.0)
                    rows = [r for r in rows if r.get('dev') is not None and r['dev'] <= thr]
        if industry_map and rows:
            best = {}
            other = []
            for r in rows:
                ind = industry_map.get(r['code'])
                if not ind:
                    meta['industry_missing'] += 1
                    other.append(r)
                    continue
                cur = best.get(ind)
                if cur is None or rank_key(r, rank) < rank_key(cur, rank):
                    best[ind] = r
            ind_rows = sum(1 for r in rows if industry_map.get(r['code']))
            meta['industry_skipped'] += max(0, ind_rows - len(best))
            rows = list(best.values()) + other
        rows = sorted(rows, key=lambda r: rank_key(r, rank))
        if max_per_day > 0:
            rows = rows[:max_per_day]
        meta['daily_selected'][day] = len(rows)
        if cooldown > 0:
            for r in rows:
                if pos is not None:
                    last_sel[r['code']] = pos
        selected.extend(rows)
    return selected, meta


def _block_summary(rows, cal_len):
    """汇总块 (字段与 out['A'/'B'] 同名, 供基线/限流对照复用)."""
    def vals(key):
        return [t[key] for t in rows if t.get(key) is not None]

    return {'signals': len(rows),
            'per_day_mean': round(len(rows) / cal_len, 1) if cal_len else 0,
            'legal': stats(vals('legal')),
            'd5': stats(vals('d5')),
            'disc_tp3': stats(vals('disc_tp3')),
            'disc_tp5': stats(vals('disc_tp5')),
            'disc_path': discipline_path_summary(rows)}


def yearly_summary(rows, years=(2022, 2023, 2024, 2025, 2026)):
    """逐年 (calendar year) n / legal 均值与胜率 / D+5 均值."""
    out = {}
    for y in years:
        sel = [t for t in rows if str(t.get('day', ''))[:4] == str(y)]
        legal = [t['legal'] for t in sel if t.get('legal') is not None]
        d5 = [t['d5'] for t in sel if t.get('d5') is not None]
        out[str(y)] = {
            'n': len(sel),
            'legal_n': len(legal),
            'legal_mean': round(sum(legal) / len(legal), 2) if legal else None,
            'legal_win': round(sum(1 for x in legal if x > 0) / len(legal) * 100, 1) if legal else None,
            'd5_n': len(d5),
            'd5_mean': round(sum(d5) / len(d5), 2) if d5 else None,
        }
    return out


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

    lq = int(getattr(args, 'limit_quantile', 0) or 0)
    lqb = getattr(args, 'limit_quantile_basis', 'pool') or 'pool'
    lcd = int(getattr(args, 'limit_cooldown', 0) or 0)
    lind = bool(getattr(args, 'limit_industry', False))
    lmax = int(getattr(args, 'limit_max_per_day', 0) or 0)
    limit_on = bool(lq or lcd or lind or lmax)
    need_market_dev = bool(limit_on and lq > 0 and lqb == 'market')

    codes = list_codes(tdx)
    print(f'📡 主板代码 {len(codes)} 只 → 读日线...')
    cache_path = os.path.join(_HERE, '.cache', 'universe_clist.json')
    uni = fetch_universe(cache_path)
    industry_available, industry_note = False, 'off'
    if lind:
        if uni is None:
            industry_note = '行业去重未启用（无行业数据）: 全市场列表不可用'
        else:
            has_ind = any((v or {}).get('industry') for v in uni.values())
            if has_ind:
                n_ind = sum(1 for v in uni.values() if (v or {}).get('industry'))
                industry_available = True
                industry_note = f'已启用 (缓存东财行业映射, 覆盖 {n_ind}/{len(uni)} 只)'
            else:
                ok, note = merge_industry_from_em(uni, cache_path)
                if ok:
                    industry_available = True
                    industry_note = f'已启用 ({note})'
                else:
                    industry_note = f'行业去重未启用（无行业数据）: {note}'
        print(f'  🏭 行业去重: {industry_note}')
    st_skipped = 0
    raw = {'A': [], 'B': []}
    trades = {'A': [], 'B': []}
    fills = {'A': {}, 'B': {}}
    per_day = {'A': {}, 'B': {}}
    dev_hist = {} if need_market_dev else None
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
                              args.min_amount * 1e8, args.min_price, state=state,
                              dev_hist=dev_hist):
            r = replay(bars, sig['i'])
            rec = {'code': code, 'day': sig['day'],
                   'dev': sig['dev'], 'amt': sig['amt'],
                   'status': r['status'], 'reason': r.get('reason'),
                   'legal': r.get('legal'), 'd5': r.get('d5'),
                   'disc_tp3': r.get('disc_tp3'), 'disc_tp5': r.get('disc_tp5')}
            if r['status'] == 'ok':
                p3, p5 = r['disc_tp3_path'], r['disc_tp5_path']
                rec.update({
                    'disc_reason_tp3': p3['reason'] if p3['status'] == 'ok' else None,
                    'disc_reason_tp5': p5['reason'] if p5['status'] == 'ok' else None,
                    'mfe10': p3['mfe10'], 'mae10': p3['mae10'],
                    'first_tp3_day': p3['first_tp3_day'],
                    'first_tp5_day': p3['first_tp5_day'],
                    'first_sl10_day': p3['first_sl10_day'],
                    'same_day_both': p3['same_day_both']})
            raw[sig['kind']].append(rec)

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
                    'disc_exit': 'disc_tp3(+3%/-10%/10日) / disc_tp5(+5%/-10%/10日), 跳空按开盘价',
                    'disc_rule_note': DISC_RULE_NOTE,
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
                 'disc_tp3': stats([t['disc_tp3'] for t in trades['A']
                                    if t.get('disc_tp3') is not None]),
                 'disc_tp5': stats([t['disc_tp5'] for t in trades['A']
                                    if t.get('disc_tp5') is not None]),
                 'disc_path': discipline_path_summary(trades['A']),
                 'fills': fills['A']},
           'B': {'signals': len(trades['B']),
                 'per_day_mean': round(len(trades['B']) / len(cal), 1),
                 'per_day_median': sorted(per_day['B'].values())[len(per_day['B']) // 2]
                 if per_day['B'] else 0,
                 'legal': stats([t['legal'] for t in trades['B'] if t['legal'] is not None]),
                 'd5': stats([t['d5'] for t in trades['B'] if t['d5'] is not None]),
                 'disc_tp3': stats([t['disc_tp3'] for t in trades['B']
                                    if t.get('disc_tp3') is not None]),
                 'disc_tp5': stats([t['disc_tp5'] for t in trades['B']
                                    if t.get('disc_tp5') is not None]),
                 'disc_path': discipline_path_summary(trades['B']),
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

    # --- 限流实验 (T1): 仅当 CLI 开启任一 --limit-* 时才计算/输出 ---
    limit_payload = None
    limit_base = None
    if limit_on:
        industry_map = None
        if lind and industry_available and uni is not None:
            industry_map = {c: (v or {}).get('industry') for c, v in uni.items()}
        sel_rows, lim_meta = apply_b_limits(
            raw['B'], cal, quantile=lq, quantile_basis=lqb, cooldown=lcd,
            industry_map=industry_map, max_per_day=lmax, rank=args.rank,
            dev_hist=dev_hist)
        lfills = {}
        for r in sel_rows:
            lfills[r['status']] = lfills.get(r['status'], 0) + 1
            if r.get('reason'):
                lfills[r['reason']] = lfills.get(r['reason'], 0) + 1
        ltrades = [r for r in sel_rows
                   if r['status'] == 'ok' and r.get('legal') is not None]
        lblk = _block_summary(ltrades, len(cal))
        lblk['fills'] = lfills
        lblk['selected_total'] = len(sel_rows)
        lblk['per_day_selected_mean'] = round(len(sel_rows) / len(cal), 2) if cal else 0
        lblk['per_day_filled_mean'] = round(len(ltrades) / len(cal), 2) if cal else 0
        lblk['pending_disc'] = {
            'disc_tp3': sum(1 for r in ltrades if r.get('disc_tp3') is None),
            'disc_tp5': sum(1 for r in ltrades if r.get('disc_tp5') is None)}
        yearly = yearly_summary(ltrades)
        lim_meta['days_with_selection'] = sum(1 for v in lim_meta['daily_selected'].values() if v > 0)

        legal_vals = [r['legal'] for r in ltrades]
        d5_vals = [r['d5'] for r in ltrades if r.get('d5') is not None]
        daily_avg = round(len(ltrades) / len(cal), 2) if cal else 0.0
        legal_mean_raw = round(sum(legal_vals) / len(legal_vals), 3) if legal_vals else None
        d5_mean_raw = round(sum(d5_vals) / len(d5_vals), 3) if d5_vals else None
        checks = [
            {'name': '日均买入 ≤3 只 (可成交)', 'target': '<= 3.0',
             'actual': f'{daily_avg} ({len(ltrades)} 笔 / {len(cal)} 交易日)',
             'pass': bool(cal and daily_avg <= 3.0)},
            {'name': '均值 > +0.3%/笔 (legal 口径)', 'target': '> +0.30%',
             'actual': (f'{legal_mean_raw}% (n={len(legal_vals)})'
                        if legal_mean_raw is not None else '无样本'),
             'pass': bool(legal_mean_raw is not None and legal_mean_raw > 0.3)}]
        for y in (2022, 2023, 2024, 2025, 2026):
            yvals = [r['legal'] for r in ltrades
                     if str(r.get('day', ''))[:4] == str(y) and r.get('legal') is not None]
            ym = sum(yvals) / len(yvals) if yvals else None
            checks.append({
                'name': f'{y} 年 legal 均值不为负', 'target': '>= 0',
                'actual': (f'{round(ym, 3)}% (n={len(yvals)})' if ym is not None else '无样本'),
                'pass': bool(ym is not None and ym >= 0)})
        checks.append({
            'name': 'D+5 口径同向 (均值 > 0)', 'target': '> 0',
            'actual': f'{d5_mean_raw}% (n={len(d5_vals)})' if d5_mean_raw is not None else '无样本',
            'pass': bool(d5_mean_raw is not None and d5_mean_raw > 0)})
        acceptance = {'pass': all(c['pass'] for c in checks), 'checks': checks}

        rules_text = []
        if lq:
            rules_text.append(f'相对超跌分位: 保留当日 dev 最低 {lq}% (basis={lqb})')
        if lcd:
            rules_text.append(f'冷却期: 首次触发 + 入选后 {lcd} 个交易日内不再入选')
        if lind:
            rules_text.append('行业去重: 当日同行业只保留 1 只 (dev 最深优先)'
                              if industry_available else '行业去重: 未启用（无行业数据）')
        if lmax:
            rules_text.append(f'每日上限: 前 {lmax} 只 (排序 {args.rank})')

        tag = []
        if lq:
            tag.append(f'q{lq}' + ('m' if lqb == 'market' else ''))
        if lcd:
            tag.append(f'cd{lcd}')
        if lind:
            tag.append('ind' if industry_available else 'indNA')
        if lmax:
            tag.append(f'max{lmax}')
        limit_tag = '_'.join(tag) or 'on'
        base = (f"ab_{cal[0]}_{cal[-1]}"
                + (f"_{args.state_filter}" if args.state_filter and args.state_filter != 'none' else '')
                + (f"_top{args.top_n}{args.rank}" if args.top_n else ''))
        limit_base = f'{base}_limit_{limit_tag}'
        out['meta']['limit_report'] = f'{limit_base}.md'
        out['meta']['limit'] = {'quantile': lq, 'quantile_basis': lqb, 'cooldown': lcd,
                                'industry': lind, 'industry_available': bool(industry_available),
                                'industry_note': industry_note, 'max_per_day': lmax,
                                'rank': args.rank}
        limit_payload = {
            'meta': {
                'generated_at': out['meta']['generated_at'],
                'start': cal[0], 'end': cal[-1], 'trading_days': len(cal),
                'elapsed_sec': out['meta']['elapsed_sec'],
                'base_report': f'{base}.md',
                'rule_note': DISC_RULE_NOTE,
                'entry': out['meta']['entry'],
                'exit': out['meta']['exit'] + ' / disc_tp3 / disc_tp5',
                'disc_exit': out['meta']['disc_exit'],
                'cost_pct': COST_PCT,
                'data': out['meta']['data'],
                'state_filter': args.state_filter or 'none',
                'top_n': args.top_n,
                'raw_signals_B': len(raw['B']),
                'limit': {'quantile': lq, 'quantile_basis': lqb, 'cooldown': lcd,
                          'industry': lind, 'max_per_day': lmax, 'rank': args.rank,
                          'rules_text': rules_text},
                'industry_filter': industry_note,
                'industry_available': bool(industry_available),
                'quantile_assumption': (
                    'B 池内按 dev 升序的分位阈值 (T1 原文「B 池内按 dev 排名, 只取最负的前 X%」)'
                    if lqb == 'pool' else
                    '当日全市场通过通用门槛股票 dev_pct=close/MA60-1 分布的最低 X% 分位阈值'),
                'cooldown_assumption': (
                    '同一股票入选后 N 个交易日内不再入选; N>0 时同时启用「首次触发」'
                    '(仅取当日新进入原始 B 池的票: 前一交易日已在原始 B 池则跳过)'
                    if lcd else '关闭'),
                'industry_assumption': ('当日同行业只保留 1 只, 按 rank_key 排序优先 (默认 dev 最深); '
                                        '行业缺失的候选不去重'),
                'max_per_day_assumption': ('每日按 rank_key 排序取前 M 只' if lmax else '不限制'),
            },
            'B_baseline': {
                'signals': out['B']['signals'],
                'per_day_mean': out['B']['per_day_mean'],
                'per_day_median': out['B']['per_day_median'],
                'legal': out['B']['legal'], 'd5': out['B']['d5'],
                'disc_tp3': out['B']['disc_tp3'], 'disc_tp5': out['B']['disc_tp5'],
                'disc_path': out['B']['disc_path'], 'fills': out['B']['fills']},
            'B_limited': lblk,
            'yearly': yearly,
            'acceptance': acceptance,
            'limit_meta': lim_meta,
        }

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
    print(f"  A/B 纪律路径: A disc_tp3={out['A']['disc_tp3'].get('mean')}% (n={out['A']['disc_tp3'].get('n')}) "
          f"disc_tp5={out['A']['disc_tp5'].get('mean')}%; "
          f"B disc_tp3={out['B']['disc_tp3'].get('mean')}% (n={out['B']['disc_tp3'].get('n')}) "
          f"disc_tp5={out['B']['disc_tp5'].get('mean')}%")
    print(f'\n  📄 {mp}\n  📄 {jp}\n  ⏱️ 耗时 {out["meta"]["elapsed_sec"]}s')
    if limit_payload is not None:
        limit_jp = os.path.join(args.out, f'{limit_base}.json')
        limit_mp = os.path.join(args.out, f'{limit_base}.md')
        with open(limit_jp, 'w', encoding='utf-8') as f:
            json.dump(limit_payload, f, ensure_ascii=False, indent=1)
        write_limit_md(limit_mp, limit_payload)
        L = limit_payload['B_limited']
        acc = limit_payload['acceptance']
        print(f"\n  🔬 限流实验 [{limit_tag}] 原始 B={limit_payload['meta']['raw_signals_B']} 笔 → "
              f"选中 {L['selected_total']} 笔 / 可成交 {L['signals']} 笔 "
              f"(可成交日均 {L['per_day_filled_mean']} 只)")
        print(f"     legal n={L['legal'].get('n')} 胜率={L['legal'].get('win_rate')}% "
              f"均值={L['legal'].get('mean')}% / D+5 均值={L['d5'].get('mean')}% / "
              f"disc_tp3 均值={L['disc_tp3'].get('mean')}%")
        print(f"     T1 验收: {'PASS' if acc['pass'] else 'FAIL'}")
        for c in acc['checks']:
            print(f"       [{'✅' if c['pass'] else '❌'}] {c['name']}: {c['actual']} (标准 {c['target']})")
        print(f'  📄 {limit_mp}\n  📄 {limit_jp}')
    return out


def write_md(path, o):
    m = o['meta']

    def line(name, d):
        if not d.get('n'):
            return f'| {name} | 0 | - | - | - | - | - | - | - | - |'
        return (f"| {name} | {d['n']} | {d['win_rate']}% | {d['mean']}% | {d['median']}% | "
                f"{d['p10']}% | {d['p5']}% | {d['min']}% | {d['pf']} | {d['lose5']}% |")

    limit_line = ([f"- 限流实验报告: `{m['limit_report']}`"]
                  if m.get('limit_report') else [])
    lines = [f"# A/B 低位口径回测 ({m['start']} ~ {m['end']})", '',
             f"- 交易日 {m['trading_days']} 个; 股票池 {m['universe']}"
             + (f", 剔除 ST {m['st_skipped']} 只" if m['st_filter'] != 'unavailable'
                else ", ⚠️ ST 过滤不可用 (未剔除)"),
             f"- 数据: {m['data']} (除权窗口剔除 {m.get('ex_div_skipped', 0)} 个股票日)",
             f"- 大盘状态过滤: `{m.get('state_filter', 'none')}`"
             + (f" — {m.get('state_days_on')}/{m['trading_days']} 个交易日放行"
                if m.get('state_filter', 'none') != 'none' else ' (不过滤)'),
             f"- 入场 {m['entry']} / 出场 {m['exit']} / 逐笔扣双边 {m['cost_pct']}%",
             f"- 纪律卖出路径 (诊断): {m.get('disc_exit', '')} — "
             f"{m.get('disc_rule_note', DISC_RULE_NOTE)}",
             f"- `no_fill`: 入场价封涨停价或停牌 → 不产生成交、不进分母",
             (f"- 每日限流: 取前 {m['top_n']} 只 (排序 `{m['rank']}`); "
              f"原始信号 A={m['raw_signals']['A']} B={m['raw_signals']['B']}"
              if m.get('top_n') else "- 每日限流: 不限 (原始信号全收)"),
             ] + limit_line + [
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

    # --- 6. 纪律卖出路径对照 (A/B) ---
    def dline(name, pname, d):
        d = d or {}
        if not d.get('n'):
            return f'| {name} | {pname} | 0 | - | - | - | - |'
        return (f"| {name} | {pname} | {d['n']} | {d.get('win_rate', '-')}% | "
                f"{d.get('mean', '-')}% | {d.get('median', '-')}% | {d.get('p10', '-')}% |")

    lines += ['', '## 6. 纪律卖出路径对照 (A/B, 诊断口径)', '',
              f"> 口径声明: {m.get('disc_rule_note', DISC_RULE_NOTE)} (收益在统计层扣 {m['cost_pct']}% 成本)。"
              f"入场 D+1 开盘, 持有窗口 i+1..i+10 (10 根 bar); "
              f"逐日判定顺序: 跳空按开盘价 → 同日双触止损优先 → 第 10 根未触发按收盘平仓。",
              '> disc_tp3 = 止盈 +3% / 止损 -10% / 最长 10 个交易日; '
              'disc_tp5 = 止盈 +5% / 止损 -10% / 最长 10 个交易日; '
              'i+10 越界且未提前触发记 pending, 不计入统计。', '',
              '| 口径 | 路径 | n | 胜率 | 均值 | 中位 | P10 |',
              '|---|---|---|---|---|---|---|']
    for k in ('A', 'B'):
        blk = o[k]
        label = 'A 近3日涨停' if k == 'A' else f'B 距MA{m["ma"]}≤{m["dev"]}%'
        for pname, pkey in (('legal (T+1)', 'legal'), ('D+5', 'd5'),
                            ('disc_tp3 (+3%/-10%/10日)', 'disc_tp3'),
                            ('disc_tp5 (+5%/-10%/10日)', 'disc_tp5')):
            lines.append(dline(label, pname, blk.get(pkey)))

    # --- 7. 纪律路径分布 ---
    lines += ['', '## 7. 纪律路径分布', '',
              '> 路径字段按可用 10 日窗口统计 (不因提前离场截断); 日序号以入场日 D+1 为第 1 日; '
              'first_* 为首次触及该价位所在交易日; 同日双触 = 同一交易日内既触 +3% 又触 -10%。', '']
    for k in ('A', 'B'):
        label = 'A 近3日涨停' if k == 'A' else f'B 距MA{m["ma"]}≤{m["dev"]}%'
        dp = o[k].get('disc_path') or {}
        lines += [f'### {k} · {label}', '',
                  '| 路径 | 有效 n | pending | tp | tp_gap | sl | sl_gap | time | 离场合计 |',
                  '|---|---|---|---|---|---|---|---|---|']
        for lab in ('tp3', 'tp5'):
            d = dp.get(lab) or {}
            er = d.get('exit_reasons') or {}
            lines.append(f"| {lab} | {d.get('valid_n', 0)} | {d.get('pending', 0)} | "
                         f"{er.get('tp', 0)} | {er.get('tp_gap', 0)} | {er.get('sl', 0)} | "
                         f"{er.get('sl_gap', 0)} | {er.get('time', 0)} | {sum(er.values())} |")
        lines += ['',
                  '| 路径 | MFE10 均值 | MFE10 中位 | MAE10 均值 | MAE10 中位 | '
                  '触+3% D1/≤D2/≤D5 | 触+5% D1/≤D2/≤D5 | 触-10% D1/≤D2/≤D5 | 同日双触 |',
                  '|---|---|---|---|---|---|---|---|---|']
        for lab in ('tp3', 'tp5'):
            d = dp.get(lab) or {}
            mfe = d.get('mfe10') or {}
            mae = d.get('mae10') or {}
            f3 = d.get('first_tp3_day') or {}
            f5 = d.get('first_tp5_day') or {}
            fs = d.get('first_sl10_day') or {}
            sb = d.get('same_day_both') or {}

            def _dist(f):
                return f"{f.get('day1_pct', '-')}%/{f.get('le2_pct', '-')}%/{f.get('le5_pct', '-')}%"

            lines.append(f"| {lab} | {mfe.get('mean', '-')}% | {mfe.get('median', '-')}% | "
                         f"{mae.get('mean', '-')}% | {mae.get('median', '-')}% | "
                         f"{_dist(f3)} | {_dist(f5)} | {_dist(fs)} | "
                         f"{sb.get('n', 0)} ({sb.get('pct', '-')}%) |")
        lines.append('')
    with open(path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines) + '\n')


def write_limit_md(path, o):
    """B 类限流实验报告 (T1 验收自动判定)."""
    m = o['meta']
    L = o['B_limited']
    B0 = o['B_baseline']
    acc = o['acceptance']
    lm = m.get('limit') or {}
    lm_extra = o.get('limit_meta') or {}

    def pct(v):
        return f'{v}%' if v is not None else '-'

    def row(name, pname, d):
        d = d or {}
        if not d.get('n'):
            return f'| {name} | {pname} | 0 | - | - | - | - |'
        return (f"| {name} | {pname} | {d['n']} | {pct(d.get('win_rate'))} | "
                f"{pct(d.get('mean'))} | {pct(d.get('median'))} | {pct(d.get('p10'))} |")

    lines = [f"# B 类限流实验 ({m['start']} ~ {m['end']})", '',
             f"- 基础报告: `{m.get('base_report', '')}` (基础报告口径不变, 限流实验独立输出)",
             f"- 交易日 {m['trading_days']} 个; 数据: {m['data']}",
             f"- 入场 {m['entry']} / 出场 {m['exit']} / 逐笔扣双边 {m['cost_pct']}%",
             f"- 口径声明: {m.get('rule_note', DISC_RULE_NOTE)}; 纪律卖出路径: {m.get('disc_exit', '')}",
             f"- 限流前原始 B 信号: {m.get('raw_signals_B', B0.get('signals'))} 笔",
             f"- 限流规则: {'; '.join(lm.get('rules_text') or ['无'])}",
             f"- 相对超跌分位假设: {m.get('quantile_assumption', '')}",
             f"- 冷却期/首次触发假设: {m.get('cooldown_assumption', '')}",
             f"- 行业去重状态: {m.get('industry_filter', 'off')}",
             f"- 每日上限假设: {m.get('max_per_day_assumption', '不限制')}"]
    if lm.get('industry') and not m.get('industry_available'):
        lines.append('- 注意: 行业去重未启用（无行业数据）, 本报告结果仅按其它已启用规则生成。')
    lines += [f"- 生成 {m['generated_at']}, 耗时 {m.get('elapsed_sec')}s", '',
              '## 1. T1 验收自动判定', '',
              f"**总判定: {'✅ PASS' if acc['pass'] else '❌ FAIL'}** "
              '(验收标准: 五年窗口、日均买入 ≤3 只、均值 > +0.3%/笔、2022~2026 每年不为负、'
              'D+5 口径同向; 全部满足才算过)', '',
              '| 验收项 | 标准 | 实测 | 达标 |', '|---|---|---|---|']
    for c in acc['checks']:
        lines.append(f"| {c['name']} | {c['target']} | {c['actual']} | {'✅' if c['pass'] else '❌'} |")
    lines += ['', '> 注: 小样本 (如 --days 30) 只覆盖单年, 2022~2026 中无样本年份按不达标处理; '
                  '仅五年窗口 (--days 1200 或 --start 20220101) 的 PASS 才可作 T1 验收结论; '
                  '达不到即「B 不进主链」, 不得再调排序凑数 (T1 原文)。', '',
              '## 2. 指标对照 (基线 B vs 限流 B)', '',
              '| 口径 | 路径 | n | 胜率 | 均值 | 中位 | P10 |', '|---|---|---|---|---|---|---|']
    for name, blk in (('B 基线 (全买)', B0), ('B 限流', L)):
        for pname, pkey in (('legal (T+1)', 'legal'), ('D+5', 'd5'),
                            ('disc_tp3 (+3%/-10%/10日)', 'disc_tp3'),
                            ('disc_tp5 (+5%/-10%/10日)', 'disc_tp5')):
            lines.append(row(name, pname, blk.get(pkey)))
    nf = {k: v for k, v in (L.get('fills') or {}).items() if k != 'ok'}
    raw_per_day = round(m.get('raw_signals_B', 0) / m['trading_days'], 2) if m.get('trading_days') else 0
    lines += ['',
              f"- 日均: 限流前原始 B {raw_per_day} 只 → 限流选中 {L.get('per_day_selected_mean')} 只 / "
              f"可成交 {L.get('per_day_filled_mean')} 只 (基线 B 可成交日均 {B0.get('per_day_mean')} 只)",
              f"- 成交: 选中 {L.get('selected_total', 0)} 笔 → 可成交 {L.get('signals', 0)} 笔; "
              f"no_fill 明细 {nf}",
              f"- 行业去重: 同行业跳过 {lm_extra.get('industry_skipped', 0)} 只; "
              f"行业缺失未去重 {lm_extra.get('industry_missing', 0)} 只候选",
              f"- 有选中的交易日: {lm_extra.get('days_with_selection', 0)} / {m['trading_days']}",
              f"- 纪律 pending (i+10 越界, 不计入统计): {L.get('pending_disc') or {}}", '',
              '## 3. 逐年 (2022~2026)', '',
              '| 年份 | n | legal n | 胜率 | legal 均值 | D+5 n | D+5 均值 |',
              '|---|---|---|---|---|---|---|']
    for y in ('2022', '2023', '2024', '2025', '2026'):
        d = (o.get('yearly') or {}).get(y) or {}
        lines.append(f"| {y} | {d.get('n', 0)} | {d.get('legal_n', 0)} | {pct(d.get('legal_win'))} | "
                     f"{pct(d.get('legal_mean'))} | {d.get('d5_n', 0)} | {pct(d.get('d5_mean'))} |")

    lines += ['', '## 4. 限流 B 纪律路径分布', '',
              '| 路径 | 有效 n | pending | tp | tp_gap | sl | sl_gap | time |',
              '|---|---|---|---|---|---|---|---|']
    dp = L.get('disc_path') or {}
    for lab in ('tp3', 'tp5'):
        d = dp.get(lab) or {}
        er = d.get('exit_reasons') or {}
        lines.append(f"| {lab} | {d.get('valid_n', 0)} | {d.get('pending', 0)} | "
                     f"{er.get('tp', 0)} | {er.get('tp_gap', 0)} | {er.get('sl', 0)} | "
                     f"{er.get('sl_gap', 0)} | {er.get('time', 0)} |")

    lines += ['', '## 5. 规则假设与口径说明', '',
              f"1. 数据与成本: {m.get('rule_note', DISC_RULE_NOTE)}; 收益为毛收益 (exit/entry-1), "
              f"统计层扣 {m['cost_pct']}% 双边成本。",
              f"2. 相对超跌分位 (--limit-quantile {lm.get('quantile', 0)}, basis={lm.get('quantile_basis', 'pool')}): "
              f"{m.get('quantile_assumption', '关闭')}。",
              f"3. 冷却期/首次触发 (--limit-cooldown {lm.get('cooldown', 0)}): "
              f"{m.get('cooldown_assumption', '关闭')}。",
              f"4. 行业去重 (--limit-industry): {m.get('industry_assumption', '')}; "
              f"状态: {m.get('industry_filter', 'off')}。",
              f"5. 每日上限 (--limit-max-per-day {lm.get('max_per_day', 0)}): "
              f"{m.get('max_per_day_assumption', '不限制')}。",
              '6. D+5 同向判定: 取限流后可成交样本 D+5 均值 > 0 (与 legal 正值同向), 不额外要求 D+5 均值 > legal 均值。',
              '7. 执行顺序 (逐交易日): 首次触发+冷却 → 相对超跌分位 → 行业去重 → 每日上限; '
              '冷却计数只对最终选中 (通过全部过滤) 的股票更新。',
              '8. 限流实验只作用于 B 类, 不改基础报告口径与 A 类; 不接入推送/权重计算。']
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
    ap.add_argument('--limit-quantile', type=int, default=0, choices=[0, 5, 10, 20],
                    help='B 类限流: 相对超跌分位, 保留当日 dev 最低 X%% 分位以内的 B 候选 (0=关闭)')
    ap.add_argument('--limit-quantile-basis', default='pool', choices=['pool', 'market'],
                    help='相对超跌分位基准: pool=当日 B 池内 dev 分位 (T1 原文, 默认) / '
                         'market=当日全市场通过通用门槛股票 dev 分布')
    ap.add_argument('--limit-cooldown', type=int, default=0, choices=[0, 5, 10],
                    help='B 类限流: 首次触发 + 入选后 N 个交易日内不再入选 (0=关闭)')
    ap.add_argument('--limit-industry', action='store_true',
                    help='B 类限流: 当日同行业只保留 1 只 (东财 clist f100, 失败回退 F10 EM2016; 无行业数据跳过并标注)')
    ap.add_argument('--limit-max-per-day', type=int, default=0,
                    help='B 类限流: 每日最多取 M 只 (按 --rank 排序; 0=不限)')
    ap.add_argument('--out', default=os.path.join(_HERE, 'backtest_out'))
    run(ap.parse_args(argv))
    return 0


if __name__ == '__main__':
    sys.exit(main())
