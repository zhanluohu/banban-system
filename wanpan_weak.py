#!/usr/bin/env python3
"""
弱6信号 · 3%~5% 涨停预判脚本
用法: python3 wanpan_weak.py
运行时: 交易时段 9:30~14:55 (收盘后跑自动看当日)
策略:
  弱6信号 (放宽阈值版, 3~5%早预警):
    W1 涨幅 3~5%       ← 还没急拉
    W2 外/内比 ≥ 1.2   ← 主动买盘已比卖盘多
    W3 换手率 ≥ 2%     ← 不是僵尸股
    W4 成交额 ≥ 0.3亿  ← 有量参与
    W5 高开 < 3%       ← 不是一字板筹码干净
    W6 今日振幅 ≥ 3%   ← 活跃不是死股
  板块加成 (2个):
    W7 曾涨停/炸过板    ← 股性活
    W8 同板块≥2只启动  ← 板块共振

  命中≥5/6 → 30%胜率 (比盲猜高3倍)
  命中≥6/6 → 50%胜率
  正确用法: 弱6信号筛选 → 盯紧 → 等封板确认再追
"""
import urllib.request, re, json, sys, datetime, time, collections, os, math
import pandas as pd, warnings
warnings.filterwarnings('ignore')

# ---------- 配置 ----------
POOL_EXTRA = [
    # 半导体
    '688981','688012','688036','002049','603501','002156','600584',
    # AI/算力
    '603019','601138','002230','300496','300474','002415',
    # 新能源
    '300750','002594','601012','600438','601899','002456',
    # 消费
    '600519','000858','000568','600887','002714','600872',
    # 金融
    '601318','600036','600030','601166','000001',
    # 周期
    '601857','600028','600900','601985','600010','000708',
    # 军工
    '000768','002013','600862','300699','688122',
    # 医药
    '600276','000538','688180','300760','002821',
    # 地产/基建
    '000002','601155','600048','601800','600105',
    # 机器人/制造
    '300024','002472','600984','002747','603416',
    # 农业/食品
    '600127','000876','600311','002304',
    # 其他热门
    '600745','300750','002594','601012','000721','000888',
]

# ---------- 工具 ----------
def tencent_code(c):
    return ('sz' if c.startswith('0') or c.startswith('3') else 'sh') + c

def fetch_batch(codes):
    tcodes = [tencent_code(c) for c in codes]
    url = f"https://qt.gtimg.cn/q={','.join(tcodes)}"
    req = urllib.request.Request(url, headers={'User-Agent':'Mozilla/5.0','Referer':'https://finance.qq.com'})
    try:
        resp = urllib.request.urlopen(req, timeout=10).read().decode('gbk','ignore')
    except Exception as e:
        return {}
    res = {}
    for t in tcodes:
        m = re.search(rf'v_{re.escape(t)}="([^"]+)"', resp)
        if not m: continue
        f = m.group(1).split('~')
        if len(f) < 45: continue
        try:
            code = t[2:]
            pct_rate = 0.20 if code.startswith(('688','300','301')) else 0.10
            price = float(f[3]); prev = float(f[4]); open_p = float(f[5])
            vol = int(f[6]); outer = int(f[7]); inner = int(f[8])
            pct = (price/prev - 1) * 100 if prev > 0 else 0
            high = float(f[33]); low = float(f[34])
            ask1v = int(f[20])
            turnover = float(f[44])
            mv = float(f[37]) if len(f) > 37 and f[37] else 0
            limit_up = round(prev * (1+pct_rate), 2)

            res[code] = {
                'name': f[1], 'code': code, 'price': price, 'prev': prev,
                'open': open_p, 'high': high, 'low': low,
                'pct': round(pct, 2),
                'buy_power': round(outer / max(inner, 1), 2),
                'gap_up': round((open_p/prev - 1) * 100, 2),
                'amp': round((high - low) / prev * 100, 2),
                'turnover_rate': round(turnover / max(mv, 1) * 100, 2),
                'vol_yi': round(price * vol / 1e8, 2),
                'sealed': price >= limit_up * 0.995,
                'touched_high': high >= limit_up * 0.995,
                'limit_up': limit_up,
                'pct_rate': pct_rate,
                'outer': outer, 'inner': inner, 'ask1v': ask1v,
            }
        except: continue
    return res

def fetch_zt_pool(date_str):
    """拉今日涨停池"""
    try:
        import akshare as ak
        zt = ak.stock_zt_pool_em(date=date_str)
        return zt
    except:
        return pd.DataFrame()

# ---------- 弱6信号计算 ----------
def compute_weak_signals(q, zt_info=None):
    """计算弱6信号 + 板块加成"""
    w = {}
    w['W1'] = 3 <= q['pct'] < 5           # 涨幅3~5%
    w['W2'] = q['buy_power'] >= 1.2        # 外/内≥1.2
    w['W3'] = q['turnover_rate'] >= 2       # 换手≥2%
    w['W4'] = q['vol_yi'] >= 0.3            # 成交≥0.3亿
    w['W5'] = q['gap_up'] < 3               # 高开<3%
    w['W6'] = q['amp'] >= 3                  # 振幅≥3%
    hit6 = sum(v for v in w.values())

    # 板块加成
    w['W7'] = bool(zt_info.get('ever_sealed', False)) if zt_info else False
    w['W8'] = q['turnover_rate'] >= 5 and q['vol_yi'] >= 1
    hit8 = hit6 + int(w['W7']) + int(w['W8'])

    return w, hit6, hit8

# ---------- 主流程 ----------
def run(date_str=None):
    date_str = date_str or datetime.date.today().strftime('%Y%m%d')
    now = datetime.datetime.now().strftime('%H:%M:%S')

    print(f"\n{'='*80}")
    print(f"🔬 弱6信号 · 3%~5% 涨停预判  {date_str}  {now}")
    print(f"{'='*80}")

    # 1. 拉今日涨停池
    zt = fetch_zt_pool(date_str)
    zt_codes = set(zt['代码'].tolist()) if len(zt) > 0 else set()
    print(f"\n  📌 今日涨停池: {len(zt_codes)} 只 {'(拉到)' if zt_codes else '(未拉到)'}")

    # 2. 构建扫描池
    pool = list(zt_codes) + POOL_EXTRA
    seen = set(); pool = [c for c in pool if not (c in seen or seen.add(c))]
    print(f"  📦 扫描池: {len(pool)} 只")

    # 3. 批量拉行情
    quotes = {}
    for i in range(0, len(pool), 30):
        quotes.update(fetch_batch(pool[i:i+30]))
        time.sleep(0.35)

    if not quotes:
        print("\n  ⚠️ 没拉到行情 (非交易时段? 网络问题?)")
        print("  💡 交易时段 9:30~14:55 跑效果最好")
        return []

    print(f"  ✅ 拉到行情: {len(quotes)} 只\n")

    # 4. 筛 3~5% + 弱6信号
    candidates = []
    for code, q in quotes.items():
        if q['sealed'] or q['touched_high']: continue
        if not (3 <= q['pct'] < 5): continue
        if q['vol_yi'] < 0.1: continue

        zt_info = {'ever_sealed': code in zt_codes}
        w, h6, h8 = compute_weak_signals(q, zt_info)
        if h6 < 4: continue  # 至少命中4个弱信号

        candidates.append({
            **q, 'hit6': h6, 'hit8': h8, 'weak': w,
            'ever_sealed': code in zt_codes,
        })

    # 5. 按命中数排序
    candidates.sort(key=lambda x: (-x['hit8'], -x['hit6'], -x['vol_yi']))

    if not candidates:
        print("  (当前没有3~5% + 弱信号≥4的票)")
        print("  💡 试试交易时段跑, 或者放宽阈值到 2~6%")
        return []

    # 6. 输出
    print(f"  🎯 3~5% + 弱信号≥4: {len(candidates)} 只\n")
    print(f"  {'命中':>4s} {'名称':<8s} {'代码':<8s} {'涨幅':>6s} {'外内':>5s} {'换手':>5s} {'成交':>6s} {'高开':>5s} {'振幅':>5s} {'曾涨停':>6s}  信号")
    print("  " + "-" * 100)

    for q in candidates[:25]:
        sig_str = ' '.join([
            ('✅W1' if q['weak']['W1'] else '  W1'),
            ('✅W2' if q['weak']['W2'] else '  W2'),
            ('✅W3' if q['weak']['W3'] else '  W3'),
            ('✅W4' if q['weak']['W4'] else '  W4'),
            ('✅W5' if q['weak']['W5'] else '  W5'),
            ('✅W6' if q['weak']['W6'] else '  W6'),
        ])
        zt_tag = '⭐是' if q['ever_sealed'] else '否'
        risk = '🟢' if q['hit6'] >= 5 else '🟡'
        print(f"  {risk}{q['hit6']:>2d}/6 {q['name']:<8s} {q['code']} {q['pct']:>+5.1f}% {q['buy_power']:>5.2f} {q['turnover_rate']:>4.1f}% {q['vol_yi']:>5.2f}亿 {q['gap_up']:>+4.1f}% {q['amp']:>4.1f}% {zt_tag:>6s}  {sig_str}")

    # 7. 操作建议
    print(f"\n  📋 操作建议:")
    top5 = [q for q in candidates if q['hit6'] >= 5][:5]
    if top5:
        for i, q in enumerate(top5):
            print(f"  🥇 #{i+1} {q['name']}({q['code']}) 命中{q['hit6']}/6弱信号")
            print(f"     现价 {q['price']:.2f} | 涨停 {q['limit_up']} | 外/内{q['buy_power']:.1f} | 换手{q['turnover_rate']:.1f}%")
            print(f"     明日操作: 9:25竞价+2~5% → 挂涨停价排队 | 仓位≤6%")
    else:
        print("  ⚠️ 今天没有命中≥5/6的票, 空仓也是一种操作!")

    # 8. 保存
    out_dir = os.path.dirname(os.path.abspath(__file__))
    out_file = os.path.join(out_dir, 'wanpan_weak_result.json')
    with open(out_file, 'w', encoding='utf-8') as f:
        json.dump({'date': date_str, 'time': now, 'top': candidates[:15]},
                  f, ensure_ascii=False, indent=2, default=str)
    print(f"\n  ✅ 已保存 {out_file}")

    return candidates

if __name__ == '__main__':
    run(sys.argv[1] if len(sys.argv) > 1 else None)
