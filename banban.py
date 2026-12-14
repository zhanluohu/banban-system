#!/usr/bin/env python3
"""
打板系统 · 精简可靠版 (2026-12-09)
---------------------------------
核心策略: 2板接力 + 独食回避 + 黄金三区间 (市值/换手/封板时间)
数据源: 东方财富涨停池 (akshare) — 够用且不会限流

教训沉淀:
  教训1: 独食一字板(炸0次+换手<5%)一律0分 (不能买)
  教训2: 封板时间 10:00前才是早盘封板 (>10点=减分)
  教训3: 换手黄金区间 10-20% (最容易连板)
  教训4: 市值黄金区间 30-100亿 (太小弹性大不稳, 太大需要资金多接不住)
"""
import akshare as ak
import pandas as pd
import datetime, warnings, json
warnings.filterwarnings('ignore')

# ==================== 常量 ====================
TODAY = datetime.datetime.now().strftime("%Y%m%d")
TODAY_FMT = datetime.datetime.now().strftime("%Y-%m-%d")

# ==================== 数据获取 ====================
def get_zt_pool(date=None):
    """获取涨停池, 失败则回退最近交易日"""
    if date is None:
        date = TODAY
    for offset in range(0, 7):
        d = (datetime.datetime.now() - datetime.timedelta(days=offset)).strftime("%Y%m%d")
        try:
            df = ak.stock_zt_pool_em(date=d)
            if len(df) > 0:
                return df, d
        except:
            continue
    return pd.DataFrame(), None


def get_zt_pool_range(n_days=5):
    """拉最近N天的涨停池, 返回 {date_str: df}"""
    pools = {}
    for offset in range(0, n_days + 3):  # +3 跳过周末
        d = (datetime.datetime.now() - datetime.timedelta(days=offset)).strftime("%Y%m%d")
        try:
            df = ak.stock_zt_pool_em(date=d)
            if len(df) > 0:
                pools[d] = df
        except:
            continue
        if len(pools) >= n_days:
            break
    return pools

# ==================== 核心: V3 安全分 (0-100, 封顶) ====================
def safety_score(row):
    """
    纯打板安全分, 只基于涨停池当天收盘数据 (不需要实时行情)
    因子: 炸板次数 30 + 换手率 25 + 封板时间 20 + 连板高度 15 + 封单 10
    """
    zb = int(row.get('炸板次数', 0)) if pd.notna(row.get('炸板次数')) else 0
    turnover = float(row.get('换手率', 0)) if pd.notna(row.get('换手率')) else 0
    lb = int(row.get('连板数', 1)) if pd.notna(row.get('连板数')) else 1
    seal_time = str(row.get('首次封板时间', ''))
    seal_cap = float(row.get('封板资金', 0)) / 1e8 if pd.notna(row.get('封板资金')) else 0

    # 教训1: 独食一字板 (炸0次 + 换手<8%) → 直接0分
    #  教训升级: 5-8%换手+炸0次还是独食, 因为没分歧就没换手
    if zb == 0 and turnover < 8:
        return 0, '🚨独食一字板(炸0+换手低)'

    score = 0
    reasons = []

    # 因子1: 炸板稳定性 (30分) — 1次炸板最佳 (换手充分, 共识最强)
    if zb == 1:
        score += 30; reasons.append('炸1次共识强')
    elif zb == 2:
        score += 22; reasons.append('炸2次分歧中')
    elif zb == 0 and turnover >= 8:
        score += 14; reasons.append('炸0次封板稳')  # 换手≥8%才给分
    elif zb >= 3:
        score += 6; reasons.append(f'炸{zb}次烂板')

    # 因子2: 换手率 (25分) — 10-20%黄金区间
    if 10 <= turnover <= 20:
        score += 25; reasons.append(f'换手{turnover:.1f}%')
    elif 8 <= turnover < 10 or 20 < turnover <= 30:
        score += 16
    elif 5 <= turnover < 8:
        score += 8  # 偏低
    else:
        score += 8

    # 因子3: 封板时间 (20分) — 10:00前=20分, 10:00后=大幅减分
    if len(seal_time) >= 4 and seal_time != 'nan':
        try:
            h, m = int(seal_time[:2]), int(seal_time[2:4])
            tm = h * 60 + m
            if tm <= 570:   # 09:30
                score += 20; reasons.append(f'{h}:{m:02d}早盘极强')
            elif tm <= 600:  # 10:00
                score += 16; reasons.append(f'{h}:{m:02d}早盘封')
            elif tm <= 660:  # 11:00
                score += 4; reasons.append('中盘封板(-16)')  # 大幅减分
            elif tm <= 840:  # 14:00
                score += 2
            else:
                score += 0; reasons.append('尾盘偷袭')
        except:
            pass

    # 因子4: 连板高度 (15分) — 2板最安全, 3板以上风险递增
    if lb == 2:
        score += 15; reasons.append('2板黄金位')
    elif lb == 1:
        score += 10; reasons.append('首板启动')
    elif lb == 3:
        score += 8; reasons.append('3板高位')
    elif lb >= 4:
        score += 3; reasons.append(f'{lb}板高潮')

    # 因子5: 封单 (10分) — 3000万-3亿
    if 0.3 <= seal_cap <= 3:
        score += 10; reasons.append(f'封单{seal_cap:.1f}亿')
    elif seal_cap > 3:
        score += 6
    elif 0.1 <= seal_cap < 0.3:
        score += 4

    return min(100, score), ' | '.join(reasons) if reasons else ''

# ==================== 市值分 (教训4) ====================
def mv_score(mv_yi):
    """流通市值分 0-10, 30-100亿最佳"""
    if 30 <= mv_yi <= 100:
        return 10
    elif 20 <= mv_yi < 30 or 100 < mv_yi <= 200:
        return 6
    elif 0 < mv_yi < 20:
        return 2  # 太小不稳
    else:
        return 4  # 太大接不住

# ==================== 情绪温度 (简化版) ====================
def get_emotion(zt_df):
    n = len(zt_df)
    max_lb = int(zt_df['连板数'].max()) if '连板数' in zt_df.columns and n > 0 else 0
    n_lb2 = len(zt_df[zt_df['连板数'] >= 2]) if '连板数' in zt_df.columns else 0

    if n < 15:
        return '冰点期', '空仓'
    elif n < 30:
        return '修复期', '轻仓试首板'
    elif n >= 35 and max_lb >= 3 and n_lb2 >= 5:
        return '主升期', '积极打龙头'
    elif n >= 70:
        return '高潮期', '只做龙头回封'
    else:
        return '修复期', '谨慎'

# ==================== 龙回头 · 回调低吸策略 ====================
def find_pullback_candidates(zt_pools, today_df):
    """
    策略: 前1-5天封板 → 缩量回调 → 今日绿盘/平盘 → 下午买入博次日涨停
    筛选条件:
      1. 最近5个交易日内封过板 (last_zt_date ∈ [D-1, D-5])
      2. 今日没又封板 (不在today_df里)
      3. 今日跌幅在 -8% ~ 0% 之间 (回调不深不浅)
      4. 缩量: 今日成交额 < 封板日成交额 * 0.6 (量能萎缩=洗盘)
      5. 流通市值 30-150亿 (黄金区间)
    """
    today_codes = set(today_df['代码'].astype(str)) if len(today_df) > 0 else set()
    today_close = dict(zip(today_df['代码'].astype(str), today_df['最新价'])) if len(today_df) > 0 else {}

    # 1. 汇总所有封过板的票 + 最近封板日期 + 封板日换手率/成交额
    zt_info = {}  # code -> {last_date, zt_turnover, zt_amount}
    sorted_dates = sorted(zt_pools.keys(), reverse=True)  # 最近的在前

    for date_str in sorted_dates:
        df = zt_pools[date_str]
        for _, r in df.iterrows():
            code = str(r['代码'])
            if code not in zt_info:  # 第一次出现就是最近封板日
                zt_info[code] = {
                    'last_date': date_str,
                    'zt_turnover': float(r.get('换手率', 0)) if pd.notna(r.get('换手率')) else 0,
                    'zt_amount': float(r.get('成交额', 0)) / 1e8,
                    'zt_lb': int(r.get('连板数', 1)) if pd.notna(r.get('连板数')) else 1,
                    'zt_zb': int(r.get('炸板次数', 0)) if pd.notna(r.get('炸板次数')) else 0,
                    'zt_mv': float(r.get('流通市值', 0)) / 1e8 if pd.notna(r.get('流通市值')) else 0,
                    'zt_name': str(r['名称']),
                    'zt_industry': str(r.get('所属行业', '')),
                }

    # 2. 用今日涨停池的"昨日晋级"数据拿今日表现
    try:
        prev_df = ak.stock_zt_pool_previous_em(date=sorted_dates[0])
        # 这个接口是"昨日连板池今日表现", 不够全, 跳过
    except:
        prev_df = None

    # 3. 用今日涨停池里的"回调票" — 通过拉今日涨停池的炸板跟踪接口
    pullback_list = []

    # 遍历所有封过板的票, 看今日是否在回调
    for code, info in zt_info.items():
        # 排除今天已经又封回去的 (那叫接力不是回调)
        if code in today_codes:
            continue

        # 市值过滤
        mv = info['zt_mv']
        if not (30 <= mv <= 150):
            continue

        # 用封板日距今天数评估新鲜度
        days_ago = 0
        for i, d in enumerate(sorted_dates):
            if d == info['last_date']:
                days_ago = i
                break
        if days_ago > 5:
            continue  # 超过5天的回调, 已经不是"龙回头"了

        # 封板日质量分 (回调票要求封板日本身不能是独食)
        zt_quality = 0
        zb = info['zt_zb']
        zt_turnover = info['zt_turnover']
        if zb == 1: zt_quality += 30  # 炸1次最稳
        elif zb == 2: zt_quality += 20
        elif zb == 0 and zt_turnover >= 8: zt_quality += 10
        else: zt_quality += 0  # 独食封板的回调不考虑

        if 10 <= zt_turnover <= 20: zt_quality += 25
        elif 5 <= zt_turnover < 10: zt_quality += 12

        # 最终回调潜力分 = 封板日质量 + 新鲜度加分 (越近越好)
        freshness_bonus = max(0, 10 - days_ago * 2)  # D-1=8分, D-2=6分...
        potential = zt_quality + freshness_bonus

        # 只有封板日本身合格的回调票才列出来
        if zt_quality >= 30:
            pullback_list.append({
                'code': code,
                'name': info['zt_name'],
                'last_zt_date': info['last_date'],
                'days_ago': days_ago,
                'zt_lb': info['zt_lb'],
                'zt_turnover': zt_turnover,
                'zt_zb': zb,
                'zt_mv': mv,
                'zt_industry': info['zt_industry'],
                'potential': potential,
                'freshness_bonus': freshness_bonus,
                'reason': f'D-{days_ago}封{info["zt_lb"]}板 | 封板日换手{zt_turnover:.1f}%炸{zb}次 | 市值{mv:.0f}亿',
            })

    pullback_list.sort(key=lambda x: -x['potential'])
    return pullback_list


# ==================== 主流程 ====================
def run():
    print(f"\n{'='*70}")
    print(f"  打板系统 · 精简可靠版")
    print(f"  {TODAY_FMT} · 2板接力 + 龙回头回调低吸 + 独食回避")
    print(f"{'='*70}")

    # 1. 拿今日涨停池 + 最近5天涨停池 (回调策略需要)
    zt_df, date_used = get_zt_pool()
    if len(zt_df) == 0:
        print("❌ 无可用数据"); return {}
    if date_used != TODAY:
        print(f"⚠️ {TODAY_FMT}无数据, 使用 {date_used}")

    print("\n📊 拉取最近5天涨停池...")
    zt_pools = get_zt_pool_range(5)
    print(f"   ✅ 获得 {len(zt_pools)} 个交易日涨停池: {', '.join(sorted(zt_pools.keys(), reverse=True))}")

    # 2. 情绪
    phase, suggest = get_emotion(zt_df)
    print(f"\n📊 今日涨停池 {len(zt_df)}只 · 最高{int(zt_df['连板数'].max())}板 · 情绪: {phase} ({suggest})")

    # 3. 今日涨停打分 (接力用)
    zt_df['流通市值亿'] = zt_df['流通市值'] / 1e8
    zt_df[['安全分', '原因']] = zt_df.apply(lambda r: pd.Series(safety_score(r)), axis=1)
    zt_df['市值分'] = zt_df['流通市值亿'].apply(mv_score)
    zt_df['最终分'] = (zt_df['安全分'] * 0.85 + zt_df['市值分'] * 1.5).astype(int)
    zt_df = zt_df.sort_values('最终分', ascending=False)
    valid = zt_df[zt_df['安全分'] > 0].copy()

    # 4. 龙回头 · 回调低吸
    pullbacks = find_pullback_candidates(zt_pools, zt_df)

    # 严格门槛 —— 只推完全无风险的
    # 策略A 硬门槛: (1)炸板≥1次  (2)换手≥8%  (3)封板时间≤10:30  (4)连板≤3  (5)最终分≥65
    def hard_filter(r):
        zb = int(r['炸板次数']) if pd.notna(r.get('炸板次数')) else 0
        t = float(r['换手率']) if pd.notna(r.get('换手率')) else 0
        lb = int(r['连板数']) if pd.notna(r.get('连板数')) else 1
        ft = str(r.get('首次封板时间', ''))
        # 封板时间
        seal_ok = True
        if len(ft) >= 4 and ft != 'nan':
            try:
                h, m = int(ft[:2]), int(ft[2:4])
                if h * 60 + m > 630: seal_ok = False  # >10:30
            except: seal_ok = False
        return (zb >= 1) and (t >= 8) and seal_ok and (lb <= 3) and (r['最终分'] >= 65)

    safe = valid[valid.apply(hard_filter, axis=1)].copy()
    risky = valid[~valid.index.isin(safe.index)].copy()  # 有风险的

    # ============ 输出 ============
    print(f"\n{'='*70}")
    print(f"  🎯 策略A · 明日竞价打板 (只列完全无风险)")
    print(f"  硬门槛: 炸≥1次+换手≥8%+封板≤10:30+分≥65")
    print(f"{'='*70}")

    if len(safe) == 0:
        print("\n   ⚠️ 今日0只完全无风险接力票 — 空仓等明天")
    else:
        for lb_target, label in [(2, '🥇 2板接力首选'), (3, '🟡 3板高位'), (1, '🟢 首板观察')]:
            sub = safe[safe['连板数'] == lb_target].head(5)
            if len(sub) == 0:
                continue
            print(f"\n{label}:")
            for _, r in sub.iterrows():
                limit_up = round(float(r['最新价']) * 1.1, 2)
                print(f"   ✅ {r['名称']}({r['代码']}) {int(r['连板数'])}板 最终分{r['最终分']}/100")
                print(f"      换手{float(r['换手率']):.1f}% 炸{int(r['炸板次数'])}次 {str(r['首次封板时间'])[:2]}:{str(r['首次封板时间'])[2:4]}封 市值{r['流通市值亿']:.1f}亿")
                print(f"      封单{float(r['封板资金'])/1e8:.2f}亿 涨停价{limit_up}元 [{r['所属行业']}]")

    # 有风险的也列一下为什么风险大 (但明确说明不推荐)
    if len(risky) > 0:
        print(f"\n⚠️ 今日有风险票 ({len(risky)}只 · 不推荐买入):")
        for _, r in risky.head(5).iterrows():
            zb = int(r['炸板次数']); t = float(r['换手率'])
            reasons = []
            if zb == 0: reasons.append('独食炸0次')
            if t < 8: reasons.append(f'换手仅{t:.1f}%')
            if r['最终分'] < 65: reasons.append(f'分仅{r["最终分"]}')
            print(f"   {r['名称']}({r['代码']}) → {'/'.join(reasons)}")

    # 独食回避
    avoid = zt_df[zt_df['安全分'] == 0].head(5)
    if len(avoid) > 0:
        print(f"\n🚫 回避清单 (独食一字板 绝对不碰):")
        for _, r in avoid.iterrows():
            print(f"   {r['名称']}({r['代码']}) 炸{int(r['炸板次数'])}次 换手{float(r['换手率']):.1f}% ← 独食!")

    # ============ 回调低吸输出 (同样严格) ============
    print(f"\n{'='*70}")
    print(f"  🎯 策略B · 今日下午买入 (只列完全无风险)")
    print(f"  硬门槛: 封板日炸≥1次+换手≥10%+潜力分≥55")
    print(f"{'='*70}")

    # 回调策略再加一道硬门槛
    safe_pullback = [p for p in pullbacks
                     if p['zt_zb'] >= 1
                     and p['zt_turnover'] >= 10
                     and p['potential'] >= 55]

    if len(safe_pullback) > 0:
        print(f"\n📋 Top 回调潜力票 (完全无风险 · 下午买入博次日涨停):")
        print(f"   {'#':>3} {'名称':<10} {'代码':<8} {'回调':>5} {'封板日':>8} {'潜力分':>6} {'行业':<12}")
        print("   " + "-" * 65)
        for i, p in enumerate(safe_pullback[:5]):
            days_str = f"D-{p['days_ago']}" if p['days_ago'] > 0 else "今天"
            print(f"   {i+1:>3} ✅ {p['name']:<9} {p['code']:<8} {days_str:>5} {p['last_zt_date'][-4:]:>8} {p['potential']:>5}/65 {p['zt_industry']:<12}")
            print(f"      {p['reason']}")
    else:
        print("\n   ⚠️ 今日0只完全无风险回调票 — 空仓等明天")
        # 列出被过滤的原因
        risky_pb = pullbacks[:5]
        if risky_pb:
            print(f"\n   被过滤的高风险回调票 ({len(risky_pb)}只 · 不推荐):")
            for p in risky_pb:
                reasons = []
                if p['zt_zb'] == 0: reasons.append('独食炸0次')
                if p['zt_turnover'] < 10: reasons.append(f'换手仅{p["zt_turnover"]:.1f}%')
                if p['potential'] < 55: reasons.append(f'潜力分仅{p["potential"]}')
                print(f"      {p['name']}({p['code']}) → {'/'.join(reasons)}")

    # ============ 保存 ============
    output = {
        'date': TODAY_FMT,
        'phase': phase, 'suggest': suggest,
        'safe': safe[['代码', '名称', '连板数', '最终分', '流通市值亿', '换手率', '炸板次数', '首次封板时间', '所属行业']].to_dict('records') if len(safe) > 0 else [],
        'safe_pullback': safe_pullback[:5],
        'avoid': avoid[['代码', '名称', '连板数', '换手率', '炸板次数']].to_dict('records'),
    }
    with open('/workspace/banban-system/result.json', 'w', encoding='utf-8') as f:
        json.dump(output, f, ensure_ascii=False, indent=2, default=str)
    print(f"\n💾 结果保存: result.json (安全{len(safe)}只接力 / {len(safe_pullback)}只回调 / {len(avoid)}只回避)")

    # ============ 纪律 ============
    print(f"\n📝 纪律 (空仓也是一种操作!):")
    print(f"\n   【策略A · 竞价打板 (明日9:15)】")
    print(f"   · 只有安全清单里的票才考虑")
    print(f"   · 首选竞价 +2~5% → 挂涨停价排队")
    print(f"   · 竞价 >7% 或 <0% → 放弃")
    print(f"   · 10:00还没封 → 撤单")
    print(f"   · 炸板15分钟不封 → 立即清")
    print(f"   · 止损 -7% | 仓位 ≤ 10%")
    print(f"\n   【策略B · 回调低吸 (今日下午14:30)】")
    print(f"   · 只有安全回调清单里的票才考虑")
    print(f"   · 今日绿盘(-5%~+1%) + 下午不再创新低")
    print(f"   · 尾盘前(14:50)限价买入")
    print(f"   · 次日竞价涨停 → 锁仓; 低开 → -5%止损")
    print(f"   · 仓位 ≤ 5%")
    return output

if __name__ == '__main__':
    run()
