#!/usr/bin/env python3
"""持仓下行风险计算 (纯函数 + CLI, 不联网; 数据来自本地 state/holdings.json).

为什么需要它: 系统选股侧已有止损/仓位口径, 但持仓侧一直没有运行时监控
(docs/留去添加-风控-20261220.md P0-1/P0-3/P1-1/P1-2). 本脚本把已有口径落到
一份真实持仓上, 只做计算与提示, 不下单、不替人决策.

输入 state/holdings.json (本地隐私, .gitignore 忽略, 严禁入库):
  {
    "updated_at": "2026-12-18",          # 价格/持仓的基准日 (可选, 默认今天)
    "trade_capital": 3000000,            # 打板账户分母 (默认 disposal_dashboard.TRADE_CAPITAL)
    "holdings": [
      {"code": "600000", "name": "示例", "qty": 1000, "cost": 10.0, "price": 9.5,
       "entry_date": "2026-12-15", "industry": "银行",
       "avg_amount_20d": 500000000,      # 20 日日均成交额(元), 用于流动性占比
       "lb_history": 1, "zbs_today": 0,
       "user_decision": "hold",          # 可选: 用户决定持有 (如 2026-12-21 卡片选 A 不减)
       "user_decision_date": "2026-12-21", "user_decision_note": "用户卡片选择 hold"}
    ]
  }
  兼容字段: cost 缺失时读 entry_price; qty 缺失但给了 invested 时只算成本口径.
  缺价格/成本 → 该只 status='unknown', 不猜.

用户决定持有 (hold override):
  - user_decision == 'hold' → 破位/近止损 (raw_status ∈ breached_stop/breached_reduce/near_stop)
    时 status 显示 'hold_by_user': 尊重用户决定, 不按 -7% 止损线催减仓/清仓;
  - 事实字段不抹掉: raw_status / stop_breached / reduce_line_breached 照常输出;
  - 组合计数区分: stop_breached_count / reduce_line_breached_count 是事实口径,
    *_active_count / active_breach_count 是仍催办口径, hold_by_user_count 是已按用户决定持有.
  - 这只是登记用户自己的决定, 不是系统建议; 不下单、不代用户做交易决定.

口径 (单一来源 = run_all.RULES / disposal_dashboard.SYSTEM_CALIBER):
  - 硬止损线 = 成本 × 0.93 (铁律 2: -7% 无条件止损)
  - 减仓/第二道线 = 成本 × 0.90 (disposal_dashboard 非强票 -10%)
  - 单票 ≤6% / 总仓 ≤30% / 单日新开 ≤18% (分母 = 打板账户)
  - 流动性: 持仓市值 / 20日日均成交额 > 5% → 提示退出流动性风险
  - 行业集中度 40%: 仅参考线, 2026-12-20 裁决未定论

用法:
  python3 tools/holdings_risk.py                       # 读 state/holdings.json 打印文本
  python3 tools/holdings_risk.py --json                # 输出 JSON
  python3 tools/holdings_risk.py --path /tmp/h.json    # 指定文件
文件缺失/非法 → status='unknown', 打印提示, exit 0 (不按 0 猜).
"""
import argparse
import json
import os
import sys
from datetime import date, datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import disposal_dashboard as dd  # noqa: E402  系统口径数值唯一来源

DEFAULT_PATH = os.path.join(ROOT, 'state', 'holdings.json')

STOP_LOSS_PCT = -7.0        # 铁律 2: -7% 无条件止损 (价格 = 成本 × 0.93)
REDUCE_LINE_PCT = -10.0     # disposal_dashboard: 非强票 ≤ -10% → 止损
NEAR_STOP_PP = 2.0          # 距止损 ≤2pp 提示 (对应 001230/603662 观察对象)
LIQUIDITY_MAX_PCT = 5.0     # 持仓市值 / 20日日均成交额 > 5% → 退出流动性风险
INDUSTRY_REF_PCT = 40.0     # 行业集中度参考线 (未裁决, 只展示)
USER_DECISION_HOLD = 'hold'  # 用户决定持有 (不按 -7%/-10% 催减仓/清仓; 事实破位字段保留)
NAG_STATUSES = ('breached_reduce', 'breached_stop', 'near_stop')
SYSTEM_CALIBER = dict(dd.SYSTEM_CALIBER)
DEFAULT_TRADE_CAPITAL = float(dd.TRADE_CAPITAL)


def _num(v):
    """转 float; None/空/非法 → None (不把缺失当 0)."""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, str):
        v = v.strip().replace(',', '')
        if not v:
            return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x


def _r2(x):
    return None if x is None else round(float(x), 2)


def limit_pct_for(code):
    """按代码前缀给单日涨跌停幅度%: 创业板 300/301、科创板 688 → 20; 北交所 8/4/920 → 30; 其余 10."""
    c = str(code or '').strip()
    if c.startswith(('300', '301', '688')):
        return 20.0
    if c.startswith(('8', '4', '920')):
        return 30.0
    return 10.0


def _days_held(entry_date, asof):
    try:
        d0 = datetime.strptime(str(entry_date)[:10], '%Y-%m-%d').date()
        d1 = datetime.strptime(str(asof)[:10], '%Y-%m-%d').date() if asof else date.today()
        return (d1 - d0).days
    except (TypeError, ValueError):
        return None


def evaluate_position(h, trade_capital, caliber=None, asof=None):
    """单只持仓的风控指标. 缺字段 → 对应指标 None / status='unknown', 不猜."""
    caliber = caliber or SYSTEM_CALIBER
    trade_capital = float(trade_capital or DEFAULT_TRADE_CAPITAL)
    code = str((h or {}).get('code') or '').strip()
    cost = _num(h.get('cost'))
    if cost is None:
        cost = _num(h.get('entry_price'))
    price = _num(h.get('price'))
    qty = _num(h.get('qty'))
    invested = _num(h.get('invested'))

    cost_amount = invested if (invested is not None and invested > 0) else (
        qty * cost if (qty is not None and cost is not None) else None)
    market_value = qty * price if (qty is not None and price is not None) else None
    pnl_pct = (price / cost - 1) * 100 if (cost and price is not None) else None
    pnl_amount = qty * (price - cost) if (qty is not None and cost is not None
                                          and price is not None) else None

    stop_price = cost * (1 + STOP_LOSS_PCT / 100.0) if cost else None
    reduce_price = cost * (1 + REDUCE_LINE_PCT / 100.0) if cost else None
    dist_to_stop_pct = (price / stop_price - 1) * 100 if (price is not None and stop_price) else None
    buffer_to_stop_pp = (pnl_pct - STOP_LOSS_PCT) if pnl_pct is not None else None

    # 边界比较用 4 位小数: 9.3/10-1 的浮点误差 (-6.9999...%) 不应把 -7% 判成 near_stop
    pnl_cmp = round(pnl_pct, 4) if pnl_pct is not None else None
    if pnl_cmp is None:
        raw_status = 'unknown'
    elif pnl_cmp <= REDUCE_LINE_PCT:
        raw_status = 'breached_reduce'
    elif pnl_cmp <= STOP_LOSS_PCT:
        raw_status = 'breached_stop'
    elif pnl_cmp <= STOP_LOSS_PCT + NEAR_STOP_PP:
        raw_status = 'near_stop'
    elif pnl_cmp > 0:
        raw_status = 'above_cost'
    else:
        raw_status = 'normal'

    # 用户决定持有 (hold override): 只改「是否催办」的状态显示, 事实破位字段不动
    decision_raw = h.get('user_decision')
    decision = (str(decision_raw).strip().lower()
                if decision_raw is not None and str(decision_raw).strip() else None)
    hold_override = decision == USER_DECISION_HOLD
    status = ('hold_by_user' if (hold_override and raw_status in NAG_STATUSES)
              else raw_status)

    single_cap = trade_capital * caliber['单票上限']
    pct_cost = cost_amount / trade_capital * 100 if cost_amount is not None else None
    pct_mv = market_value / trade_capital * 100 if market_value is not None else None
    over_single_cost = max(0.0, cost_amount - single_cap) if cost_amount is not None else None
    over_single_mv = max(0.0, market_value - single_cap) if market_value is not None else None

    avg_amount = _num(h.get('avg_amount_20d'))
    liquidity_ratio = (market_value / avg_amount * 100
                       if (market_value is not None and avg_amount and avg_amount > 0) else None)

    limit_pct = limit_pct_for(code)
    limit_down_price = price * (1 - limit_pct / 100.0) if price is not None else None

    return {
        'code': code,
        'name': h.get('name') or '',
        'industry': h.get('industry') or '(未知)',
        'qty': qty,
        'cost': cost,
        'price': price,
        'entry_date': h.get('entry_date'),
        'days_held': _days_held(h.get('entry_date'), asof),
        'cost_amount': _r2(cost_amount),
        'market_value': _r2(market_value),
        'pnl_pct': _r2(pnl_pct),
        'pnl_amount': _r2(pnl_amount),
        'stop_loss_pct': STOP_LOSS_PCT,
        'stop_price': _r2(stop_price),
        'reduce_line_pct': REDUCE_LINE_PCT,
        'reduce_price': _r2(reduce_price),
        'dist_to_stop_pct': _r2(dist_to_stop_pct),
        'buffer_to_stop_pp': _r2(buffer_to_stop_pp),
        'stop_breached': bool(pnl_cmp is not None and pnl_cmp <= STOP_LOSS_PCT),
        'reduce_line_breached': bool(pnl_cmp is not None and pnl_cmp <= REDUCE_LINE_PCT),
        'status': status,
        'raw_status': raw_status,
        'user_decision': decision,
        'user_decision_date': h.get('user_decision_date'),
        'user_decision_note': h.get('user_decision_note'),
        'hold_override': hold_override,
        'pct_of_trade_cost': _r2(pct_cost),
        'pct_of_trade_mv': _r2(pct_mv),
        'single_cap_amount': _r2(single_cap),
        'over_single_cap_cost': _r2(over_single_cost),
        'over_single_cap_mv': _r2(over_single_mv),
        'single_cap_breached': bool(cost_amount is not None and cost_amount > single_cap + 1e-6),
        'avg_amount_20d': avg_amount,
        'liquidity_ratio_pct': _r2(liquidity_ratio),
        'liquidity_flag': (bool(liquidity_ratio > LIQUIDITY_MAX_PCT)
                           if liquidity_ratio is not None else None),
        'limit_pct': limit_pct,
        'limit_down_price': _r2(limit_down_price),
    }


def evaluate_portfolio(doc, asof=None):
    """组合层: 单票/总仓/单日新开上限占用 (成本与市值两种口径) + 行业集中度."""
    doc = doc if isinstance(doc, dict) else {}
    holdings = doc.get('holdings') or []
    trade_capital = _num(doc.get('trade_capital')) or DEFAULT_TRADE_CAPITAL
    asof = asof or doc.get('updated_at')
    cal = dict(SYSTEM_CALIBER)
    positions = [evaluate_position(h, trade_capital, cal, asof)
                 for h in holdings if isinstance(h, dict)]

    known_cost = [p['cost_amount'] for p in positions if p['cost_amount'] is not None]
    known_mv = [p['market_value'] for p in positions if p['market_value'] is not None]
    known_pnl = [p['pnl_amount'] for p in positions if p['pnl_amount'] is not None]
    total_cost = sum(known_cost) if known_cost else None
    total_mv = sum(known_mv) if known_mv else None
    total_pnl = sum(known_pnl) if known_pnl else None
    total_pnl_pct = (total_pnl / total_cost * 100
                     if (total_pnl is not None and total_cost) else None)

    total_cap = trade_capital * cal['总仓上限']
    daily_cap = trade_capital * cal['单日新开上限']
    pct_total_cost = total_cost / trade_capital * 100 if total_cost is not None else None
    pct_total_mv = total_mv / trade_capital * 100 if total_mv is not None else None
    over_total_cost = max(0.0, total_cost - total_cap) if total_cost is not None else None
    over_total_mv = max(0.0, total_mv - total_cap) if total_mv is not None else None

    # 单日新开: 以 entry_date == asof 近似 (真实成交日期需在 holdings.json 如实填写)
    today_new_cost = sum(p['cost_amount'] for p in positions
                         if p['cost_amount'] is not None and asof
                         and str(p.get('entry_date') or '')[:10] == str(asof)[:10])
    over_daily_new = max(0.0, today_new_cost - daily_cap)

    top1 = max(positions, key=lambda p: p['cost_amount'] or 0, default=None)
    top1_share_cost = (top1['cost_amount'] / total_cost * 100
                       if (top1 and top1['cost_amount'] is not None and total_cost) else None)
    top1_trade_pct = (top1['pct_of_trade_cost'] if top1 else None)

    ind = {}
    for p in positions:
        g = ind.setdefault(p['industry'], {'industry': p['industry'], 'count': 0,
                                           'cost_amount': 0.0, 'market_value': 0.0})
        g['count'] += 1
        g['cost_amount'] += p['cost_amount'] or 0.0
        g['market_value'] += p['market_value'] or 0.0
    industries = []
    for g in sorted(ind.values(), key=lambda x: -x['cost_amount']):
        share_cost = (g['cost_amount'] / total_cost * 100 if total_cost else None)
        pct_trade = g['cost_amount'] / trade_capital * 100
        industries.append({
            'industry': g['industry'],
            'count': g['count'],
            'cost_amount': _r2(g['cost_amount']),
            'market_value': _r2(g['market_value']),
            'pct_of_holdings_cost': _r2(share_cost),
            'pct_of_trade_capital': _r2(pct_trade),
            'over_ref_40': bool(share_cost is not None and share_cost > INDUSTRY_REF_PCT),
        })

    counts = {}
    for p in positions:
        counts[p['status']] = counts.get(p['status'], 0) + 1
    active = [p for p in positions if p['status'] in ('breached_stop', 'breached_reduce')]

    return {
        'status': 'ok' if positions else 'empty',
        'asof': asof,
        'trade_capital': trade_capital,
        'caliber': {
            **cal,
            'stop_loss_pct': STOP_LOSS_PCT,
            'reduce_line_pct': REDUCE_LINE_PCT,
            'near_stop_pp': NEAR_STOP_PP,
            'liquidity_max_pct': LIQUIDITY_MAX_PCT,
            'industry_ref_pct': INDUSTRY_REF_PCT,
            'industry_ref_note': '参考线, 2026-12-20 裁决未定论',
            'occupancy_basis': '成本为主口径, 同时给出市值口径; 分母=打板账户',
        },
        'positions': positions,
        'status_counts': counts,
        'summary': {
            'count': len(positions),
            'unknown_price_count': sum(1 for p in positions if p['status'] == 'unknown'),
            'total_cost': _r2(total_cost),
            'total_market_value': _r2(total_mv),
            'total_pnl_amount': _r2(total_pnl),
            'total_pnl_pct': _r2(total_pnl_pct),
            'pct_of_trade_cost': _r2(pct_total_cost),
            'pct_of_trade_mv': _r2(pct_total_mv),
            'total_cap_amount': _r2(total_cap),
            'over_total_cap_cost': _r2(over_total_cost),
            'over_total_cap_mv': _r2(over_total_mv),
            'over_total_pp_cost': (_r2(max(0.0, pct_total_cost - cal['总仓上限'] * 100))
                                   if pct_total_cost is not None else None),
            'daily_new_cap_amount': _r2(daily_cap),
            'today_new_open_cost': _r2(today_new_cost),
            'over_daily_new_amount': _r2(over_daily_new),
            'top1_code': top1['code'] if top1 else None,
            'top1_share_of_holdings_cost': _r2(top1_share_cost),
            'top1_pct_of_trade_capital': top1_trade_pct,
            'single_cap_amount': _r2(trade_capital * cal['单票上限']),
            'single_over_count': sum(1 for p in positions if p['single_cap_breached']),
            'stop_breached_count': sum(1 for p in positions if p['stop_breached']),
            'reduce_line_breached_count': sum(1 for p in positions if p['reduce_line_breached']),
            'stop_breached_active_count': sum(1 for p in active if p['raw_status'] == 'breached_stop'),
            'reduce_line_breached_active_count': sum(1 for p in active if p['raw_status'] == 'breached_reduce'),
            'active_breach_count': len(active),
            'hold_by_user_count': sum(1 for p in positions if p['status'] == 'hold_by_user'),
            'liquidity_flag_count': sum(1 for p in positions if p['liquidity_flag'] is True),
        },
        'industries': industries,
    }


def load_holdings(path=DEFAULT_PATH):
    """读 state/holdings.json; 缺失/非法返回 (None, reason)."""
    if not os.path.exists(path):
        return None, 'missing'
    try:
        with open(path, encoding='utf-8') as f:
            doc = json.load(f)
    except (OSError, ValueError):
        return None, 'invalid_json'
    if not isinstance(doc, dict):
        return None, 'invalid_json'
    return doc, None


def analyze(path=DEFAULT_PATH, asof=None, today=None):
    """完整入口: 读文件 → evaluate_portfolio; 缺文件/坏文件 → status='unknown'."""
    doc, err = load_holdings(path)
    if doc is None:
        note = {
            'missing': f'持仓文件不存在: {path} → 持仓风险 unknown, 不猜',
            'invalid_json': f'持仓文件不是合法 JSON: {path} → 持仓风险 unknown, 不猜',
        }[err]
        return {'status': 'unknown', 'reason': err, 'path': path, 'note': note,
                'caliber': {**SYSTEM_CALIBER, 'stop_loss_pct': STOP_LOSS_PCT,
                            'reduce_line_pct': REDUCE_LINE_PCT},
                'positions': [], 'status_counts': {}, 'industries': [],
                'summary': {'count': 0}}
    res = evaluate_portfolio(doc, asof=asof or today)
    res['path'] = path
    if res['status'] == 'empty':
        res['note'] = 'holdings 为空 → 没有持仓可算'
    return res


def format_report(res):
    """人类可读文本 (不定下达指令, 只列状态与超限)."""
    lines = []
    if res.get('status') == 'unknown':
        return [f"❓ {res.get('note')}"]
    if res.get('status') == 'empty':
        return [f"ℹ️ {res.get('note')} ({res.get('path')})"]
    cal = res['caliber']
    s = res['summary']
    lines.append(f"📅 持仓风险 @ {res.get('asof') or '未标注日期'}  (分母 打板账户 ¥{res['trade_capital']:,.0f})")
    lines.append(f"   系统口径: 单票≤{cal['单票上限']:.0%} (¥{s['single_cap_amount']:,.0f}) / "
                 f"总仓≤{cal['总仓上限']:.0%} (¥{s['total_cap_amount']:,.0f}) / "
                 f"单日新开≤{cal['单日新开上限']:.0%} (¥{s['daily_new_cap_amount']:,.0f})")
    lines.append(f"   持仓 {s['count']} 只 · 成本 ¥{s['total_cost']:,.0f} ({s['pct_of_trade_cost']}%) · "
                 f"市值 ¥{s['total_market_value']:,.0f} ({s['pct_of_trade_mv']}%) · "
                 f"浮亏 ¥{s['total_pnl_amount']:,.0f} ({s['total_pnl_pct']}%)")
    if s.get('over_total_cap_cost'):
        lines.append(f"   ⚠️ 总仓(成本口径) 超限 ¥{s['over_total_cap_cost']:,.0f} (+{s['over_total_pp_cost']}pp); "
                     f"市值口径超限 ¥{s['over_total_cap_mv']:,.0f}")
    if s.get('over_daily_new_amount'):
        lines.append(f"   ⚠️ 单日新开超限 ¥{s['over_daily_new_amount']:,.0f} (按 entry_date=基准日 估算)")
    if (s.get('stop_breached_count') or s.get('reduce_line_breached_count')
            or s.get('hold_by_user_count')):
        lines.append(f"   破位统计: 事实破 -7% {s['stop_breached_count']} 只 / 破 -10% {s['reduce_line_breached_count']} 只 · "
                     f"仍催办 {s['active_breach_count']} 只 (止损 {s['stop_breached_active_count']} / "
                     f"减仓线 {s['reduce_line_breached_active_count']}) · "
                     f"用户决定持有 {s['hold_by_user_count']} 只 (不催减仓/清仓)")
    lines.append("")
    for p in res['positions']:
        mark = {'breached_reduce': '🔴', 'breached_stop': '❌', 'near_stop': '⚠️',
                'hold_by_user': '🤝', 'above_cost': '✅', 'normal': '⚪',
                'unknown': '❓'}.get(p['status'], '·')
        if p['status'] == 'unknown':
            lines.append(f"{mark} {p['code']} {p['name']} [{p['status']}] 缺价格/成本 → 指标未知")
            continue
        extra = []
        if p['status'] == 'hold_by_user':
            raw = p.get('raw_status')
            if raw == 'breached_reduce':
                extra.append(f"事实: 已破 -10% 减仓线 / -7% 止损线(距止损 {p['dist_to_stop_pct']:+.2f}%)")
            elif raw == 'breached_stop':
                extra.append(f"事实: 已破 -7% 止损线(距止损 {p['dist_to_stop_pct']:+.2f}%)")
            else:
                extra.append(f"事实: 近 -7% 止损线(距止损 {p['dist_to_stop_pct']:+.2f}%)")
            dnote = (f"用户决定持有(hold, {p.get('user_decision_date') or '日期未记'}): "
                     f"不减, 不催减仓/清仓")
            if p.get('user_decision_note'):
                dnote += f" · 备注: {p['user_decision_note']}"
            extra.append(dnote)
        elif p['stop_breached']:
            extra.append(f"已破 -7% 止损线(距止损 {p['dist_to_stop_pct']:+.2f}%)")
        elif p['dist_to_stop_pct'] is not None and p['dist_to_stop_pct'] <= 5.0:
            extra.append(f"距止损 {p['dist_to_stop_pct']:+.2f}%")
        if p['single_cap_breached']:
            extra.append(f"单票超 6% 上限 ¥{p['over_single_cap_cost']:,.0f}")
        if p['liquidity_flag']:
            extra.append(f"流动性占比 {p['liquidity_ratio_pct']}% > {cal['liquidity_max_pct']}%")
        if p['limit_pct'] != 10.0:
            extra.append(f"单日跌停幅度 -{p['limit_pct']:.0f}%")
        lines.append(f"{mark} {p['code']} {p['name']} [{p['status']}] "
                     f"成本 {p['cost']} 现价 {p['price']} 盈亏 {p['pnl_pct']:+.2f}% "
                     f"止损价 {p['stop_price']} (距 {p['dist_to_stop_pct']:+.2f}%) "
                     f"成本¥{p['cost_amount']:,.0f} 市值¥{p['market_value']:,.0f}"
                     + (" · " + " · ".join(extra) if extra else ""))
    if res.get('industries'):
        top = res['industries'][0]
        lines.append("")
        lines.append(f"   行业集中度(成本口径): {top['industry']} {top['pct_of_holdings_cost']}% "
                     f"(>40% 参考线: {'是' if top['over_ref_40'] else '否'}; 未裁决)")
    return lines


def main(argv=None):
    ap = argparse.ArgumentParser(description='持仓下行风险 (只读本地 state/holdings.json)')
    ap.add_argument('--path', default=DEFAULT_PATH, help=f'持仓文件 (默认 {DEFAULT_PATH})')
    ap.add_argument('--json', action='store_true', help='输出 JSON')
    ap.add_argument('--asof', default=None, help='价格基准日 YYYY-MM-DD (默认取文件 updated_at)')
    a = ap.parse_args(argv)
    res = analyze(a.path, asof=a.asof)
    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=2, default=str))
    else:
        for line in format_report(res):
            print(line)
    return 0


if __name__ == '__main__':
    sys.exit(main())
