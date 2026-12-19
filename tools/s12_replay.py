#!/usr/bin/env python3
"""⑫ 低位启动 (s12) 独立复算 / 对账工具.

目的: 用「原始涨停池 + 新浪日K」独立重算某一天的 s12 名单, 再和
`run_all_result.json` 里引擎产出的 `s12_low_start` 逐只对账 (数量 + 代码)。

为什么独立写一遍: 引擎链路里有 manifest 派生、权重截断、每策略 5 只上限、
T+1 附加字段等中间层; 这里只按 RULES['低位启动'] 的阈值从原始数据重算,
两条路径结果一致才能说明「出票不是某段中间层造出来的」。

阈值唯一来源 = run_all.RULES['低位启动'] (本脚本不写死任何数字).

用法:
  python3 tools/s12_replay.py --date 20261218
  python3 tools/s12_replay.py --date 20261218 --compare run_all_result.json
  python3 tools/s12_replay.py --date 20261218 --json /tmp/s12_20261218.json
退出码: 0 = 复算完成且对账一致; 1 = 对账不一致; 2 = 参数/取数错误.
"""
import argparse
import json
import re
import ssl
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import run_all  # noqa: E402  (只读 RULES 配置 + 每策略上限, 不复用 scan 逻辑)

CFG = run_all.RULES['低位启动']
PREFIXES = tuple(CFG['代码前缀'])
MAX_PER_STRATEGY = run_all.MAX_PER_STRATEGY


def _http(url, timeout=10, retries=2):
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    last = None
    for i in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
            return urllib.request.urlopen(req, context=ctx, timeout=timeout).read()
        except Exception as e:      # noqa: BLE001 - 逐次重试后统一返回 None
            last = e
            if i < retries:
                time.sleep(0.3)
    print(f'  ⚠️ 请求失败: {type(last).__name__}: {last} | {url[:90]}', file=sys.stderr)
    return None


def fetch_zt_pool(date_str):
    """东财 ZTPool 原始池 + qdate (pagesize=500 按 tc 翻页). 失败返回 (None, None)."""
    seen, rows, tc, qdate = set(), [], 0, ''
    for page in range(6):
        url = ('https://push2ex.eastmoney.com/getTopicZTPool'
               '?ut=7eea3edcaed734bea9cbfc24409ed989&dpt=wz.ztzt'
               f'&Pageindex={page}&pagesize=500&sort=fbt%3Aasc&date={date_str}'
               f'&_={int(time.time() * 1000)}')
        raw = _http(url)
        if not raw:
            return None, None
        try:
            data = json.loads(raw.decode('utf-8', 'ignore')).get('data') or {}
        except ValueError:
            return None, None
        q = str(data.get('qdate') or '')
        if qdate and q and q != qdate:
            return None, None
        qdate = qdate or q
        try:
            tc = max(tc, int(data.get('tc') or 0))
        except (TypeError, ValueError):
            pass
        got = data.get('pool') or []
        new = 0
        for r in got:
            c = str(r.get('c') or '')
            if c and c in seen:
                continue
            if c:
                seen.add(c)
            rows.append(r)
            new += 1
        if (tc and len(rows) >= tc) or not got or new == 0:
            break
    return rows, qdate


def fetch_kline(code, days=None):
    """新浪日K (唯一可用历史源). 返回升序 dict 列表."""
    sym = ('sh' if str(code).startswith('6') else 'sz') + str(code)
    url = ('https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/'
           f'CN_MarketData.getKLineData?symbol={sym}&scale=240&ma=no&datalen={days or CFG["K线根数"]}')
    raw = _http(url)
    if not raw:
        return []
    text = raw.decode('utf-8', 'ignore').strip()
    if text.startswith('var '):
        text = re.sub(r'^var \w+\s*=\s*', '', text)
    try:
        data = json.loads(text)
    except ValueError:
        return []
    return data if isinstance(data, list) else []


def trading_days(date_str, need):
    """按池内容签名取真实交易日 (周末跳过; 节假日与上一交易日同一份池 → 只留最早日期)."""
    first_seen, days_asc = {}, []
    t = time.mktime(time.strptime(date_str, '%Y%m%d'))
    for i in range(18, -1, -1):
        d = time.strftime('%Y%m%d', time.localtime(t - i * 86400))
        if time.strptime(d, '%Y%m%d').tm_wday >= 5:
            continue
        pool, _qdate = fetch_zt_pool(d)
        if not pool:
            continue
        sig = tuple(sorted((str(p.get('c') or ''), p.get('lbc'), p.get('fbt')) for p in pool))
        if sig in first_seen:
            continue
        first_seen[sig] = d
        days_asc.append((d, pool))
    return list(reversed(days_asc))[:need]


def is_st(name):
    n = str(name or '').upper()
    return 'ST' in n or '退' in n or '整理' in n


def replay(date_str):
    days = trading_days(date_str, CFG['启动窗口'])
    print(f'📅 交易日窗口 (按池内容签名): {[d for d, _ in days]}')
    if not days:
        return [], {'error': 'no_pool'}
    counts, day_maps = {}, []
    for _q, pool in days:
        dm = {}
        for p in pool:
            code, name = str(p.get('c') or ''), str(p.get('n') or '')
            if not code.startswith(PREFIXES) or (CFG['剔除ST'] and is_st(name)):
                continue
            dm[code] = p
            counts[code] = counts.get(code, 0) + 1
        day_maps.append(dm)
    d0 = days[0][0]
    d0_map = day_maps[0]
    cand = []
    three_plus = 0
    for code, n in counts.items():
        if n > CFG['涨停数上限']:
            three_plus += 1
            continue
        if n < CFG['涨停数下限']:
            continue
        row = d0_map.get(code)
        if row is not None:
            try:
                if int(row.get('lbc')) > CFG['连板上限']:
                    three_plus += 1
                    continue
            except (TypeError, ValueError):
                pass
        cand.append(code)
    print(f'🧮 候选 {len(cand)} 只 | 3 板及以上剔除 {three_plus} 只 | 涨停池窗口计数 {len(counts)} 只')

    d0_day = f'{d0[:4]}-{d0[4:6]}-{d0[6:8]}'
    rows, skips = [], {}
    for code in sorted(cand):
        name = ''
        for dm in day_maps:
            if code in dm:
                name = str(dm[code].get('n') or '')
                break
        bars = fetch_kline(code)
        if len(bars) < CFG['最少上市交易日']:
            skips['listed_lt_min'] = skips.get('listed_lt_min', 0) + 1
            continue
        if len(bars) < CFG['低位窗口']:
            skips['kline_lt_window'] = skips.get('kline_lt_window', 0) + 1
            continue
        idx = next((i for i in range(len(bars) - 1, -1, -1)
                    if str(bars[i].get('day')) == d0_day), None)
        if idx is None:
            skips['no_d0_bar'] = skips.get('no_d0_bar', 0) + 1
            continue
        window = bars[max(0, idx - CFG['低位窗口'] + 1): idx + 1]
        try:
            close = float(bars[idx]['close'])
            high250 = max(float(b['high']) for b in window)
            volume = float(bars[idx].get('volume') or 0)
        except (KeyError, TypeError, ValueError):
            skips['bad_bar'] = skips.get('bad_bar', 0) + 1
            continue
        if close <= 0 or high250 <= 0:
            skips['bad_price'] = skips.get('bad_price', 0) + 1
            continue
        if volume <= 0:
            skips['zero_volume'] = skips.get('zero_volume', 0) + 1
            continue
        # 低位门槛 (2026-12-19 A/B): close / MA60 − 1 ≤ −20%; dd250 只展示
        ma_bars = window[-CFG['均线窗口']:]
        ma60 = sum(float(b['close']) for b in ma_bars) / CFG['均线窗口']
        dev60 = close / ma60 - 1
        if dev60 > CFG['MA60偏离上限'] + 1e-9:
            skips['not_low'] = skips.get('not_low', 0) + 1
            continue
        pr = d0_map.get(code) or {}
        amt = pr.get('amount')
        if pr and amt is not None and float(amt) <= 0:
            skips['zero_amount'] = skips.get('zero_amount', 0) + 1
            continue
        rows.append({
            'code': code, 'name': name, 'zt3': counts.get(code, 0),
            'dd250': round((close / high250 - 1) * 100, 2),
            'dev60': round(dev60 * 100, 2), 'ma60': round(ma60, 2),
            'close': round(close, 2), 'high250': round(high250, 2),
            'to': pr.get('hs'), 'amt_yi': round(float(amt) / 1e8, 2) if amt is not None else None,
            'mv_yi': round(float(pr.get('ltsz')) / 1e8, 2) if pr.get('ltsz') is not None else None,
            'seal_min': pr.get('fbt'), 'zb': pr.get('zbc'), 'lb': pr.get('lbc'),
        })
    rows.sort(key=lambda x: (x['dd250'], x['code']))
    meta = {'date': date_str, 'd0': d0, 'candidates': len(cand),
            'three_plus': three_plus, 'matched': len(rows), 'skips': skips,
            'batch_day': len(rows) >= CFG['批量信号日阈值'],
            'batch_threshold': CFG['批量信号日阈值']}
    return rows, meta


def compare(rows, engine_path, d0):
    with open(engine_path, encoding='utf-8') as f:
        doc = json.load(f)
    key = run_all.BY_SHORT['s12']['key']
    eng = doc.get(key) or []
    eng_codes = [r.get('code') for r in eng]
    rep_codes = [r['code'] for r in rows[:MAX_PER_STRATEGY]]
    print('\n🔎 对账 (独立复算 vs 引擎 JSON)')
    print(f'  引擎文件: {engine_path} (date={doc.get("date")}, s12 d0={d0})')
    print(f'  复算命中: {len(rows)} 只 → 按每策略 {MAX_PER_STRATEGY} 只上限取 {rep_codes}')
    print(f'  引擎输出: {len(eng)} 只 → {eng_codes}')
    ok = (rep_codes == eng_codes)
    print(f'  {"✅ 代码与顺序一致" if ok else "❌ 代码/顺序不一致"}')
    if not ok:
        print(f'    复算多出: {sorted(set(rep_codes) - set(eng_codes))}')
        print(f'    引擎多出: {sorted(set(eng_codes) - set(rep_codes))}')
    return 0 if ok else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description='s12 低位启动独立复算 / 对账')
    ap.add_argument('--date', default=time.strftime('%Y%m%d'), help='YYYYMMDD')
    ap.add_argument('--compare', metavar='JSON', help='与 run_all_result.json 对账')
    ap.add_argument('--json', metavar='PATH', help='把复算结果写成 JSON')
    args = ap.parse_args(argv)
    if not re.match(r'^\d{8}$', args.date):
        print(f'❌ --date 必须是 YYYYMMDD: {args.date}')
        return 2
    rows, meta = replay(args.date)
    print(f"\n{'代码':<8}{'名称':<10}{'近3日涨停':<8}{'MA60偏离':<10}{'距250日高点':<12}{'收盘':<8}{'换手':<8}{'成交亿':<8}{'流通亿':<8}")
    for r in rows:
        print(f"{r['code']:<8}{r['name']:<10}{r['zt3']:<11}{r['dev60']:<11}{r['dd250']:<13}"
              f"{r['close']:<9}{str(r['to']):<9}{str(r['amt_yi']):<9}{str(r['mv_yi']):<9}")
    print(f"批量信号日: {'是' if meta.get('batch_day') else '否'} "
          f"(命中 {meta.get('matched')} / 阈值 {meta.get('batch_threshold')})")
    if not rows:
        print('  （今日无符合条件）')
    if meta.get('skips'):
        print(f"跳过明细: {meta['skips']}")
    if args.json:
        with open(args.json, 'w', encoding='utf-8') as f:
            json.dump({'meta': meta, 'rows': rows}, f, ensure_ascii=False, indent=2)
        print(f'💾 已写: {args.json}')
    if args.compare:
        return compare(rows, args.compare, meta.get('d0'))
    return 0


if __name__ == '__main__':
    sys.exit(main())
