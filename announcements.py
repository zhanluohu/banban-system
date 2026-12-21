#!/usr/bin/env python3
"""公告利空扫描 —— 东财公告接口，按标题关键词归类（只打标记，不删票）。

为什么需要它：仓库原来的过滤全在盘口和技术面（炸板/封板时间/换手/市值），
一只票明天解禁、今晚发减持公告，这些字段一个都看不出来 —— 而打板最典型的
「次日闷杀」就是这么来的。

接口（2026-12-21 实测可用）:
  https://np-anotice-stock.eastmoney.com/api/security/ann
      ?sr=-1&page_size=50&page_index=1&ann_type=A&client_source=web&stock_list=600000
返回 data.list[]：{art_code, notice_date, title, columns:[{column_name}], ...}
详情页: https://data.eastmoney.com/notices/detail/{code}/{art_code}.html

口径:
  - 分类只看**标题关键词**（唯一来源 RISK_TAGS），不做语义判断，宁可漏也不错杀
  - 每条公告可命中多个标签；一只票的标签取并集
  - 接口失败 / 无记录 → status='unknown' 或 'ok'，**绝不把「取不到」当「没利空」**
  - 只输出标记，是否拦推送/降仓位由调用方决定（与 risk_flags 同一哲学）

用法:
  python3 announcements.py 600000 --days 30
  python3 announcements.py 600000 000001 --days 7 --json
"""
import argparse
import datetime as _dt
import json
import os
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.abspath(__file__))
CACHE_DIR = os.path.join(ROOT, '.cache', 'ann')
API = ('https://np-anotice-stock.eastmoney.com/api/security/ann'
       '?sr=-1&page_size={ps}&page_index=1&ann_type=A&client_source=web&stock_list={code}')
HEADERS = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)'}
DETAIL_URL = 'https://data.eastmoney.com/notices/detail/{code}/{art}.html'

# 标签 → 标题关键词（顺序即优先级；一条公告可命中多个）
RISK_TAGS = [
    ('减持', ('减持', '拟减持', '减持计划', '减持股份')),
    ('解禁', ('解除限售', '限售股上市流通', '限售股份上市流通', '解禁', '解除股份限售')),
    ('业绩预警', ('业绩预亏', '业绩预减', '预亏', '首亏', '续亏', '业绩预降', '亏损', '业绩变脸')),
    ('监管问询', ('问询函', '关注函', '监管函', '警示函', '监管工作函')),
    ('立案调查', ('立案调查', '立案告知', '行政处罚', '市场禁入')),
]
# 命中这些标签即视为「需要在页面上看得见」的高危项
HIGH_RISK_TAGS = ('减持', '解禁', '业绩预警', '监管问询', '立案调查')


def _cache_path(code, day):
    return os.path.join(CACHE_DIR, f'{code}_{day}.json')


def _read_cache(path):
    try:
        with open(path, encoding='utf-8') as f:
            doc = json.load(f)
        return doc if isinstance(doc, dict) else None
    except (OSError, ValueError):
        return None


def _write_cache(path, doc):
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(doc, f, ensure_ascii=False)
    except OSError:
        pass


def classify(title):
    """标题 → 命中标签列表（按 RISK_TAGS 顺序，去重）。"""
    t = str(title or '')
    return [tag for tag, words in RISK_TAGS if any(w in t for w in words)]


def _parse_date(s):
    t = str(s or '').strip()
    if len(t) >= 8 and t[:8].isdigit():          # 兼容 20261221 / 2026-12-21 / 带时分秒
        t = f'{t[:4]}-{t[4:6]}-{t[6:8]}'
    try:
        return _dt.datetime.strptime(t[:10], '%Y-%m-%d').date()
    except (TypeError, ValueError):
        return None


def scan(code, days=30, page_size=50, use_cache=True, today=None, timeout=8):
    """取一只票最近 days 天的公告并分类。

    返回 {'code', 'status': ok|unknown, 'items': [...], 'tags': [...],
          'high_risk': bool, 'error': str|None, 'source'}
    items 每项: {'date','title','tags','url'}，按日期降序。
    """
    code = str(code).strip()
    out = {'code': code, 'status': 'unknown', 'items': [], 'tags': [],
           'high_risk': False, 'error': None,
           'source': 'np-anotice-stock.eastmoney.com'}
    day = today or time.strftime('%Y%m%d')
    path = _cache_path(code, day)
    raw = _read_cache(path) if use_cache else None
    if raw is None:
        url = API.format(ps=int(page_size), code=code)
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = json.loads(r.read().decode('utf-8', 'replace'))
        except Exception as e:                       # noqa: BLE001
            out['error'] = f'{type(e).__name__}: {e}'
            return out
        if use_cache and isinstance(raw, dict):
            _write_cache(path, raw)
    lst = ((raw or {}).get('data') or {}).get('list') or []
    cutoff = None
    if days:
        base = _parse_date(today) if today else _dt.date.today()
        if base:
            cutoff = base - _dt.timedelta(days=int(days))
    tags, items = set(), []
    for r in lst:
        title = str(r.get('title') or r.get('title_ch') or '')
        d = _parse_date(r.get('notice_date'))
        if cutoff and d and d < cutoff:
            continue
        hit = classify(title)
        tags.update(hit)
        art = str(r.get('art_code') or '')
        items.append({'date': d.isoformat() if d else None, 'title': title,
                      'tags': hit,
                      'url': DETAIL_URL.format(code=code, art=art) if art else None})
    items.sort(key=lambda x: (x.get('date') or ''), reverse=True)
    out['status'] = 'ok'
    out['items'] = items
    out['tags'] = [t for t, _w in RISK_TAGS if t in tags]
    out['high_risk'] = any(t in HIGH_RISK_TAGS for t in out['tags'])
    return out


def attach_news_risk(rows, days=7, **kw):
    """给候选行补 news_risk / news_items；返回被打标记的只数。

    只读字段，不改任何筛选/排序/仓位。接口失败的票不写标记（status=unknown 留痕在
    row['news_status']），避免「取不到」被当成「没利空」。
    """
    marked = 0
    for row in rows or []:
        code = str(row.get('code') or '')
        if not code:
            continue
        res = scan(code, days=days, **kw)
        row['news_status'] = res['status']
        if res['status'] != 'ok':
            if res.get('error'):
                row['news_error'] = res['error']
            continue
        if res['tags']:
            row['news_risk'] = list(res['tags'])
            row['news_items'] = [{'date': it['date'], 'title': it['title'], 'tags': it['tags'],
                                  'url': it['url']} for it in res['items'] if it['tags']][:3]
            marked += 1
    return marked


def main(argv=None):
    ap = argparse.ArgumentParser(description='公告利空扫描（东财公告 + 标题关键词）')
    ap.add_argument('codes', nargs='+')
    ap.add_argument('--days', type=int, default=30)
    ap.add_argument('--json', action='store_true')
    ap.add_argument('--no-cache', action='store_true')
    a = ap.parse_args(argv)
    results = {}
    for code in a.codes:
        results[code] = scan(code, days=a.days, use_cache=not a.no_cache)
    if a.json:
        print(json.dumps(results, ensure_ascii=False, indent=2))
        return 0
    for code, r in results.items():
        if r['status'] != 'ok':
            print(f'{code}: ❌ 取不到公告（{r.get("error")}）—— 不当作「没利空」')
            continue
        flag = '⚠️ ' + '、'.join(r['tags']) if r['tags'] else '✅ 无命中风险标签'
        print(f'{code}: {flag}（近 {a.days} 天 {len(r["items"])} 条公告）')
        for it in r['items']:
            if it['tags']:
                print(f"   {it['date']} [{'/'.join(it['tags'])}] {it['title'][:60]}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
