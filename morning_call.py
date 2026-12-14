#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
打板系统 · 每日竞价唤醒 (9:25 定时运行)
功能: 昨日涨停池 → 今日竞价高开多少 → 判断哪些能打板

高开区间结论 (游资经典 + 历史统计):
  +2~+5%  黄金区间 → 最容易封板 → ✅ 挂涨停价排队
  0~+2%   低开/平开 → 承接弱     → 🚫 放弃
  +5~+7%  太一致   → 容易砸盘   → ⚠️ 等开盘
  >+7%    一字跳空 → 独食       → 🚫 放弃
"""
import akshare as ak, pandas as pd
import warnings; warnings.filterwarnings('ignore')
import datetime, os, json

TODAY = datetime.datetime.now().strftime("%Y%m%d")
YESTERDAY = (datetime.datetime.now() - datetime.timedelta(days=1)).strftime("%Y%m%d")
OUTPUT_DIR = os.path.dirname(os.path.abspath(__file__))

def run_morning_call():
    print(f"\n{'='*70}")
    print(f"  📢 打板系统 · 9:25竞价唤醒")
    print(f"  {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"{'='*70}")

    # 1. 拿昨日涨停池 (候选池)
    print(f"\n📊 1. 昨日({YESTERDAY})涨停池候选...")
    try:
        zt_yd = ak.stock_zt_pool_em(date=YESTERDAY)
        if len(zt_yd) == 0:
            # 回退最近有数据的
            for offset in range(2, 10):
                d = (datetime.datetime.now() - datetime.timedelta(days=offset)).strftime("%Y%m%d")
                try:
                    zt_yd = ak.stock_zt_pool_em(date=d)
                    if len(zt_yd) > 0:
                        print(f"   ⚠️ 昨日无数据, 用 {d}")
                        break
                except: continue
    except Exception as e:
        print(f"   ❌ 无法获取昨日涨停池: {str(e)[:60]}")
        return

    # 2. 严格候选筛选 (只有"值得关注"的才列)
    candidates = []
    for _, r in zt_yd.iterrows():
        code = str(r['代码'])
        name = r['名称']
        lb = int(r['连板数'])
        zb = int(r['炸板次数']) if pd.notna(r['炸板次数']) else 0
        to = float(r['换手率']) if pd.notna(r['换手率']) else 0
        seal = str(r['首次封板时间'])
        amount = float(r['封板资金']) if pd.notna(r['封板资金']) else 0
        mv = float(r['流通市值']) / 1e8 if pd.notna(r['流通市值']) else 0
        industry = str(r.get('所属行业', ''))
        
        # 硬门槛: 炸≥1 + 换手≥8 + 连板≤2 (太高不追) + 封板≤10:30
        if zb < 1: continue        # 独食不碰
        if to < 8: continue        # 换手不够
        if lb > 2: continue        # 3板太高
        if len(seal) >= 4 and seal != 'nan':
            try:
                h, m = int(seal[:2]), int(seal[2:4])
                if h * 60 + m > 630: continue  # >10:30
            except: continue
        
        # 用昨日收盘价算今日涨停价
        close = float(r['最新价']) if pd.notna(r['最新价']) else 0
        limit_up = round(close * 1.1, 2)
        
        candidates.append({
            'code': code, 'name': name, 'lb': lb, 'zb': zb, 'to': to,
            'seal': seal, 'amount': amount/1e8, 'mv': mv, 'industry': industry,
            'close': close, 'limit_up': limit_up
        })

    candidates.sort(key=lambda x: (-x['lb'], x['zb']))
    print(f"   ✅ 严格候选池: {len(candidates)} 只 (炸≥1次+换手≥8%+≤2板)")

    # 3. 计算"理想高开区间" + "封板胜率估算"
    print(f"\n{'='*70}")
    print(f"  🎯 9:25竞价指引 (高开2-5%最易封板)")
    print(f"{'='*70}")
    print(f"\n  ⚠️ 现在还没到9:25, 高开幅度要9:25竞价结束才知道!")
    print(f"  📋 下面是候选池 + 明天9:25 要盯的高开区间:")
    print(f"\n  {'#':>3} {'名称':<10} {'代码':<8} {'板':>2} {'炸':>2} {'换手':>6} {'市值':>7} 理想高开 涨停价")
    print("  " + "-" * 65)

    for i, c in enumerate(candidates[:15]):
        lb_tag = "首板" if c['lb'] == 1 else "2板"
        ideal_low = round(c['close'] * 1.02, 2)
        ideal_high = round(c['close'] * 1.05, 2)
        print(f"  {i+1:>3} {c['name']:<10} {c['code']:<8} {lb_tag:>2} {c['zb']:>2} {c['to']:>5.1f}% {c['mv']:>6.0f}亿 {ideal_low}~{ideal_high}  {c['limit_up']}  [{c['industry']}]")

    # 4. 如果现在是9:25之后, 拉竞价数据
    now = datetime.datetime.now()
    is_trading_day = now.weekday() < 5
    
    if is_trading_day and (now.hour > 9 or (now.hour == 9 and now.minute >= 25)):
        print(f"\n{'='*70}")
        print(f"  📡 实时竞价数据 (现在 {now.strftime('%H:%M')})")
        print(f"{'='*70}")
        try:
            # 拉实时行情算高开
            df = ak.stock_zh_a_spot_em()
            df['代码'] = df['代码'].astype(str)
            df['涨跌幅'] = pd.to_numeric(df['涨跌幅'], errors='coerce')
            
            print(f"\n  {'#':>3} {'名称':<10} {'代码':<8} {'今开':>8} {'昨收':>8} {'高开%':>7} {'判定'}")
            print("  " + "-" * 60)
            
            gold = []  # 高开2-5%
            too_high = []
            too_low = []
            
            for i, c in enumerate(candidates[:15]):
                row = df[df['代码'] == c['code']]
                if len(row) == 0:
                    print(f"  {i+1:>3} {c['name']:<10} {c['code']:<8} — — 查不到")
                    continue
                r = row.iloc[0]
                open_p = float(r['今开'])
                pre = float(r['昨收'])
                open_pct = (open_p - pre) / pre * 100
                
                if 2 <= open_pct <= 5:
                    verdict = "✅ 黄金高开 → 挂涨停价排队!"
                    gold.append({**c, 'open_pct': open_pct, 'open': open_p})
                elif open_pct < 2:
                    verdict = "🚫 高开不够 → 放弃"
                    too_low.append({**c, 'open_pct': open_pct})
                else:
                    verdict = "⚠️ 高开太高 → 等开盘"
                    too_high.append({**c, 'open_pct': open_pct})
                
                print(f"  {i+1:>3} {c['name']:<10} {c['code']:<8} {open_p:>8.2f} {pre:>8.2f} {open_pct:>+6.2f}% {verdict[:35]}")
            
            # 黄金区间汇总
            if gold:
                print(f"\n  🏆 今日黄金高开票 ({len(gold)}只, 最容易封板!):")
                for i, g in enumerate(gold):
                    print(f"    {i+1}. ✅ {g['name']}({g['code']}) 高开{g['open_pct']:+.2f}% 挂{g['limit_up']}元排队 涨停价")
            else:
                print(f"\n  ⚠️ 今日0只黄金高开票 — 可能今天没机会, 空仓也可以!")
                
        except Exception as e:
            print(f"   实时行情获取失败: {str(e)[:60]}")
            print(f"   💡 东方财富可能限流, 手动在券商APP看竞价即可")

    # 5. 纪律输出
    print(f"\n{'='*70}")
    print(f"  📝 9:25纪律 (必须遵守)")
    print(f"{'='*70}")
    print(f"""
  1. 只有【高开2-5%】的票才挂涨停价排队
  2. 竞价 >7% → 放弃, 太一致容易砸
  3. 竞价 <0% → 放弃, 承接弱
  4. 10:00还没封板 → 撤单
  5. 炸板15分钟不封 → 立即清
  6. 任何时候亏损 -7% → 止损
  7. 单票仓位 ≤ 总资金 10%
  8. 空仓也是一种操作!
""")

    # 6. 保存结果
    output = {
        'run_time': now.strftime('%Y-%m-%d %H:%M:%S'),
        'candidates': candidates[:20],
        'note': '9:25后运行时会有实时高开判定'
    }
    out_path = os.path.join(OUTPUT_DIR, f"morning_{TODAY}.json")
    with open(out_path, 'w', encoding='utf-8') as f:
        json.dump(output, f, ensure_ascii=False, indent=2, default=str)
    print(f"  💾 结果保存: morning_{TODAY}.json")

if __name__ == '__main__':
    run_morning_call()
