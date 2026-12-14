#!/usr/bin/env python3
"""
尾盘买入策略 · 选股脚本
用法: python3 wanpan.py [日期, 默认今日]
策略: 13:00~14:55封板 + 涨停基因打分 → 次日竞价追
"""
import akshare as ak, pandas as pd, json, sys, datetime, os, warnings
warnings.filterwarnings('ignore')

def get_zt_pool(date_str):
    """拉涨停池"""
    zt = ak.stock_zt_pool_em(date=date_str)
    return zt

def seal_to_min(seal_str):
    """
    把封板时间解析成分钟数 (0~1439), 解析失败返回 9999
    支持格式:
      6位纯数字 HHMMSS  → "131543" → 795 (13:15)  ← akshare 涨停池
      4位纯数字 HHMM   → "1315"   → 795
      带冒号 HH:MM(:SS) → "13:15:43" → 795
      NaN / 空 / 异常   → 9999
    """
    import math
    # NaN / None
    if seal_str is None or (isinstance(seal_str, float) and math.isnan(seal_str)):
        return 9999
    s = str(seal_str).strip()
    if not s or s.lower() == 'nan':
        return 9999
    try:
        if ':' in s:
            # "13:15:43" 或 "13:15"
            parts = s.split(':')
            h, m = int(parts[0]), int(parts[1])
        elif len(s) == 6 and s.isdigit():
            # "131543" akshare 格式
            h, m = int(s[:2]), int(s[2:4])
        elif len(s) == 4 and s.isdigit():
            # "1315"
            h, m = int(s[:2]), int(s[2:])
        elif len(s) >= 4 and s.isdigit():
            # 兜底: 前2位小时 + 中间2位分
            h, m = int(s[:2]), int(s[2:4])
        else:
            return 9999
        if 0 <= h <= 23 and 0 <= m <= 59:
            return h * 60 + m
        return 9999
    except (ValueError, IndexError):
        return 9999

def get_limit_up(code, close):
    """
    根据板块算涨停价
      688开头 科创板 20%
      300/301开头 创业板 20%
      8/4开头 北交所 30%
      其他 10%
    """
    if code.startswith('688'):
        rate = 0.20
    elif code.startswith('300') or code.startswith('301'):
        rate = 0.20
    elif code.startswith('8') or code.startswith('4'):
        rate = 0.30
    else:
        rate = 0.10
    return round(close * (1 + rate), 2), rate

def safe_get(row, col, default=0):
    v = row.get(col)
    if pd.isna(v): return default
    try: return float(v) if '.' in str(v) else int(v)
    except: return default

def score_gene(r):
    """涨停基因打分"""
    zb_cnt = safe_get(r, '炸板次数', 99)
    to = safe_get(r, '换手率', 0)
    mv = safe_get(r, '流通市值', 0) / 1e8
    amt = safe_get(r, '成交额', 0) / 1e8
    lb = safe_get(r, '连板数', 1)
    seal_amt = safe_get(r, '封板资金', 0) / 1e8
    seal_min = seal_to_min(r.get('首次封板时间', ''))
    close = safe_get(r, '最新价', 0)
    
    score = 0; reasons = []
    
    if zb_cnt == 0: score += 25; reasons.append("炸0次独食")
    elif zb_cnt == 1: score += 18; reasons.append("炸1次换手充分")
    elif zb_cnt == 2: score += 10; reasons.append("炸2次有分歧")
    else: score -= 20
    
    if 10 <= to <= 18: score += 25; reasons.append(f"换手{to:.1f}%黄金")
    elif 8 <= to <= 22: score += 18
    elif 5 <= to <= 28: score += 10
    else: score -= 10
    
    if 30 <= mv <= 100: score += 20; reasons.append(f"市值{mv:.0f}亿中盘")
    elif 20 <= mv <= 150: score += 12
    elif 15 <= mv <= 200: score += 5
    else: score -= 10
    
    if amt >= 5: score += 15; reasons.append(f"成交{amt:.1f}亿放量")
    elif amt >= 2: score += 10
    elif amt >= 1: score += 5
    else: score -= 5
    
    if seal_min >= 870: score += 15; reasons.append("14:30后尾盘抢筹")
    elif seal_min >= 840: score += 10
    elif seal_min >= 810: score += 5
    
    if lb == 2: score += 10; reasons.append("2板接力位")
    elif lb == 1: score += 8; reasons.append("首板突破")
    elif lb == 3: score += 3
    else: score -= 15
    
    if seal_amt >= 0.5: score += 10; reasons.append(f"封单{seal_amt:.2f}亿够")
    elif seal_amt >= 0.2: score += 5
    elif seal_amt < 0.05: score -= 10
    
    return score, reasons, seal_min, close

def main():
    date_str = sys.argv[1] if len(sys.argv) > 1 else datetime.date.today().strftime('%Y%m%d')
    print(f"\n🎯 尾盘买入策略选股 · {date_str}")
    print(f"{'='*90}")
    
    zt = get_zt_pool(date_str)
    results = []
    
    for _, r in zt.iterrows():
        seal_min = seal_to_min(r.get('首次封板时间', ''))
        # 尾盘窗口: 13:00(780) ~ 14:55(895)
        if seal_min < 780 or seal_min > 895:
            continue
        
        score, reasons, sm, close = score_gene(r)
        seal_str = f"{sm//60}:{sm%60:02d}"
        limit_up, rate = get_limit_up(r['代码'], close)
        
        results.append({
            'name': r['名称'], 'code': r['代码'], 'close': close,
            'seal_str': seal_str, 'lb': safe_get(r, '连板数', 1),
            'zb': safe_get(r, '炸板次数', 0), 'to': safe_get(r, '换手率', 0),
            'mv': round(safe_get(r, '流通市值', 0)/1e8, 0),
            'amt': round(safe_get(r, '成交额', 0)/1e8, 1),
            'ind': r.get('所属行业', ''), 'score': score, 'reasons': reasons,
            'limit_up': limit_up, 'pct_rate': int(rate*100)
        })
    
    results.sort(key=lambda x: x['score'], reverse=True)
    
    # 去重
    seen = set(); unique = []
    for r in results:
        if r['code'] not in seen:
            seen.add(r['code']); unique.append(r)
    
    print(f"\n  午后封板总数: {len(unique)}只")
    top = [r for r in unique if r['score'] >= 55]
    print(f"  涨停基因≥55: {len(top)}只")
    
    print(f"\n{'='*90}")
    print(f"  ⭐ 尾盘买入推荐 TOP{min(5, len(top))}")
    print(f"{'='*90}")
    
    for i, r in enumerate(top[:5]):
        print(f"""
  🥇 #{i+1} {r['name']}({r['code']}) · {r['lb']}板 · {r['score']}/120分
     今日 {r['seal_str']}封板 | 炸{r['zb']}次 | 换手{r['to']:.1f}% | 市值{r['mv']:.0f}亿
     涨停价: {r['limit_up']} | 基因: {" / ".join(r['reasons'])}
     明日: 9:25竞价+2~5% → 挂涨停价排队 | 仓位≤6%
""")
    
    # 保存
    os.makedirs('/workspace/banban-system', exist_ok=True)
    with open('/workspace/banban-system/wanpan_result.json', 'w', encoding='utf-8') as f:
        json.dump({'date': date_str, 'top': top[:10]}, f, ensure_ascii=False, indent=2, default=str)
    print(f"✅ 已保存 /workspace/banban-system/wanpan_result.json")

if __name__ == '__main__':
    main()
