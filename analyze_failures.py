#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
真实失败案例分析: v1 vs v2 打分对比
- 拉最近 5 日涨停池
- 用 v1 和 v2 分别打分
- 对比: v1 高分但 v2 过滤 = 大概率失败票
"""
import akshare as ak
import pandas as pd
from datetime import datetime, timedelta
import sys

print("=" * 60)
print("🔍 真实失败案例分析: v1 vs v2 策略打分对比")
print("=" * 60)

# 最近 5 个交易日
end = datetime.now()
days = pd.bdate_range(end=end, periods=5).strftime('%Y%m%d').tolist()
print(f"\n📅 分析日期: {days}")

def seal_to_min(t):
    if not t: return 9999
    try:
        if isinstance(t, str) and ':' in t:
            parts = t.split(':')
            return int(parts[0]) * 60 + int(parts[1])
        return int(float(t[:2])) * 60 + int(float(t[2:4]))
    except: return 9999

def score_v1(r):
    """旧版 v1 打分 (有独食漏洞)"""
    try:
        seal_min = seal_to_min(r.get('首次封板时间', ''))
        zb = r.get('炸板次数', 99)
        to = r.get('换手率', 0)
        amt = r.get('成交额', 0) / 1e8
        mv = r.get('流通市值', 0) / 1e8
        lb = r.get('连板数', 1)
        score = 0
        if zb == 0: score += 25
        elif zb == 1: score += 18
        elif zb == 2: score += 10
        else: score -= 20
        if 10 <= to <= 18: score += 25
        elif 8 <= to <= 22: score += 18
        elif 5 <= to <= 28: score += 10
        else: score -= 10
        if 30 <= mv <= 100: score += 20
        elif 20 <= mv <= 150: score += 12
        else: score -= 10
        if amt >= 5: score += 15
        elif amt >= 2: score += 10
        else: score -= 5
        if lb == 2: score += 10
        elif lb == 1: score += 8
        elif lb == 3: score += 12
        elif lb >= 4: score += 8
        return score
    except: return 0

def score_v2(r):
    """新版 v2 打分 (硬门槛过滤)"""
    try:
        seal_min = seal_to_min(r.get('首次封板时间', ''))
        zb = r.get('炸板次数', 99)
        to = r.get('换手率', 0)
        amt = r.get('成交额', 0) / 1e8
        mv = r.get('流通市值', 0) / 1e8
        lb = r.get('连板数', 1)
        seal_amt = r.get('封板资金', 0) / 1e8

        # 硬门槛
        if seal_min < 600 or seal_min > 880: return None, "窗口外"
        if zb >= 3: return None, "烂板"
        if lb >= 4: return None, "高板"
        if seal_min <= 575 and to < 3: return None, "一字板"
        if seal_min >= 880: return None, "尾盘偷袭"
        if to < 4: return None, "换手低"
        if amt < 1: return None, "成交低"

        score = 0
        red_flags = []
        if zb == 1: score += 30
        elif zb == 2: score += 15
        elif zb == 0:
            if to < 5:
                score -= 15; red_flags.append("独食")
            else: score += 12
        if 8 <= to <= 18: score += 20
        elif 6 <= to <= 22: score += 15
        elif 4 <= to <= 28: score += 8
        if 25 <= mv <= 80: score += 15
        elif 15 <= mv <= 120: score += 10
        if amt >= 5: score += 12
        elif amt >= 2: score += 8
        if seal_min <= 660: score += 12
        elif seal_min <= 720: score += 10
        if lb == 2: score += 10
        elif lb == 3: score += 6
        elif lb == 1: score += 4
        if seal_amt >= 0.5: score += 8
        elif seal_amt < 0.03: score -= 8; red_flags.append("封单薄")

        if red_flags: score = int(score * 0.6)
        return score, None
    except: return None, "异常"

# 拉数据 + 对比
all_comparisons = []
for d in days:
    try:
        df = ak.stock_zt_pool_em(date=d)
        if df is None or len(df) == 0: continue
        print(f"\n📅 {d}: 涨停 {len(df)} 只")
        
        v1_picks = []  # v1 高分
        v2_picks = []  # v2 合格
        v1_fail_v2_pass = []   # v1 错杀但 v2 过
        v1_pass_v2_filter = [] # v1 推荐但 v2 过滤 ← 这些就是失败票!
        
        for _, r in df.iterrows():
            code = r.get('代码', '')
            name = r.get('名称', '')
            zb = r.get('炸板次数', 99)
            lb = r.get('连板数', 1)
            to = r.get('换手率', 0)
            amt = r.get('成交额', 0) / 1e8
            mv = r.get('流通市值', 0) / 1e8
            
            s1 = score_v1(r)
            s2, reject = score_v2(r)
            
            if s1 >= 55: v1_picks.append((name, code, s1, zb, lb, round(to,1), round(amt,1), round(mv,0)))
            if s2 is not None and s2 >= 50: v2_picks.append((name, code, s2))
            
            if s1 >= 55 and (s2 is None or s2 < 50):
                v1_pass_v2_filter.append((name, code, s1, s2, reject, zb, lb, round(to,1), round(amt,1)))
        
        print(f"  v1 推荐: {len(v1_picks)} 只 | v2 推荐: {len(v2_picks)} 只")
        print(f"  v1→v2 过滤掉: {len(v1_pass_v2_filter)} 只 ← 这些就是失败票!")
        
        if v1_pass_v2_filter:
            print(f"\n  ⚠️ v1 推荐但 v2 过滤的失败票:")
            for item in v1_pass_v2_filter[:8]:
                name, code, s1, s2, reject, zb, lb, to, amt = item
                print(f"    {name}({code}) v1={s1} v2={'滤:'+reject if s2 is None else s2} zb={zb} lb={lb} to={to}% amt={amt}亿")
        
        all_comparisons.extend([(d,) + x for x in v1_pass_v2_filter])
        
    except Exception as e:
        print(f"  {d} 失败: {e}")

# 汇总
print("\n" + "=" * 60)
print(f"📊 汇总: v1→v2 共过滤 {len(all_comparisons)} 只失败候选")
print("=" * 60)

# 查这些票次日表现
if all_comparisons:
    print("\n🔍 查这些票的次日表现...")
    codes = list(set([x[2] for x in all_comparisons]))
    # 用腾讯行情查最近收盘价 vs 涨停日收盘
    import subprocess
    code_str = ','.join(['sh'+c if c.startswith(('6','9')) else 'sz'+c for c in codes[:15]])
    q = f"https://qt.gtimg.cn/q={code_str}"
    result = subprocess.run(['curl', '-s', q], capture_output=True, text=True, timeout=10)
    for line in result.stdout.strip().split(';'):
        if '~' in line:
            parts = line.split('~')
            name = parts[1] if len(parts) > 1 else ''
            price = parts[3] if len(parts) > 3 else '0'
            pct = parts[32] if len(parts) > 32 else '0'
            print(f"  {name}: 当前价={price} 涨跌幅={pct}%")

print("\n✅ 分析完成")
