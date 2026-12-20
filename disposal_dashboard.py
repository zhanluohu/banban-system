#!/usr/bin/env python3
# ====== 持仓处置仪表盘 v2 (lessons #71 — 强票最小持有期版) ======
# 跑法: python3 disposal_dashboard.py
# 功能: 读 run_all_result.json 情绪 → 输出每只持仓该割还是该拿
# 核心升级: 强票(≥2连板) 最小持有 D+3, 炸板≠清仓（Lessons #71 修卖飞）
# 用法: 把持仓填到 HOLDINGS 列表, 每天盘中跑一次

import json, os, sys, urllib.request
from datetime import datetime, date

SYSTEM_DIR = os.path.dirname(os.path.abspath(__file__))
RESULT = os.path.join(SYSTEM_DIR, 'run_all_result.json')

# ====== 账户信息 (lessons #73v2: 三层账户) ======
# 用户最新: 总资产 800 万, 打板 300 万, 中长线 350 万, 现金 150 万
# 铁律分母 = TRADE_CAPITAL (打板账户), 不是总资产!
# STYLE: 'spread'=系统口径 (单票 6% / 总仓 30%) | 'focus'=用户个人纪律 (集中进攻龙头)
#
# 📌 仓位口径 (2026-12-20 用户裁决): 系统唯一一套 = 单票 ≤6% / 总仓 ≤30% / 单日新开 ≤18%,
#    与 run_all.py 的 RULES 同源; 本脚本只是个人持仓处置的辅助工具, 不参与系统选股/推送/
#    回测/仓位计算 (run_all.py 不 import 本文件). 'focus' 档 (龙头 50% / 强票 30% / 弱票 10%,
#    总仓 120% 含 20% 杠杆) 属于【用户个人实盘纪律】, 不进系统, 也不对外发布.
CAPITAL      = 8_000_000   # 总资产
TRADE_CAPITAL= 3_000_000   # 打板账户 ← 铁律按这个算!
LONG_CAPITAL = 3_500_000   # 中长线账户 (不受打板纪律约束)
CASH         = 1_500_000   # 流动资金
STYLE        = 'spread'    # 'spread' 系统口径 (默认) | 'focus' 个人纪律·集中进攻龙头

# 系统口径常量 (唯一一套, 与 run_all.py RULES 对齐; 本脚本只做对照展示)
SYSTEM_CALIBER = {'单票上限': 0.06, '总仓上限': 0.30, '单日新开上限': 0.18}

# 铁律自动生成 (lessons #73v2):
# 重要: 铁律分母 = TRADE_CAPITAL, 不是 CAPITAL!
if STYLE == 'focus':
    # 个人纪律·集中进攻龙头 (lessons #73 改进): 仅个人实盘参考, 不进系统
    SINGLE_PCT_DRAGON = 0.50    # 龙头 (≥3连板) 单票最高 50% 打板账户
    SINGLE_PCT_STRONG = 0.30    # 强票 (2连板)    单票最高 30%
    SINGLE_PCT_WEAK   = 0.10    # 弱票 (<2连板)    单票最高 10%
    TOTAL_MAX         = 1.20    # 个人纪律: 打板账户总仓最高 120% (含 20% 杠杆), 不进系统
else:
    # 系统口径 (与 run_all.py RULES 铁律3 一致): 单票≤6% 总仓≤30%
    SINGLE_PCT_DRAGON = 0.06
    SINGLE_PCT_STRONG = 0.06
    SINGLE_PCT_WEAK   = 0.06
    TOTAL_MAX         = 0.30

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
# 修 lessons #71: 之前"炸板即清"让 7 只里 6 只卖飞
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

    # 按玩法 + 连板数动态算上限 (lessons #73v2: 铁律分母 = TRADE_CAPITAL)
    def limit_for(lb):
        base = TRADE_CAPITAL
        if lb >= 3: return base * SINGLE_PCT_DRAGON
        if lb >= 2: return base * SINGLE_PCT_STRONG
        return base * SINGLE_PCT_WEAK

    total_limit_abs = TRADE_CAPITAL * TOTAL_MAX

    print(f"{'='*70}")
    print(f"📅 {ts}")
    print(f"   情绪: {phase}  |  炸板率: {blow_up}%  |  最高板: {max_lb}  |  追板: {'✅' if strategies_on else '❌'}")
    print(f"   账户: 总资产 ¥{CAPITAL:,}  |  打板 ¥{TRADE_CAPITAL:,}  |  中长线 ¥{LONG_CAPITAL:,}  |  现金 ¥{CASH:,}")
    print(f"   系统口径: 单票≤{SYSTEM_CALIBER['单票上限']:.0%}  总仓≤{SYSTEM_CALIBER['总仓上限']:.0%}  "
          f"单日新开≤{SYSTEM_CALIBER['单日新开上限']:.0%}  (run_all.py RULES, 唯一一套)")
    print(f"   玩法: {'个人纪律·集中进攻龙头 (不进系统)' if STYLE=='focus' else '系统口径·分散'}  |  铁律分母 = 打板账户")
    if STYLE == 'focus':
        print(f"   打板[个人纪律]: 龙头≤¥{TRADE_CAPITAL*SINGLE_PCT_DRAGON:,.0f}  强票≤¥{TRADE_CAPITAL*SINGLE_PCT_STRONG:,.0f}  弱票≤¥{TRADE_CAPITAL*SINGLE_PCT_WEAK:,.0f}  总仓≤¥{total_limit_abs:,.0f} (不进系统)")
    else:
        print(f"   打板: 单票≤¥{TRADE_CAPITAL*SINGLE_PCT_DRAGON:,.0f}  总仓≤¥{total_limit_abs:,.0f}  单日新开≤¥{TRADE_CAPITAL*SYSTEM_CALIBER['单日新开上限']:,.0f}")
    print(f"{'='*70}")

    if not HOLDINGS:
        print("\nℹ️  没有持仓, 填到脚本 HOLDINGS 列表里")
        print("    格式: {'code':'000572', 'entry_price':3.22, 'entry_date':'2026-12-16', 'lb_history':2, 'zbs_today':1, 'invested':200_000}")
        print("    invested = 你实际投入的本金 (lessons #73 铁律会和这个对比)")
        print("    zbs_today = 今日盘中炸板次数 (0/1/2/3+, 盘中手动更新)")
        print(f"    账户参数改顶部: CAPITAL={CAPITAL:,}  STYLE='{STYLE}'")
    else:
        rt = fetch_realtime([h['code'] for h in HOLDINGS])
        total_pnl = 0
        total_invested = 0
        for h in HOLDINGS:
            q = rt.get(h['code'], {})
            price = q.get('price', h['entry_price'])
            loss = (price - h['entry_price']) / h['entry_price'] * 100
            total_pnl += loss
            invested = h.get('invested', 0)
            total_invested += invested
            d = days_held(h['entry_date'])
            action, reason = disposal_rule(
                phase, blow_up, h['lb_history'], loss, max_lb, strategies_on,
                d, h.get('zbs_today', 0)
            )
            inv_limit = limit_for(h['lb_history'])
            over = invested - inv_limit if invested else 0
            over_str = f"⚠️ 超上限 ¥{over:,.0f}" if over > 0 else "✓ 合规"

            strong_mark = '🔥龙头' if h['lb_history'] >= 3 else '💪强票' if h['lb_history'] >= 2 else '弱票'
            mark = '🎯' if '持有' in action or action in ('等回暖', '拿着', '死拿') else '❌' if '止损' in action or '清仓' in action else '⚠️'

            print(f"\n{mark} {h['code']} {q.get('name','?')}  [{strong_mark}]")
            print(f"  买入: {h['entry_price']} ({h['entry_date']}, 已持有 {d} 天)")
            print(f"  现价: {price}  盈亏: {loss:+.1f}%  今日炸板: {h.get('zbs_today', 0)} 次")
            if invested:
                pct_of_trade = invested / TRADE_CAPITAL * 100
                print(f"  投入: ¥{invested:,.0f} ({pct_of_trade:.0f}%打板账户)  铁律上限: ¥{inv_limit:,.0f}  {over_str}")
            print(f"  处置: {action}")
            print(f"  理由: {reason}")

        print(f"\n📊 打板账户投入: ¥{total_invested:,.0f} ({total_invested/TRADE_CAPITAL*100:.0f}%打板账户 / {total_invested/CAPITAL*100:.0f}%总资产)  组合盈亏: {total_pnl:+.1f}%")
        if total_invested > total_limit_abs:
            print(f"  ⚠️  打板账户总仓超铁律上限 ¥{total_limit_abs:,.0f} ({total_invested/total_limit_abs*100:.0f}%)")

    print(f"\n{'='*70}")
    print(f"🔒 铁律速查 (lessons #57/#71/#73v2):")
    print(f"  ① 冰点期 → 非强票 0 仓, 龙头强票(≥2连板)可保留等回暖")
    print(f"  ② -7% → 任何时期硬止损 (lessons 原始铁律)")
    print(f"  ③ 龙头(≥3连板) 主升期炸板≥4次才清, 最小 D+5")
    print(f"  ④ 强票(2连板) 主升期炸板≥3次才清, 最小 D+3")
    print(f"  ⑤ 弱票(<2连板) 炸板≥2次清, 亏≥-10%清")
    if STYLE == 'focus':
        print(f"  ⑥ [个人纪律] 打板单票上限: 龙头≤¥{TRADE_CAPITAL*SINGLE_PCT_DRAGON:,.0f}  强票≤¥{TRADE_CAPITAL*SINGLE_PCT_STRONG:,.0f}  弱票≤¥{TRADE_CAPITAL*SINGLE_PCT_WEAK:,.0f}")
        print(f"  ⑦ [个人纪律] 打板总仓上限 ¥{total_limit_abs:,.0f} ({TOTAL_MAX:.0%}, 含 20% 杠杆)  最高板≥5板可满, ≤2板去杠杆")
        print(f"  ⚠️  'focus' 档是用户个人实盘纪律, 不进系统 (系统口径见上方 6%/30%/18%)")
    else:
        print(f"  ⑥ 系统口径: 打板单票≤¥{TRADE_CAPITAL*SINGLE_PCT_DRAGON:,.0f}  总仓≤¥{total_limit_abs:,.0f}  "
              f"单日新开≤¥{TRADE_CAPITAL*SYSTEM_CALIBER['单日新开上限']:,.0f} (run_all.py RULES)")
    print(f"  ℹ️  铁律分母=打板账户, 中长线账户({LONG_CAPITAL:,})不受此约束")

if __name__ == '__main__':
    main()
