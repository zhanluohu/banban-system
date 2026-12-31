#!/usr/bin/env python3
"""
📊 历史回测 (S1 数据层 + S2/S3 replay) — 独立脚本, 不改每日流程

策略 replay: s1 s3 s5 s6 s8 s9 s10 (②④⑦ 是盘中/实时策略, 不进统计)
  s6        入场 = D 收盘
  s1/s3/s5/s8/s9/s10 入场 = D+1 开盘
  **默认出场 = 合法 T+1** (2026-12-17 起唯一对外口径):
    open 入场 (D+1 开盘买) -> D+2 收盘卖 (A 股 T+1 最早可卖点)
    close 入场 (s6, D 收盘买) -> D+1 收盘卖
  诊断出场 D+3 / D+5 收盘 (D 相对, 仅参考, 不对外)
  旧口径 "D+1 开盘买、D+1 收盘卖" (当日回转) 不可执行, 仅 --legacy-d1-exit 内部调试,
  报告会标「不可执行」, 禁止作为对外数字。
  s1 竞价纪律 2~7% 作用在 D+1 入场日 (gap = D+1 开盘 / D 收盘 - 1)
  可成交性: 入场价封在涨停价 → 记 no_fill, 不产生成交/不进分母 (台账 #30);
            --allow-limit-entry 仅供复现 12-19 前旧报告, 不可对外

用法:
  python3 backtest_history.py --probe-range
  python3 backtest_history.py --days 20 --strategies s1,s3,s5,s6,s8,s9,s10
  python3 backtest_history.py --start 20261126 --end 20261216
  python3 backtest_history.py --days 20 --report-only

数据契约:
  - 池 pagesize=500, 按 data.tc 翻页拉全, 同码去重
  - qdate: 等于请求日=正常; 不等但池非空、tc 与已拉条数一致、且与 qdate 当日池代码不同
    → 接受并标 qdate_stale; 池空或与 qdate 池同一批代码 → 失败跳过
  - --strict-qdate 恢复"必须 qdate==请求日"的严格复核
  - 请求间隔 150~250ms, 失败重试 3 次; 取不到的日子跳过并记录, 绝不填充
"""
import argparse
import contextlib
import json
import logging
import os
import random
import re
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import run_all as R  # noqa: E402
import weak_turn as W  # noqa: E402
from backtest import fetch_sina_kline  # noqa: E402

log = logging.getLogger('hb')

PUSH2EX = 'https://push2ex.eastmoney.com/getTopic{}Pool'
LHB_URL = ('https://datacenter-web.eastmoney.com/api/data/v1/get'
           '?sortColumns=TRADE_DATE&sortTypes=-1&pageSize=80&pageNumber=1'
           '&reportName=RPT_DAILYBILLBOARD_DETAILSNEW&columns=ALL'
           '&filter=(TRADE_DATE%3D%27{}%27)')
UT = '7eea3edcaed734bea9cbfc24409ed989'
PAGESIZE = 500
MAX_PAGES = 6
RETRIES = 3
HOLDS = (1, 3, 5)                 # 诊断持有期 (D 相对); 合法 T+1 单独统计
LEGAL_EXIT_KEY = 'legal'          # 合法 T+1: 入场后第一个交易日收盘
DIAG_EXIT_KEYS = ('d3', 'd5')     # 诊断持有期 (D 相对收盘, 仅参考)
COST_PCT = 0.3                    # 手续费/印花税双边口径 (逐笔扣减)
# 🧾 真实成交成本模型 (2027-01-01): 不再按"理想成交"回测
#    真实成本 = 手续费双边 COST_PCT + 滑点 2×SLIP_PCT_PER_SIDE (打板挂单/排队/撤单滑点)
#              + 炸板冲击 ZBC_COST_PCT (入场日封板不稳 = 成交价普遍更差)
#    --no-slip 可关闭附加成本 (仅用于复现旧报告), 报告里会写明本次用的哪套口径
SLIP_PCT_PER_SIDE = 0.2           # 单边滑点 %
ZBC_COST_PCT = 0.15               # 炸板冲击成本 % (一次性)
SLIP_ON = True                    # 默认开启真实成本


def cost_extra():
    """附加成本 = 滑点×2 + 炸板冲击; --no-slip 时为 0."""
    return round(2 * SLIP_PCT_PER_SIDE + ZBC_COST_PCT, 3) if SLIP_ON else 0.0


def cost_total():
    """本次回测逐笔扣减的总成本 %."""
    return round(COST_PCT + cost_extra(), 3)


COST_EFFECTIVE = cost_total()     # 运行时以 main() 里按 --no-slip 重算的值为准
# 卖出纪律诊断路径 (裁决 §3.2): 仅诊断/上界参考, 不改合法 T+1 口径, 必须与主口径分表
DISC_EXIT_KEYS = ('disc_tp3', 'disc_tp5')
DISC_EXIT_RULES = {               # key → (tp_pct, sl_pct, max_hold)
    'disc_tp3': (0.03, 0.10, 10),
    'disc_tp5': (0.05, 0.10, 10),
}
DISC_EXIT_LABELS = {
    'disc_tp3': '纪律TP3/SL10/D10',
    'disc_tp5': '纪律TP5/SL10/D10',
}
# 路径字段固定阈值: 首触 +3% / +5% / -10%, 同日双触 (+3% 且 -10%)
DISC_PATH_TP3 = 0.03
DISC_PATH_TP5 = 0.05
DISC_PATH_SL10 = 0.10
# 高开闸门 (默认开启): 对 s3/s5/s8/s9/s10 (D+1 开盘入场) 剔除 D+1 开盘高开 >7% 的信号
# 依据: 铁律 6 "竞价高开 >7% 放弃" + 250 日回测 gap>7% 已成交 219 笔净 -1.92% vs <=7% -0.54%,
# s3/s10 大样本 H1/H2 双半年均更差; s1 自有 2~7% 竞价纪律, s6 为 D 收盘入场不适用
GAP_GUARD_STRATEGIES = ('s3', 's5', 's8', 's9', 's10')
GAP_GUARD_MAX_PCT = 7.0
PHASE_ORDER = ('冰点/退潮', '分歧期', '震荡期', '主升期', '回暖期', '未知')

# ── tushare (limit_list_d) ────────────────────────────────
# token 只从环境变量读, 不落盘/不进日志/不进报告
TUSHARE_API = 'https://api.tushare.pro'
TUSHARE_PAGE = 2500          # 单次返回上限
TUSHARE_MIN_INTERVAL = 0.3   # 200 次/分钟 → 300ms 间隔 (保守)
TUSHARE_MV_UNIT = 1e4        # float_mv 万元 → 元
TUSHARE_AMT_UNIT = 1000.0    # amount 千元 → 元
_TUSHARE_STATE = {'last': 0.0, 'warned_mv': False}

SUPPORTED = ['s1', 's3', 's5', 's6', 's8', 's9', 's10']
EXCLUDED = {'s2': '盘中弱转强 (需要盘中快照)', 's4': '尾盘预判 (需要盘中快照)',
            's7': '冲板预警 (实时 JSONP)'}
STRATEGY_NAMES = {
    's1': 's1 竞价追板', 's3': 's3 尾盘买入', 's5': 's5 2板接力',
    's6': 's6 龙回头', 's8': 's8 T-1埋伏', 's9': 's9 弱转强', 's10': 's10 龙虎榜',
}
ONLINE_KEYS = {
    's1': 's1_chase_next_day', 's3': 's3_eod_buy', 's5': 's5_two_board_relay',
    's6': 's6_dragon_pullback', 's8': 's8_prev_day_setup', 's9': 's_weak_turn',
    's10': 's10_dragon_tiger',
}
# 入场价定义 (规格): D 收盘 或 D+1 开盘
# s3 尾盘买入: 信号日 D 收盘时票是封板价, 按 D 收盘成交 = 按涨停价成交 (60 日 737 笔可成交 0 笔),
# 因此回测入场改用 D+1 开盘 (可执行价); s6 龙回头是绿盘回调, D 收盘可成交, 保持 close.
ENTRY_KIND = {'s1': 'open', 's3': 'open', 's5': 'open', 's6': 'close',
              's8': 'open', 's9': 'open', 's10': 'open'}
ENTRY_DESC = {'close': 'D 日收盘', 'open': 'D+1 开盘'}
# 可成交性闸门 (台账 #30): 入场价已封在涨停价 → 排队买不进, 记 no_fill 不进胜率分母。
# 涨停价按前一交易日收盘 ×1.1 取两位小数 (主板 ±10%), 容差 0.005 元覆盖四舍五入。
# --allow-limit-entry 仅用于复现 2026-12-19 之前的旧报告, 不得作为对外数字。
LIMIT_UP_RATIO = 1.1
LIMIT_UP_TOL = 0.005
NO_FILL = 'no_fill'


def limit_up_price(prev_close):
    """主板涨停价: 昨收 ×1.1 四舍五入到分."""
    try:
        return round(float(prev_close) * LIMIT_UP_RATIO + 1e-9, 2)
    except (TypeError, ValueError):
        return None


def entry_blocked_by_limit(klines, j, px):
    """入场价是否已触涨停价 (一字板 / 开盘即封 / 收盘封板).

    j = 入场 bar 下标; px = 该 bar 的入场价 (open 或 close)。
    前一交易日收盘取 klines[j-1]; 没有前一日 → 无法判定, 按可成交处理 (不因缺数据丢样本)。
    """
    if j <= 0 or j >= len(klines):
        return False
    try:
        prev_close = float(klines[j - 1]['close'])
    except (KeyError, TypeError, ValueError):
        return False
    lu = limit_up_price(prev_close)
    if lu is None or lu <= 0:
        return False
    try:
        return float(px) >= lu - LIMIT_UP_TOL
    except (TypeError, ValueError):
        return False


# ============================================================
# 0. 工具
# ============================================================
def _norm_date(s):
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


def _gap():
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
# 1. 数据层: 池翻页拉全 + 缓存 + qdate 内容判定
# ============================================================
def _pool_url(kind, ymd, page=0):
    sort = 'zdp%3Adesc' if kind == 'QS' else 'fbt%3Aasc'
    return (f'{PUSH2EX.format(kind)}?ut={UT}&dpt=wz.ztzt&Pageindex={page}'
            f'&pagesize={PAGESIZE}&sort={sort}&date={ymd}&_={int(time.time() * 1000)}')


def _request(url, headers=None):
    """单次 HTTP (带间隔 + 外层重试), 返回 (raw|None, err)"""
    last = None
    for attempt in range(RETRIES + 1):
        _gap()
        raw = R.http_get(url, headers=headers, max_retries=0)
        if raw:
            return raw, None
        last = 'http_fail'
        if attempt < RETRIES:
            log.warning(f'  ⚠️ 请求失败 第 {attempt + 1} 次, 重试: {url[:70]}')
    return None, f'http_fail_x{RETRIES + 1}:{last}'


def _fetch_pool_paged(kind, ymd):
    """按 data.tc 翻页拉全 → {'qdate','tc','pool','raw_rows','pages'}"""
    pool, seen, tc, qdate, raw_rows = [], set(), 0, '', 0
    for page in range(MAX_PAGES):
        raw, err = _request(_pool_url(kind, ymd, page))
        if not raw:
            return None, err
        try:
            data = json.loads(raw).get('data') or {}
        except Exception as e:
            return None, f'parse_fail:{type(e).__name__}'
        q = str(data.get('qdate') or '')
        if qdate and q and q != qdate:
            return None, f'qdate_inconsistent:{qdate}!={q}'
        qdate = qdate or q
        if isinstance(data.get('tc'), (int, float)):
            tc = max(tc, int(data['tc']))
        rows = data.get('pool') or []
        raw_rows += len(rows)
        new = 0
        for row in rows:
            c = str(row.get('c') or '')
            if c and c in seen:
                continue
            if c:
                seen.add(c)
            pool.append(row)
            new += 1
        done = len(rows) < PAGESIZE or (tc and raw_rows >= tc) or new == 0
        if done:
            break
    if not pool and not tc:
        # 该日无池 (周末/节假日/超出可回溯范围): 返回"有效空池", 由 evaluate 判为非交易日
        return {'qdate': qdate, 'tc': 0, 'pool': [], 'raw_rows': 0}, None
    return {'qdate': qdate, 'tc': tc or raw_rows, 'pool': pool,
            'raw_rows': raw_rows}, None


def _pool_cache_path(cache_dir, ymd, kind):
    return os.path.join(cache_dir, ymd, f'{kind.lower()}.json')


def fetch_day_pool(kind, day, cache_dir, use_cache=True, offline=False):
    """抓某日某池 (ZT/ZB/QS) 并落缓存. 只存原始数据, qdate 判定在 evaluate 里做."""
    ymd = _ymd(day)
    cpath = _pool_cache_path(cache_dir, ymd, kind)
    if use_cache:
        cached = _read_json(cpath)
        if cached is not None:
            cached['cached'] = True
            return cached
    if offline:
        return {'date': ymd, 'kind': kind, 'ok': False, 'reason': 'not_cached',
                'qdate': '', 'tc': 0, 'raw_rows': 0, 'pool': [], 'cached': False}
    got, err = _fetch_pool_paged(kind, ymd)
    if not got:
        return {'date': ymd, 'kind': kind, 'ok': False, 'reason': err or 'fetch_fail',
                'qdate': '', 'tc': 0, 'raw_rows': 0, 'pool': [], 'cached': False}
    res = {'date': ymd, 'kind': kind, 'ok': True, 'reason': '',
           'qdate': got['qdate'], 'tc': got['tc'], 'raw_rows': got['raw_rows'],
           'pool': got['pool'], 'cached': False}
    _write_json(cpath, res)
    return res


def fetch_day_lhb(day, cache_dir, use_cache=True, offline=False):
    ymd = _ymd(day)
    cpath = os.path.join(cache_dir, ymd, 'lhb.json')
    if use_cache:
        cached = _read_json(cpath)
        if cached is not None and 'items' in cached:
            cached['cached'] = True
            return cached
    if offline:
        return {'date': ymd, 'kind': 'LHB', 'ok': False, 'reason': 'not_cached',
                'count': 0, 'codes': [], 'items': [], 'cached': False}
    iso = _iso(day)
    raw, err = _request(LHB_URL.format(iso), headers={'Referer': 'https://data.eastmoney.com/'})
    res = {'date': ymd, 'kind': 'LHB', 'ok': False, 'reason': '',
           'count': 0, 'codes': [], 'items': [], 'cached': False}
    if not raw:
        res['reason'] = err or 'http_fail'
        return res
    try:
        items = ((json.loads(raw).get('result') or {}).get('data') or [])
    except Exception as e:
        res['reason'] = f'parse_fail:{type(e).__name__}'
        return res
    bad = [it for it in items if not str(it.get('TRADE_DATE', '')).startswith(iso)]
    if bad:
        res['reason'] = f'trade_date_mismatch:{str(bad[0].get("TRADE_DATE"))[:10]}'
        return res
    keep = ('SECURITY_CODE', 'SECURITY_NAME_ABBR', 'TRADE_DATE', 'EXPLAIN',
            'BILLBOARD_BUY_AMT', 'BILLBOARD_SELL_AMT', 'BUY_AMT', 'SELL_AMT',
            'CHANGE_RATE', 'FREE_MARKET_CAP', 'TURNOVERRATE', 'ACCUM_AMOUNT',
            'CLOSE_PRICE', 'TRADE_MARKET')
    items = [{k: it.get(k) for k in keep} for it in items]
    codes = sorted({str(it.get('SECURITY_CODE') or '') for it in items} - {''})
    res.update({'ok': True, 'count': len(codes), 'codes': codes, 'items': items})
    _write_json(cpath, res)
    return res


def evaluate_pool(res, day, get_qdate_codes, strict, allow_empty=False):
    """按内容判定 qdate 是否可接受 → 在 res 上补 ok/stale/reason"""
    ymd = _ymd(day)
    out = dict(res)
    out['stale'] = False
    if not res.get('ok'):
        out['ok'] = False
        return out
    pool = res.get('pool') or []
    qdate = str(res.get('qdate') or '')
    codes = {str(p.get('c') or '') for p in pool}
    if not pool:
        out['ok'] = bool(allow_empty)
        out['reason'] = '' if allow_empty else 'pool_empty'
        return out
    if qdate == ymd:
        out['ok'] = True
        out['reason'] = 'qdate_ok'
        return out
    if strict:
        out.update({'ok': False, 'reason': f'qdate_mismatch:{qdate}!={ymd}'})
        return out
    if res.get('tc') and res.get('raw_rows') != res.get('tc'):
        out.update({'ok': False, 'reason': f'incomplete:{res.get("raw_rows")}/{res.get("tc")}'})
        return out
    other = get_qdate_codes(qdate) if qdate else None
    if other and codes == other:
        out.update({'ok': False, 'reason': f'same_as_qdate_pool:{qdate}'})
        return out
    out.update({'ok': True, 'stale': True,
                'reason': f'qdate_stale:{qdate}' + ('' if other else '(unverified)')})
    return out


# ============================================================
# 2B. tushare 数据源 (limit_list_d U/Z)
#     token 只从环境变量 TUSHARE_TOKEN 读, 不写仓库/日志/缓存/报告
# ============================================================
def tushare_token():
    return (os.environ.get('TUSHARE_TOKEN') or '').strip()


def resolve_source(requested, token=None):
    """auto: 有 token 用 tushare, 否则东财; 指定 tushare 但没 token 时明确回退."""
    tok = tushare_token() if token is None else token
    if requested == 'auto':
        if tok:
            return 'tushare', ''
        return 'eastmoney', '未检测到 TUSHARE_TOKEN → 用东财 (仅最近约 15 个交易日)'
    if requested == 'tushare' and not tok:
        return ('eastmoney',
                '指定 --source tushare 但未检测到 TUSHARE_TOKEN → 回退东财 (仅最近约 15 个交易日)')
    return requested, ''


def _tushare_call(api_name, params, token):
    """POST api.tushare.pro → list[dict]. 200 次/分钟限速 + 重试 3 次 (warning).
    返回值 (rows, err); rows=None 表示失败. token 不打印、不落盘."""
    err = None
    for attempt in range(RETRIES + 1):
        wait = TUSHARE_MIN_INTERVAL - (time.time() - _TUSHARE_STATE['last'])
        if wait > 0:
            time.sleep(wait)
        _TUSHARE_STATE['last'] = time.time()
        body = json.dumps({'api_name': api_name, 'token': token,
                           'params': params, 'fields': ''}).encode('utf-8')
        try:
            req = urllib.request.Request(
                TUSHARE_API, data=body,
                headers={'Content-Type': 'application/json'})
            with urllib.request.urlopen(req, timeout=20) as resp:
                payload = json.loads(resp.read().decode('utf-8', 'ignore'))
        except Exception as e:
            err = type(e).__name__
        else:
            if payload.get('code') == 0:
                data = payload.get('data') or {}
                fields = data.get('fields') or []
                items = data.get('items') or []
                return [dict(zip(fields, it)) for it in items], None
            err = f"code={payload.get('code')}:{str(payload.get('msg'))[:60]}"
        if attempt < RETRIES:
            log.warning(f'  ⚠️ tushare {api_name} 第 {attempt + 1} 次失败 ({err}), 重试')
            time.sleep(0.5 * (attempt + 1))
    return None, f'tushare_fail_x{RETRIES + 1}:{err}'


def _hhmmss(v):
    """'09:30:00' / '093000' / 93000 / '930' → 'HHMMSS' (seal_to_min 认 'HH:MM:SS')."""
    if v is None or v == '':
        return ''
    s = str(v).strip().replace(':', '')
    if not s.isdigit():
        return ''
    s = s.zfill(6) if len(s) >= 5 else s.zfill(4) + '00'
    return s if len(s) == 6 else ''


def _num(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def tushare_row_to_pool_row(r, limit_type):
    """limit_list_d 一行 → 东财池同构行 (策略入参不变).
    列名映射: first_time→fbt, open_times→zbc, limit_times→lbc, turnover_ratio→hs,
    float_mv→ltsz(万元→元), industry→hybk, amount(千元→元)."""
    code = str(r.get('ts_code') or '').split('.')[0]
    if not code:
        return None
    mv_raw = _num(r.get('float_mv'))
    if not mv_raw and not _TUSHARE_STATE['warned_mv']:
        _TUSHARE_STATE['warned_mv'] = True
        log.warning('  ⚠️ limit_list_d 缺 float_mv (流通市值), 策略市值门槛会全部过滤; 请核对字段/权限')
    return {
        'c': code,
        'n': r.get('name') or '',
        'p': _num(r.get('close')),
        'zdp': _num(r.get('pct_chg')),
        'fbt': _hhmmss(r.get('first_time') or r.get('fb_time')),
        'zbc': int(_num(r.get('open_times'))),
        'lbc': int(_num(r.get('limit_times'), 1)) or 1,
        'hs': _num(r.get('turnover_ratio') if r.get('turnover_ratio') is not None
                   else r.get('fl_ratio')),
        'ltsz': mv_raw * TUSHARE_MV_UNIT,
        'amount': _num(r.get('amount')) * TUSHARE_AMT_UNIT,
        'hybk': r.get('industry') or '',
        'fund': _num(r.get('fd_amount')),
        'lbc_raw': r.get('up_stat') or '',
        'limit_type': limit_type,
    }


def split_limit_list_by_day(rows, start_ymd, end_ymd, limit_type):
    """按 trade_date 切日; 行日期必须落在请求区间内且 limit 类型一致, 否则丢弃并计数."""
    by_day, dropped = {}, 0
    for r in rows or []:
        td = str(r.get('trade_date') or '')
        lt = str(r.get('limit') or limit_type)
        if not td or td < start_ymd or td > end_ymd or lt != limit_type:
            dropped += 1
            continue
        row = tushare_row_to_pool_row(r, limit_type)
        if not row or not row.get('c'):
            dropped += 1
            continue
        by_day.setdefault(td, []).append(row)
    return by_day, dropped


def fetch_limit_list_range(start_ymd, end_ymd, limit_type, token):
    """limit_list_d 区间拉取 (2500/次, offset 翻页直到不足一页). 返回 (rows|None, err)."""
    rows, offset = [], 0
    while True:
        page, err = _tushare_call('limit_list_d', {
            'start_date': start_ymd, 'end_date': end_ymd,
            'limit_type': limit_type, 'offset': offset, 'limit': TUSHARE_PAGE,
        }, token)
        if page is None:
            return None, err
        rows += page
        if len(page) < TUSHARE_PAGE:
            break
        offset += TUSHARE_PAGE
        if offset >= 200000:
            break
    return rows, None


def _tushare_day_result(kind, day, pool, dropped, err=None):
    ymd = _ymd(day)
    if err:
        return {'date': ymd, 'kind': kind, 'source': 'tushare', 'ok': False,
                'reason': err, 'qdate': '', 'tc': 0, 'raw_rows': 0,
                'pool': [], 'dropped': 0}
    return {'date': ymd, 'kind': kind, 'source': 'tushare', 'ok': True,
            'reason': '' if pool else 'tushare_empty', 'qdate': ymd,
            'tc': len(pool), 'raw_rows': len(pool), 'pool': pool or [],
            'dropped': dropped}


def _fetch_tushare_day(kind, day, token, cache_dir, use_cache=True, offline=False):
    """按日抓 limit_list_d (带 _tushare 后缀缓存, 不与东财缓存混用)."""
    ymd = _ymd(day)
    limit_type = 'U' if kind == 'ZT' else 'Z'
    cpath = os.path.join(cache_dir, ymd, f'{kind.lower()}_tushare.json')
    if use_cache:
        cached = _read_json(cpath)
        if cached is not None:
            cached['cached'] = True
            return cached
    if offline:
        return {'date': ymd, 'kind': kind, 'source': 'tushare', 'ok': False,
                'reason': 'not_cached', 'qdate': '', 'tc': 0, 'raw_rows': 0,
                'pool': [], 'dropped': 0, 'cached': False}
    rows, err = fetch_limit_list_range(ymd, ymd, limit_type, token)
    if rows is None:
        return _tushare_day_result(kind, day, [], 0, err=err)
    by_day, dropped = split_limit_list_by_day(rows, ymd, ymd, limit_type)
    res = _tushare_day_result(kind, day, by_day.get(ymd, []), dropped)
    _write_json(cpath, res)
    return res


def fetch_zt_tushare(day, token, cache_dir, use_cache=True, offline=False):
    """涨停池 (limit_list_d, limit_type=U) 单日."""
    return _fetch_tushare_day('ZT', day, token, cache_dir, use_cache, offline)


# ============================================================
# 2D. 同花顺日线成交额 (limit_up_pool 不返回成交额, order_amount 是封单额)
#     每只票按年请求一次, 缓存 .cache/amount/{year}/{code}.json
# ============================================================
THS_LINE = 'https://d.10jqka.com.cn/v6/line/hs_{code}/01/{year}.js'


def fetch_ths_amount_year(code, year, cache_dir, use_cache=True, offline=False):
    """返回 {YYYYMMDD: 成交额(元)}; 失败返回 None (调用方计入 amount_missing)."""
    cpath = os.path.join(cache_dir, 'amount', str(year), f'{code}.json')
    if use_cache:
        cached = _read_json(cpath)
        if isinstance(cached, dict):
            return cached
    if offline:
        return None
    raw = R.http_get(THS_LINE.format(code=code, year=year),
                     headers={'Referer': 'https://stockpage.10jqka.com.cn/',
                              'User-Agent': 'Mozilla/5.0'},
                     timeout=10, max_retries=1)
    if not raw:
        return None
    try:
        s = raw[raw.index('(') + 1:raw.rindex(')')]
        payload = json.loads(s)
        out = {}
        for line in str(payload.get('data') or '').split(';'):
            f = line.split(',')
            if len(f) < 7 or len(f[0]) != 8:
                continue
            try:
                out[f[0]] = float(f[6])
            except ValueError:
                continue
    except Exception:
        return None
    _write_json(cpath, out)
    return out


# ============================================================
# 2C. 同花顺涨停池 (dataapi/limit_up/limit_up_pool)
#     单请求上限 200 条, 必须按 total 翻页 (11-27 C=417 会被截断)
#     open_num=None 表示"未炸板"(0 次), 全为 None 才是字段缺失 → degraded
# ============================================================
THS_API = 'https://data.10jqka.com.cn/dataapi/limit_up/limit_up_pool'
THS_FIELDS = ('199112,10,9001,330323,330324,330325,9002,330329,'
              '133971,133970,1968584,3475914,9003,9004')
THS_PAGE = 200


def _ths_get(day_ymd, page):
    url = (f'{THS_API}?page={page}&limit={THS_PAGE}&field={THS_FIELDS}'
           f'&filter=HS,GEM2STAR&order_field=330324&order_type=0'
           f'&date={day_ymd}&_={int(time.time() * 1000)}')
    raw = R.http_get(url, headers={'Referer': 'https://data.10jqka.com.cn/'},
                     timeout=15, max_retries=RETRIES)
    if not raw:
        return None
    try:
        return json.loads(raw)
    except Exception:
        return None


# 同花顺 first_limit_up_time 是北京时间 Unix 戳: 显式按 UTC+8 格式化, 不跟随宿主 TZ
# (容器默认 UTC 时 datetime.fromtimestamp 会早 8 小时, 封板时间过滤全灭, lessons #91)
_CN_TZ = timezone(timedelta(hours=8))


def _ths_hhmmss(v):
    try:
        ts = int(float(v))
    except (TypeError, ValueError):
        return ''
    return datetime.fromtimestamp(ts, tz=_CN_TZ).strftime('%H%M%S')


def _parse_high_days(text, val=None):
    """同花顺 high_days: 首板=1, N连板=N, N天M板=M (high_days_value 是编码位, 不可直接用)."""
    s = str(text or '')
    if s == '首板':
        return 1
    m = re.match(r'^(\d+)天(\d+)板$', s)
    if m:
        return int(m.group(2))
    m = re.match(r'^(\d+)连板$', s)
    if m:
        return int(m.group(1))
    return 0


def _ths_row_to_pool_row(r):
    return {
        'c': str(r.get('code') or ''),
        'n': r.get('name') or '',
        'p': _num(r.get('latest')),
        'zdp': _num(r.get('change_rate')),
        'fbt': _ths_hhmmss(r.get('first_limit_up_time')),
        'zbc': int(_num(r.get('open_num'))),
        'lbc': _parse_high_days(r.get('high_days'), r.get('high_days_value')) or 1,
        'hs': _num(r.get('turnover_rate')),
        'ltsz': _num(r.get('currency_value')),      # 流通市值 (元)
        'amount': _num(r.get('order_amount')),      # 同花顺只给封单额, 无成交额
        'hybk': r.get('reason_type') or '',
        'fund': _num(r.get('order_amount')),
        'high_days': r.get('high_days') or '',
        'open_num_none': r.get('open_num') is None,
    }


def fetch_zt_ths(day, cache_dir, use_cache=True, offline=False):
    """同花顺涨停池单日: 按 total 翻页拉满 + 校验 n==C + open_num 全空判 degraded."""
    ymd = _ymd(day)
    cpath = os.path.join(cache_dir, ymd, 'zt_ths.json')
    if use_cache:
        cached = _read_json(cpath)
        if cached is not None:
            cached['cached'] = True
            return cached
    if offline:
        return {'date': ymd, 'kind': 'ZT', 'source': 'ths', 'ok': False,
                'reason': 'not_cached', 'qdate': '', 'tc': 0, 'raw_rows': 0, 'pool': []}
    rows, total, page = [], 0, 1
    while page <= 10:
        j = _ths_get(ymd, page)
        if j is None or j.get('status_code') not in (0, None):
            return {'date': ymd, 'kind': 'ZT', 'source': 'ths', 'ok': False,
                    'reason': f'ths_fail(status={None if j is None else j.get("status_code")})',
                    'qdate': '', 'tc': 0, 'raw_rows': 0, 'pool': []}
        data = j.get('data') or {}
        total = int((data.get('page') or {}).get('total')
                    or ((data.get('limit_up_count') or {}).get('today') or {}).get('num') or 0)
        info = data.get('info') or []
        rows += info
        if not info or (total and len(rows) >= total):
            break
        page += 1
        time.sleep(0.3)      # 同花顺限速, 翻页间隔 300ms
    reason = ''
    if total and len(rows) != total:
        reason = f'page_truncated(n={len(rows)}!=C={total})'
    elif rows and all(r.get('open_num') is None for r in rows):
        reason = 'open_num_all_null'
    pool = [_ths_row_to_pool_row(r) for r in rows if str(r.get('code') or '')]
    res = {'date': ymd, 'kind': 'ZT', 'source': 'ths',
           'ok': not reason, 'reason': reason or ('' if pool else 'ths_empty'),
           'qdate': ymd, 'tc': total, 'raw_rows': len(rows), 'pool': pool,
           'open_num_coverage': round(
               sum(1 for r in rows if r.get('open_num') is not None) / len(rows) * 100, 1)
           if rows else 0.0}
    _write_json(cpath, res)
    return res


def fetch_zb_tushare(day, token, cache_dir, use_cache=True, offline=False):
    """炸板池 (limit_list_d, limit_type=Z) 单日."""
    return _fetch_tushare_day('ZB', day, token, cache_dir, use_cache, offline)


# ============================================================
# 2. 交易日历 (ZTPool 非空)
# ============================================================
class DataStore:
    """一天四池 + qdate 内容判定 + 供 replay 复用的内存映射.
    source='tushare' 时 ZT/ZB 走 limit_list_d (U/Z), QS/龙虎榜仍走东财."""

    def __init__(self, cache_dir, strict=False, use_cache=True, offline=False,
                 source='eastmoney', token=''):
        self.cache_dir = cache_dir
        self.strict = strict
        self.use_cache = use_cache
        self.offline = offline
        self.source = source
        self.token = token
        self.raw = {}            # (kind, ymd) → 原始 fetch 结果
        self.evaluated = {}      # (kind, ymd) → 判定后结果
        self.lhb = {}            # ymd → lhb
        self.amount_year = {}    # (year, code) → {ymd: 成交额}
        self.amount_missing = 0  # 补不到成交额被剔除的票数
        self.tushare = {}        # (kind, ymd) → 池行
        self.tushare_err = {}    # kind → err
        self.tushare_dropped = {}  # kind → 被丢弃行数 (日期越界/类型不符)

    # ---------- tushare ----------
    def warm_tushare(self, start_day, end_day):
        """按区间一次拉 U/Z 两类, 切日写缓存; 失败只记录, 由调用方决定是否回退."""
        if self.source != 'tushare':
            return
        for lt, kind in (('U', 'ZT'), ('Z', 'ZB')):
            rows, err = fetch_limit_list_range(_ymd(start_day), _ymd(end_day), lt, self.token)
            if rows is None:
                self.tushare_err[kind] = err
                log.warning(f'  ⚠️ tushare {kind} 区间拉取失败: {err}')
                continue
            by_day, dropped = split_limit_list_by_day(rows, _ymd(start_day), _ymd(end_day), lt)
            self.tushare_dropped[kind] = dropped
            for ymd, pool in by_day.items():
                self.tushare[(kind, ymd)] = pool
                try:
                    _write_json(os.path.join(self.cache_dir, ymd, f'{kind.lower()}_tushare.json'),
                                _tushare_day_result(kind, _norm_date(ymd), pool, 0))
                except Exception:
                    pass
            print(f'  📥 tushare {kind}: {len(rows)} 行 → {len(by_day)} 个交易日, 丢弃 {dropped} 行')

    def _tushare_pool(self, kind, day):
        ymd = _ymd(day)
        key = (kind, ymd)
        if key in self.tushare:
            res = _tushare_day_result(kind, day, self.tushare[key], 0)
        else:
            res = _fetch_tushare_day(kind, day, self.token, self.cache_dir,
                                     self.use_cache, self.offline)
            if res.get('ok') and res.get('pool'):
                self.tushare[key] = res['pool']
        return evaluate_pool(res, day, lambda q: self.pool_codes(kind, q),
                             self.strict, allow_empty=False)

    # ---------- 统一入口 ----------
    def _ths_pool(self, day):
        res = fetch_zt_ths(day, self.cache_dir, self.use_cache, self.offline)
        return evaluate_pool(res, day, None, self.strict, allow_empty=False)

    def pool(self, kind, day):
        if self.source == 'ths' and kind == 'ZT':
            res = self._ths_pool(day)
            self.evaluated[(kind, _ymd(day))] = res
            return res
        if self.source == 'tushare' and kind in ('ZT', 'ZB'):
            res = self._tushare_pool(kind, day)
            self.evaluated[(kind, _ymd(day))] = res
            return res
        ymd = _ymd(day)
        key = (kind, ymd)
        if key not in self.raw:
            self.raw[key] = fetch_day_pool(kind, day, self.cache_dir,
                                           self.use_cache, self.offline)
        if key not in self.evaluated:
            self.evaluated[key] = evaluate_pool(
                self.raw[key], day, lambda q: self.pool_codes(kind, q),
                self.strict, allow_empty=(kind == 'QS'))
        return self.evaluated[key]

    def pool_codes(self, kind, qdate_ymd):
        try:
            day = _norm_date(qdate_ymd)
        except ValueError:
            return None
        if self.source == 'tushare' and kind in ('ZT', 'ZB'):
            res = self._tushare_pool(kind, day)
        else:
            key = (kind, qdate_ymd)
            if key not in self.raw:
                self.raw[key] = fetch_day_pool(kind, day, self.cache_dir,
                                               self.use_cache, self.offline)
            res = self.raw.get(key) or {}
        pool = res.get('pool') or []
        if not pool:
            return None
        return {str(p.get('c') or '') for p in pool}

    def amount(self, day, code):
        """按 (date, code) 取成交额; 缓存按年, 失败返回 None (计入 amount_missing)."""
        ymd = _ymd(day)
        year = int(ymd[:4])
        key = (year, code)
        if key not in self.amount_year:
            self.amount_year[key] = fetch_ths_amount_year(
                code, year, self.cache_dir, self.use_cache, self.offline)
            if self.amount_year[key] is None:
                self.amount_fail = getattr(self, 'amount_fail', 0) + 1
            elif not self.offline:
                time.sleep(0.05)     # 同花顺限速
        return (self.amount_year[key] or {}).get(ymd)

    def day_lhb(self, day):
        ymd = _ymd(day)
        if ymd not in self.lhb:
            self.lhb[ymd] = fetch_day_lhb(day, self.cache_dir, self.use_cache, self.offline)
        return self.lhb[ymd]


def build_calendar(store, end_day, need_days, limit_days, max_gap=15):
    """从 end 往前扫, ZT 池可接受且非空 = 交易日. 连续 max_gap 空日停.

    max_gap 必须 ≥ 长假长度 (国庆/春节 通常 9~11 个日历日): 早期用 5 会在
    2026 国庆 (10-01~10-07 + 相邻周末) 处提前停止, 导致 60 日只拿到 49 天.
    """
    days, missing = [], []
    gap, scanned, d = 0, 0, end_day
    while len(days) < need_days and scanned < limit_days:
        res = store.pool('ZT', d)
        if res.get('ok') and res.get('pool'):
            days.append(d)
            gap = 0
        else:
            missing.append({'date': _ymd(d),
                            'reason': res.get('reason') or ('zt_pool_empty' if res.get('ok') else 'unknown')})
            gap += 1
            if gap >= max_gap:
                break
        scanned += 1
        d -= timedelta(days=1)
    days.sort()
    return days, missing, scanned


# ============================================================
# 3. 池 → 策略入参
# ============================================================
def _fbt_str(v):
    return (lambda x: f'{x[:2]}:{x[2:4]}:{x[4:6]}' if x else '')(
        str(v or '').zfill(6))


def to_strategy_rows(pool):
    """原始 ZT 池 → scan_today_limit_up 同构行 (主板/≤100亿/非 ST), 同码去重."""
    rows, seen = [], set()
    for p in pool or []:
        code = str(p.get('c', ''))
        if not code or code in seen:
            continue
        if not R.is_mainboard(code):
            continue
        mv = p.get('ltsz') or 0
        if mv <= 0 or mv > R.MAX_MV * 1e8:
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
    return [z for z in rows if not R.is_st_or_delist(z['名称'])]


def pool_info_map(*pools):
    """池 → {code: {name, amount, hs, ltsz, zdp, hybk}} (取首个出现的行)"""
    info = {}
    for pool in pools:
        for p in pool or []:
            code = str(p.get('c') or '')
            if not code or code in info:
                continue
            info[code] = {
                'name': p.get('n', '') or '',
                'amount': p.get('amount') or 0,
                'hs': p.get('hs') or 0,
                'ltsz': p.get('ltsz') or 0,
                'zdp': p.get('zdp'),
                'hybk': p.get('hybk', '') or '',
            }
    return info


# ============================================================
# 4. K 线 + 模拟行情 (替代 fetch_realtime)
# ============================================================
def _kline_path(kline_dir, code):
    return os.path.join(kline_dir, f'_kline_{code}.json')


def get_kline(code, kline_dir, days=120, use_cache=True, offline=False):
    cp = _kline_path(kline_dir, code)
    if use_cache and os.path.exists(cp):
        cached = _read_json(cp)
        if cached and (offline or cached.get('ts', 0) + 3600 > time.time()):
            return cached.get('data') or []
    if offline:
        return []
    data = fetch_sina_kline(code, days=days, use_cache=False)
    if data:
        try:
            _write_json(cp, {'ts': int(time.time()), 'data': data})
        except Exception:
            pass
    return data


def prefetch_klines(codes, kline_dir, workers=6, use_cache=True, offline=False):
    """并发预热 K 线缓存, 返回 {code: [bars]}

    KLINE_BARS 需覆盖最远信号日到其 D+5: 253 个交易日的窗口约需 260 根日 K,
    取 400 根留足余量 (新浪按 datalen 返回最近 N 根)。
    """
    KLINE_BARS = 400
    out = {}
    todo = []
    for c in codes:
        cp = _kline_path(kline_dir, c)
        cached = _read_json(cp) if (use_cache and os.path.exists(cp)) else None
        if cached and (offline or cached.get('ts', 0) + 3600 > time.time()):
            out[c] = cached.get('data') or []
        elif offline:
            out[c] = []
        else:
            todo.append(c)
    if todo:
        with ThreadPoolExecutor(max_workers=workers) as ex:
            for c, data in zip(todo, ex.map(lambda x: fetch_sina_kline(x, days=KLINE_BARS, use_cache=False), todo)):
                out[c] = data or []
                if data:
                    try:
                        _write_json(_kline_path(kline_dir, c), {'ts': int(time.time()), 'data': data})
                    except Exception:
                        pass
    return out


def make_quotes(day, klines, kidx, info, lhb_info, zt_codes, zb_codes):
    """
    用历史 K 线 + 当日池字段模拟 fetch_realtime 的返回.
    pct/成交额/市值 优先取池字段 (精确), 其次龙虎榜字段, 最后 K 线;
    封板/触板用当日涨停池/炸板池成员判定 (精确), 没有 K 线时退回池/龙虎榜字段
    (amp/gap_up 仅 K 线可得, 缺失记 0 并在统计里标注 derived 数量).
    """
    iso = _iso(day)

    def _get(codes):
        out = {}
        for c in sorted(set(codes)):        # 排序保证回放可复现 (set 顺序受 hash 随机化影响)
            inf = info.get(c) or {}
            lh = lhb_info.get(c) or {}
            bars = klines.get(c) or []
            i = (kidx.get(c) or {}).get(iso)
            derived = not (i is not None and i >= 1)
            prev_close = close = high = low = open_p = 0.0
            if not derived:
                bar, prev = bars[i], bars[i - 1]
                try:
                    prev_close = float(prev['close'])
                    close = float(bar['close'])
                    high = float(bar['high'])
                    low = float(bar['low'])
                    open_p = float(bar['open'])
                except Exception:
                    derived = True
            if derived:
                close = float(lh.get('close') or 0)
                if not (close or inf or lh):
                    continue
                high = low = open_p = close
                prev_close = close
            pct = inf.get('zdp')
            if pct is None:
                pct = lh.get('chg')
            if pct is None:
                pct = (close / prev_close - 1) * 100 if prev_close > 0 else 0
            amount = inf.get('amount') or lh.get('amount') or 0
            if not amount and not derived:
                amount = float(bar.get('volume') or 0) * close          # 近似 = 量×收盘
            ltsz = inf.get('ltsz') or lh.get('mcap') or 0
            if derived and R.is_mainboard(c):
                _get.derived += 1
            out[c] = {
                'name': inf.get('name') or lh.get('name', ''),
                'code': c, 'price': close, 'prev': prev_close, 'open': open_p,
                'high': high, 'low': low, 'pct': round(float(pct), 2),
                'buy_power': 1.0,                                   # K 线无内外盘, 仅 s2 用
                'gap_up': round((open_p / prev_close - 1) * 100, 2) if prev_close > 0 else 0,
                'amp': round((high - low) / prev_close * 100, 2) if prev_close > 0 else 0,
                'vol_yi': round(amount / 1e8, 2),
                'turnover_wan': round(amount / 1e4, 2),
                'float_mv': round(ltsz / 1e8, 2) if ltsz else 0.0,
                'mv_basis': 'float',
                'sealed': c in zt_codes,
                'touched_high': c in zt_codes or c in zb_codes,
                'derived': derived,
            }
        return out
    _get.derived = 0
    return _get


def make_entry_gap(day, klines, kidx):
    """D+1 入场日竞价 gap (%) = D+1 开盘 / D 收盘 - 1 (与 replay_one 的 D+1 开盘入场同源).

    s1 的竞价纪律 (2~7%) 问的是"D+1 能不能买", 必须用 D+1 竞价; 用 D 日自身 gap 是昨日竞价,
    与入场无关 (错杀/错放). 返回 {code: gap}; D+1 K 线缺失时给 None, 由调用方决定保留.
    """
    iso = _iso(day)

    def _get(codes):
        out = {}
        for c in sorted(set(codes)):
            bars = klines.get(c) or []
            i = (kidx.get(c) or {}).get(iso)
            if i is None or i + 1 >= len(bars):
                out[c] = None
                continue
            try:
                prev_close = float(bars[i]['close'])
                open_p = float(bars[i + 1]['open'])
            except (KeyError, TypeError, ValueError):
                out[c] = None
                continue
            out[c] = round((open_p / prev_close - 1) * 100, 2) if prev_close > 0 else None
        return out
    return _get


def filter_gap_guard(signals, entry_gap, strategy, gap_guard=True, gap_dropped=None, day=None):
    """高开闸门 (默认开启): 对 GAP_GUARD_STRATEGIES 剔除 D+1 开盘相对 D 收盘高开 >7% 的信号.

    gap 口径复用 make_entry_gap (D+1 开盘 / D 收盘 - 1, 百分比两位小数);
    gap=None (D+1 无 K 线无法判定) 保留, 与 s1 竞价纪律处理一致.
    gap_dropped 传入列表时记录被滤信号 (含原始 sig/date/gap), 供报告「高开闸门对照」。
    """
    rows = [dict(r) for r in (signals or [])]
    if not gap_guard or strategy not in GAP_GUARD_STRATEGIES or not rows:
        return rows
    codes = [r.get('code') for r in rows if r.get('code')]
    gaps = entry_gap(codes) if codes else {}
    kept = []
    for r in rows:
        g = gaps.get(r.get('code'))
        if g is not None and g > GAP_GUARD_MAX_PCT:
            if gap_dropped is not None:
                rec = {'strategy': strategy, 'code': r.get('code'),
                       'name': r.get('name', ''), 'gap': g, 'sig': dict(r)}
                if day is not None:
                    try:
                        rec['date'] = _iso(day)
                    except Exception:
                        rec['date'] = None
                gap_dropped.append(rec)
            continue
        kept.append(r)
    return kept


# ============================================================
# 5. 回放环境: 用缓存池/模拟行情替换 run_all 的联网函数
# ============================================================
def _decode_sort(url):
    m = re.search(r'sort=([^&]+)', url)
    if not m:
        return None
    s = m.group(1).replace('%3A', ':').replace('%3a', ':')
    field, _, order = s.partition(':')
    return field, order or 'asc'


def _sort_pool(pool, sort):
    if not sort:
        return pool
    field, order = sort
    rows = [p for p in pool if isinstance(p.get(field), (int, float))]
    rest = [p for p in pool if not isinstance(p.get(field), (int, float))]
    rows.sort(key=lambda p: p.get(field), reverse=(order == 'desc'))
    return rows + rest


def make_cached_http(store, day_pools):
    """replay 期间替代 http_get: 命中缓存回放, 未命中的池查询返回空 (不联网污染).
    非池类请求 (龙虎榜/同花顺日线成交额) 回落到创建时捕获的真 http, 避免自递归."""
    real_http = R.http_get
    def _http(url, headers=None, timeout=15, max_retries=2):
        m = re.search(r'getTopic(ZT|ZB|QS)Pool', url)
        if m:
            kind = m.group(1)
            d = re.search(r'date=(\d{8})', url)
            ymd = d.group(1) if d else ''
            if ymd in day_pools and kind in day_pools[ymd].get('pools', {}):
                rec = day_pools[ymd]['pools'][kind]
                return json.dumps({'rc': 0, 'data': {
                    'qdate': rec.get('qdate', ''),
                    'tc': rec.get('tc', len(rec.get('pool') or [])),
                    'pool': _sort_pool(rec.get('pool') or [], _decode_sort(url)),
                }})
            if ymd in day_pools:      # 该日已知无池
                return json.dumps({'rc': 0, 'data': {'qdate': ymd, 'tc': 0, 'pool': []}})
            return json.dumps({'rc': 0, 'data': {'qdate': ymd, 'tc': 0, 'pool': []}})
        if 'RPT_DAILYBILLBOARD' in url:
            d = re.search(r'TRADE_DATE%3D%27(\d{4})-(\d{2})-(\d{2})%27', url)
            if d:
                ymd = ''.join(d.groups())
                rec = day_pools.get(ymd, {}).get('lhb') or store.day_lhb(_norm_date(ymd))
                if rec:
                    return json.dumps({'result': {'data': rec.get('items') or []}})
            return '{}'
        return real_http(url, headers=headers, timeout=timeout, max_retries=max_retries)
    return _http


@contextlib.contextmanager
def replay_env(quotes, cached_http):
    saved = (R.fetch_realtime, W.fetch_realtime, R.http_get, W.http_get)
    R.fetch_realtime = W.fetch_realtime = quotes
    R.http_get = W.http_get = cached_http
    try:
        yield
    finally:
        (R.fetch_realtime, W.fetch_realtime, R.http_get, W.http_get) = saved


def run_day_strategies(day, store, quotes, cached_http, prev_day, strategies, entry_gap,
                       gap_guard=True, gap_dropped=None):
    """在 D 日跑已实现的策略, 返回 {short: [signal dict]}

    gap_guard=True (默认) 时对 s3/s5/s8/s9/s10 应用高开闸门: 剔除
    D+1 开盘相对 D 收盘高开 >7% 的信号; 被滤信号写入 gap_dropped (可选列表)。
    """
    ymd = _ymd(day)
    zt_rows = to_strategy_rows(store.pool('ZT', day)['pool'])
    # 同花顺池无成交额 → 按 (date, code) 补同花顺日线成交额; 补不到的票剔除并计数
    for r in zt_rows:
        a = store.amount(day, r.get('code') or r.get('代码'))
        if a is None:
            r['amount'] = None
        else:
            r['amount'] = a
            r['成交额'] = a      # strategy1 读中文键, 必须同步 (封单额不是成交额)
    out = {s: [] for s in strategies}
    if 's1' in strategies:
        _miss = [r for r in zt_rows if r.get('amount') is None]
        if _miss:
            store.amount_missing += len(_miss)
            zt_rows = [r for r in zt_rows if r.get('amount') is not None]

    # s1/s3/s5: 纯 ZT 池函数
    if 's1' in strategies:
        raw = R.strategy1_竞价追板(zt_rows)
        if raw:
            # 竞价纪律 (铁律 5/6/7) 作用在 D+1 入场日: gap = D+1 开盘 / D 收盘 - 1, 阈值不变.
            # 用 D 日 gap 是口径错误 (D 日竞价 ≠ 入场日竞价); D+1 无 K 线时无法判定 → 保留,
            # 该笔在 replay 里是 pending_entry/no_kline, 不进胜率分母.
            gaps = entry_gap([r['code'] for r in raw])
            out['s1'] = [dict(r) for r in raw
                         if gaps.get(r['code']) is None or 2 <= gaps[r['code']] <= 7]
    if 's3' in strategies:
        raw = [dict(r) for r in R.strategy3_尾盘选票(zt_rows)]
        out['s3'] = filter_gap_guard(raw, entry_gap, 's3', gap_guard, gap_dropped, day)
    if 's5' in strategies:
        raw = [dict(r) for r in R.strategy5_2板接力(zt_rows)]
        out['s5'] = filter_gap_guard(raw, entry_gap, 's5', gap_guard, gap_dropped, day)

    with replay_env(quotes, cached_http):
        if 's6' in strategies:
            d1_rows = to_strategy_rows(store.pool('ZT', prev_day)['pool']) if prev_day else []
            d1_codes = [z['代码'] for z in d1_rows]
            out['s6'] = [dict(r) for r in R.strategy6_龙回头(quotes(d1_codes) if d1_codes else {}, d1_rows)]
        if 's8' in strategies:
            raw = [dict(r) for r in R.scan_prev_day_setup(d0=ymd)]
            out['s8'] = filter_gap_guard(raw, entry_gap, 's8', gap_guard, gap_dropped, day)
        if 's9' in strategies:
            raw = [dict(r) for r in W.scan_weak_turn(d0=ymd, d1=_ymd(prev_day) if prev_day else None)]
            out['s9'] = filter_gap_guard(raw, entry_gap, 's9', gap_guard, gap_dropped, day)
        if 's10' in strategies:
            raw = [dict(r) for r in R.scan_dragon_tiger(date_str=ymd, force_date=True)]
            out['s10'] = filter_gap_guard(raw, entry_gap, 's10', gap_guard, gap_dropped, day)
    return out


# ============================================================
# 6. replay / 统计
# ============================================================
def _bar_ohlc(bar):
    """取单根 K 线 (open, high, low, close); 缺 high/low 时用 open/close 兜底."""
    try:
        o = float(bar['open'])
        c = float(bar['close'])
    except (KeyError, TypeError, ValueError):
        return None
    try:
        h = float(bar['high'])
    except (KeyError, TypeError, ValueError):
        h = max(o, c)
    try:
        l = float(bar['low'])
    except (KeyError, TypeError, ValueError):
        l = min(o, c)
    return o, h, l, c


def _simulate_discipline_exit(klines, entry_day_idx, entry_price, tp_pct, sl_pct, max_hold=10):
    """卖出纪律路径模拟 (裁决 §3.2, 诊断口径; 不改合法 T+1).

    entry_day_idx = 首个可交易/持仓 bar 下标:
      open 入场 (s1/s3/s5/s8/s9/s10): 入场日 j (D+1), 窗口 j..j+max_hold-1 (D+1..D+10);
      s6 close 入场: i+1 (D 收盘买入, 从下一交易日起算), 窗口 i+1..i+max_hold.
    每个持仓 bar 判定顺序 (跳空按开盘价成交, 同日双触止损优先):
      a) open <= entry*(1-sl) → 以 open 成交, reason='sl_gap'
      b) open >= entry*(1+tp) → 以 open 成交, reason='tp_gap'
      c) low  <= entry*(1-sl) → 以止损价成交, reason='sl'
      d) high >= entry*(1+tp) → 以止盈价成交, reason='tp'
    第 max_hold 根仍未触发 → 该 bar 收盘平仓, reason='time'.
    数据不足 max_hold 根且未触发 → status='pending' (不进入统计); 已触发则正常返回 ok.
    ret/mfe10/mae10 均为百分比毛收益 (未扣成本, 成本由 stats_for 扣减).
    10 日窗口路径字段 (固定阈值 TP3/TP5/SL10, 按可用窗口 bars 计算, 与是否提前出场无关):
      mfe10/max(high), mae10/min(low), first_tp3_day/first_tp5_day/first_sl10_day,
      same_day_both (同日 low<=entry*0.90 且 high>=entry*1.03).
    """
    empty_path = {'mfe10': None, 'mae10': None, 'first_tp3_day': None,
                  'first_tp5_day': None, 'first_sl10_day': None, 'same_day_both': False}
    try:
        entry_price = float(entry_price)
    except (TypeError, ValueError):
        entry_price = None
    if not entry_price or entry_price <= 0:
        return {'status': 'bad_entry', 'ret': None, 'exit_reason': None,
                'exit_day': None, 'exit_price': None, **empty_path}
    klines = klines or []
    try:
        start = int(entry_day_idx)
    except (TypeError, ValueError):
        start = len(klines)
    window = klines[start:start + max_hold] if start >= 0 else []
    tp_px = entry_price * (1 + tp_pct)
    sl_px = entry_price * (1 - sl_pct)
    tp3_px = entry_price * (1 + DISC_PATH_TP3)
    tp5_px = entry_price * (1 + DISC_PATH_TP5)
    sl10_px = entry_price * (1 - DISC_PATH_SL10)
    exit_px = exit_reason = exit_day = None
    max_high = min_low = None
    first_tp3 = first_tp5 = first_sl10 = None
    same_day_both = False
    for n, bar in enumerate(window, 1):
        hl = _bar_ohlc(bar)
        if hl is None:
            continue
        o, h, l, c = hl
        if max_high is None or h > max_high:
            max_high = h
        if min_low is None or l < min_low:
            min_low = l
        if first_tp3 is None and h >= tp3_px:
            first_tp3 = n
        if first_tp5 is None and h >= tp5_px:
            first_tp5 = n
        if first_sl10 is None and l <= sl10_px:
            first_sl10 = n
        if l <= sl10_px and h >= tp3_px:
            same_day_both = True
        if exit_reason is not None:
            continue
        if o <= sl_px:
            exit_px, exit_reason, exit_day = o, 'sl_gap', n
        elif o >= tp_px:
            exit_px, exit_reason, exit_day = o, 'tp_gap', n
        elif l <= sl_px:
            exit_px, exit_reason, exit_day = sl_px, 'sl', n
        elif h >= tp_px:
            exit_px, exit_reason, exit_day = tp_px, 'tp', n
        elif n == max_hold:
            exit_px, exit_reason, exit_day = c, 'time', n
    path = {
        'mfe10': round((max_high / entry_price - 1) * 100, 2) if max_high is not None else None,
        'mae10': round((min_low / entry_price - 1) * 100, 2) if min_low is not None else None,
        'first_tp3_day': first_tp3,
        'first_tp5_day': first_tp5,
        'first_sl10_day': first_sl10,
        'same_day_both': same_day_both,
    }
    if exit_reason is None:
        return {'status': 'pending', 'ret': None, 'exit_reason': None,
                'exit_day': None, 'exit_price': None, **path}
    return {'status': 'ok',
            'ret': round((exit_px / entry_price - 1) * 100, 2),
            'exit_reason': exit_reason, 'exit_day': exit_day,
            'exit_price': exit_px, **path}


def replay_one(strategy, sig, day, klines, legacy_same_day=False, allow_limit_entry=False):
    """入场: s6 = D 收盘, 其余 (含 s3) = D+1 开盘.

    默认出场 = 合法 T+1: 入场后第一个交易日收盘.
      open 入场 (D+1 开盘买)  -> D+2 收盘 (A 股 T+1 最早可卖点)
      close 入场 (s6, D 收盘买) -> D+1 收盘
    另给诊断出场 d3/d5 (D 相对收盘, 仅参考).
    可成交性 (台账 #30): allow_limit_entry=False 时, 入场价已封涨停价 → status='no_fill',
    不产生成交与收益, 不进胜率分母; 单独计数并在报告/ selfcheck 里露出.
    legacy_same_day=True 只用于内部调试: open 入场按 D+1 收盘卖 (当日回转, 不可执行),
    报告必须标「不可执行」, 不得作为对外数字.
    """
    kind = ENTRY_KIND[strategy]
    t = {'date': _iso(day), 'code': sig.get('code'), 'name': sig.get('name', ''),
         'score': sig.get('score'), 'entry_kind': kind,
         'entry_date': None, 'entry_price': None, 'exits': {}, 'status': 'ok'}
    if not klines:
        t['status'] = 'no_kline'
        return t
    days = [k['day'] for k in klines]
    if _iso(day) not in days:
        t['status'] = 'no_bar_D'
        return t
    i = days.index(_iso(day))
    j = i if kind == 'close' else i + 1
    if j >= len(klines):
        t['status'] = 'pending_entry'      # 最后一天, D+1 还没开盘
        return t
    try:
        t['entry_price'] = float(klines[j][kind])
    except Exception:
        t['status'] = 'bad_entry'
        return t
    t['entry_date'] = klines[j]['day']
    # 可成交性闸门 (台账 #30): 入场价已封涨停价 → 实盘买不进
    if not allow_limit_entry and entry_blocked_by_limit(klines, j, t['entry_price']):
        t['status'] = NO_FILL
        t['no_fill_reason'] = f'limit_up_{kind}'
        t['entry_price'] = None
        t['entry_date'] = None
        return t

    def _record(key, k):
        if k >= len(klines):
            t['exits'][key] = {'status': 'pending'}
            return
        try:
            px = float(klines[k]['close'])
        except Exception:
            t['exits'][key] = {'status': 'bad_exit'}
            return
        # 跌停判定: 出场日收盘 / 前一日收盘 - 1 <= -9.8% (主板 ±10%, 留 0.2pp 容差)
        ld = None
        if k > 0:
            try:
                prev = float(klines[k - 1]['close'])
                ld = (px / prev - 1) * 100 <= -9.8 if prev else None
            except Exception:
                ld = None
        t['exits'][key] = {'status': 'ok', 'date': klines[k]['day'], 'price': px,
                           'ret': round((px / t['entry_price'] - 1) * 100, 2)
                           if t['entry_price'] else None, 'ld': ld}

    # 合法 T+1: 入场后第一个交易日收盘
    _record(LEGAL_EXIT_KEY, j + 1)
    # 诊断持有期: D+3 / D+5 收盘 (必须晚于入场日)
    for h in (3, 5):
        if i + h > j:
            _record(f'd{h}', i + h)
    # 旧口径 (仅调试): open 入场当日回转 D+1 收盘 = 入场日收盘, 不可执行
    if legacy_same_day and kind == 'open':
        _record('legacy', i + 1)
    # 卖出纪律诊断路径 (TP3/TP5 + SL10 + D10 收盘): 仅诊断, 不改 legal/d3/d5 语义
    # open 入场从入场日 j 起算 (j..j+9, 即 D+1..D+10); s6 close 入场从 i+1 起算 (i+1..i+10)
    disc_start = j if kind == 'open' else i + 1
    path10 = None
    for key in DISC_EXIT_KEYS:
        tp, sl, hold = DISC_EXIT_RULES[key]
        sim = _simulate_discipline_exit(klines, disc_start, t['entry_price'], tp, sl,
                                        max_hold=hold)
        if path10 is None:
            path10 = {k: sim.get(k) for k in ('mfe10', 'mae10', 'first_tp3_day',
                                              'first_tp5_day', 'first_sl10_day',
                                              'same_day_both')}
        if sim.get('status') != 'ok':
            t['exits'][key] = {'status': sim.get('status') or 'pending'}
            continue
        k = disc_start + sim['exit_day'] - 1
        ld = None
        if k > 0:
            try:
                px_exit = float(klines[k]['close'])
                prev = float(klines[k - 1]['close'])
                ld = (px_exit / prev - 1) * 100 <= -9.8 if prev else None
            except Exception:
                ld = None
        epx = sim.get('exit_price')
        t['exits'][key] = {
            'status': 'ok', 'date': klines[k]['day'],
            'price': round(float(epx), 4) if epx is not None else None,
            'ret': sim.get('ret'), 'ld': ld,
            'exit_reason': sim.get('exit_reason'), 'exit_day': sim.get('exit_day'),
        }
    if path10 is not None:
        t['path10'] = path10
    return t


def _pctl(sorted_vals, q):
    """线性插值分位数 (无需 numpy); sorted_vals 已升序."""
    n = len(sorted_vals)
    if not n:
        return None
    if n == 1:
        return sorted_vals[0]
    pos = (n - 1) * q
    lo = int(pos)
    hi = min(lo + 1, n - 1)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (pos - lo)


def stats_for(trades, hold, cost=0.0):
    """hold 可为 int (兼容旧 d{h}) 或 exits 键名 ('legal'/'d3'/'d5').

    cost>0 时逐笔扣双边成本 (对外口径 0.3%)。
    """
    key = f'd{hold}' if isinstance(hold, int) else str(hold)
    rows = [tr['exits'][key] for tr in trades
            if tr['exits'].get(key, {}).get('status') == 'ok'
            and tr['exits'][key].get('ret') is not None]
    rets = [r['ret'] - cost for r in rows]
    n = len(rets)
    out = {'n': n, 'pf': None}
    if not n:
        return out
    wins = [r for r in rets if r > 0]
    losses = [r for r in rets if r <= 0]
    out['win_rate'] = round(len(wins) / n * 100, 1)
    out['mean'] = round(sum(rets) / n, 2)
    s = sorted(rets)
    out['median'] = round(_pctl(s, 0.5), 2)
    out['p10'] = round(_pctl(s, 0.10), 2)
    out['min'] = round(s[0], 2)
    out['max'] = round(s[-1], 2)
    out['dd7'] = round(sum(1 for r in rets if r <= -7) / n * 100, 1)
    ld_rows = [r for r in rows if r.get('ld') is not None]
    out['limit_down'] = (round(sum(1 for r in ld_rows if r['ld']) / len(ld_rows) * 100, 1)
                         if ld_rows else None)
    if n >= 10:
        out['avg_win'] = round(sum(wins) / len(wins), 2) if wins else None
        out['avg_loss'] = round(sum(losses) / len(losses), 2) if losses else None
        gross_loss = abs(sum(losses))
        out['pf'] = round(sum(wins) / gross_loss, 2) if gross_loss > 0 else None
    return out


def derive_day_phase(zt_pool, zb_pool):
    """从当日 ZT/ZB 原始池派生情绪阶段 (阈值复用 run_all.classify_phase).

    炸板率口径同 run_all.analyze_sentiment v2 (全市场, 不做主板/ST 过滤):
      A = ZT 池 zbc>0 只数, C = ZT 池只数, B = ZB 池中不在 ZT 代码集的只数;
      rate = (A + B) / (C + B) * 100.
    ZB 池不可用/为空时退化为 ZT 池内炸板率 A/C (basis='zt_only').
    最高板 = 主板非 ST 的 ZT 行 max(lbc); lbc 缺失/<=0 时 max_board_ok=False
    (不得触发「最高板≤1 → 冰点」, 与 run_all 降级口径一致).
    算不出 (无 ZT 行 / zbc 字段缺失) → phase='未知', 报告说明原因。
    """
    rows = R._all_rows(zt_pool)
    if not rows:
        return {'phase': '未知', 'rate': None, 'max_board': None,
                'max_board_ok': False, 'basis': 'no_zt', 'zbc_missing': False}
    zbc_missing, lbc_missing = R._pool_missing(zt_pool)
    if zbc_missing:
        return {'phase': '未知', 'rate': None, 'max_board': None,
                'max_board_ok': False, 'basis': 'zbc_missing', 'zbc_missing': True}
    total = len(rows)
    zbc_count = sum(1 for r in rows if (r['zbc'] or 0) > 0)
    zt_codes = {r['code'] for r in rows}
    zb_rows = R._all_rows(zb_pool)
    if zb_rows:
        zb_new = sum(1 for r in zb_rows if r['code'] not in zt_codes)
        rate = round((zbc_count + zb_new) / (total + zb_new) * 100, 2) if (total + zb_new) else 0.0
        basis = 'zt_zb'
    else:
        zb_new = 0
        rate = round(zbc_count / total * 100, 2)
        basis = 'zt_only'
    mb_rows = R._mainboard_rows(zt_pool)
    lbst = [r['lbc'] for r in mb_rows if r['lbc']]
    max_lb = max(lbst) if lbst else 0
    max_board_ok = (not lbc_missing) and max_lb >= 1
    phase, _on, _why = R.classify_phase(rate, max_lb, max_board_ok)
    return {'phase': phase, 'rate': rate, 'max_board': max_lb,
            'max_board_ok': max_board_ok, 'basis': basis,
            'zbc_missing': False, 'lbc_missing': bool(lbc_missing),
            'zb_new': zb_new, 'limit_up_count': total}


def _brief_stats(st):
    """报告用简版统计 (n/胜率/均值/中位/P10); 无样本只留 n=0."""
    if not st or not st.get('n'):
        return {'n': 0}
    return {k: st.get(k) for k in ('n', 'win_rate', 'mean', 'median', 'p10')}


def phase_breakdown(trades_by_strategy, strategies, day_records, cost=COST_EFFECTIVE,
                    exit_key=LEGAL_EXIT_KEY):
    """按信号日 D 的 phase 聚合合法 T+1 统计: 策略 × 阶段 + 冰点期汇总."""
    phase_by_date = {}
    basis_counts = {}
    unknown_days = []
    for r in day_records or []:
        d = str(r.get('date') or '')
        iso = f'{d[:4]}-{d[4:6]}-{d[6:8]}' if len(d) == 8 and d.isdigit() else d
        ph = r.get('phase') or '未知'
        phase_by_date[iso] = ph
        b = r.get('phase_basis') or 'unknown'
        basis_counts[b] = basis_counts.get(b, 0) + 1
        if ph == '未知':
            unknown_days.append(r.get('date'))
    phases = list(PHASE_ORDER)
    for s in strategies:
        for tr in trades_by_strategy.get(s) or []:
            ph = phase_by_date.get(tr.get('date'), '未知')
            if ph not in phases:
                phases.append(ph)
    by_strategy = {}
    for s in strategies:
        row = {}
        for ph in phases:
            subset = [tr for tr in (trades_by_strategy.get(s) or [])
                      if phase_by_date.get(tr.get('date'), '未知') == ph]
            row[ph] = _brief_stats(stats_for(subset, exit_key, cost=cost))
        by_strategy[s] = row
    all_trades = [tr for s in strategies for tr in (trades_by_strategy.get(s) or [])]
    ice_trades = [tr for tr in all_trades
                  if phase_by_date.get(tr.get('date')) == '冰点/退潮']
    return {
        'phases': phases,
        'by_strategy': by_strategy,
        'ice': _brief_stats(stats_for(ice_trades, exit_key, cost=cost)),
        'overall': _brief_stats(stats_for(all_trades, exit_key, cost=cost)),
        'basis_counts': basis_counts,
        'unknown_days': unknown_days,
        'exit_key': exit_key,
        'cost_pct': cost,
    }


def fill_stats(trades):
    """成交可行性计数: 信号 → 可成交 / 涨停买不进 / 无K线 / 待定."""
    out = {'signals': len(trades)}
    for tr in trades:
        out[tr['status']] = out.get(tr['status'], 0) + 1
    out['filled'] = out.get('ok', 0)
    return out


def fill_gate_meta(allow_limit_entry, fill, strategies):
    """报告口径字段 (P0-1): fill_check 结论 + 逐策略 no_fill 计数.

    fill_check 只有两个合法值: PASS = 闸门开启正常 (默认参数), OFF = 用
    --allow-limit-entry 关闭 (仅复现 2026-12-19 前旧报告, 不可对外).
    """
    no_fill = {s: (fill.get(s) or {}).get(NO_FILL, 0) for s in strategies}
    return {
        'fill_check': 'OFF' if allow_limit_entry else 'PASS',
        'fill_check_desc': ('--allow-limit-entry 关闭闸门: 入场价封涨停也当成交, 不可对外'
                            if allow_limit_entry else
                            '入场价封在涨停价 (昨收×1.1) → 记 no_fill, 不进胜率分母'),
        'no_fill': no_fill,
        'no_fill_total': sum(no_fill.values()),
    }


# ============================================================
# 7. probe-range
# ============================================================
def probe_range(store, limit_days):
    today = datetime.now().date()
    print(f'\n🔎 probe-range: 从 {_iso(today)} 往前 {limit_days} 个日历日 (ZTPool 非空=交易日)')
    print(f'{"日期":<12}{"条数":>5}{"tc":>5}  {"qdate":<10}{"状态"}')
    earliest = earliest_strict = None
    d = today
    for _ in range(limit_days):
        res = store.pool('ZT', d)
        if res.get('ok') and res.get('pool'):
            status = '✅ 交易日' + (f' (qdate_stale {res["qdate"]})' if res.get('stale') else '')
            earliest = _ymd(d)
            if res.get('qdate') == _ymd(d):
                earliest_strict = _ymd(d)
        elif res.get('ok'):
            status = '⬜ 空池'
        else:
            status = f'❌ {res.get("reason")}'
        print(f'{_iso(d):<12}{len(res.get("pool") or []):>5}{res.get("tc", 0):>5}  '
              f'{(res.get("qdate") or "-"):<10}{status}')
        d -= timedelta(days=1)
    print(f'\n📌 最远可回溯交易日: {earliest or "无"}')
    print(f'📌 qdate==请求日 的最远交易日: {earliest_strict or "无"}')
    print(f'📌 探测范围: {_iso(today - timedelta(days=limit_days - 1))} ~ {_iso(today)}')


# ============================================================
# 8. 主流程
# ============================================================
def run(args):
    t0 = time.time()
    gap_guard = bool(getattr(args, 'gap_guard', True))
    cache_dir = os.path.abspath(args.cache_dir)
    kline_dir = os.path.abspath(args.kline_cache_dir)
    out_dir = os.path.abspath(args.out)
    os.makedirs(cache_dir, exist_ok=True)
    os.makedirs(out_dir, exist_ok=True)
    strategies = [s.strip() for s in args.strategies.split(',') if s.strip()]
    bad = [s for s in strategies if s not in SUPPORTED]
    if bad:
        raise SystemExit(f'❌ 不支持: {bad}; 支持 {SUPPORTED} (②④⑦ 盘中策略不进统计)')
    source, note = resolve_source(args.source)
    if note:
        print(f'\n  ⚠️ {note}')
    print(f'  📚 数据源: {source}'
          + ('  (ZT = 同花顺 limit_up_pool, 按 total 翻页; ZB/QS/龙虎榜仍走东财)'
             if source == 'ths' else
             '  (ZT/ZB = limit_list_d U/Z, QS/龙虎榜仍走东财)'
             if source == 'tushare' else '  (ZT/ZB/QS = 东财 push2ex)'))
    store = DataStore(cache_dir, strict=args.strict_qdate,
                      use_cache=not args.refresh, offline=args.report_only,
                      source=source, token=tushare_token() if source == 'tushare' else '')

    # tushare 先按区间一次拉全 (分页), 失败则整体回退东财
    if source == 'tushare' and not args.report_only:
        if args.start and args.end:
            warm_start, warm_end = _norm_date(args.start), _norm_date(args.end)
        else:
            warm_end = _norm_date(args.end) if args.end else datetime.now().date()
            warm_start = warm_end - timedelta(days=args.limit)
        store.warm_tushare(warm_start, warm_end)
        if store.tushare_err.get('ZT') and not store.tushare:
            note = (f"tushare limit_list_d 不可用 → 回退东财 (仅约 15 个交易日): "
                    f"{store.tushare_err.get('ZT')}")
            print(f'  ⚠️ {note}')
            store.source = 'eastmoney'
            source = 'eastmoney'

    if args.start or args.end:
        if not (args.start and args.end):
            raise SystemExit('❌ --start/--end 必须成对出现')
        start_day, end_day = _norm_date(args.start), _norm_date(args.end)
        if start_day > end_day:
            raise SystemExit('❌ --start 不能晚于 --end')
        print(f'\n📅 显式区间 {_iso(start_day)} ~ {_iso(end_day)}')
        days, missing = [], []
        d = start_day
        while d <= end_day:
            res = store.pool('ZT', d)
            if res.get('ok') and res.get('pool'):
                days.append(d)
            else:
                missing.append({'date': _ymd(d),
                                'reason': res.get('reason') or ('zt_pool_empty' if res.get('ok') else 'unknown')})
            d += timedelta(days=1)
        scanned = len(days) + len(missing)
    else:
        end_day = _norm_date(args.end) if args.end else datetime.now().date()
        print(f'\n📅 最近 {args.days} 个交易日 (截止 {_iso(end_day)})')
        days, missing, scanned = build_calendar(store, end_day, args.days, args.limit)
    if not days:
        raise SystemExit('❌ 区间内没有可用交易日')
    print(f'  ✅ 交易日 {len(days)} 个: {_iso(days[0])} ~ {_iso(days[-1])} '
          f'(扫描 {scanned} 日历日, 缺 {len(missing)} 日)')

    # --- 非交易日也要能被 replay 里的"往前找 D-1/D-2"命中 (返回空池) ---
    day_pools = {_ymd(d): {'pools': {}} for d in days}
    for d in days:
        for kind in ('ZT', 'ZB', 'QS'):
            res = store.pool(kind, d)
            day_pools[_ymd(d)]['pools'][kind] = res
    for m in missing:
        day_pools.setdefault(m['date'], {'pools': {}})

    day_records = []
    for i, d in enumerate(days, 1):
        zt, zb, qs = (store.pool(k, d) for k in ('ZT', 'ZB', 'QS'))
        lhb = store.day_lhb(d)
        day_pools[_ymd(d)]['lhb'] = lhb
        rec = {'date': _ymd(d),
               'zt': len(zt.get('pool') or []), 'zb': len(zb.get('pool') or []),
               'qs': len(qs.get('pool') or []), 'lhb': lhb.get('count', 0),
               'zt_tc': zt.get('tc', 0), 'zb_tc': zb.get('tc', 0), 'qs_tc': qs.get('tc', 0),
               'zt_raw': zt.get('raw_rows', 0), 'zb_raw': zb.get('raw_rows', 0),
               'qs_raw': qs.get('raw_rows', 0),
               'zt_qdate': zt.get('qdate', ''), 'zb_qdate': zb.get('qdate', ''),
               'qs_qdate': qs.get('qdate', ''),
               'zt_stale': zt.get('stale', False), 'zb_stale': zb.get('stale', False),
               'qs_stale': qs.get('stale', False),
               'zt_ok': zt.get('ok', False), 'zb_ok': zb.get('ok', False),
               'qs_ok': qs.get('ok', False), 'lhb_ok': lhb.get('ok', False),
               'zt_reason': zt.get('reason', ''), 'zb_reason': zb.get('reason', ''),
               'qs_reason': qs.get('reason', ''), 'lhb_reason': lhb.get('reason', '')}
        rec['zt_dup_rows'] = rec['zt_raw'] - rec['zt'] if rec['zt_raw'] > rec['zt'] else 0
        ph = derive_day_phase(zt.get('pool') or [], zb.get('pool') or [])
        rec['phase'] = ph['phase']
        rec['phase_rate'] = ph.get('rate')
        rec['phase_max_board'] = ph.get('max_board')
        rec['phase_basis'] = ph.get('basis')
        day_records.append(rec)
        flags = []
        if rec['zt_stale']:
            flags.append(f"qdate_stale({rec['zt_qdate']})")
        if not rec['lhb_ok']:
            flags.append(f"lhb {rec['lhb_reason']}")
        print(f'  [{i}/{len(days)}] {_iso(d)}  zt={rec["zt"]:>3}/{rec["zt_tc"]:<3} '
              f'zb={rec["zb"]:>3}/{rec["zb_tc"]:<3} qs={rec["qs"]:>3}/{rec["qs_tc"]:<3} '
              f'lhb={rec["lhb"]:>3}' + ('  ' + '; '.join(flags) if flags else ''))

    # --- K 线预热: 池内主板 ≤100亿 票 + 龙虎榜主板票 ---
    info_by_day, lhb_info_by_day, need = {}, {}, set()
    for d in days:
        ymd = _ymd(d)
        pools = day_pools[ymd]['pools']
        info = pool_info_map(*[pools[k].get('pool') for k in ('ZT', 'ZB', 'QS')])
        info_by_day[ymd] = info
        lhb_info = {}
        for it in (day_pools[ymd].get('lhb') or {}).get('items') or []:
            code = str(it.get('SECURITY_CODE') or '')
            if not code:
                continue
            lhb_info[code] = {'name': it.get('SECURITY_NAME_ABBR') or '',
                              'mcap': it.get('FREE_MARKET_CAP') or 0,
                              'chg': it.get('CHANGE_RATE'),
                              'amount': it.get('ACCUM_AMOUNT') or 0,
                              'close': it.get('CLOSE_PRICE') or 0}
        lhb_info_by_day[ymd] = lhb_info
        # 全量主板池票都预热 K 线 (策略会对未过市值门槛的候选也请求行情)
        for code in list(info.keys()) + list(lhb_info.keys()):
            if R.is_mainboard(code):
                need.add(code)
    print(f'  📡 K 线预热 {len(need)} 只...')
    klines = prefetch_klines(sorted(need), kline_dir,
                             use_cache=not args.refresh, offline=args.report_only)
    no_kline = [c for c in sorted(need) if not klines.get(c)]
    kidx = {c: {b['day']: i for i, b in enumerate(bars)} for c, bars in klines.items()}

    # --- 逐日 replay ---
    signals = {s: [] for s in strategies}
    gap_dropped = [] if gap_guard else None
    for idx, d in enumerate(days):
        ymd = _ymd(d)
        prev_day = days[idx - 1] if idx > 0 else (d - timedelta(days=1))
        zt_codes = {str(p.get('c') or '') for p in day_pools[ymd]['pools']['ZT'].get('pool') or []}
        zb_codes = {str(p.get('c') or '') for p in day_pools[ymd]['pools']['ZB'].get('pool') or []}
        quotes = make_quotes(d, klines, kidx, info_by_day[ymd], lhb_info_by_day[ymd],
                             zt_codes, zb_codes)
        cached_http = make_cached_http(store, day_pools)
        got = run_day_strategies(d, store, quotes, cached_http, prev_day, strategies,
                                 make_entry_gap(d, klines, kidx),
                                 gap_guard=gap_guard, gap_dropped=gap_dropped)
        day_records[idx]['quote_derived'] = quotes.derived
        for s in strategies:
            for r in got[s]:
                signals[s].append({'date': _iso(d), 'code': r.get('code'),
                                   'name': r.get('name', ''), 'score': r.get('score'),
                                   'flag': r.get('flag'), 'reasons': r.get('reasons') or []})

    # --- replay 成交 ---
    trades = {s: [] for s in strategies}
    for s in strategies:
        for sig in signals[s]:
            trades[s].append(replay_one(s, sig, _norm_date(sig['date']),
                                        klines.get(sig['code']) or [],
                                        legacy_same_day=args.legacy_d1_exit,
                                        allow_limit_entry=args.allow_limit_entry))
    stat_keys = ((LEGAL_EXIT_KEY,) + DIAG_EXIT_KEYS + DISC_EXIT_KEYS
                 + (('legacy',) if args.legacy_d1_exit else ()))
    stats = {s: {k: stats_for(trades[s], k, cost=COST_EFFECTIVE) for k in stat_keys}
             for s in strategies}
    fill = {s: fill_stats(trades[s]) for s in strategies}
    phase_stats = phase_breakdown(trades, strategies, day_records, cost=COST_EFFECTIVE)
    gap_guard_payload = None
    if gap_guard:
        by_s = {}
        for s in GAP_GUARD_STRATEGIES:
            if s not in strategies:
                continue
            dropped_trades = [
                replay_one(s, it['sig'], _norm_date(it['date']),
                           klines.get((it['sig'] or {}).get('code')) or [],
                           legacy_same_day=args.legacy_d1_exit,
                           allow_limit_entry=args.allow_limit_entry)
                for it in (gap_dropped or []) if it.get('strategy') == s
            ]
            kept_trades = trades.get(s) or []
            all_trades = kept_trades + dropped_trades
            by_s[s] = {
                'dropped': dict(stats_for(dropped_trades, LEGAL_EXIT_KEY, cost=COST_EFFECTIVE),
                                signals=len(dropped_trades)),
                'kept': dict(stats_for(kept_trades, LEGAL_EXIT_KEY, cost=COST_EFFECTIVE),
                             signals=len(kept_trades)),
                'all': dict(stats_for(all_trades, LEGAL_EXIT_KEY, cost=COST_EFFECTIVE),
                            signals=len(all_trades)),
            }
        gap_guard_payload = {
            'threshold_pct': GAP_GUARD_MAX_PCT,
            'strategies': [s for s in GAP_GUARD_STRATEGIES if s in strategies],
            'by_strategy': by_s,
            'dropped_total': len(gap_dropped or []),
            'post_filter_mean': {
                s: (stats.get(s, {}).get(LEGAL_EXIT_KEY) or {}).get('mean')
                for s in strategies},
        }

    for s in strategies:
        st = stats[s][LEGAL_EXIT_KEY]
        f = fill[s]
        print(f'  🎯 {STRATEGY_NAMES[s]}: {len(signals[s])} 信号, '
              f'合法T+1 n={st["n"]} ' +
              (f'胜率={st.get("win_rate", "-")}% 均值={st.get("mean", "-")}%'
               if st.get('n') else '') +
              (f'  [涨停买不进 {f.get(NO_FILL)} / 待定 {f.get("pending_entry", 0)}]'
               if f.get(NO_FILL) else ''))

    # --- 线上一致性 ---
    online = _read_json(os.path.join(_HERE, 'run_all_result.json')) or {}
    online_check = {'date': online.get('date'), 'items': {}, 'matched': None}
    if online.get('date'):
        od = _norm_date(online['date'])
        if od in days:
            for s in strategies:
                mine = [x['code'] for x in signals[s] if x['date'] == _iso(od)]
                theirs = [str(r.get('code')) for r in (online.get(ONLINE_KEYS[s]) or [])]
                topk = (theirs == mine[:len(theirs)]) and (bool(theirs) or not mine)
                online_check['items'][s] = {'replay': mine, 'online': theirs,
                                            'topk': topk, 'same': mine == theirs}
            # 2026-12-21 起策略/回测统一流通市值 (线上 float_mv=f44, replay ltsz), s10 也纳入整体判定
            online_check['matched'] = all(v['topk'] for v in online_check['items'].values())

    elapsed = round(time.time() - t0, 1)
    payload = {
        'meta': {
            'generated_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            'start': _ymd(days[0]), 'end': _ymd(days[-1]),
            'trading_days': len(days), 'strategies': strategies,
            'holds': list(HOLDS), 'entry': {s: ENTRY_KIND[s] for s in strategies},
            'exit_rule': 'legal_t1',
            'exit_rule_desc': '合法 T+1: open 入场 D+2 收盘 / s6 close 入场 D+1 收盘',
            'cost_pct': COST_EFFECTIVE,
            'allow_limit_entry': bool(args.allow_limit_entry),
            **fill_gate_meta(args.allow_limit_entry, fill, strategies),
            'legacy_d1_exit': bool(args.legacy_d1_exit),
            'qdate_policy': 'strict' if args.strict_qdate else 'content',
            'data_source': source,
            'data_source_note': note,
            'tushare_dropped': store.tushare_dropped,
            'tushare_errors': store.tushare_err,
            'cache_dir': cache_dir, 'kline_cache_dir': kline_dir,
            'elapsed_sec': elapsed,
            'amount_source': ('同花顺日线 (d.10jqka.com.cn f[6])' if source == 'ths'
                              else 'ZT/ZB 池自带'),
            'amount_missing': store.amount_missing,
        },
        'days': day_records,
        'missing_days': missing,
        'signals': signals,
        'trades': trades,
        'stats': stats,
        'fill': fill,
        'phase_stats': phase_stats,
        'online_check': online_check,
        'no_kline_codes': no_kline,
    }
    if gap_guard_payload is not None:
        payload['gap_guard'] = gap_guard_payload
        payload['meta']['gap_guard'] = True
    base = f'{"_".join([_ymd(days[0]), _ymd(days[-1])])}'
    json_path = os.path.join(out_dir, f'hb_{base}.json')
    md_path = os.path.join(out_dir, f'hb_{base}.md')
    sc_path = os.path.join(out_dir, f'selfcheck_{base}.md')
    _write_json(json_path, payload)
    write_markdown(md_path, payload)
    write_selfcheck(sc_path, payload)
    # 📉 净值 / 最大回撤 / 夏普 (2026-12-21, lessons #77): 复用 tools/backtest_synth.py 唯一实现,
    #    自动写进报告「合成组合」段; 失败只告警, 不影响报告其余部分与退出码.
    try:
        _attach_equity_section(md_path, payload)
    except Exception as e:                       # noqa: BLE001
        print(f'  ⚠️ 合成组合段(含 MDD/夏普)写入失败: {type(e).__name__}: {e} '
              '(报告其余部分不受影响; 可手动跑 tools/backtest_synth.py --write)')
    print(f'\n  📄 {json_path}\n  📄 {md_path}\n  📄 {sc_path}\n  ⏱️ 耗时 {elapsed}s')
    return payload


def _attach_equity_section(md_path, payload):
    """把「合成组合」段(含 MDD/夏普/净值曲线)写回报告 md.

    单一实现 = tools/backtest_synth.py; 这里只做调用, 不重算任何指标.
    """
    tools_dir = os.path.join(_HERE, 'tools')
    if tools_dir not in sys.path:
        sys.path.insert(0, tools_dir)
    import backtest_synth as bs
    res = bs.synth_stats(payload)
    section = bs.render_section(res, os.path.basename(md_path))
    bs.write_into_md(md_path, section)


# ============================================================
# 9. 报告
# ============================================================
def _sig_desc(x):
    parts = []
    if x.get('score') is not None:
        parts.append(f"score {x['score']}")
    if x.get('flag'):
        parts.append(str(x['flag']))
    return f"{x['code']} {x['name']}({', '.join(parts)})" if parts else f"{x['code']} {x['name']}"


def _stats_line(st):
    if not st.get('n'):
        return '0 (无到期样本)'
    line = f"n={st['n']} 胜率={st['win_rate']}% 均值={st.get('mean', '-')}%"
    line += f" 中位={st.get('median', '-')}% P10={st.get('p10', '-')}%"
    line += f" 跌破-7%={st.get('dd7', '-')}%"
    line += (f" 跌停={st['limit_down']}%" if st.get('limit_down') is not None else ' 跌停=-')
    if 'avg_win' in st:
        line += (f" 均盈={st['avg_win'] if st['avg_win'] is not None else '-'}%"
                 f" 均亏={st['avg_loss'] if st['avg_loss'] is not None else '-'}%"
                 f" 盈亏比={st['pf'] if st['pf'] is not None else '-'}")
    else:
        line += ' (<10 笔, 只给分布不下盈亏比结论)'
    return line


def _fmt_pct(v):
    return '-' if v is None else f'{round(float(v), 2)}%'


def _fmt_day(v):
    return '-' if v is None else f'{round(float(v), 2)}'


def write_markdown(path, p):
    m = p['meta']
    lines = [f"# 历史回测 — {' / '.join(m['strategies'])} ({m['start']} ~ {m['end']})", '',
             f"- 交易日 {m['trading_days']} 个, 缺数 {len(p['missing_days'])} 日",
             f"- qdate 策略: `{m['qdate_policy']}` (content = 内容为准 + 逐日标注 stale)",
             f"- 数据源: `{m.get('data_source', 'eastmoney')}`"
             + (f" — {m['data_source_note']}" if m.get('data_source_note') else ''),
             f"- 入场价: " + ', '.join(f"{s}={ENTRY_DESC[m['entry'][s]]}" for s in m['strategies']),
             '- 出场价（对外唯一口径）: **合法 T+1 = 入场后第一个交易日收盘**'
             '（open 入场 = D+2 收盘；s6 close 入场 = D+1 收盘）',
             '- 诊断持有期: D+3 / D+5 收盘（D 相对，仅参考，不对外）',
             '- 纪律路径（诊断）: TP3/TP5 + SL10 + D10 收盘（仅诊断上界，与合法 T+1 分表，见 §3.2）',
             f'- 成本: 逐笔扣双边 {m.get("cost_pct", COST_EFFECTIVE)}%'
             f'（手续费/印花税 {COST_PCT}% + 滑点 2×{SLIP_PCT_PER_SIDE}% + 炸板冲击 {ZBC_COST_PCT}%'
             + ('；本次 `--no-slip` 已关闭附加成本，数字偏乐观' if not SLIP_ON else '') + '）',
             '- 可成交性假设: 入场价封在涨停价 → 记 `no_fill`（竞价排队买不到，不进胜率分母）；'
             '不假设"涨停也能买到"，也不假设滑点为 0',
             f"- 口径字段: exit_rule=`{m.get('exit_rule')}` / fill_check=`{m.get('fill_check')}` / "
             f"allow_limit_entry=`{m.get('allow_limit_entry')}` / "
             f"cost_pct=`{m.get('cost_pct')}`",
             f"- 可成交性闸门: {m.get('fill_check_desc', '')}；本次 `no_fill` 合计 "
             f"{m.get('no_fill_total', 0)} 笔（不进胜率分母，逐策略见 §3.1）",
             ('- ⚠️ **旧口径 D+1 开盘买、D+1 收盘卖（当日回转）不可执行**，'
              '本报告含 legacy 行仅供调试，禁止引用' if m.get('legacy_d1_exit') else ''),
             f"- 生成: {m['generated_at']}, 耗时 {m['elapsed_sec']}s", '',
             '## 1. 每日四池条数 (拉到 tc 为止)', '',
             '| 日期 | ZT | ZB | QS | 龙虎榜 | 备注 |', '|---|---|---|---|---|---|']
    for r in p['days']:
        note = []
        if r['zt_stale'] or r['zb_stale']:
            note.append(f"qdate_stale→{r['zt_qdate'] or r['zb_qdate']}")
        trunc = []
        for k in ('zt', 'zb', 'qs'):
            if r.get(f'{k}_raw', 0) < r.get(f'{k}_tc', 0):
                trunc.append(f'{k.upper()} {r[f"{k}_raw"]}/{r[f"{k}_tc"]}')
        if trunc:
            note.append('未拉满 ' + ','.join(trunc))
        if r['zt_dup_rows']:
            note.append(f"重复行{r['zt_dup_rows']}已去重")
        if r.get('quote_derived'):
            note.append(f"派生行情{r['quote_derived']}只")
        if not r['lhb_ok']:
            note.append(f"lhb {r['lhb_reason']}")
        lines.append(f"| {r['date']} | {r['zt']} | {r['zb']} | {r['qs']} | {r['lhb']} | "
                     f"{'; '.join(note)} |")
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
            lines.append(f'- {d}: ' + ', '.join(_sig_desc(x) for x in by_day[d]))
        lines.append('')

    lines += ['## 3. 结果统计', '',
              '对外唯一口径 = **合法 T+1**：open 入场（s1/s3/s5/s8/s9/s10）'
              'D+1 开盘买 → D+2 收盘卖；s6 为 D 收盘买 → D+1 收盘卖。'
              f'统计已逐笔扣双边 {m.get("cost_pct", COST_EFFECTIVE)}% 真实成本'
              f'（含滑点与炸板冲击）；D+3/D+5 仅为诊断持有期。', '',
              '| 策略 | 口径 | 统计 |', '|---|---|---|']
    exit_rows = [(LEGAL_EXIT_KEY, '合法T+1'), ('d3', 'D+3诊断'), ('d5', 'D+5诊断')]
    if m.get('legacy_d1_exit'):
        exit_rows.append(('legacy', '旧口径·不可执行'))
    for s in m['strategies']:
        for key, label in exit_rows:
            lines.append(f'| {s} | {label} | {_stats_line(p["stats"][s][key])} |')

    fill = p.get('fill') or {}
    if fill:
        lines += ['', '### 3.1 成交可行性 (可成交性闸门)', '',
                  (f"入场价封在涨停价（昨收×1.1）→ 记 `no_fill`，不产生成交、不进胜率分母。"
                   f"本报告：`fill_check={m.get('fill_check', 'PASS')}`，"
                   f"`no_fill` 合计 {m.get('no_fill_total', 0)} 笔。"
                   + ('⚠️ **本次用 --allow-limit-entry 关闭了闸门，仅可用于复现旧报告**'
                      if m.get('allow_limit_entry') else '')),
                  '',
                  '| 策略 | 信号 | 可成交 | 涨停买不进 | 无K线 | D+1未到期 | 买不进占比 |',
                  '|---|---|---|---|---|---|---|']
        for s in m['strategies']:
            f = fill.get(s) or {}
            nf = f.get(NO_FILL, 0)
            base = f.get('signals') or 0
            lines.append(
                f'| {s} | {base} | {f.get("filled", 0)} | {nf} | '
                f'{f.get("no_kline", 0) + f.get("no_bar_D", 0)} | {f.get("pending_entry", 0)} | '
                f'{(round(nf / base * 100, 1) if base else 0)}% |')

    # ---- 3.2 卖出纪律路径 (诊断口径, 不改合法 T+1) ----
    disc_cost = m.get('cost_pct', COST_EFFECTIVE)
    lines += ['', '### 3.2 纪律路径（诊断口径：TP3/TP5 + SL10 + D10 收盘）', '',
              '卖出纪律路径仅作诊断/上界参考，**不改合法 T+1 口径、不与主口径混排**：'
              'open 入场从入场日 D+1 起算 10 个交易日（j..j+9，即 D+1..D+10）；'
              's6 close 入场从下一交易日 D+1 起算（i+1..i+10）；'
              '每日先判 -10% 止损（跳空按开盘价、同日双触止损优先），再判 +3% / +5% 止盈'
              '（跳空按开盘价）；第 10 日未触发按收盘平仓；'
              f'逐笔扣双边 {disc_cost}% 成本（成本继续由 stats_for 扣减）。', '',
              '| 策略 | 口径 | 统计 |', '|---|---|---|']
    disc_rows = [(LEGAL_EXIT_KEY, '合法T+1'),
                 ('disc_tp3', DISC_EXIT_LABELS['disc_tp3']),
                 ('disc_tp5', DISC_EXIT_LABELS['disc_tp5'])]
    stats_by_s = p.get('stats') or {}
    for s in m['strategies']:
        smap = stats_by_s.get(s) or {}
        for key, label in disc_rows:
            lines.append(f'| {s} | {label} | {_stats_line(smap.get(key) or {})} |')

    trades_by_s = p.get('trades') or {}
    all_trades = [tr for s in m['strategies'] for tr in (trades_by_s.get(s) or [])]
    sens_costs = sorted({round(float(COST_EFFECTIVE), 4), 0.75}
                        | ({round(float(disc_cost), 4)} if disc_cost is not None else set()))
    lines += ['', '**全策略汇总成本敏感性（逐笔池未去重）**', '',
              '| 成本 | 合法T+1 均值 / 胜率 | 纪律TP3 均值 / 胜率 | 纪律TP5 均值 / 胜率 |',
              '|---|---|---|---|']
    for c in sens_costs:
        cells = []
        for key, _label in disc_rows:
            st = stats_for(all_trades, key, cost=c) if all_trades else {}
            if st.get('n'):
                cells.append(f"{st.get('mean')}% / {st.get('win_rate')}% (n={st['n']})")
            else:
                cells.append('-')
        lines.append(f'| {c}% | ' + ' | '.join(cells) + ' |')

    path_rows = [tr.get('path10') for s in m['strategies']
                 for tr in (trades_by_s.get(s) or []) if tr.get('path10')]
    if path_rows:
        mfes = sorted(x['mfe10'] for x in path_rows if x.get('mfe10') is not None)
        maes = sorted(x['mae10'] for x in path_rows if x.get('mae10') is not None)
        meds = {}
        for fld in ('first_tp3_day', 'first_tp5_day', 'first_sl10_day'):
            vals = sorted(x[fld] for x in path_rows if x.get(fld) is not None)
            meds[fld] = _pctl(vals, 0.5) if vals else None
        n_path = len(path_rows)
        both_n = sum(1 for x in path_rows if x.get('same_day_both'))
        lines += ['', '**10 日窗口路径分布（全策略汇总，固定阈值 TP3/TP5/SL10）**', '',
                  '| 指标 | 值 |', '|---|---|',
                  f'| 路径样本 n | {n_path} |',
                  f"| MFE10 中位 / P10 | {_fmt_pct(_pctl(mfes, 0.5))} / "
                  f"{_fmt_pct(_pctl(mfes, 0.10))} |",
                  f"| MAE10 中位 / P10 | {_fmt_pct(_pctl(maes, 0.5))} / "
                  f"{_fmt_pct(_pctl(maes, 0.10))} |",
                  f"| 首次触 +3% 日序号中位 | {_fmt_day(meds['first_tp3_day'])} |",
                  f"| 首次触 +5% 日序号中位 | {_fmt_day(meds['first_tp5_day'])} |",
                  f"| 首次触 -10% 日序号中位 | {_fmt_day(meds['first_sl10_day'])} |",
                  f'| 同日双触（low≤-10% 且 high≥+3%） | {both_n} 笔 '
                  f'({round(both_n / n_path * 100, 2)}%) |']

    # ---- 3.3 策略 × 情绪阶段 (信号日 D, 合法 T+1) ----
    ps = p.get('phase_stats')
    if not ps:
        ps = phase_breakdown(trades_by_s, m['strategies'], p.get('days') or [])
    lines += ['', '### 3.3 策略 × 情绪阶段（信号日 D 的 phase，合法 T+1 口径）', '',
              '情绪阶段阈值同 `run_all.classify_phase`：炸板率≥72 或 最高板≤1 → 冰点/退潮；'
              '≥67 分歧期；≥61 震荡期；<61 且最高板≥7 主升期；否则回暖期。'
              '炸板率口径同 run_all（A=ZT 池 zbc>0 只数，B=ZB 池去重新增只数，C=ZT 池只数，'
              'rate=(A+B)/(C+B)）；ZB 池不可用/为空的日子退化为 ZT 池内炸板率 A/C（见 basis 标注）。']
    bc = ps.get('basis_counts') or {}
    if bc:
        lines.append('- 阶段派生输入 basis: '
                     + ', '.join(f'{k}={v} 日' for k, v in sorted(bc.items())))
    unk = ps.get('unknown_days') or []
    lines.append(f'- 无法派生阶段（无 ZT 行或 zbc 字段缺失）标 `未知` 的交易日: {len(unk)} 个'
                 + ((': ' + ', '.join(str(x) for x in unk[:10])
                     + (' ...' if len(unk) > 10 else '')) if unk else ''))
    lines += ['', '| 策略 | 阶段 | 合法T+1 n | 胜率 | 均值 | 中位 | P10 |',
              '|---|---|---|---|---|---|---|']
    phases = ps.get('phases') or list(PHASE_ORDER)
    for s in m['strategies']:
        smap = (ps.get('by_strategy') or {}).get(s) or {}
        for ph in phases:
            st = smap.get(ph) or {}
            n = st.get('n', 0)
            if n:
                lines.append(f"| {s} | {ph} | {n} | {st.get('win_rate')}% | "
                             f"{st.get('mean')}% | {st.get('median')}% | {st.get('p10')}% |")
            else:
                lines.append(f'| {s} | {ph} | 0 | - | - | - | - |')
    ice = ps.get('ice') or {}
    ov = ps.get('overall') or {}
    ice_n = ice.get('n', 0)
    if ice_n:
        share = (f"，占全部合法 T+1 {ov['n']} 笔的 {round(ice_n / ov['n'] * 100, 1)}%"
                 if ov.get('n') else '')
        ice_line = (f"- **冰点期汇总**: 合法 T+1 交易 {ice_n} 笔，均值 {ice.get('mean')}%，"
                    f"胜率 {ice.get('win_rate')}%{share}；若执行「冰点 0 仓」将剔除以上笔数"
                    '（仅量化影响，不改本报告主口径）。')
    else:
        ice_line = ('- **冰点期汇总**: 合法 T+1 交易 0 笔（无到期样本，均值 -）；'
                    '若执行「冰点 0 仓」对本次样本无额外剔除。')
    lines.append(ice_line)

    # ---- 3.4 高开闸门对照 (默认开启; --no-gap-guard 关闭时无此节) ----
    gg = p.get('gap_guard')
    if gg:
        gg_strats = gg.get('strategies') or list(GAP_GUARD_STRATEGIES)
        lines += ['', '### 3.4 高开闸门对照（默认开启，--no-gap-guard 可关闭）', '',
                  f"高开闸门：对 {'/'.join(gg_strats)} 剔除 D+1 开盘相对 D 收盘高开 "
                  f">{gg.get('threshold_pct', GAP_GUARD_MAX_PCT)}% 的信号"
                  '（D+1 无 K 线无法判定时保留，与 s1 竞价纪律一致）；'
                  's1 自有 2~7% 竞价纪律、s6 为 D 收盘入场，不受本闸门影响。', '',
                  '| 策略 | 组别 | 信号 | legal n | 胜率 | 均值 |',
                  '|---|---|---|---|---|---|']
        for s in gg.get('strategies') or GAP_GUARD_STRATEGIES:
            v = (gg.get('by_strategy') or {}).get(s)
            if not v:
                continue
            for label, key in (('被滤组', 'dropped'), ('保留组', 'kept'), ('全体', 'all')):
                st = v.get(key) or {}
                lines.append(f"| {s} | {label} | {st.get('signals', 0)} | {st.get('n', 0)} | "
                             f"{_fmt_pct(st.get('win_rate'))} | {_fmt_pct(st.get('mean'))} |")
        pfm = gg.get('post_filter_mean') or {}
        lines.append('- 剔除后各策略合法 T+1 均值: ' + ', '.join(
            f'{s}={_fmt_pct(pfm.get(s))}' if pfm.get(s) is not None else f'{s}=-'
            for s in m['strategies']))

    oc = p.get('online_check') or {}
    lines += ['', '## 4. 线上一致性 (run_all_result.json)', '']
    if oc.get('items'):
        for s, v in oc['items'].items():
            verdict = ('线上 = replay 前 N 只 (三层记忆权重截断)' if v.get('topk')
                       else ('完全一致' if v.get('same') else '不一致'))
            lines.append(f"- {s} ({oc['date']}): replay={v['replay']} 线上={v['online']} → {verdict}")
    else:
        lines.append(f"- 线上 JSON 日期 {oc.get('date')} 不在本次区间, 跳过对比")

    lines += ['', '## 5. 说明与已知偏差', '',
              '- 阈值/门槛全部复用 run_all / weak_turn 的实现, 未改任何参数; 未叠加情绪闸门与三层记忆截断.',
              '- 历史 ZT/ZB/QS 池字段 (ltsz/amount/hs/fbt/zbc/lbc) 直接来自东财, 去重后使用, 未做填充.',
              '- replay 用 D 日 K 线模拟 fetch_realtime: pct/换手/成交额优先取池字段, 振幅/开盘/封板由 K 线算;',
              '  成交额缺失时用"成交量×收盘价"近似 (仅影响量比类加分项), buy_power 无历史数据按 1.0.',
              '- s8/s9/s10 的"今日"字段全部来自历史池与 K 线, 不读取实时行情.',
              '- 11-26 是数据源最远日, 该日的 D-1/D-2 不在缓存内, s6/s8/s9 首日信号会偏少 (边界效应).',
              '- data.tc 是接口返回行数; 个别日子源里同码重复 (如 12-10: 59 行/48 只), '
              'qdate 判定用"已拉行数==tc + 代码集与 qdate 当日不同", 同码重复单独记录并去重.',
              '- 主板边界 = 白名单 600/601/603/605 + 000/001/002/003; '
              '920(北交所)/900/200(B股)/可转债(11x,12x)/基金(5xx) 全部排除.']
    qs_empty = [r['date'] for r in p['days'] if not r['qs']]
    if qs_empty:
        lines.append(f'- QS 池为 0 的交易日 {len(qs_empty)} 个: 东财强势股池只保留约 15 日, '
                     f'tushare limit_list_d 无对应池 → s8/s9 在这些日子缺候选 (s1/s3/s5/s6/s10 不受影响).')
    stale = [r for r in p['days'] if r['zt_stale'] or r['zb_stale']]
    if stale:
        lines += ['', '## 6. qdate 说明', '',
                  f'- {len(stale)}/{len(p["days"])} 日数据源返回的 qdate 为最新交易日 '
                  f'({stale[0]["zt_qdate"] or stale[0]["zb_qdate"]}), 与请求日不同.',
                  '- 按"内容为准"接受: 池非空 + 已拉条数 == data.tc + 与 qdate 当日池代码不同, '
                  '该日标 qdate_stale; 池空或与 qdate 同一批代码才判失败.',
                  '- 复核可加 `--strict-qdate` (要求 qdate 严格等于请求日).']
    with open(path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines) + '\n')


def write_selfcheck(path, p):
    m = p['meta']
    days = p['days']
    checks = []

    src = m.get('data_source') or 'eastmoney'
    if src == 'tushare':
        checks.append(('数据源', 'PASS',
                       f"tushare limit_list_d (U/Z); 丢弃行 {m.get('tushare_dropped') or 0}; "
                       f"errors {m.get('tushare_errors') or '无'}"))
    elif src == 'ths':
        checks.append(('数据源', 'PASS',
                       '同花顺 limit_up_pool (按 total 翻页); 成交额按 (date, code) 取同花顺日线, '
                       f'补不到剔除 {m.get("amount_missing") or 0} 只并计入 amount_missing; '
                       'ZB/QS/龙虎榜仍走东财'))
    else:
        checks.append(('数据源', 'WARN',
                       f"东财 (仅约 15 个交易日)"
                       + (f"; {m['data_source_note']}" if m.get('data_source_note') else '')
                       + (f"; tushare errors {m['tushare_errors']}" if m.get('tushare_errors') else '')))

    stale = [r for r in days if r['zt_stale'] or r['zb_stale']]
    checks.append(('qdate 逐日标注', 'WARN' if stale else 'PASS',
                   f"{len(days) - len(stale)}/{len(days)} 日 qdate==请求日; "
                   + (f"{len(stale)} 日 qdate_stale 已标注: "
                      + ', '.join(f"{r['date']}→{r['zt_qdate']}" for r in stale[:5]) + ' ...'
                      if stale else '全部一致')))
    not_full = [r for r in days if any(r.get(f'{k}_raw', 0) < r.get(f'{k}_tc', 0)
                                       for k in ('zt', 'zb', 'qs'))]
    checks.append(('池按 tc 拉满', 'FAIL' if not_full else 'PASS',
                   '全部拉满' if not not_full else
                   '未拉满: ' + ', '.join(f"{r['date']}" for r in not_full)))
    dup = [r for r in days if r['zt_dup_rows']]
    checks.append(('池同码去重', 'WARN' if dup else 'PASS',
                   f"{len(dup)} 日有重复行, 已去重: "
                   + ', '.join(f"{r['date']}({r['zt_dup_rows']})" for r in dup) if dup else '无重复'))
    bse = sorted({x['code'] for s in m['strategies'] for x in p['signals'][s]
                  if not str(x['code']).startswith(('600', '601', '603', '605',
                                                    '000', '001', '002', '003'))})
    checks.append(('信号全为沪深主板', 'FAIL' if bse else 'PASS',
                   '全部主板' if not bse else f'非主板混入: {bse}'))
    no_k = p.get('no_kline_codes') or []
    checks.append(('K 线覆盖', 'WARN' if no_k else 'PASS',
                   f'{len(no_k)} 只无 K 线, 已用池/龙虎榜字段派生行情 (amp/gap 记 0): '
                   f'{no_k[:8]}' if no_k else '全部有 K 线'))
    bad_entry = [t for s in m['strategies'] for t in p['trades'][s]
                 if t['status'] not in ('ok', 'pending_entry', NO_FILL)]
    pending_entry = sum(1 for s in m['strategies'] for t in p['trades'][s]
                        if t['status'] == 'pending_entry')
    checks.append(('replay 入场可算', 'FAIL' if bad_entry else 'PASS',
                   f'{len(bad_entry)} 笔无法入场: '
                   + ', '.join(f"{t['date']}/{t['code']}={t['status']}" for t in bad_entry[:8])
                   if bad_entry else f'全部可入场 (另有 {pending_entry} 笔 D+1 未到期)'))
    fill = p.get('fill') or {}
    no_fill = {s: (v or {}).get(NO_FILL, 0) for s, v in fill.items()}
    total_nf = sum(no_fill.values())
    checks.append(('成交可行性闸门 fill_check',
                   'PASS' if m.get('fill_check') == 'PASS' else 'WARN',
                   ('⚠️ 已用 --allow-limit-entry 关闭: 涨停买不进的样本被当成成交, 报告不可对外'
                    if m.get('allow_limit_entry') else
                    f'fill_check={m.get("fill_check")}; 涨停买不进剔除 {total_nf} 笔 (不进分母): '
                    + ', '.join(f'{s}={n}' for s, n in no_fill.items() if n))))
    pending = {s: sum(1 for t in p['trades'][s]
                      for key in (LEGAL_EXIT_KEY, 'd3', 'd5', 'legacy')
                      if t['exits'].get(key, {}).get('status') == 'pending')
               for s in m['strategies']}
    checks.append(('样本到期情况', 'PASS',
                   '未到期(待补): ' + ', '.join(f'{s}={n}' for s, n in pending.items())))
    oc = p.get('online_check') or {}
    checks.append(('12-16 线上一致', 'PASS' if oc.get('matched') else 'FAIL',
                   '线上 == replay 前 N (权重截断)' if oc.get('matched')
                   else f'{oc.get("items") or "无同日线上数据"}'))
    s10 = (oc.get('items') or {}).get('s10')
    if s10:
        checks.append(('s10 候选口径', 'PASS' if s10.get('topk') else 'WARN',
                       '一致 (流通市值口径已统一)' if s10.get('topk') else
                       '线上/回放均已用流通市值 (float_mv), 候选仍不一致请查日期/权重: '
                       f"replay={s10['replay']} 线上={s10['online']}"))
    checks.append(('缺数日不填充', 'PASS',
                   f"{len(p['missing_days'])} 日跳过, 未用 0/前值填充"))

    passed = sum(1 for _, st, _ in checks if st == 'PASS')
    warned = sum(1 for _, st, _ in checks if st == 'WARN')
    icon = {'PASS': '✅ PASS', 'FAIL': '❌ FAIL', 'WARN': '⚠️ WARN'}
    lines = [f"# selfcheck {m['start']} ~ {m['end']}", '',
             f"- qdate 策略: `{m['qdate_policy']}`",
             f"- 策略: {', '.join(m['strategies'])}",
             f"- 交易日 {m['trading_days']} 个 / 缺数 {len(p['missing_days'])} 日",
             f"- 结论: {passed} PASS / {warned} WARN / {len(checks) - passed - warned} FAIL", '',
             '| 检查 | 结果 | 明细 |', '|---|---|---|']
    for name, st, detail in checks:
        lines.append(f'| {name} | {icon[st]} | {detail} |')
    if stale:
        lines += ['', '## qdate_stale 明细', '', '| 日期 | qdate | 判定 |', '|---|---|---|']
        for r in stale:
            lines.append(f"| {r['date']} | {r['zt_qdate'] or r['zb_qdate']} | {r['zt_reason']} |")
    if p['missing_days']:
        lines += ['', '## 缺数日明细', '', '| 日期 | 原因 |', '|---|---|']
        for x in p['missing_days']:
            lines.append(f"| {x['date']} | {x['reason']} |")
    with open(path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines) + '\n')


# ============================================================
# 10. CLI
# ============================================================
def main(argv=None):
    ap = argparse.ArgumentParser(description='历史回测: 数据层 + s1/s3/s5/s6/s8/s9/s10 replay')
    ap.add_argument('--days', type=int, default=20, help='最近 N 个交易日 (ZTPool 非空)')
    ap.add_argument('--start', help='起始日 YYYYMMDD 或 YYYY-MM-DD')
    ap.add_argument('--end', help='结束日 YYYYMMDD 或 YYYY-MM-DD')
    ap.add_argument('--limit', type=int, default=60, help='最大回溯日历日')
    ap.add_argument('--strategies', default=','.join(SUPPORTED))
    ap.add_argument('--cache-dir', default=os.path.join(_HERE, '.cache', 'hist'))
    ap.add_argument('--kline-cache-dir', default=os.path.join(_HERE, '.cache', 'kline'))
    ap.add_argument('--out', default=os.path.join(_HERE, 'backtest_out'))
    ap.add_argument('--report-only', action='store_true', help='只用缓存重出报告 (不联网)')
    ap.add_argument('--probe-range', action='store_true', help='探测最远可回溯日期')
    ap.add_argument('--legacy-d1-exit', action='store_true',
                    help='内部调试: 复现旧口径 D+1 收盘卖 (open 入场=当日回转, 不可执行); 默认关闭')
    ap.add_argument('--allow-limit-entry', action='store_true',
                    help='内部调试: 关闭可成交性闸门 (涨停价也当成交), 只用于复现 12-19 前旧报告')
    ap.add_argument('--no-slip', action='store_true',
                    help='关闭滑点与炸板冲击成本 (只扣手续费 0.3%%), 仅用于复现旧报告; '
                         '默认开启真实成本 = 0.3 + 2×0.2 + 0.15 = 0.85%%')
    ap.add_argument('--gap-guard', action=argparse.BooleanOptionalAction, default=True,
                    help='高开闸门 (默认开启): 对 s3/s5/s8/s9/s10 剔除 D+1 开盘相对 D 收盘高开 >7%% 的信号; --no-gap-guard 关闭')
    ap.add_argument('--refresh', action='store_true', help='忽略缓存重新抓取')
    ap.add_argument('--strict-qdate', action='store_true',
                    help='严格复核: qdate 必须等于请求日, 否则该日失败')
    ap.add_argument('--source', choices=['auto', 'eastmoney', 'tushare', 'ths'], default='auto',
                    help='数据源: auto=有 TUSHARE_TOKEN 用 tushare 否则东财; ths=同花顺涨停池 (默认)')
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.WARNING, format='%(levelname)s  %(message)s')
    # 🧾 真实成本模型: 默认开启滑点 + 炸板冲击; --no-slip 只用于复现旧报告
    global SLIP_ON, COST_EFFECTIVE
    SLIP_ON = not args.no_slip
    COST_EFFECTIVE = cost_total()
    print(f'  🧾 成本口径: 逐笔扣 {COST_EFFECTIVE}% '
          f'(手续费 {COST_PCT}% + 滑点 2×{SLIP_PCT_PER_SIDE if SLIP_ON else 0}% '
          f'+ 炸板冲击 {ZBC_COST_PCT if SLIP_ON else 0}%)')

    if args.probe_range:
        source, note = resolve_source(args.source)
        if note:
            print(f'  ⚠️ {note}')
        print(f'  📚 数据源: {source}')
        store = DataStore(os.path.abspath(args.cache_dir), strict=args.strict_qdate,
                          use_cache=not args.refresh, source=source,
                          token=tushare_token() if source == 'tushare' else '')
        if source == 'tushare' and not args.report_only:
            today = datetime.now().date()
            store.warm_tushare(today - timedelta(days=args.limit), today)
            if store.tushare_err.get('ZT') and not store.tushare:
                print(f'  ⚠️ tushare 不可用 ({store.tushare_err.get("ZT")}) → 回退东财')
                store.source = 'eastmoney'
        probe_range(store, args.limit)
        return 0
    run(args)
    return 0


if __name__ == '__main__':
    sys.exit(main())
