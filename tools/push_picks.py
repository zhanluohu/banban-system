#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把"每日买入清单"整份推到手机 (收盘后发, 给的是明天能用的清单, 不含盘中判定).

与 tools/remind.py 的分工:
  · push_picks.py = 收盘后 / 盘前, 发完整清单 + 七维理由 + 两档买点 (不求实时价)
  · remind.py     = 09:30-10:20 / 14:35-14:53, 用实时价判"现在这一只到底能不能买"

用法:
  python tools/push_picks.py                      # 打印 markdown
  python tools/push_picks.py --json <path>        # 指定 JSON
  python tools/push_picks.py --out reminders/x.md # 存文件
  python tools/push_picks.py --webhook <url>      # 直接推 (飞书/企微/Server酱自动识别)
"""
import argparse
import datetime
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

DIMS = ('题材', '交易', '数据', '资金', '公司质地', '估值与安全线')
LIVE = 'https://zhanluohu.github.io/banban-system/run_all_result.json'


def load(path):
    p = pathlib.Path(path)
    if p.is_file():
        return json.loads(p.read_text(encoding='utf-8'))
    import urllib.request
    with urllib.request.urlopen(LIVE, timeout=30) as r:   # noqa: S310
        return json.loads(r.read().decode('utf-8'))


def fmt(v, nd=2):
    if v is None:
        return '—'
    try:
        return f'{float(v):.{nd}f}'
    except (TypeError, ValueError):
        return str(v)


def render(data, today=None):
    dp = (data or {}).get('daily_picks') or {}
    rows = dp.get('rows') or []
    date = dp.get('date') or ''
    stamp = today or datetime.date.today().strftime('%Y-%m-%d')
    out = [f"# 📌 明日买入清单 {date or stamp}", '']
    if not rows:
        out.append('今日清单为空: 没有票同时满足"多策略共振 + 价格可买 + 不在高位"——空仓也是一种操作。')
        return '\n'.join(out)
    out.append(f"共 {len(rows)} 只 · 早盘 09:30-10:20 / 尾盘 14:35-14:53 两档 · "
               f"参考价 = 上一交易日收盘 (D0)")
    out.append('')
    for r in rows:
        e = r.get('entry') or {}
        a, b = e.get('a') or {}, e.get('b') or {}
        p = r.get('plan') or {}
        rs = r.get('reasons') or {}
        out.append(f"## {r.get('rank')}. {r.get('name')}({r.get('code')}) · {r.get('industry') or '—'}")
        out.append(f"**{r.get('verdict') or ''}** · 质地 {r.get('quality') or '—'} · "
                   f"命中 {(r.get('shorts') or []) and '+'.join(r.get('shorts') or []) or '—'}")
        out.append(f"- 参考价 {fmt(r.get('ref_price'))} · 持有 {fmt(p.get('hold_days'), 0)} 个交易日 · "
                   f"目标 +{fmt(p.get('target_pct'), 1)}% ({fmt(r.get('target_price'))}) · "
                   f"止损 -{fmt(p.get('stop_pct'), 1)}% ({fmt(r.get('stop_price'))}) · "
                   f"仓位≤{fmt(r.get('risk_parity_pos_pct'), 1)}%")
        if a:
            out.append(f"- 早盘 {a.get('window') or '09:30-10:20'} 买 {fmt(a.get('low'))}~{fmt(a.get('high'))}"
                       f" — {a.get('cond') or ''}")
        if b:
            out.append(f"- 尾盘 {b.get('window') or '14:35-14:53'} 买 {fmt(b.get('low'))}~{fmt(b.get('high'))}"
                       f" — {b.get('cond') or ''}")
        for k in DIMS:
            if rs.get(k):
                out.append(f"- **{k}**: {rs[k]}")
        out.append('')
    if dp.get('blocked'):
        out.append('## 🚫 今日排雷剔除（不进清单）')
        for b in dp['blocked']:
            out.append(f"- {b.get('code')} {b.get('name') or ''} · "
                       + (' / '.join(b.get('reasons') or []) or '高危'))
        out.append('')
    out.append('触发才买, 不触发不买; 破止损无条件走。目标是按个股 ATR 推的"可及幅度", 不是承诺。')
    return '\n'.join(out)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--json', default=str(ROOT / 'run_all_result.json'))
    ap.add_argument('--out', default='')
    ap.add_argument('--webhook', default='')
    ap.add_argument('--dry-run', action='store_true')
    a = ap.parse_args(argv)
    text = render(load(a.json) if a.json else {})
    print(text)
    if a.out:
        p = pathlib.Path(a.out)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding='utf-8')
        print(f'\n[写出] {p}', file=sys.stderr)
    if a.webhook and not a.dry_run:
        from tools import remind as RM
        ok = RM.push(text, a.webhook, title='明日买入清单')
        print('已推送' if ok else '推送失败', file=sys.stderr)
    return 0


if __name__ == '__main__':
    sys.exit(main())
