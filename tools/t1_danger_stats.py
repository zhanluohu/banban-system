#!/usr/bin/env python3
"""T+1 个股级高危样本复算 (60 日回放).

口径 (与 run_all.py 的个股级闸门一致):
  1. 候选 = backtest_out/hb_<start>_<end>.md 里 7 策略的每日出票;
  2. 形态 = 距 MA20 > 15% 且 (换手 > 15% 或 龙虎榜净卖);
     换手优先用同花顺涨停池 hs, 池外票用 新浪日K volume / 流通股本 近似;
  3. 买入价 = s6 用 D 日收盘, s1/s3/s5/s8/s9/s10 用 D+1 开盘 (可执行价);
     卖出价 = D+1/D+3/D+5 收盘 (与 backtest_history.py replay 一致);
  4. D+5 中位/亏损率按 (日期,代码) 去重 (同一票跨策略不重复计),
     D+1 跌停率按候选行计 (同一票出现在两张卡 = 两次独立推送).

产物只用于核对 run_all.py 里 RULES['T1风险']['个股高危样本'] 的常数,
不参与运行时选股; 需要网络 (新浪日K / 同花顺涨停池 / 东财龙虎榜)。

用法:
  python3 tools/t1_danger_stats.py --start 20260915 --end 20261216
  python3 tools/t1_danger_stats.py --start 20260915 --end 20261216 --check
  python3 tools/t1_danger_stats.py --offline          # 只读本地缓存, 不联网
"""
import argparse
import json
import os
import re
import statistics
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

CACHE_DIR = ROOT / '.cache' / 't1_danger'
HOLDS = (1, 3, 5)
DEV_MIN = 15.0
TURN_MIN = 15.0
LIMITDOWN_LINE = -9.8
DROP7_LINE = -7.0
ENTRY_CLOSE = {'s6'}   # 与 backtest_history.ENTRY_KIND 一致 (s3 已改 D+1 开盘)


# ============================================================
# 纯函数: 形态筛选 + 统计 (离线可测)
# ============================================================
def select_danger(rows, dev_min=DEV_MIN, turn_min=TURN_MIN):
    """个股级高危: 距 MA20 > 15% 且 (换手 > 15% 或 龙虎榜净卖).

    与 run_all.t1_stock_flags 一致: 先 round(dev, 1) 再比阈值, 避免 15.04 这类
    边界在复算与线上一个进一个出。
    """
    out = []
    for r in rows:
        dev = r.get('ma20_dev')
        turn = r.get('turnover')
        lhb = r.get('lhb_net')
        if dev is None or round(dev, 1) <= dev_min:
            continue
        hot_turn = turn is not None and turn > turn_min
        lhb_sell = lhb is not None and lhb < 0
        if hot_turn or lhb_sell:
            out.append(r)
    return out


def dedupe_by_day_code(rows):
    """同一交易日同一代码跨策略只保留第一条 (中位/亏损率口径)."""
    seen = {}
    for r in rows:
        seen.setdefault((r['date'], r['code']), r)
    return list(seen.values())


def _dist(values):
    vals = [v for v in values if v is not None]
    n = len(vals)
    if not n:
        return {'n': 0}
    ordered = sorted(vals)
    return {
        'n': n,
        'median': round(statistics.median(vals), 2),
        'mean': round(sum(vals) / n, 2),
        'loss_pct': round(sum(1 for v in vals if v < 0) / n * 100, 1),
        'down7_pct': round(sum(1 for v in vals if v <= DROP7_LINE) / n * 100, 1),
        'limitdown_pct': round(sum(1 for v in vals if v <= LIMITDOWN_LINE) / n * 100, 1),
        'p10': round(ordered[max(0, int(n * 0.1) - 1)], 2),
        'min': round(min(vals), 2),
    }


def summarize(rows):
    """rows 已由 select_danger 过滤; 返回去重/候选行两套口径."""
    uniq = dedupe_by_day_code(rows)
    dates = sorted(r['date'] for r in rows)
    return {
        'range': f'{dates[0]}-{dates[-1]}' if dates else '',
        'n_rows': len(rows),
        'n_unique': len(uniq),
        'unique': {f'd{h}': _dist([r.get(f'd{h}') for r in uniq]) for h in HOLDS},
        'rows': {f'd{h}': _dist([r.get(f'd{h}') for r in rows]) for h in HOLDS},
        # D+1 跌停率按候选行计: 同一票在两张卡 = 两次推送
        'd1_limitdown_rows': _dist([r.get('d1') for r in rows])['limitdown_pct']
        if rows else 0.0,
    }


# ============================================================
# 数据准备 (需要网络; --offline 只读缓存)
# ============================================================
def _read_json(path, default=None):
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _write_json(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(obj, f, ensure_ascii=False)


def parse_hb_picks(path):
    """解析 backtest_out/hb_*.md 的「出票」段 → [(short, YYYYMMDD, code)]."""
    text = Path(path).read_text(encoding='utf-8')
    picks = []
    for sec in re.split(r'^### ', text, flags=re.M):
        m = re.match(r'(s\d+) .*?— 共 (\d+) 个', sec)
        if not m:
            continue
        short = m.group(1)
        for line in sec.splitlines():
            dm = re.match(r'- (\d{4}-\d{2}-\d{2}): (.*)', line)
            if not dm:
                continue
            date = dm.group(1).replace('-', '')
            for part in dm.group(2).split('), '):
                cm = re.match(r'(\d{6}) ([^(]+)\(score (\d+)', part.rstrip(')'))
                if cm:
                    picks.append((short, date, cm.group(1)))
    return picks


def fetch_float_shares(offline=False):
    """新浪全市场列表 → {code: 流通股本(股)}; nmc 单位万元, trade 单位元."""
    cache = CACHE_DIR / 'float_shares.json'
    if cache.exists():
        return _read_json(cache, {})
    if offline:
        raise SystemExit('❌ --offline 但缺少 .cache/t1_danger/float_shares.json')
    base = ('https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/'
            'Market_Center.getHQNodeData?page={}&num=100&sort=symbol&asc=1&node=hs_a&symbol=&_s_r_a=page')
    rows = []
    for page in range(1, 70):
        req = urllib.request.Request(
            base.format(page),
            headers={'User-Agent': 'Mozilla/5.0', 'Referer': 'https://finance.sina.com.cn/'})
        try:
            with urllib.request.urlopen(req, timeout=12) as r:
                data = json.loads(r.read().decode('gbk', 'ignore'))
        except Exception as e:  # 网络失败必须显式报错, 不拿半份出统计
            raise SystemExit(f'❌ 新浪全市场列表第 {page} 页失败: {type(e).__name__}: {e}')
        if not data:
            break
        rows.extend(data)
    shares = {}
    for r in rows:
        try:
            price, nmc = float(r['trade']), float(r['nmc'])
            if price > 0 and nmc > 0:
                shares[str(r['code'])] = nmc * 1e4 / price
        except (KeyError, TypeError, ValueError):
            continue
    if not shares:
        raise SystemExit('❌ 新浪全市场列表为空, 无法复算 (不拿默认值兜底)')
    _write_json(cache, shares)
    return shares


def fetch_klines(codes, offline=False):
    """新浪日K (复用 backtest.fetch_sina_kline 的 .cache/kline)."""
    import time

    import backtest as BT
    out = {}

    def one(code):
        cp = Path(BT._kline_cache_path(code))
        if cp.exists():
            data = _read_json(cp, {}) or {}
            bars = data.get('data') or []
            if bars and (offline or (data.get('ts', 0) + 3600) > time.time()):
                return code, bars
        if offline:
            return code, []
        try:
            return code, BT.fetch_sina_kline(code, days=240)
        except Exception:
            return code, []

    with ThreadPoolExecutor(max_workers=8) as pool:
        for code, bars in pool.map(one, sorted(codes)):
            out[code] = bars or []
    return out


def fetch_lhb_by_date(dates, offline=False):
    """东财龙虎榜净买额 (亿元) → {YYYYMMDD: {code: net_yi}}."""
    import run_all as R
    cache = CACHE_DIR / 'lhb.json'
    cached = _read_json(cache, {}) or {}
    todo = [d for d in dates if d not in cached]
    if todo and not offline:
        for d in todo:
            try:
                _q, net = R.fetch_lhb_net_map(d, force_date=True)
            except Exception as e:
                print(f'  ⚠️ 龙虎榜 {d} 失败: {type(e).__name__}: {e}')
                net = None
            if net is not None:
                cached[d] = net
        _write_json(cache, cached)
    return {d: cached.get(d, {}) for d in dates}


def fetch_zt_turnover(dates, offline=False):
    """同花顺涨停池换手率 (limit_up_pool 带 turnover_rate) → {date: {code: hs}}."""
    import backtest_history as BH
    cache = CACHE_DIR / 'zt_turnover.json'
    cached = _read_json(cache, {}) or {}
    todo = [d for d in dates if d not in cached]
    if todo and not offline:
        for d in todo:
            try:
                res = BH.fetch_zt_ths(datetime.strptime(d, '%Y%m%d').date(),
                                      str(CACHE_DIR / 'ths'), use_cache=True)
            except Exception as e:
                print(f'  ⚠️ 同花顺涨停池 {d} 失败: {type(e).__name__}: {e}')
                continue
            if res.get('pool'):
                cached[d] = {str(p['c']): p.get('hs') for p in res['pool'] if p.get('c')}
        _write_json(cache, cached)
    return {d: cached.get(d, {}) for d in dates}


def build_rows(picks, klines, shares, zt_hs, lhb):
    rows = []
    for short, date, code in picks:
        bars = klines.get(code) or []
        idx = next((i for i, b in enumerate(bars) if b['day'].replace('-', '') == date), None)
        if idx is None or idx < 19:
            continue
        closes = [float(b['close']) for b in bars]
        close = closes[idx]
        ma20 = sum(closes[idx - 19:idx + 1]) / 20
        dev = (close / ma20 - 1) * 100
        hs = (zt_hs.get(date) or {}).get(code)
        if hs is None:
            fs = shares.get(code)
            hs = (float(bars[idx]['volume']) / fs * 100) if fs else None
        if short in ENTRY_CLOSE:
            buy = close
        else:
            if idx + 1 >= len(bars):
                continue
            buy = float(bars[idx + 1]['open'])
        if buy <= 0:
            continue
        gains = {}
        for h in HOLDS:
            gains[f'd{h}'] = ((closes[idx + h] / buy - 1) * 100
                              if idx + h < len(closes) else None)
        rows.append({
            'strategy': short, 'date': date, 'code': code,
            'ma20_dev': dev, 'turnover': hs,
            'lhb_net': (lhb.get(date) or {}).get(code),
            'entry_kind': 'd0_close' if short in ENTRY_CLOSE else 'd1_open',
            **gains,
        })
    return rows


# ============================================================
# CLI
# ============================================================
def _pick_hb(start=None, end=None):
    """优先用 hb_{start}_{end}.md; 否则取最新一份."""
    if start and end:
        exact = ROOT / 'backtest_out' / f'hb_{start}_{end}.md'
        if exact.exists():
            return exact
        raise SystemExit(f'❌ 缺少 {exact.name}; 先跑 '
                         f'python3 backtest_history.py --start {start} --end {end} --source ths')
    files = sorted((ROOT / 'backtest_out').glob('hb_*.md'))
    if not files:
        raise SystemExit('❌ backtest_out/ 下没有 hb_*.md, 先跑 python3 backtest_history.py --days 60 --source ths')
    return files[-1]


def print_report(stats, constants=None):
    print('\n📐 T+1 个股级高危样本复算')
    print(f"  区间: {stats['range']}")
    print(f"  样本: 候选行 {stats['n_rows']} / 去重 {stats['n_unique']}")
    print('  买入价: s6=D0 收盘, s1/s3/s5/s8/s9/s10=D+1 开盘; 出场=D+1/D+3/D+5 收盘')
    print('  形态: 距MA20 > 15% 且 (换手 > 15% 或 龙虎榜净卖)')
    for h in HOLDS:
        d = stats['unique'][f'd{h}']
        if not d.get('n'):
            continue
        print(f"  去重 D+{h}: n={d['n']} 中位 {d['median']}% 均值 {d['mean']}% "
              f"亏损率 {d['loss_pct']}% ≤-7% {d['down7_pct']}% 跌停率 {d['limitdown_pct']}% "
              f"P10 {d['p10']}% 最差 {d['min']}%")
    print(f"  候选行 D+1 跌停率: {stats['d1_limitdown_rows']}%")
    print(f"  → 页面口径: D+5 中位 {stats['unique']['d5'].get('median')}% / "
          f"D+1 跌停率 {stats['d1_limitdown_rows']}%")
    if constants:
        ok = (round(stats['unique']['d5'].get('median') or 0, 2) == round(constants['d5_median'], 2)
              and round(stats['d1_limitdown_rows'], 1) == round(constants['d1_limitdown'], 1)
              and stats['n_unique'] == constants['n_unique']
              and stats['n_rows'] == constants['n_rows'])
        print('  ✅ 与 RULES[\'T1风险\'][\'个股高危样本\'] 一致' if ok
              else '  ❌ 与 RULES[\'T1风险\'][\'个股高危样本\'] 不一致, 先核对数据源再改常数')
        return ok
    return True


def main(argv=None):
    ap = argparse.ArgumentParser(description='复算 T+1 个股级高危样本 (60 日回放)')
    ap.add_argument('--start', help='开始日 YYYYMMDD (默认取 hb 文件名)')
    ap.add_argument('--end', help='结束日 YYYYMMDD (默认取 hb 文件名)')
    ap.add_argument('--hb', help='hb_*.md 路径 (默认最新)')
    ap.add_argument('--offline', action='store_true', help='只读 .cache/t1_danger, 不联网')
    ap.add_argument('--json-out', help='把统计结果写到指定 JSON 路径')
    ap.add_argument('--check', action='store_true', help='与 run_all 常数不一致时 exit 1')
    args = ap.parse_args(argv)

    hb = Path(args.hb) if args.hb else _pick_hb(args.start, args.end)
    picks = parse_hb_picks(hb)
    dates = sorted({p[1] for p in picks})
    if args.start:
        picks = [p for p in picks if p[1] >= args.start]
    if args.end:
        picks = [p for p in picks if p[1] <= args.end]
    dates = sorted({p[1] for p in picks})
    if not picks:
        raise SystemExit('❌ 没解析到任何回放出票, 检查 hb 文件与区间')

    print(f'  📚 {hb.name}: {len(picks)} 条出票 / {len(dates)} 个交易日')
    shares = fetch_float_shares(offline=args.offline)
    klines = fetch_klines({p[2] for p in picks}, offline=args.offline)
    zt_hs = fetch_zt_turnover(dates, offline=args.offline)
    lhb = fetch_lhb_by_date(dates, offline=args.offline)

    rows = build_rows(picks, klines, shares, zt_hs, lhb)
    danger = select_danger(rows)
    stats = summarize(danger)

    import run_all  # 只为读同一份常数, 不跑策略
    constants = run_all.RULES['T1风险']['个股高危样本']
    ok = print_report(stats, constants)
    if args.json_out:
        _write_json(Path(args.json_out), stats)
        print(f'  📄 已写 {args.json_out}')
    if args.check and not ok:
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
