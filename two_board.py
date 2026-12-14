#!/usr/bin/env python3
"""
🔥 策略5: 2板接力硬门槛 — 独立运行脚本

来源: banban.py 策略A → 合并进 run_all.py → 单独抽出来
作者: 打板决策系统

═══════════════════════════════════════════════════════
硬门槛 (不打折扣, 必须全过):
  A. 连板数 == 2           ← 只做 2 板接力, 不追 3 板以上
  B. 炸板次数 ≥ 1          ← 换手充分, 不是独食板/一字板
  C. 换手率 ≥ 8%           ← 筹码充分交换, 散户也能买到
  D. 封板时间 ≤ 10:30      ← 早盘封板, 主力态度坚决
  E. 流通市值 ≤ 100 亿     ← 中小盘, 弹性足

排序: 封板时间越早越优先 (主力坚决度), 换手率越高越优先

═══════════════════════════════════════════════════════
操作纪律 (run_all.py 每次启动自动打印):
  📢 9. 必须硬门槛全过: 炸板 ≥ 1 + 换手 ≥ 8% + 封板 ≤ 10:30 + 连板 ≤ 2
  📢 10. 2板最安全, 3板以上风险递增, ≥4板只做龙头回封
  📢 7. 高开 > 7% → 放弃 (太一致, 容易诱多砸盘)
  📢 8. 低开 → 放弃 (承接弱)
  📢 6. 高开 +2~5% → 挂涨停价排队 (这个区间承接最好)
  📢 2. 炸板立即清! 不管亏多少, 不抱幻想
  📢 3. -7% 无条件止损!
  📢 15. 退潮/冰点 → 所有追板策略暂停, 空仓!

═══════════════════════════════════════════════════════
用法:
  python3 two_board.py              # 跑今日
  python3 two_board.py 20261211     # 跑历史日期 (验证/回测)
  python3 two_board.py --api        # 同时推送到飞书/钉钉

═══════════════════════════════════════════════════════
"""

import sys, os, math, json
from datetime import datetime

# ── 可调参数 ────────────────────────────────────────
MAX_MV = 100             # 市值上限 (亿)
SEAL_MAX = 630           # 最晚封板分钟 (630=10:30)
ZB_MIN = 1               # 最低炸板次数 (≥1, 换手充分)
TURNOVER_MIN = 8         # 最低换手率 (%)
LB_TARGET = 2            # 只做第几板
# ─────────────────────────────────────────────────────

try:
    import akshare as ak
    import pandas as pd
except ImportError:
    print("❌ 缺少依赖, 先装: pip install akshare pandas")
    sys.exit(1)


# ══════════════════════════════════════════════════════
# 辅助函数 (从 run_all.py 复制过来, 保持独立)
# ══════════════════════════════════════════════════════

def seal_to_min(seal_str):
    """封板时间 → 分钟数 (健壮版, 支持6位HHMMSS / 4位HHMM / 冒号格式)"""
    if seal_str is None or (isinstance(seal_str, float) and math.isnan(seal_str)):
        return 9999
    s = str(seal_str).strip()
    if not s or s.lower() == 'nan':
        return 9999
    try:
        if ':' in s:
            parts = s.split(':')
            h, m = int(parts[0]), int(parts[1])
        elif len(s) == 6 and s.isdigit():
            h, m = int(s[:2]), int(s[2:4])
        elif len(s) == 4 and s.isdigit():
            h, m = int(s[:2]), int(s[2:])
        elif len(s) >= 4 and s.isdigit():
            h, m = int(s[:2]), int(s[2:4])
        else:
            return 9999
        return h * 60 + m
    except:
        return 9999


def get_limit_up(code, close, name=None):
    """
    涨停价 — 2026.7.6 新规后:
      沪深主板(600/000) 10%, 创业板(300/301) 20%, 科创板(688) 20%, 北交所(8/4) 30%
      ✅ ST/*ST 已恢复同板块同幅 (2026.7.6 放宽)
      ❌ 退市/整理股才是 5%
    """
    if name and ('退' in str(name).upper() or '整理' in str(name)):
        rate = 0.05
    elif code.startswith(('688', '300', '301')): rate = 0.20
    elif code.startswith(('8', '4')): rate = 0.30
    else: rate = 0.10
    return round(close * (1 + rate), 2), rate


# ══════════════════════════════════════════════════════
# 核心: 2 板接力硬门槛
# ══════════════════════════════════════════════════════

def scan_two_board(date_str=None):
    """
    主扫描函数

    硬门槛:
      1. 连板数 == 2
      2. 炸板次数 ≥ 1
      3. 封板时间 ≤ 10:30
      4. 换手率 ≥ 8%
      5. 流通市值 ≤ 100 亿
    """
    # 1. 拉涨停池
    if date_str is None:
        date_str = datetime.now().strftime('%Y%m%d')
    print(f"\n🔴 2板接力硬门槛扫描  {date_str}  {datetime.now().strftime('%H:%M:%S')}")
    print(f"   硬门槛: 连板=={LB_TARGET} + 炸≥{ZB_MIN} + 封板≤10:30 + 换手≥{TURNOVER_MIN}% + 市值≤{MAX_MV}亿")
    print("─" * 60)

    try:
        zt = ak.stock_zt_pool_em(date=date_str)
    except Exception as e:
        print(f"❌ 拉涨停池失败: {e}")
        return []

    if zt.empty:
        print("⚠️ 涨停池为空 (非交易日? 或 akshare 限流)")
        return []

    print(f"📥 涨停池: {len(zt)} 只  |  拉取成功\n")

    # 2. 逐票过硬门槛 + 打印中间过程
    pass_count = 0
    results = []
    for _, r in zt.iterrows():
        code = r.get('代码', '?')
        name = r.get('名称', '?')

        lb = int(r.get('连板数', 0))
        zb_cnt = int(r.get('炸板次数', 0))
        seal_min = seal_to_min(str(r.get('首次封板时间', '')))
        turnover = float(r.get('换手率', 0))
        mv_yuan = float(r.get('流通市值', 0))
        mv = round(mv_yuan / 1e8, 1) if mv_yuan > 1e6 else mv_yuan

        # ── 硬门槛逐项判定 ──
        fails = []
        if lb != LB_TARGET:   fails.append(f"连板={lb}≠{LB_TARGET}")
        if zb_cnt < ZB_MIN:   fails.append(f"炸板={zb_cnt}<{ZB_MIN}")
        if seal_min > SEAL_MAX: fails.append(f"封板={seal_min//60:02d}:{seal_min%60:02d}>10:30")
        if turnover < TURNOVER_MIN: fails.append(f"换手={turnover:.1f}%<{TURNOVER_MIN}%")
        if mv > MAX_MV:       fails.append(f"市值={mv:.0f}亿>{MAX_MV}亿")

        if fails:
            # 调试: 打印被淘汰的 TOP (太多就只打印连板≥2的)
            if lb >= 2:
                print(f"  ❌ {name} {code} | 淘汰: {', '.join(fails)}")
            continue

        # ── 全过 ──
        pass_count += 1
        close = float(r.get('最新价', r.get('收盘价', 0)))
        limit_up, rate = get_limit_up(code, close, name)
        results.append({
            'rank': 0, 'code': code, 'name': name,
            'close': close, 'limit_up': limit_up, 'pct_rate': int(rate * 100),
            'lb': lb, 'zb': zb_cnt, 'turnover': round(turnover, 1),
            'mv': mv, 'seal_min': seal_min,
            'reason': f'炸{zb_cnt}次换手充分 | 封板{seal_min//60:02d}:{seal_min%60:02d}早盘 | 换手{turnover:.1f}% | {mv:.0f}亿中盘',
        })
        print(f"  ✅ #{pass_count} {name} {code} | 炸{zb_cnt}次 | 封{seal_min//60:02d}:{seal_min%60:02d} | 换手{turnover:.1f}% | {mv:.0f}亿")

    # 3. 排序 (封板越早越优先, 换手越高越优先)
    results.sort(key=lambda x: (x['seal_min'], -x['turnover']))
    for i, r in enumerate(results): r['rank'] = i + 1

    # 4. 输出纪律 + 总结
    print("\n" + "─" * 60)
    print(f"📊 今日 2 板接力入选: {len(results)} 只 (硬门槛全过)")
    print(f"   被淘汰(连板≥2但门槛没过): 见上方 ❌ 标记")
    print("─" * 60)

    print("\n🛡️ 操作纪律 (必须遵守):")
    print("   📢 1. 高开 +2~5% → 挂涨停价排队")
    print("   📢 2. 高开 > 7% → 放弃! (太一致, 容易诱多砸盘)")
    print("   📢 3. 低开 → 放弃! (承接弱)")
    print("   📢 4. 炸板立即清! 不管亏多少, 不抱幻想")
    print("   📢 5. -7% 无条件止损!")
    print("   📢 6. 2板最安全, 3板以上风险递增")
    print("   📢 7. 情绪退潮/冰点 → 暂停所有追板, 空仓!")
    print()

    # 5. 保存 JSON
    out = {
        'date': date_str, 'time': datetime.now().strftime('%H:%M:%S'),
        'strategy': '2板接力硬门槛',
        'params': {'MAX_MV': MAX_MV, 'SEAL_MAX': SEAL_MAX, 'ZB_MIN': ZB_MIN,
                   'TURNOVER_MIN': TURNOVER_MIN, 'LB_TARGET': LB_TARGET},
        'count': len(results),
        'results': results,
    }
    out_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'two_board_result.json')
    with open(out_file, 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print(f"✅ 结果已保存: {out_file}")

    return results


# ══════════════════════════════════════════════════════
# main
# ══════════════════════════════════════════════════════

if __name__ == '__main__':
    date_arg = sys.argv[1] if len(sys.argv) > 1 else None
    scan_two_board(date_arg)
