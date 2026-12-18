#!/usr/bin/env python3
# ====== 持仓处置仪表盘 (lessons #57 补充版) ======
# 跑法: python3 disposal_dashboard.py
# 功能: 读 run_all_result.json 情绪 → 输出当前持仓该割还是该拿
# 用法: 把你的持仓填到 HOLDINGS 列表里，每天盘中跑一次

import json, os, sys, urllib.request
from datetime import datetime

SYSTEM_DIR = os.path.dirname(os.path.abspath(__file__))
RESULT = os.path.join(SYSTEM_DIR, 'run_all_result.json')

# ====== 你的持仓 ======
# 格式: {'code':'000572', 'entry_price':3.22, 'entry_date':'2026-12-16', 'lb_history':2}
# lb_history = 买入前该票的历史连板数 (≥2 = 强票)
HOLDINGS = [
    # 示例: 海马已卖, 如果没卖应该这么填
    # {'code': '000572', 'entry_price': 3.22, 'entry_date': '2026-12-16', 'lb_history': 2},
]

# ====== 实时行情 (腾讯) ======
def fetch_realtime(codes):
    """codes: ['sz000572','sh600519'] 返回 {code: {pct, price, mv_yi, turnover}}"""
    if not codes: return {}
    url = 'https://qt.gtimg.cn/q=' + ','.join(codes)
    raw = urllib.request.urlopen(url, timeout=8).read().decode('gbk', errors='ignore')
    out = {}
    for line in raw.strip().split(';'):
        if '=' not in line: continue
        f = line.split('"')[1].split('~')
        if len(f) < 45: continue
        out[f[2]] = {  # code
            'name': f[1], 'price': float(f[3]), 'prev': float(f[4]),
            'open': float(f[5]), 'pct': float(f[32]),
            'high': float(f[33]), 'low': float(f[34]),
            'turnover': float(f[38]), 'mv_yi': float(f[45])/1e8 if len(f)>45 else 0,
        }
    return out

# ====== 处置规则 (lessons #57 + #58 补) ======
def disposal_rule(phase, blow_up, lb_history, loss_pct, max_lb, strategies_on):
    """返回 (action, reason)"""
    rules = {
        '冰点期': {
            # 冰点期 0 仓铁律
            'strong_hold': (-10, None),   # 强票亏 10% 以内 → 等回暖
            'hard_stop':   (-7,  '非强票且亏 ≥7% → 硬止损'),
            'default':     (None, '冰点期 → 清仓/只留 ≥2 连板强票等回暖'),
        },
        '分歧期': {
            'default':     (None, '分歧期 → 浮盈就拿, 亏 ≥5% 反弹冲高走'),
        },
        '回暖期': {
            'strong_hold': (-15, None),   # 回暖期强票多拿
            'take_profit': (15, '浮盈 ≥15% → 分批止盈'),
            'default':     (None, '回暖期 → 浮盈就继续持有'),
        },
        '主升期': {
            'strong_hold': (-20, None),
            'take_profit': (20, '浮盈 ≥20% → 分批止盈'),
            'default':     (None, '主升期 → 强票拿着, 炸板即清'),
        },
    }
    bucket = rules.get(phase, {'default': (None, '—')})
    is_strong = lb_history >= 2
    in_strategies = strategies_on and loss_pct >= -5  # 系统启用 + 亏少 → 大概率在候选里

    # 冰点期特殊处理
    if phase == '冰点期':
        if is_strong and loss_pct >= bucket['strong_hold'][0]:
            return '等回暖', f'强票 (历史 {lb_history} 连板) + 亏 {loss_pct:+.1f}% ≥ -10% 阈值 → 清仓太急, 等情绪拐点'
        if loss_pct <= bucket['hard_stop'][0]:
            return '硬止损', bucket['hard_stop'][1]
        return '清仓', '冰点期 0 仓铁律, 全部清'

    # 非冰点期
    if loss_pct >= 15 and is_strong and phase in ('回暖期', '主升期'):
        return '分批止盈', f'强票浮盈 +{loss_pct:.1f}% ≥ 15% → 减半仓'
    if loss_pct <= -10 and not is_strong:
        return '止损', f'亏 {loss_pct:.1f}% ≥ -10% 阈值 + 非强票 → 清'
    if loss_pct <= -7:
        return '硬止损', f'亏 {loss_pct:.1f}% ≤ -7% 铁律线 → 清'

    return '持有', f'{phase} + 浮盈 {loss_pct:+.1f}% → 继续, 炸板即清'


def main():
    if not os.path.exists(RESULT):
        print(f"❌ run_all_result.json 不存在, 先跑 bash start.sh")
        sys.exit(1)

    with open(RESULT) as f:
        data = json.load(f)
    sent = data['sentiment']
    phase = sent['phase']
    blow_up = sent['blow_up_rate']
    max_lb = sent.get('max_board', sent.get('max_lb', 0))
    strategies_on = sent['strategies_on']
    ts = datetime.now().strftime('%F %T')

    print(f"{'='*60}")
    print(f"📅 {ts}  |  情绪: {phase}  |  炸板率: {blow_up}%  |  最高板: {max_lb}  |  追板: {'✅' if strategies_on else '❌'}")
    print(f"{'='*60}")

    if not HOLDINGS:
        print("\nℹ️  没有持仓, 或者把你的持仓填到脚本 HOLDINGS 列表里")
        print("    格式: {'code':'000572', 'entry_price':3.22, 'entry_date':'2026-12-16', 'lb_history':2}")
    else:
        rt = fetch_realtime([h['code'] for h in HOLDINGS])
        total_pnl = 0
        for h in HOLDINGS:
            q = rt.get(h['code'], {})
            price = q.get('price', h['entry_price'])
            loss = (price - h['entry_price']) / h['entry_price'] * 100
            total_pnl += loss
            action, reason = disposal_rule(phase, blow_up, h['lb_history'], loss, max_lb, strategies_on)

            print(f"\n【{h['code']} {q.get('name','?')}】")
            print(f"  买入: {h['entry_price']} ({h['entry_date']} {phase_init(h['entry_date'])})")
            print(f"  现价: {price}  盈亏: {loss:+.1f}%  历史连板: {h['lb_history']}")
            print(f"  处置: 🎯 {action}")
            print(f"  理由: {reason}")

        print(f"\n📊 组合浮盈亏: {total_pnl:+.1f}%")

    print(f"\n{'='*60}")
    print(f"🔒 铁律速查:")
    print(f"  冰点期(炸板率≥50%) → 0 仓")
    print(f"  分歧期(35-50%)    → 总仓 ≤ 15%")
    print(f"  回暖期(<35%)      → 总仓 ≤ 20%")
    print(f"  主升期            → 总仓 ≤ 30%")
    print(f"  单票 ≤ 6%, -7% 硬止损, 炸板即清")
    print(f"  强票(≥2连板)冰点回调 ≠ 走坏, 等回暖")

def phase_init(date_str):
    """简化版: 不查历史情绪, 只返回日期"""
    return '当日'

if __name__ == '__main__':
    main()
