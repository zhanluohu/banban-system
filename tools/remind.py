#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""盘中买入提醒 (lessons #87): 按每日买入清单, 在两个窗口里判定"现在能不能买".

窗口 A 09:30-10:20: 开盘涨幅 0~3% 且 价格落在 A 区间 → 可买; 高开>5% / 低开>2% → 放弃
窗口 B 14:35-14:53: 当日涨幅 ≤5% 且 站上 MA20 且 价格落在 B 区间 → 可买; 涨>7% → 不追

用法:
  python tools/remind.py --window a          # 早盘
  python tools/remind.py --window b          # 尾盘
  python tools/remind.py --dry-run           # 只打印, 不推送

退出码恒为 0 (提醒失败不该让 workflow 变红); 是否推送看 BANBAN_WEBHOOK。
"""
import argparse
import datetime
import json
import os
import pathlib
import sys
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import run_all as R  # noqa: E402


def _load(path):
    p = pathlib.Path(path)
    if not p.is_file():
        return {}
    try:
        return json.loads(p.read_text(encoding='utf-8'))
    except (ValueError, OSError):
        return {}


def is_trading_today():
    """日 K 末根是不是今天 → 今天有没有开市. 取不到就返回 None (未知, 不阻断)."""
    today = datetime.date.today().strftime('%Y%m%d')
    try:
        bars = R.fetch_sina_kline('000001', 10, use_cache=False)
    except Exception:
        return None
    if not bars:
        return None
    last = str((bars[-1] or {}).get('day') or '').replace('-', '')[:8]
    if not last:
        return None
    return last == today


def judge(row, q, window):
    """返回 (状态, 说明). 状态 ∈ 可买 / 观望 / 放弃."""
    price = float(q.get('price') or 0)
    gap = q.get('gap_up')
    pct = q.get('pct')
    entry = row.get('entry') or {}
    plan = row.get('plan') or {}
    safe = row.get('safe_line') or {}
    verdict = str(row.get('verdict') or '')
    # 清单自己的结论优先: 页面写"不买/缺 ATR", 提醒不许说可买 (lessons #87)
    if '不买' in verdict:
        return '放弃', verdict
    if '缺 ATR' in verdict:
        return '观望', verdict
    if price <= 0:
        return '观望', '无实时价'
    chill = '回踩' in verdict     # 等回踩的票, 追上去只是"再等", 不是"放弃"
    if window == 'a':
        a = entry.get('a') or {}
        lo, hi = float(a.get('low') or 0), float(a.get('high') or 0)
        if gap is None:
            return '观望', '无开盘价, 等分时确认'
        if float(gap) > 5:
            return '放弃', f'高开 {gap}% >5%, 不追'
        if float(gap) < -2:
            return '放弃', f'低开 {gap}% < -2%, 走弱'
        if lo and hi and lo <= price <= hi:
            return '可买', f'开盘 {gap}% · 现价 {price} 在 {lo}~{hi} 区间'
        if hi and price > hi:
            if chill:
                return '观望', f'现价 {price} 高于 {hi}, 等回踩到 {lo}~{hi}'
            return '放弃', f'现价 {price} 已高于 {hi}, 追高风险'
        return '观望', f'现价 {price} 低于 {lo}, 等回到区间'
    b = entry.get('b') or {}
    lo, hi = float(b.get('low') or 0), float(b.get('high') or 0)
    ma20 = safe.get('ma20')
    if pct is not None and float(pct) > 7:
        return '放弃', f'当日已涨 {pct}% >7%, 不追尾盘'
    if ma20 and price < float(ma20):
        return '放弃', f'跌破 MA20 {ma20}, 趋势走坏'
    if lo and hi and lo <= price <= hi:
        extra = f' · 当日 {pct}%' if pct is not None else ''
        return '可买', f'现价 {price} 在 {lo}~{hi} 区间{extra}'
    if hi and price > hi and chill:
        return '观望', f'现价 {price} 高于 {hi}, 等回踩到 {lo}~{hi}'
    return '观望', f'现价 {price} 不在 {lo}~{hi} 区间'


def build_text(dp, window, judgments, stamp):
    lines = [f"## 📌 买入提醒 {stamp} · 窗口 {'A 早盘' if window == 'a' else 'B 尾盘'}", '']
    if not judgments:
        lines.append('今日清单为空, 不买。')
        return '\n'.join(lines)
    buy = [j for j in judgments if j[1] == '可买']
    lines.append(f"**可买 {len(buy)} 只 / 共 {len(judgments)} 只**")
    blocked = dp.get('blocked') or []
    if blocked:
        lines.append(f"🚫 另有 {len(blocked)} 只被排雷剔除: "
                     + '; '.join(f"{b.get('code')} {b.get('name') or ''}"
                                 f"({'/'.join(b.get('reasons') or []) or '高危'})"
                                 for b in blocked[:5]))
    lines.append('')
    for row, state, why in judgments:
        plan = row.get('plan') or {}
        mark = {'可买': '✅', '观望': '⏳', '放弃': '❌'}[state]
        lines.append(f"- {mark} **{row.get('name')}({row.get('code')})** {state} · {why}")
        if plan:
            lines.append(f"  目标 +{plan.get('target_pct')}% ({plan.get('target_price')}) · "
                         f"止损 -{plan.get('stop_pct')}% ({plan.get('stop_price')}) · "
                         f"持有 {plan.get('hold_days')} 日 · 仓位≤{row.get('risk_parity_pos_pct')}%")
    lines += ['', '触发才买, 不触发当天不买; 止损价破了无条件走。']
    return '\n'.join(lines)


def _md_to_plain(text):
    """飞书 text 消息不认 markdown, 只去掉最外层语法, 保住换行和缩进."""
    out = []
    for ln in text.splitlines():
        ln = ln.replace('**', '')
        if ln.startswith('- '):
            ln = '· ' + ln[2:]
        if ln.startswith('## '):
            ln = ln[3:]
        out.append(ln)
    return '\n'.join(out)


def feishu_sign(secret, timestamp):
    """飞书自定义机器人签名: base64(hmac_sha256(key=f'{ts}\\n{secret}', msg=''))."""
    import base64
    import hashlib
    import hmac
    key = f'{timestamp}\n{secret}'.encode('utf-8')
    digest = hmac.new(key, b'', digestmod=hashlib.sha256).digest()
    return base64.b64encode(digest).decode('utf-8')


def build_payload(url, text, title='买入提醒', feishu_secret=None, ts=None):
    """按 webhook 域名决定报文格式 (返回 (body_dict, is_bytes))."""
    host = (url or '').lower()
    if 'feishu' in host or 'larksuite' in host:
        body = {'msg_type': 'text', 'content': {'text': f'{title}\n{_md_to_plain(text)}'}}
        if feishu_secret:
            import time
            stamp = str(int(ts if ts is not None else time.time()))
            body['timestamp'] = stamp
            body['sign'] = feishu_sign(feishu_secret, stamp)
        return body
    if 'sctapi.ftqq.com' in host or 'pushplus' in host:
        return {'title': title, 'desp': text}
    # 企业微信 / 钉钉 / 通用 markdown
    return {'msgtype': 'markdown', 'markdown': {'content': text}}


def push(text, webhook, title='买入提醒', feishu_secret=None):
    """企业微信 / 飞书 / Server酱 推送; 失败静默 (不阻断提醒本身)."""
    if not webhook:
        return False
    body = json.dumps(build_payload(webhook, text, title, feishu_secret)).encode('utf-8')
    req = urllib.request.Request(webhook, data=body,
                                 headers={'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            r.read()
        return True
    except Exception as e:  # noqa: BLE001
        print(f"推送失败: {type(e).__name__}: {e}")
        return False


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--window', choices=['a', 'b'], default='a')
    ap.add_argument('--json', default=str(ROOT / 'run_all_result.json'))
    ap.add_argument('--dry-run', action='store_true')
    args = ap.parse_args(argv)

    now = datetime.datetime.now()
    stamp = now.strftime('%Y-%m-%d %H:%M')
    trading = is_trading_today()
    if trading is False:
        print(f"非交易日 ({stamp}), 不提醒")
        return 0

    data = _load(args.json)
    dp = (data or {}).get('daily_picks') or {}
    rows = dp.get('rows') or []
    if not rows:
        print(f"{stamp} 清单为空 (daily_picks 无 rows), 不提醒")
        return 0

    codes = [r.get('code') for r in rows if r.get('code')]
    rt = R.fetch_realtime(codes)
    judgments = []
    for row in rows:
        q = rt.get(row.get('code')) or {}
        state, why = judge(row, q, args.window)
        judgments.append((row, state, why))

    text = build_text(dp, args.window, judgments, stamp)
    # 落盘: 手机上 GitHub Actions 日志/产物也能看到
    outdir = ROOT / 'reminders'
    outdir.mkdir(exist_ok=True)
    (outdir / f"{now.strftime('%Y%m%d_%H%M')}_{args.window}.md").write_text(text, encoding='utf-8')

    print(text)
    summary = os.environ.get('GITHUB_STEP_SUMMARY')
    if summary:
        with open(summary, 'a', encoding='utf-8') as fh:
            fh.write(text + '\n')
    if not args.dry_run:
        webhook = (os.environ.get('BANBAN_FEISHU_WEBHOOK')
                   or os.environ.get('FEISHU_WEBHOOK')
                   or os.environ.get('BANBAN_WEBHOOK')
                   or os.environ.get('WEBHOOK_URL'))
        secret = os.environ.get('BANBAN_FEISHU_SECRET') or os.environ.get('FEISHU_SECRET')
        if webhook:
            title = f"买入提醒 {stamp} · 窗口 {'A 早盘' if args.window == 'a' else 'B 尾盘'}"
            ok = push(text, webhook, title=title, feishu_secret=secret)
            print('已推送到手机' if ok else '推送失败 (看上面错误)')
        else:
            print('未设置 BANBAN_FEISHU_WEBHOOK / BANBAN_WEBHOOK → 只写日志/产物, 不推送手机')
    return 0


if __name__ == '__main__':
    sys.exit(main())
