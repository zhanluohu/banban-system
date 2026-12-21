#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""排雷: 公告文本 + 财务/交易硬指标, 给每只票一个风险等级 (lessons #89).

为什么要有这个模块
------------------
2026-12-21 百傲化学 (603360) 当日涨停进池, 当晚公告: 因 2024 年报虚假记载收到
《行政处罚事先告知书》, 股票将被实施其他风险警示 (ST)。这种票进"买入清单"就是事故。
光靠 PE/ROE 看不出来, 必须读公告标题。

覆盖什么 (能抓到的)
-------------------
· 公告类: 立案 / 行政处罚 / 风险警示(ST) / 退市 / 虚假记载 / 资金占用 / 非标审计意见
          / 警示函 / 问询函 / 诉讼 / 股份冻结 / 司法拍卖 / 减持 / 质押 / 业绩预亏
· 财务类: 亏损 (PE<=0) / ROE<-20 / 流通市值过小
· 交易类: 股价 <2 元 (面值退市) / 上市不足 90 天 (次新)

不覆盖 (必须明说, 不许假装)
--------------------------
商誉减值明细 / 违规担保 / 大股东占款金额 / 内控缺陷 / 问询函回复内容 / 实控人个人风险
——这些要多读公告正文, 这里只按标题给信号。清单里一律标注"标题级筛查, 需人工复核"。

等级
----
高危 (hard): 直接踢出买入清单, 只能在"风险剔除"区看到
注意 (soft): 保留但扣分 + 明示, verdict 前面挂 ⚠️
正常 (none) / 未知 (取数失败, 不假装正常)
"""
import datetime
import json
import urllib.parse
import urllib.request

ANN_API = 'https://np-anotice-stock.eastmoney.com/api/security/ann'
UA = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)',
      'Referer': 'https://data.eastmoney.com/'}

# 硬雷: 命中即踢出名单
HARD = {
    '风险警示': '被实施风险警示 (ST)',
    '退市风险': '退市风险警示',
    '终止上市': '终止上市',
    '强制退市': '强制退市',
    '立案': '证监会立案调查',
    '行政处罚': '行政处罚',
    '市场禁入': '市场禁入',
    '虚假记载': '财务/信披虚假记载',
    '财务造假': '财务造假',
    '资金占用': '资金占用',
    '无法表示意见': '非标审计意见',
    '否定意见': '非标审计意见',
    '保留意见': '非标审计意见',
    '涉嫌犯罪': '涉嫌犯罪',
    '重大违法': '重大违法',
    '暂停上市': '暂停上市',
    '面值退市': '面值退市',
}

# 软雷: 保留但扣分 + 明示
SOFT = {
    '警示函': '警示函',
    '监管措施': '监管措施',
    '问询函': '交易所问询函',
    '关注函': '交易所关注函',
    '诉讼': '诉讼',
    '仲裁': '仲裁',
    '冻结': '股份被冻结',
    '司法拍卖': '股份司法拍卖',
    '司法强制': '股份司法强制卖出',
    '减持': '股东减持',
    '质押': '股权质押',
    '预亏': '业绩预亏',
    '业绩预减': '业绩预减',
    '亏损': '亏损',
    '下修': '业绩下修',
    '商誉减值': '商誉减值',
    '业绩承诺': '业绩承诺',
    '异常波动': '交易异常波动',
    '风险提示': '交易风险提示',
    '担保': '对外担保',
    '关联交易': '关联交易',
    '占用': '资金占用',
    '延期': '延期',
}

# 出现这些词说明是"撤销/解除/更正", 不算硬雷 (例如 撤销退市风险警示)
NEG = ('撤销', '解除', '取消', '已更正', '恢复上市')

# 关键词出现在"制度/防范/专项说明"这类文件标题里时不算事件 (例如
# 《防范控股股东、实际控制人及其他关联方资金占用管理制度》= IPO 常规制度, 不是真占款)
HARD_CTX_SKIP = {
    '资金占用': ('防范', '制度', '专项说明', '管理办法'),
    '占用': ('防范', '制度', '专项说明', '管理办法'),
    '立案': ('立案调查制度',),
    '风险警示': ('风险警示制度',),
}


def _hard_ok(kw, title):
    for bad in HARD_CTX_SKIP.get(kw, ()):
        if bad in title:
            return False
    return True


def classify_title(title):
    """返回 [(level, label), ...]; level ∈ hard/soft. 同一标签只留最高等级."""
    t = str(title or '')
    if not t:
        return []
    neg = any(n in t for n in NEG)
    got = {}
    for kw, label in HARD.items():
        if kw in t and not neg and _hard_ok(kw, t):
            got[label] = 'hard'
    for kw, label in SOFT.items():
        if kw in t and got.get(label) != 'hard' and _hard_ok(kw, t):
            got[label] = 'soft'
    return sorted(((lvl, lab) for lab, lvl in got.items()),
                  key=lambda kv: (kv[0] != 'hard', kv[1]))


def fetch_announcements(codes, days=45, page_size=50, today=None, timeout=20):
    """按代码批量拉公告标题 → {code: [{date,title,level,label}]}.

    接口对多代码用逗号拼接; 每 8 只发一次请求 (page_size 覆盖不了太多票)。
    """
    codes = [str(c) for c in (codes or []) if c]
    today = today or datetime.date.today()
    since = (today - datetime.timedelta(days=int(days))).strftime('%Y-%m-%d')
    out, ok = {}, True
    for i in range(0, len(codes), 8):
        chunk = codes[i:i + 8]
        q = urllib.parse.urlencode({
            'sr': -1, 'page_size': page_size, 'page_index': 1, 'ann_type': 'A',
            'client_source': 'web', 'stock_list': ','.join(chunk),
            'f_node': 0, 's_node': 0})
        try:
            req = urllib.request.Request(f'{ANN_API}?{q}', headers=UA)
            with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310
                data = json.loads(r.read().decode('utf-8'))
        except Exception:      # noqa: BLE001  取不到就记未知, 不拖垮整轮
            ok = False
            continue
        for item in ((data.get('data') or {}).get('list') or []):
            day = str(item.get('notice_date') or '')[:10]
            if day and day < since:
                continue
            title = str(item.get('title') or '')
            hits = classify_title(title)
            if not hits:
                continue
            for c in (item.get('codes') or []):
                code = str(c.get('stock_code') or '')
                if not code or (codes and code not in codes):
                    continue
                for level, label in hits:
                    out.setdefault(code, []).append(
                        {'date': day, 'title': title, 'level': level, 'label': label})
    out['__ok__'] = ok
    return out


def financial_flags(fund=None, quote=None, today=None):
    """财务/交易硬指标 → [(level, text)]. 只用能确认口径的字段."""
    fund = fund or {}
    quote = quote or {}
    today = today or datetime.date.today()
    flags = []
    pe, roe = fund.get('pe'), fund.get('roe')
    price = quote.get('price') or fund.get('price')
    fmv = fund.get('float_mv_yi') or fund.get('float_mv')
    if pe is not None and pe <= 0:
        flags.append(('soft', f'亏损 (PE {pe})'))
    if roe is not None and roe < -20:
        flags.append(('soft', f'ROE {roe}% 深度亏损'))
    if price:
        try:
            if float(price) < 2:
                flags.append(('hard', f'股价 {price} 元 <2, 面值退市风险'))
        except (TypeError, ValueError):
            pass
    if fmv:
        try:
            if float(fmv) < 15:
                flags.append(('soft', f'流通市值 {round(float(fmv), 1)} 亿, 偏小'))
        except (TypeError, ValueError):
            pass
    ld = fund.get('list_date')
    if ld:
        try:
            d = datetime.datetime.strptime(str(ld)[:8], '%Y%m%d').date()
            if (today - d).days < 90:
                flags.append(('soft', f'次新股 (上市 {(today - d).days} 天)'))
        except ValueError:
            pass
    return flags


def assess(code, name, anns=None, fund=None, quote=None, ok=True, today=None):
    """单只票风险结论 → dict(level/hard/soft/items/checked/note)."""
    hard, soft, items = [], [], []
    for a in (anns or []):
        items.append(a)
        bucket = hard if a.get('level') == 'hard' else soft
        if a.get('label') not in bucket:
            bucket.append(a.get('label'))
    for level, text in financial_flags(fund, quote, today):
        (hard if level == 'hard' else soft).append(text)
    if hard:
        level = '高危'
    elif soft:
        level = '注意'
    elif not ok:
        level = '未知'
    else:
        level = '正常'
    items.sort(key=lambda x: (x.get('level') != 'hard', x.get('date') or ''), reverse=False)
    return {
        'code': str(code), 'name': name or '', 'level': level,
        'hard': hard, 'soft': soft[:6],
        'items': sorted(items, key=lambda x: x.get('date') or '', reverse=True)[:8],
        'checked': bool(ok),
        'note': '公告标题级筛查 (近 45 天) + 财务/交易硬指标; 商誉/违规担保/占款金额等需人工复核',
    }


def scan(codes, funds=None, quotes=None, days=45, today=None, fetch=True):
    """批量排雷 → {code: assessment}. fetch=False 时只跑财务/交易指标 (测试用)."""
    funds = funds or {}
    quotes = quotes or {}
    codes = [str(c) for c in (codes or []) if c]
    anns = fetch_announcements(codes, days=days, today=today) if (fetch and codes) else {'__ok__': True}
    ok = bool(anns.get('__ok__', True))
    out = {}
    for code in codes:
        name = (funds.get(code) or {}).get('name') or ''
        out[code] = assess(code, name, anns.get(code) or [], funds.get(code),
                           quotes.get(code), ok=ok, today=today)
    return out


if __name__ == '__main__':      # 手工查一只: python risk_scan.py 603360
    import sys
    cds = sys.argv[1:] or ['603360']
    res = scan(cds)
    print(json.dumps(res, ensure_ascii=False, indent=2))
