#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""多源数据接入层 —— 每个维度至少两个源, 一个断了自动切下一个。

已实测可用 (2026-12-31):
  行情  腾讯 qt.gtimg.cn  ✓   新浪 hq.sinajs.cn ✓(需 Referer)
  日K   新浪 quotes_service ✓  腾讯 ifzq.gtimg.cn ✓
  公告  巨潮 hisAnnouncement ✓ 东财 np-anotice (备用)
  清单  深交所 szse API ✓      东财 ZTPool ✓(主用)
未验证/需凭据 (拿到 key/token 后自动启用, 失败则跳过, 不影响主链):
  同花顺 fuyao (THS_KEY)      雪球 (XQ_TOKEN)

凭据只从环境变量或 secrets.local.json 读, 不写进代码、不进 git。
用法:
  python3 strategies/datasource.py health          # 每个源探活
  python3 strategies/datasource.py quote 000001    # 带兜底的行情
  python3 strategies/datasource.py kline 000001 20 # 带兜底的日K
"""
import json
import os
import ssl
import sys
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_CTX = ssl.create_default_context()
_CTX.check_hostname = False
_CTX.verify_mode = ssl.CERT_NONE
_UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36'


def _secrets():
    p = os.path.join(HERE, 'secrets.local.json')
    try:
        with open(p, encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _key(name):
    return os.environ.get(name) or _secrets().get(name) or ''


def _curl(url, headers=None, timeout=8):
    """urllib 被指纹拦截时用 curl 兜底 (新浪 hq 在本机只认 curl)。

    ⚠️ 必须返回原始 bytes: 腾讯/新浪行情都是 GBK, 若在这里 text=True 解码,
    GBK 汉字会让 subprocess 抛 UnicodeDecodeError, 调用方按"取不到"静默退化 (截至今日本机一直如此)。
    调用方各自 `.decode('gbk'|'utf-8', errors='ignore')`。
    """
    import subprocess
    cmd = ['curl', '-sk', '-m', str(timeout), url]
    for k, v in (headers or {}).items():
        cmd += ['-H', f'{k}: {v}']
    r = subprocess.run(cmd, capture_output=True, timeout=timeout + 3)
    return r.stdout or b''


def _http(url, headers=None, data=None, timeout=6):
    h = {'User-Agent': _UA}
    h.update(headers or {})
    req = urllib.request.Request(url, data=data, headers=h)
    with urllib.request.urlopen(req, timeout=timeout, context=_CTX) as r:
        return r.read()


def _sym(code, prefix=''):
    c = str(code).strip()
    if c.startswith(('6', '9')):
        return ('sh' if not prefix else prefix) + c
    return ('sz' if not prefix else prefix) + c


# ---------------- 行情 ----------------

def quote_tencent(codes):
    q = ','.join(_sym(c) for c in codes)
    raw = _http(f'https://qt.gtimg.cn/q={q}').decode('gbk', errors='ignore')
    out = {}
    for line in raw.split(';'):
        f = line.split('~')
        if len(f) < 40 or not f[2]:
            continue
        out[f[2]] = {'price': float(f[3] or 0), 'prev': float(f[4] or 0),
                     'turnover': float(f[38] or 0), 'float_mv_yi': float(f[44] or 0) / 1 if f[44] else None,
                     'source': '腾讯'}
    return out


def quote_sina(codes):
    q = ','.join(_sym(c) for c in codes)
    try:
        raw = _http(f'https://hq.sinajs.cn/list={q}',
                    headers={'Referer': 'https://finance.sina.com.cn/'}).decode('gbk', errors='ignore')
    except OSError:      # 403 指纹拦截 → curl 兜底
        raw = _curl(f'https://hq.sinajs.cn/list={q}',
                    headers={'Referer': 'https://finance.sina.com.cn/'}).decode('gbk', errors='ignore')
    out = {}
    for line in raw.split(';'):
        if '="' not in line:
            continue
        body = line.split('="', 1)[1].strip('"\n')
        f = body.split(',')
        if len(f) < 32 or not f[0]:
            continue
        code = line.split('_')[-1].split('=')[0][2:]
        try:
            out[code] = {'price': float(f[3] or 0), 'prev': float(f[2] or 0),
                         'turnover': None, 'float_mv_yi': None, 'source': '新浪'}
        except ValueError:
            continue
    return out


def quote_ths(codes):
    """同花顺 fuyao: 需要 THS_KEY; 端点未验证 → 无 key 直接空返回。"""
    key = _key('THS_KEY')
    if not key:
        return {}
    try:
        raw = _http('https://fuyao.aifinance.10jqka.com.cn/api/quote',
                    headers={'Authorization': f'Bearer {key}'}, timeout=5)
        data = json.loads(raw.decode('utf-8', errors='ignore'))
        return {str(d.get('code')): {'price': float(d.get('price') or 0), 'prev': None,
                                     'turnover': None, 'float_mv_yi': None, 'source': '同花顺'}
                for d in (data.get('data') or [])}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def quote_xueqiu(codes):
    token = _key('XQ_TOKEN')
    if not token:
        return {}
    out = {}
    for c in codes:
        try:
            raw = _http(f'https://stock.xueqiu.com/v5/stock/quote.json?symbol={_sym(c).upper()}&extend=detail',
                        headers={'Cookie': f'xq_a_token={token}'}, timeout=5)
            d = json.loads(raw.decode('utf-8', errors='ignore')).get('data', {}).get('quote', {})
            if d.get('current'):
                out[str(c)] = {'price': float(d['current']), 'prev': d.get('last_close'),
                               'turnover': d.get('turnover_rate'), 'float_mv_yi': None, 'source': '雪球'}
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return out


def quote(codes):
    """按顺序兜底: 腾讯 → 新浪 → 同花顺(需 key) → 雪球(需 token)。"""
    for fn in (quote_tencent, quote_sina, quote_ths, quote_xueqiu):
        try:
            got = fn(codes)
        except (OSError, ValueError, TypeError, KeyError):
            got = {}
        if got:
            return got, next(iter(got.values()))['source']
    return {}, None


# ---------------- 日K ----------------

def kline_sina(code, days=60):
    url = ('https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/'
           f'CN_MarketData.getKLineData?symbol={_sym(code)}&scale=240&ma=no&datalen={days}')
    raw = _http(url).decode('utf-8', errors='ignore')
    rows = json.loads(raw) if raw.strip().startswith('[') else []
    return [{'date': r['day'], 'open': float(r['open']), 'close': float(r['close']),
             'high': float(r['high']), 'low': float(r['low']), 'volume': float(r['volume'])}
            for r in rows]


def kline_tencent(code, days=60):
    url = (f'https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param={_sym(code)},day,,,{days},qfq')
    raw = _http(url).decode('utf-8', errors='ignore')
    data = json.loads(raw).get('data', {}).get(_sym(code), {})
    rows = data.get('qfqday') or data.get('day') or []
    return [{'date': r[0], 'open': float(r[1]), 'close': float(r[2]),
             'high': float(r[3]), 'low': float(r[4]), 'volume': float(r[5])} for r in rows]


def kline(code, days=60):
    for fn in (kline_sina, kline_tencent):
        try:
            bars = fn(code, days)
        except (OSError, ValueError, TypeError, KeyError, IndexError):
            bars = []
        if bars:
            return bars, fn.__name__.replace('kline_', '')
    return [], None


# ---------------- 隔夜外围 (盘前第一件事) ----------------

OVERSEAS_SYMBOLS = [
    ('usDJI', '道琼斯'), ('usIXIC', '纳斯达克'), ('usINX', '标普500'), ('hkHSI', '恒生指数'),
]


def quote_overseas():
    """隔夜外围指数涨跌幅 (腾讯 gtimg): {'道琼斯': {'price': x, 'pct': -1.2}, ...}。

    取不到/字段不足 → 该指数不出现 (调用方按 unknown 处理, 不按 0 猜)。
    """
    out = {}
    raw = _curl('http://qt.gtimg.cn/q=' + ','.join(s for s, _ in OVERSEAS_SYMBOLS)).decode(
        'gbk', errors='ignore')
    for line in raw.split(';'):
        line = line.strip()
        if '="' not in line:
            continue
        sym = line.split('=', 1)[0].replace('v_', '').strip()
        body = line.split('="', 1)[1].rstrip('"')
        f = body.split('~')
        name = dict(OVERSEAS_SYMBOLS).get(sym)
        if not name or len(f) < 6:
            continue
        try:
            cur, prev = float(f[3]), float(f[4])
        except (TypeError, ValueError):
            continue
        if prev <= 0:
            continue
        out[name] = {'price': round(cur, 2), 'pct': round((cur / prev - 1) * 100, 2),
                     'time': f[30] if len(f) > 30 else None}
    return out


def overseas_bias():
    """隔夜外围 → 风险偏好判定 (只作提示, 不进任何门槛/仓位)。

    纳指/标普均跌 ≥1.5% → 利空; 均涨 ≥1% → 利多; 其余 → 中性; 无数据 → unknown。
    """
    q = {}
    try:
        q = quote_overseas()
    except (OSError, ValueError, TypeError, KeyError):
        q = {}
    nas, spx = q.get('纳斯达克'), q.get('标普500')
    if not nas or not spx:
        return {'status': 'unknown', 'bias': '未知', 'detail': '隔夜外围取不到', 'quotes': q}
    avg = (nas['pct'] + spx['pct']) / 2
    if nas['pct'] <= -1.5 and spx['pct'] <= -1.5:
        bias, detail = '利空', f"纳指 {nas['pct']:+.2f}% / 标普 {spx['pct']:+.2f}% 双跌超1.5% → 谨慎, 不追高开"
    elif avg >= 1.0:
        bias, detail = '利多', f"纳指 {nas['pct']:+.2f}% / 标普 {spx['pct']:+.2f}% → 外围配合"
    else:
        bias, detail = '中性', f"纳指 {nas['pct']:+.2f}% / 标普 {spx['pct']:+.2f}%"
    return {'status': 'ok', 'bias': bias, 'detail': detail, 'avg_pct': round(avg, 2), 'quotes': q}


# ---------------- 公告 ----------------

def announce_eastmoney(code, days=45):
    u = ('https://np-anotice-stock.eastmoney.com/api/security/ann'
         f'?sr=-1&page_size=30&page_index=1&ann_type=A&client_source=web&stock_list={code}')
    raw = _http(u, headers={'Referer': 'https://data.eastmoney.com/'}, timeout=8)
    j = json.loads(raw.decode('utf-8', errors='ignore'))
    return [{'date': str(a.get('notice_date'))[:10], 'title': a.get('title')}
            for a in ((j.get('data') or {}).get('list') or [])]


def announce_cninfo(code, days=45):
    data = urllib.parse.urlencode({
        'pageNum': '1', 'pageSize': '30', 'column': 'szse', 'tabName': 'fulltext',
        'plate': '', 'stock': f'{code},' + ('szse' if not str(code).startswith('6') else 'sse'),
        'searchkey': '', 'secid': '', 'category': '', 'trade': '', 'seDate': '',
        'sortName': '', 'sortType': '', 'isHLtitle': 'true'}).encode()
    raw = _http('http://www.cninfo.com.cn/new/hisAnnouncement/query',
                headers={'Content-Type': 'application/x-www-form-urlencoded'}, data=data, timeout=8)
    j = json.loads(raw.decode('utf-8', errors='ignore'))
    return [{'date': str(a.get('announcementTime'))[:10], 'title': a.get('announcementTitle')}
            for a in (j.get('announcements') or [])]


def announce(code, days=45):
    """公告兜底: 东财 → 巨潮。"""
    for fn in (announce_eastmoney, announce_cninfo):
        try:
            rows = fn(code, days)
        except (OSError, ValueError, TypeError, KeyError):
            rows = []
        if rows:
            return rows, fn.__name__.replace('announce_', '')
    return [], None


# ---------------- 探活 ----------------

def health():
    checks = [
        ('腾讯行情', lambda: bool(quote_tencent(['000001']))),
        ('新浪行情', lambda: bool(quote_sina(['000001']))),
        ('新浪日K', lambda: bool(kline_sina('000001', 5))),
        ('腾讯日K', lambda: bool(kline_tencent('000001', 5))),
        ('东财公告', lambda: bool(announce_eastmoney('000001'))),
        ('巨潮公告(备)', lambda: bool(announce_cninfo('000001'))),
        ('深交所清单', lambda: 'recordcount' in _http(
            'http://www.szse.cn/api/report/ShowReport/data?SHOWTYPE=JSON&CATALOGID=1110'
        ).decode('utf-8', errors='ignore')),
        ('同花顺(需THS_KEY)', lambda: bool(_key('THS_KEY')) and bool(quote_ths(['000001']))),  # 端点不可达时显示未启用
        ('雪球(需XQ_TOKEN)', lambda: bool(_key('XQ_TOKEN')) and bool(quote_xueqiu(['000001']))),
    ]
    res = []
    for name, fn in checks:
        try:
            res.append((name, 'OK' if fn() else '未启用/空'))
        except (OSError, ValueError, TypeError, KeyError) as e:
            res.append((name, f'失败 {type(e).__name__}'))
    return res


def main(argv):
    cmd = argv[1] if len(argv) > 1 else 'health'
    if cmd == 'health':
        for name, st in health():
            print(f'  {name:<22} {st}')
    elif cmd == 'quote' and len(argv) > 2:
        print(quote([argv[2]]))
    elif cmd == 'kline' and len(argv) > 2:
        days = int(argv[3]) if len(argv) > 3 else 20
        bars, src = kline(argv[2], days)
        print(src, len(bars), bars[-1] if bars else None)
    else:
        print(__doc__)


if __name__ == '__main__':
    main(sys.argv)
