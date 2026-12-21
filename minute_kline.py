#!/usr/bin/env python3
"""分钟级 K 线（60 / 30 / 15 / 5 分钟）—— 新浪 CN_MarketData.getKLineData，带本地缓存。

为什么需要它：仓库原先只有 `scale=240` 的日 K（run_all.py / backtest.py），盘中只有
腾讯 60 秒快照。打板要看的是「上午封板还是尾盘偷袭」「放量是持续还是单根脉冲」，
这些必须靠分钟级量能结构，快照给不了。

接口（2026-12-21 实测可用）:
  https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketData.getKLineData
      ?symbol=sh600000&scale=60&ma=no&datalen=200
返回 JSON 数组:
  [{"day":"2026-12-21 11:30:00","open":"10.570","high":"10.580","low":"10.460",
    "close":"10.480","volume":"7242443"}, ...]
口径:
  - 不复权（与仓库日 K 一致，避免两套价格口径混用）
  - volume 单位为股；60 分钟 bar 的 `day` 是**区间结束时间**（11:30/14:00/15:00）
  - 当日最后若干根属于未走完的 bar，调用方自行按需截断（本模块原样返回）
  - scale 只允许 5/15/30/60；日线请走 run_all.fetch_sina_kline(240)

用法:
  python3 minute_kline.py 600000 --scale 60 --n 10
  python3 minute_kline.py sh600000 --scale 15 --no-cache
"""
import argparse
import json
import os
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.abspath(__file__))
CACHE_DIR = os.path.join(ROOT, '.cache', 'kline_min')
ALLOWED_SCALES = (5, 15, 30, 60)
DEFAULT_TTL = 600          # 秒；盘中 10 分钟过期，收盘后数据不变可复用
API = ('https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/'
       'CN_MarketData.getKLineData?symbol={symbol}&scale={scale}&ma=no&datalen={datalen}')
HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)',
    'Referer': 'https://finance.sina.com.cn/',
}


def to_symbol(code):
    """600000 / sh600000 / 000001 / sz000001 → 带市场前缀的 symbol。"""
    s = str(code).strip().lower()
    if s.startswith(('sh', 'sz', 'bj')):
        return s
    if len(s) != 6 or not s.isdigit():
        raise ValueError(f'无法识别的代码: {code!r}')
    if s[0] in ('6', '9'):          # 沪市主板/科创板/ B 股
        return 'sh' + s
    if s[0] in ('4', '8'):          # 北交所
        return 'bj' + s
    return 'sz' + s


def _cache_path(symbol, scale):
    return os.path.join(CACHE_DIR, f'{symbol}_{scale}.json')


def _read_cache(path, ttl):
    if not os.path.exists(path):
        return None
    try:
        if ttl is not None and time.time() - os.path.getmtime(path) > ttl:
            return None
        with open(path, encoding='utf-8') as f:
            doc = json.load(f)
        bars = doc.get('data')
        return bars if isinstance(bars, list) else None
    except (OSError, ValueError):
        return None


def _write_cache(path, bars):
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as f:
            json.dump({'ts': int(time.time()), 'data': bars}, f, ensure_ascii=False)
    except OSError:
        pass


def _normalize(raw):
    """字符串数值 → float/int；字段缺失的行直接丢掉（不按 0 补）。"""
    out = []
    for r in raw or []:
        try:
            bar = {
                'day': str(r['day']),
                'open': float(r['open']),
                'high': float(r['high']),
                'low': float(r['low']),
                'close': float(r['close']),
                'volume': float(r['volume']),
            }
        except (KeyError, TypeError, ValueError):
            continue
        out.append(bar)
    return out


def fetch_minute_kline(code, scale=60, datalen=200, use_cache=True, ttl=DEFAULT_TTL,
                       timeout=10):
    """取分钟 K 线，返回按时间升序的 bar 列表；失败返回 []（调用方自己决定是否降级）。

    ttl=None 表示缓存永不过期（回测/复盘用）；use_cache=False 强制走网络。
    """
    scale = int(scale)
    if scale not in ALLOWED_SCALES:
        raise ValueError(f'scale 只支持 {ALLOWED_SCALES}（日线用 scale=240）')
    symbol = to_symbol(code)
    path = _cache_path(symbol, scale)
    if use_cache:
        cached = _read_cache(path, ttl)
        if cached is not None:
            return _normalize(cached)[-int(datalen):]
    url = API.format(symbol=symbol, scale=scale, datalen=int(datalen))
    req = urllib.request.Request(url, headers=HEADERS)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            text = r.read().decode('utf-8', 'replace').strip()
    except Exception:                      # noqa: BLE001 - 网络失败一律降级为空
        return []
    if not text or text in ('null', '[]'):
        return []
    try:
        raw = json.loads(text)
    except ValueError:
        return []
    bars = _normalize(raw if isinstance(raw, list) else [])
    if bars and use_cache:
        _write_cache(path, bars)
    return bars


def volume_ratio(bars, lookback=5):
    """最后一根成交额 / 前 lookback 根均量；样本不足返回 None（不按 1 猜）。"""
    vols = [b.get('volume') for b in bars or [] if isinstance(b.get('volume'), (int, float))]
    if len(vols) < lookback + 1 or lookback <= 0:
        return None
    base = sum(vols[-lookback - 1:-1]) / lookback
    if base <= 0:
        return None
    return round(vols[-1] / base, 2)


def main(argv=None):
    ap = argparse.ArgumentParser(description='分钟 K 线（新浪，60/30/15/5）')
    ap.add_argument('code', help='6 位代码或带前缀 symbol')
    ap.add_argument('--scale', type=int, default=60, choices=list(ALLOWED_SCALES))
    ap.add_argument('--n', type=int, default=10, help='打印最近 N 根')
    ap.add_argument('--datalen', type=int, default=200)
    ap.add_argument('--no-cache', action='store_true')
    a = ap.parse_args(argv)
    bars = fetch_minute_kline(a.code, a.scale, a.datalen, use_cache=not a.no_cache)
    if not bars:
        print(f'❌ {a.code} {a.scale}min 未取到数据（停牌/接口失败），不做填充')
        return 1
    print(f'{a.code} {a.scale}min 共 {len(bars)} 根（不复权，volume=股）')
    for b in bars[-a.n:]:
        print(f"  {b['day']}  O{b['open']:.2f} H{b['high']:.2f} L{b['low']:.2f} "
              f"C{b['close']:.2f} V{b['volume']:,.0f}")
    vr = volume_ratio(bars)
    print(f"  末根量比(前 5 根均量) = {vr if vr is not None else '样本不足'}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
