#!/usr/bin/env python3
# ====== 持仓处置仪表盘 v2 (lessons #60 — 强票最小持有期版) ======
# 跑法: python3 disposal_dashboard.py
# 功能: 读 run_all_result.json 情绪 → 输出每只持仓该割还是该拿
# 核心升级: 强票(≥2连板) 最小持有 D+3, 炸板≠清仓（Lessons #60 修卖飞）
# 用法: 把持仓填到 HOLDINGS 列表, 每天盘中跑一次

import json, os, sys, urllib.request
from datetime import datetime, date

SYSTEM_DIR = os.path.dirname(os.path.abspath(__file__))
RESULT = os.path.join(SYSTEM_DIR, 'run_all_result.json')

# ====== 账户信息 ======
# 总资金: 你实际总资产 (用于铁律金额换算)
# 打板账户: 实际投入打板的资金 (200 万体量建议 40-50 万, lessons #61)
# 仓位%: 自动按打板账户算, 不是总资产
CAPITAL = 2_000_000        # 总资产 (填你的实际数字)
TRADE_CAPITAL = 500_000    # 打板账户 (填你实际分层的数字)
SINGLE_PCT = 0.06          # 单票上限 % (lessons #49, 你要改就改这里)
TOTAL_PCT  = 0.30          # 总仓上限 % (lessons #49)

# ====== 你的持仓 ======
# code: 6 位纯数字
# entry_price: 买入价
# entry_date: 'YYYY-MM-DD'
# lb_history: 买入前历史连板数 (≥2 = 强票, ≥3 = 龙头)
# zbs_today: 今日炸板次数 (0/1/2/3+, 盘中实时更新)
HOLDINGS = [
    # 示例 (海马已卖, 如果没卖):
    # {'code':'000572', 'entry_price':3.22, 'entry_date':'2026-12-16', 'lb_history':2, 'zbs_today':1},
]

# ====== 实时行情 (腾讯) ======
def fetch_realtime(codes):
    """codes: ['sz000572','sh600519'] 返回 {code: {name, price, prev, open, pct, high, low, turnover, mv_yi}}"""
    if not codes: return {}
    url = 'https://qt.gtimg.cn/q=' + ','.join(codes)
    try:
        raw = urllib.request.urlopen(url, timeout=8).read().decode('gbk', errors='ignore')
    except Exception as e:
        print(f"  ⚠️ 行情拉取失败: {e}")
        return {}
    out = {}
    for line in raw.strip().split(';'):
        if '=' not in line: continue
        f = line.split('"')[1].split('~')
        if len(f) < 45: continue
        out[f[2]] = {
            'name': f[1], 'price': float(f[3]), 'prev': float(f[4]),
            'open': float(f[5]), 'pct': float(f[32]),
            'high': float(f[33]), 'low': float(f[34]),
            'turnover': float(f[38]), 'mv_yi': float(f[45])/1e8 if len(f)>45 else 0,
        }
    return out

# ====== 持有天数 ======
def days_held(entry_date_str):
    """买入到今天的自然日差"""
    try:
        d = datetime.strptime(entry_date_str, '%Y-%m-%d').date()
        return (date.today() - d).days
    except Exception:
        return 0

# ====== 处置规则 (lessons #57→#60) ======
# 核心升级: 强票(≥2连板) 不适用"炸板即清", 最小持有 D+3
#          龙头(≥3连板) 更宽松, 炸板 ≥3次才清
# 修 lessons #60: 之前"炸板即清"让 7 只里 6 只卖飞
def disposal_rule(phase, blow_up, lb_history, loss_pct, max_lb, strategies_on,
                  days_in, zbs_today):
    """
    返回 (action, reason)
    phase: 冰点期/分歧期/回暖期/主升期
    blow_up: 炸板率
    lb_history: 买入前历史连板数 (强票≥2, 龙头≥3)
    loss_pct: 浮盈浮亏 %
    max_lb: 今日全市场最高板
    strategies_on: 追板是否启用
    days_in: 持有天数
    zbs_today: 今日炸板次数 (用户盘中手动更新)
    """
    is_strong = lb_history >= 2
    is_dragon = lb_history >= 3
    min_days = 3 if is_strong else 1  # 强票最小持有 D+3
    out = days_in >= min_days          # 是否已经过最小持有期

    # ====== 绝对铁律 (任何时期) ======
    if loss_pct <= -7:
        return '硬止损', f'亏 {loss_pct:.1f}% ≤ -7% 铁律线 → 清 (Lessons 原铁律不变)'

    # ====== 冰点期 (炸板率 ≥50%) ======
    if phase == '冰点期':
        if is_strong and loss_pct >= -10:
            return '等回暖', f'强票 (历史 {lb_history} 连板) + 亏 {loss_pct:+.1f}% ≥ -10% 阈值 → 清仓太急, 等情绪拐点'
        return '清仓', '冰点期 0 仓铁律, 全部清 (Lessons #57)'

    # ====== 分歧期 (35-50%) ======
    if phase == '分歧期':
        if is_strong and not out:
            return '拿着', f'强票 + 持有 {days_in} 天 < {min_days} 最小持有期 → 不看炸板, 先拿够'
        if zbs_today >= 3:
            return '清仓', f'炸板 {zbs_today} 次 ≥ 3 阈值 + 分歧期 → 走坏了'
        if loss_pct <= -10 and not is_strong:
            return '止损', f'亏 {loss_pct:.1f}% ≥ -10% + 非强票 → 清'
        return '持有', f'{phase} + 浮盈 {loss_pct:+.1f}% + 炸板 {zbs_today} 次 < 3 → 继续'

    # ====== 回暖期 (<35%) ======
    if phase == '回暖期':
        if is_strong and not out:
            return '拿着', f'强票 + 持有 {days_in} 天 < {min_days} 最小持有期 → 先拿够'
        if loss_pct >= 15 and out:
            return '分批止盈', f'强票浮盈 +{loss_pct:.1f}% ≥ 15% + 持有 {days_in} 天过了最小期 → 减半仓'
        if zbs_today >= 3 and out:
            return '清仓', f'炸板 {zbs_today} 次 ≥ 3 + 回暖期 → 走坏了'
        if loss_pct <= -10 and not is_strong:
            return '止损', f'亏 {loss_pct:.1f}% ≥ -10% + 非强票 → 清'
        return '持有', f'{phase} + 浮盈 {loss_pct:+.1f}% + 炸板 {zbs_today} → 继续拿'

    # ====== 主升期 ======
    if phase == '主升期':
        if is_dragon and not out:
            return '死拿', f'龙头 ({lb_history} 连板) + 持有 {days_in} 天 < {min_days} + 主升期 → 死拿, 过了最小期再看'
        if zbs_today >= 4 and out:
            return '清仓', f'炸板 {zbs_today} 次 ≥ 4 + 主升期 → 真走坏了'
        if loss_pct >= 20 and out:
            return '分批止盈', f'龙头浮盈 +{loss_pct:.1f}% ≥ 20% + 持有 {days_in} 天过最小期 → 减半仓'
        return '持有', f'{phase} + 浮盈 {loss_pct:+.1f}% + 炸板 {zbs_today} → 继续, 炸板 ≥4 才清'

    return '持有', f'{phase} + 浮盈 {loss_pct:+.1f}% → 继续'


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

    single_limit = TRADE_CAPITAL * SINGLE_PCT
    total_limit  = TRADE_CAPITAL * TOTAL_PCT

    print(f"{'='*64}")
    print(f"📅 {ts}")
    print(f"   情绪: {phase}  |  炸板率: {blow_up}%  |  最高板: {max_lb}  |  追板: {'✅' if strategies_on else '❌'}")
    print(f"   账户: 总资产 ¥{CAPITAL:,}  |  打板账户 ¥{TRADE_CAPITAL:,}")
    print(f"   铁律: 单票 ≤ ¥{single_limit:,.0f} ({SINGLE_PCT:.0%})  |  总仓 ≤ ¥{total_limit:,.0f} ({TOTAL_PCT:.0%})")
    print(f"{'='*64}")

    if not HOLDINGS:
        print("\nℹ️  没有持仓, 填到脚本 HOLDINGS 列表里")
        print("    格式: {'code':'000572', 'entry_price':3.22, 'entry_date':'2026-12-16', 'lb_history':2, 'zbs_today':1}")
        print("    zbs_today = 今日盘中炸板次数 (0/1/2/3+, 盘中手动更新)")
        print(f"    账户参数改顶部: CAPITAL={CAPITAL:,}  TRADE_CAPITAL={TRADE_CAPITAL:,}")
    else:
        rt = fetch_realtime([h['code'] for h in HOLDINGS])
        total_pnl = 0
        total_exposure = 0  # 打板账户实际占用
        for h in HOLDINGS:
            q = rt.get(h['code'], {})
            price = q.get('price', h['entry_price'])
            loss = (price - h['entry_price']) / h['entry_price'] * 100
            total_pnl += loss
            # 估算占用 = entry_price 对应本金的当前市值
            market_val = h.get('shares', 0) * price if h.get('shares') else (h['entry_price'] / h['entry_price']) * h.get('cost', h['entry_price'])
            if h.get('cost'):
                total_exposure += h['cost']
            d = days_held(h['entry_date'])
            action, reason = disposal_rule(
                phase, blow_up, h['lb_history'], loss, max_lb, strategies_on,
                d, h.get('zbs_today', 0)
            )

            strong_mark = '🔥龙头' if h['lb_history'] >= 3 else '💪强票' if h['lb_history'] >= 2 else '弱票'
            mark = '🎯' if '持有' in action or action in ('等回暖', '拿着', '死拿') else '❌' if '止损' in action or '清仓' in action else '⚠️'

            print(f"\n{mark} {h['code']} {q.get('name','?')}  [{strong_mark}]")
            print(f"  买入: {h['entry_price']} ({h['entry_date']}, 已持有 {d} 天)")
            print(f"  现价: {price}  盈亏: {loss:+.1f}%  今日炸板: {h.get('zbs_today', 0)} 次")
            print(f"  处置: {action}")
            print(f"  理由: {reason}")

        print(f"\n📊 组合浮盈亏: {total_pnl:+.1f}%")

    print(f"\n{'='*64}")
    print(f"🔒 铁律速查 (lessons #49/#57-61):")
    print(f"  ① 冰点期(炸板率≥50%) → 0 仓  |  -7% → 任何时期硬止损")
    print(f"  ② 强票(≥2连板) 最小持有 D+3  |  龙头(≥3连板) 主升期炸板≥4次才清")
    print(f"  ③ 弱票: 炸板≥3次清  亏≥-10%清")
    print(f"  ④ 单票 ≤ ¥{single_limit:,.0f} ({SINGLE_PCT:.0%})  |  总仓 ≤ ¥{total_limit:,.0f} ({TOTAL_PCT:.0%})")
    print(f"  ⑤ 200万+资金: 打板账户 ≤ 总资产 25% (lessons #61), 其余做中线")
    print(f"  ⑥ 手续费月均 ≈ 打板账户 × 0.75% (每天 1 来回 0.03%)")

if __name__ == '__main__':
    main()
