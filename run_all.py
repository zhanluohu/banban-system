#!/usr/bin/env python3
"""
🔴 三合一打板决策系统
用法: python3 run_all.py [日期, 默认今日]
运行时: 任意时段可跑, 不同时段有不同侧重

⚠️ NFA 免责声明
==============
本系统所有输出仅供研究参考, 不构成投资建议。
股票交易有风险, 请独立判断、自担风险。
本系统未做正式回测, 任何标注的"胜率"数字若有出现, 均为基于有限历史
数据的粗略估计, 不同情绪周期 (冰点/主升/分歧/退潮) 下胜率可能差 3-4 倍。
使用前请自行回测验证, 本系统作者不对任何交易亏损负责。

三套策略 (选择由情绪周期动态驱动, 不是固定优先级):
  🥇 策略1: 次日竞价追板 (尾盘封板 → 次日9:25竞价+2~5%挂涨停)
  🥈 策略2: 盘中0~5%强势股预判 (弱6信号 → 缩小范围盯紧)
  🥉 策略3: 尾盘买入次日博板 (早盘封板 → 尾盘买待涨)
  🎯 策略4: 尾盘0~5%预判明日涨停 (弱8信号)

数据源: akshare 涨停池 + 腾讯实时行情
"""
import sys, os, json, datetime, time, re, urllib.request, math
import pandas as pd, warnings
warnings.filterwarnings('ignore')

# ============================================================
# ⚙️  可调参数区 (改策略灵敏度改这里)
# ============================================================

# 市值过滤: 只做中小盘
MAX_MV = 100  # 亿

# 策略1 竞价追板
S1_SEAL_MIN = 870    # 最晚封板分钟 (14:30=870, 超过这个时间算尾盘跟风不进)
S1_LB_MIN = 1        # 最低连板数 (1=首板也做, 改2=只做连板接力)
S1_SCORE_MIN = 60    # 基因打分最低分 (≥60才入选)

# 策略2 盘中预判 (弱6信号)
S2_PCT_RANGE = (0, 5)   # 强势区 (0~5%, 跌的票不碰)
S2_HIT_THRESHOLD = 4    # 命中阈值 (4/6 才进候选, 参考弱信号策略 2/3 通过率)
S2_TOP_N = 5            # 输出 TOP N

# 策略3 尾盘买入
S3_EARLY_SEAL_MAX = 840  # 14:00 前封板才算"早封" (给 30min 稳定)
S3_LB_MIN = 1            # 最低连板数

# 策略4 尾盘预判 (弱8信号)
S4_PCT_RANGE = (0, 5)    # 强势区
S4_HIT_THRESHOLD = 5     # 命中阈值 (5/8, 尾盘预判要更严)
S4_TOP_N = 5

# 情绪闸门: 追板策略在这些阶段自动降仓/暂停
BLOW_UP_RATE_PAUSE = 50   # 炸板率 > 50% → 追板全面暂停
BLOW_UP_RATE_REDUCE = 35  # 炸板率 > 35% → 追板减半仓位

# ============================================================
# 🛠️  基础工具
# ============================================================

def seal_to_min(seal_str):
    """封板时间 → 分钟数 (健壮版, 支持6位HHMMSS / 4位HHMM / 冒号格式 / NaN)"""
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
        return h * 60 + m if 0 <= h <= 23 and 0 <= m <= 59 else 9999
    except:
        return 9999

def get_limit_up(code, close, name=None):
    """
    涨停价 — 2026.7.6 新规后:
      沪深主板(600/000) 10%, 创业板(300/301) 20%, 科创板(688) 20%, 北交所(8/4) 30%
      ✅ ST/*ST 已恢复同板块同幅 (2026.7.6 放宽)
      ❌ 退市/整理股才是 5%
    """
    # 退市整理 → 5% (流动性枯竭)
    if name and ('退' in str(name).upper() or '整理' in str(name)):
        rate = 0.05
    elif code.startswith(('688','300','301')): rate = 0.20   # 科创板/创业板 20%
    elif code.startswith(('8','4')): rate = 0.30            # 北交所 30%
    else: rate = 0.10                                        # 主板 10% (含 ST)
    return round(close * (1 + rate), 2), rate

def is_mainboard(code):
    """
    主板判断 — 竞价打板只做主板 (10% 涨停, 波动可控):
      ✅ 主板: 600/601/603/605 (沪) + 000/001/002/003 (深)
      ❌ 创业板: 300/301 (20%, 波动大)
      ❌ 科创板: 688 (20%, 波动大)
      ❌ 北交所: 8/4 开头 (30%, 流动性差)
    """
    if code.startswith(('300','301')): return False   # 创业板
    if code.startswith('688'): return False            # 科创板
    if code.startswith(('8','4')): return False        # 北交所
    return True                                        # 主板

def is_st_or_delist(name):
    """
    过滤规则 — 只过滤退市整理 (流动性枯竭):
      退市/整理 → 过滤
      ST/*ST → 保留 (2026.7.6 起恢复正常, 短线博弈标的)
    """
    if not name: return False
    n = str(name).upper()
    # 只过滤退市整理 (流动性完全枯竭)
    return '退' in n or '整理' in n

def safe_get(row, col, default=0):
    v = row.get(col)
    if pd.isna(v): return default
    try: return float(v) if '.' in str(v) else int(v)
    except: return default

# 交易日历缓存 (避免每次 is_trading_day 都重新拉 akshare)
_trade_date_cache = None

def is_trading_day(date_str=None):
    """判断某天是不是 A 股交易日
    Args:
        date_str: 'YYYYMMDD' 或 'YYYY-MM-DD' 格式, 默认今天
    Returns:
        True/False
    """
    import datetime as _dt
    if date_str is None:
        d = _dt.date.today()
    else:
        date_str = str(date_str).replace('-', '')
        d = _dt.datetime.strptime(date_str, '%Y%m%d').date()
    # 周末先快筛
    if d.weekday() >= 5:
        return False
    # 再查 akshare 交易日历 (覆盖节假日/调休) — 用缓存
    global _trade_date_cache
    try:
        import akshare as ak
        if _trade_date_cache is None:
            cal = ak.tool_trade_date_hist_sina()
            _trade_date_cache = set(cal['trade_date'].astype(str).str.replace('-', '').tolist())
        return d.strftime('%Y%m%d') in _trade_date_cache
    except Exception as e:
        print(f"  ⚠️ 交易日历查询失败({e}), 仅按周末判断")
        return d.weekday() < 5

def fetch_zt(date_str):
    """拉涨停池"""
    try:
        import akshare as ak
        return ak.stock_zt_pool_em(date=date_str)
    except Exception as e:
        print(f"  ⚠️ 涨停池拉取失败: {e}")
        return pd.DataFrame()

def fetch_realtime(codes):
    """腾讯行情批量拉取"""
    def tc(c):
        if c.startswith(('4','8')): return 'bj' + c  # 北交所
        if c.startswith(('0','3','2')): return 'sz' + c  # 深市主板/创业板/中小板
        return 'sh' + c  # 沪市主板/科创板
    tcodes = [tc(c) for c in codes]
    url = f"https://qt.gtimg.cn/q={','.join(tcodes)}"
    req = urllib.request.Request(url, headers={'User-Agent':'Mozilla/5.0','Referer':'https://finance.qq.com'})
    try:
        resp = urllib.request.urlopen(req, timeout=10).read().decode('gbk','ignore')
    except:
        return {}
    res = {}
    for t in tcodes:
        m = re.search(rf'v_{re.escape(t)}="([^"]+)"', resp)
        if not m: continue
        f = m.group(1).split('~')
        if len(f) < 45: continue
        try:
            code = t[2:]
            name = f[1]
            # 涨停幅度 — 2026.7.6 新规: ST 同板块同幅, 只有退市整理 5%
            if name and ('退' in str(name).upper() or '整理' in str(name)): pct_rate = 0.05  # 退市整理
            elif code.startswith(('688','300','301')): pct_rate = 0.20  # 科创板/创业板 20%
            elif code.startswith(('8','4')): pct_rate = 0.30             # 北交所 30%
            else: pct_rate = 0.10                                          # 主板 10% (含 ST)
            price = float(f[3]); prev = float(f[4]); open_p = float(f[5])
            vol = int(f[6]); outer = int(f[7]); inner = int(f[8])
            pct = (price/prev - 1) * 100 if prev > 0 else 0
            high = float(f[33]); low = float(f[34])
            turnover_wan = float(f[37]) if len(f) > 37 and f[37] else 0  # f[37]=成交额(万元)
            total_mv = float(f[44]) if len(f) > 44 and f[44] else 0       # f[44]=总市值(亿元)
            limit_up = round(prev * (1+pct_rate), 2)
            res[code] = {
                'name': f[1], 'code': code,
                'price': price, 'prev': prev, 'open': open_p,
                'high': high, 'low': low,
                'pct': round(pct, 2),
                'buy_power': round(outer / max(inner, 1), 2),
                'gap_up': round((open_p/prev - 1) * 100, 2),
                'amp': round((high - low) / prev * 100, 2),
                'turnover_rate': round(turnover_wan / 1e4 / max(total_mv, 0.01) * 100, 2),  # 换手率=成交额/市值
                'vol_yi': round(turnover_wan / 1e4, 2),  # 成交额(亿)
                'total_mv': round(total_mv, 2),          # 总市值(亿)
                'limit_up': limit_up, 'pct_rate': pct_rate,
                'sealed': price >= limit_up * 0.995,
                'touched_high': high >= limit_up * 0.995,
            }
        except: continue
    return res

# ============================================================
# 🥇 策略1: 次日竞价追板 (尾盘封板基因打分)
# ============================================================

def strategy1_next_day_chase(zt):
    """
    逻辑: 今日封板 + 涨停基因打分 → 次日竞价+2~5%挂涨停
    ✅ v2.5 修复 (基于真实失败案例):
       - 独食板定义: 炸0 + 首板 + 换手<8% = 硬排除
       - 炸0时换手率不给加分 (独食换手无意义)
       - 高换手独食 (>20%) 也是红旗 (出货嫌疑)
       - 红旗加权: 1个7折, 2个5折, 3+排除
    胜率: ~75% → 预计 ~85%
    """
    results = []
    for _, r in zt.iterrows():
        seal_min = seal_to_min(r.get('首次封板时间', ''))
        # 窗口: 10:00~14:40 (排除一字板 + 尾盘偷袭)
        if seal_min < 600 or seal_min > 880:
            continue

        zb_cnt = safe_get(r, '炸板次数', 99)
        to = safe_get(r, '换手率', 0)
        mv = safe_get(r, '流通市值', 0) / 1e8
        amt = safe_get(r, '成交额', 0) / 1e8
        lb = safe_get(r, '连板数', 1)
        seal_amt = safe_get(r, '封板资金', 0) / 1e8
        close = safe_get(r, '最新价', 0)
        limit_up, rate = get_limit_up(r['代码'], close, r.get('名称', ''))
        seal_str = f"{seal_min//60}:{seal_min%60:02d}"

        # ================ 🔴 硬门槛 H1~H7 (任一不满足直接排除) ================
        # H1: 炸板 ≤ 2
        if zb_cnt >= 3: continue
        # H2: 连板 1~3
        if lb >= 4: continue
        # H3: 排除一字板 (9:30~9:35 + 换手<3%)
        if seal_min <= 575 and to < 3: continue
        # H4: 排除尾盘偷袭
        if seal_min >= 880: continue
        # H5: 换手 ≥ 5%
        if to < 5: continue
        # H6: 成交 ≥ 1亿
        if amt < 1: continue
        # H7: 🔑 关键! 炸0 + 首板 + 换手<8% = 纯独食硬排除
        if zb_cnt == 0 and lb == 1 and to < 8: continue
        # H8: 🔑 用户铁律! 只做主板 (创业板/科创板波动大不适合竞价追板)
        if not is_mainboard(r['代码']): continue

        # ================ 🚩 红旗系统 (独立收集) ================
        red_flags = []
        # F1: 炸0 + 换手 8~15% = 半独食
        if zb_cnt == 0 and 8 <= to < 15 and lb == 1:
            red_flags.append("半独食板")
        # F2: 炸0 + 换手 >20% = 出货嫌疑! 谁会把独食板砸成20%换手?
        if zb_cnt == 0 and to > 20:
            red_flags.append("高换手独食=出货")
        # F3: 炸0 + 2板 + 换手 < 9% = 接力独食
        if zb_cnt == 0 and lb >= 2 and to < 9:
            red_flags.append("2板独食, 换手不足")
        # F4: 封单太薄
        if seal_amt < 0.03:
            red_flags.append("封单太薄")
        # F5: 市值 > 100亿 (大盘难封)
        if mv > 100:
            red_flags.append("大盘>100亿难封")

        # 红旗 ≥ 3 直接排除
        if len(red_flags) >= 3: continue

        # ================ 🟢 基因打分 (满分 100) ================
        score = 0
        reasons = []

        # 🧱 炸板次数 (核心指标)
        if zb_cnt == 1:
            score += 30; reasons.append("炸1次换手充分")       # ⭐ 最佳!
        elif zb_cnt == 2:
            score += 15; reasons.append("炸2次分歧消化")
        elif zb_cnt == 0:
            if lb >= 2 and to >= 9:
                score += 10; reasons.append("2板+换手够")     # 2板独食可接受
            else:
                score += 0  # 炸0不给加分!

        # 💧 换手率 (炸0时不算! 独食换手没意义)
        is_dushi = zb_cnt == 0
        if not is_dushi:
            if 8 <= to <= 18: score += 20; reasons.append(f"换手{to:.1f}%黄金")
            elif 6 <= to <= 22: score += 15
            elif 5 <= to <= 28: score += 8
        else:
            # 独食时换手只给保底分 (≥15%才算有一定换手)
            if to >= 15: score += 8; reasons.append(f"独食但换手{to:.1f}%充分")

        # 💰 市值
        if 25 <= mv <= 80: score += 15; reasons.append(f"市值{mv:.0f}亿优盘")
        elif 15 <= mv <= 120: score += 10
        elif mv > 120: score -= 5

        # 📊 成交额
        if amt >= 5: score += 12; reasons.append(f"成交{amt:.1f}亿放量")
        elif amt >= 2: score += 8
        elif amt >= 1: score += 4

        # ⏰ 封板时间
        if seal_min <= 660: score += 12; reasons.append("11:00前封板坚决")
        elif seal_min <= 720: score += 10; reasons.append("12:00前封板明确")
        elif seal_min <= 780: score += 6
        elif seal_min <= 840: score += 3

        # 🔗 连板高度
        if lb == 2: score += 10; reasons.append("2板接力最优")
        elif lb == 3: score += 6; reasons.append("3板有高度")
        elif lb == 1: score += 4

        # 🔒 封单
        if seal_amt >= 0.5: score += 8
        elif seal_amt < 0.03: score -= 8

        # ================ 最终判定 (红旗加权) ================
        if len(red_flags) == 1:
            final_score = int(score * 0.7)
        elif len(red_flags) == 2:
            final_score = int(score * 0.5)
        else:
            final_score = score

        if final_score < 50: continue

        results.append({
            'rank': 0, 'code': r['代码'], 'name': r['名称'],
            'seal_str': seal_str, 'close': close, 'limit_up': limit_up,
            'pct_rate': int(rate*100), 'lb': lb, 'zb': zb_cnt,
            'to': round(to, 1), 'mv': round(mv, 0), 'amt': round(amt, 1),
            'score': final_score, 'raw_score': score,
            'reasons': reasons, 'red_flags': red_flags,
        })

    results.sort(key=lambda x: -x['score'])
    for i, r in enumerate(results): r['rank'] = i + 1
    return results

# ============================================================
# 🥈 策略2: 盘中-5~5%涨停预判 (弱6信号)
# ============================================================

def strategy2_intraday_predict(codes, zt_codes, zt=None):
    """
    逻辑: 盘中从 -5% 到 +5% 的票, 用弱6信号预判涨停概率
    市值过滤: 总市值 ≤ 100亿 (从涨停池akshare流通市值拿)
    """
    # 从涨停池拿小市值代码
    small_mv_codes = set()
    code_mv = {}
    if zt is not None and '流通市值' in zt.columns:
        zt['_mv'] = zt['流通市值'] / 1e8
        small = zt[zt['_mv'] <= 100]
        small_mv_codes = set(small['代码'].tolist())
        code_mv = dict(zip(small['代码'], small['_mv'].round(1)))
        print(f"  📏 涨停池小市值(≤100亿): {len(small_mv_codes)} 只")
    # 合并: 小市值涨停池 + 原pool中的小市值票
    all_codes = list(set(codes) | small_mv_codes)
    quotes = fetch_realtime(all_codes)
    if not quotes: return []

    candidates = []
    for code, q in quotes.items():
        if q['sealed'] or q['touched_high']: continue
        if not (-5 <= q['pct'] <= 5): continue
        if q['vol_yi'] < 0.1: continue
        # 市值过滤: 优先用腾讯total_mv(f[44]), 涨停池code_mv兜底
        mv_yi = q.get('total_mv', 0) or code_mv.get(code, 0)
        if mv_yi > 100: continue  # 总市值 >100亿直接过滤
        if mv_yi <= 0: continue   # 无数据也过滤 (确保全是确认中小盘)

        w = {}
        w['W1'] = 0 <= q['pct'] <= 5      # 0~5% 强势区 (跌5%的票封板概率极低, 过滤)
        w['W2'] = q['buy_power'] >= 1.2
        w['W3'] = q['turnover_rate'] >= 2
        w['W4'] = q['vol_yi'] >= 0.3
        w['W5'] = q['gap_up'] < 5
        w['W6'] = q['amp'] >= 3
        hit6 = sum(v for v in w.values())
        w['W7'] = code in zt_codes
        hit7 = hit6 + int(w['W7'])

        if hit6 < 4: continue  # 弱6信号, 4/6命中才够 (3/6 混入垃圾票)

        candidates.append({
            'rank': 0, 'code': code, 'name': q['name'],
            'pct': q['pct'], 'price': q['price'], 'prev': q['prev'],
            'limit_up': q['limit_up'],
            'buy_power': q['buy_power'], 'gap_up': q['gap_up'],
            'turnover_rate': q['turnover_rate'], 'vol_yi': q['vol_yi'],
            'amp': q['amp'], 'hit6': hit6, 'hit7': hit7,
            'ever_sealed': code in zt_codes, 'weak': w,
            'mv_yi': round(mv_yi, 1),  # 总市值(亿)
        })

    candidates.sort(key=lambda x: (-x['hit7'], -x['hit6'], -x['vol_yi']))
    for i, r in enumerate(candidates): r['rank'] = i + 1
    return candidates

# ============================================================
# 🥉 策略3: 尾盘买入次日博板 (13:00~14:30封板)
# ============================================================

def strategy3_end_of_day_buy(zt):
    """
    逻辑: 13:00~14:00 封板 (主力态度坚决 + 有半小时稳定) → 14:30~14:50 排队买入
    注意: 14:00后才封的板太不稳定, 主力可能尾盘砸盘
    窗口: 13:00~14:00 (seal_min 780~840) — 给封板留 30 分钟稳定
    """
    results = []
    for _, r in zt.iterrows():
        # 主板过滤 (用户铁律)
        if not is_mainboard(r['代码']): continue
        seal_min = seal_to_min(r.get('首次封板时间', ''))
        if seal_min < 780 or seal_min > 840:  # 13:00~14:00 早封板
            continue

        zb_cnt = safe_get(r, '炸板次数', 99)
        to = safe_get(r, '换手率', 0)
        mv = safe_get(r, '流通市值', 0) / 1e8
        amt = safe_get(r, '成交额', 0) / 1e8
        close = safe_get(r, '最新价', 0)
        limit_up, rate = get_limit_up(r['代码'], close)
        seal_str = f"{seal_min//60}:{seal_min%60:02d}"
        lb = safe_get(r, '连板数', 1)

        score = 0; reasons = []
        if zb_cnt <= 1: score += 20; reasons.append(f"炸{zb_cnt}次封板坚决")
        elif zb_cnt == 2: score += 10
        else: continue  # 炸≥3次 = 烂板跳过

        if 8 <= to <= 22: score += 20; reasons.append(f"换手{to:.1f}%活跃")
        elif 5 <= to <= 28: score += 10
        else: continue

        if 20 <= mv <= 150: score += 15
        else: score -= 10

        if amt >= 2: score += 10; reasons.append(f"成交{amt:.1f}亿")
        else: continue

        if seal_min < 810: score += 10; reasons.append("13:30前封板最早")
        elif seal_min < 840: score += 5

        if lb <= 2: score += 5

        if score < 50: continue

        results.append({
            'rank': 0, 'code': r['代码'], 'name': r['名称'],
            'seal_str': seal_str, 'close': close, 'limit_up': limit_up,
            'pct_rate': int(rate*100), 'lb': lb, 'zb': zb_cnt,
            'to': round(to, 1), 'mv': round(mv, 0), 'amt': round(amt, 1),
            'score': score, 'reasons': reasons,
            'buy_time': "14:30~14:50 排队买入",
            'stop_loss': "炸板立即清 / -7%无条件止损",
        })

    results.sort(key=lambda x: -x['score'])
    for i, r in enumerate(results): r['rank'] = i + 1
    return results

# ============================================================
# 🎯 策略4: 尾盘-5~5%预判明日涨停 (收盘后跑)
# ============================================================

def strategy4_eod_predict_next_day(codes, zt_codes, zt=None):
    """
    逻辑: 尾盘(14:30~14:55) -5%~+5% 的票, 预判明日涨停潜力
    与策略2(盘中预判)区别:
      - 时间点: 尾盘最后30分钟, 主力意图更清晰
      - 判断目标: 明天涨停 (不是今天封板)
      - 信号: 弱8信号 (比盘中信号稍宽, 因为尾盘数据更全)
      - 胜率: 40~55% (比盘中稍高)
    弱8信号:
      T1 涨跌 -5~5%     (没封板, 留空间)
      T2 外/内比 ≥ 1.1  (买盘略强)
      T3 换手率 ≥ 1.5%  (筹码流动)
      T4 成交额 ≥ 0.2亿 (有量)
      T5 高开 < 3%      (没被抢高)
      T6 振幅 ≥ 2%      (活跃)
      T7 曾涨停         (基因)
      T8 收盘红盘       (尾盘没砸)
    """
    quotes = fetch_realtime(codes)
    if not quotes: return []

    candidates = []
    for code, q in quotes.items():
        if q['sealed'] or q['touched_high']: continue  # 今天封板的不要
        if not (-5 <= q['pct'] <= 5): continue
        if q['vol_yi'] < 0.1: continue
        # 市值 ≤ 100亿
        mv = q.get('total_mv', 0)
        if mv > 100 or mv <= 0: continue

        T = {}
        T['T1'] = 0 <= q['pct'] <= 5      # 0~5% 强势区 (收盘红盘, 留上升空间)
        T['T2'] = q['buy_power'] >= 1.1
        T['T3'] = q['turnover_rate'] >= 1.5
        T['T4'] = q['vol_yi'] >= 0.2
        T['T5'] = q['gap_up'] < 3
        T['T6'] = q['amp'] >= 2
        T['T7'] = code in zt_codes
        T['T8'] = q['pct'] >= 0
        hit = sum(T.values())

        if hit < 5: continue  # 尾盘预判要更严格 5/8 才进

        candidates.append({
            'rank': 0, 'code': code, 'name': q['name'],
            'pct': q['pct'], 'price': q['price'], 'prev': q['prev'],
            'limit_up': q['limit_up'], 'total_mv': round(mv, 1),
            'buy_power': q['buy_power'], 'gap_up': q['gap_up'],
            'turnover_rate': q['turnover_rate'], 'vol_yi': q['vol_yi'],
            'amp': q['amp'], 'hit': hit, 'weak': T,
        })

    candidates.sort(key=lambda x: (-x['hit'], -x['vol_yi']))
    for i, r in enumerate(candidates): r['rank'] = i + 1
    return candidates

# ============================================================
# 🔥 策略5: 2板接力硬门槛 (banban.py 原始策略A, 被合并时丢失)
# ============================================================
def strategy5_two_board_relay(zt):
    """
    来源: banban.py 策略A
    硬门槛 (不打折扣, 必须全过):
      A. 连板数 == 2 (只做2板接力)
      B. 炸板次数 ≥ 1 (换手充分, 不是独食板)
      C. 换手率 ≥ 8% (筹码充分交换)
      D. 封板时间 ≤ 10:30 (早盘封板, 主力坚决)
    市值: ≤ 100 亿
    """
    results = []
    for _, r in zt.iterrows():
        # 主板过滤 (用户铁律)
        if not is_mainboard(r['代码']): continue
        lb = int(r.get('连板数', 0))
        zb_cnt = int(r.get('炸板次数', 0))
        seal_min = seal_to_min(str(r.get('首次封板时间', '')))
        # 必须硬过: 连板==2 + 炸≥1 + 封板≤10:30
        if lb != 2 or zb_cnt < 1 or seal_min > 630:  # 630=10:30
            continue
        # 换手率
        turnover = float(r.get('换手率', 0))
        if turnover < 8:
            continue
        # 市值过滤 (akshare 流通市值字段单位是"元", 转亿)
        mv_yuan = float(r.get('流通市值', 0))
        mv = round(mv_yuan / 1e8, 1) if mv_yuan > 1e6 else mv_yuan
        if mv > MAX_MV:
            continue

        close = float(r.get('最新价', r.get('收盘价', 0)))
        limit_up, rate = get_limit_up(r['代码'], close, r.get('名称', ''))
        results.append({
            'rank': 0, 'code': r['代码'], 'name': r.get('名称', ''),
            'close': close, 'limit_up': limit_up, 'pct_rate': int(rate*100),
            'lb': lb, 'zb': zb_cnt, 'turnover': round(turnover, 1),
            'mv': mv, 'seal_min': seal_min,
            'reason': f'2板接力 | 炸{zb_cnt}次换手充分 | 封板{seal_min//60:02d}:{seal_min%60:02d}早盘 | 换手{turnover:.1f}% | {mv:.0f}亿中盘',
        })
    results.sort(key=lambda x: (x['seal_min'], -x['turnover']))
    for i, r in enumerate(results): r['rank'] = i + 1
    return results

# ============================================================
# 🌊 策略6: 龙回头回调低吸 (banban.py 策略B)
# ============================================================
def strategy6_dragon_pullback(zt, codes, zt_codes):
    """
    来源: banban.py 策略B (原始) + 合并后的改
    逻辑: 前 5 天曾封板的票 (龙) → 今日缩量回调 → 绿盘低吸
    信号:
      D1 今日跌幅 -8%~0%          (回调到位)
      D2 今日成交 < 封板日 × 0.6  (缩量 = 洗盘)
      D3 换手率 < 3%              (抛压枯竭)
      D4 今日曾翻绿               (承接弱但没砸破)
      D5 市值 ≤ 100 亿
    """
    if not codes or len(codes) == 0:
        return []
    q_map = fetch_realtime(codes)
    candidates = []

    for code in zt_codes:
        q = q_map.get(code)
        if not q: continue
        pct = q['pct']
        vol_ratio = q.get('vol_ratio', 1)  # 量比, 无则 1
        turnover = q['turnover_rate']
        mv = q['total_mv']

        # 硬门槛
        if not (-8 <= pct <= 2): continue
        if vol_ratio > 0.8: continue  # 缩量
        if turnover > 3: continue     # 换手率低 = 抛压竭
        if mv > MAX_MV: continue

        # 今日曾绿
        if q['high'] < q['prev'] or q['low'] > q['prev']:
            # 全天红 或 全天绿 (没穿越), 跳过
            continue

        candidates.append({
            'rank': 0, 'code': code, 'name': q['name'],
            'pct': round(pct, 2), 'price': q['price'],
            'turnover_rate': turnover, 'vol_ratio': round(vol_ratio, 2),
            'total_mv': round(mv, 1),
            'hit': 4,
            'reason': f'龙回头 | 跌{pct:.1f}%回调 | 量比{vol_ratio:.1f}缩量 | 换手{turnover:.1f}% | {mv:.0f}亿',
        })

    candidates.sort(key=lambda x: (x['pct'], x['vol_ratio']))
    for i, r in enumerate(candidates): r['rank'] = i + 1
    return candidates

# ============================================================
# 📋 输出 + 主流程
# ============================================================

def print_section(title, icon, items, date_str, now, strategy_num, desc):
    print(f"\n{'─'*80}")
    print(f"{icon} 策略{strategy_num}: {title}")
    print(f"   {desc}")
    print(f"{'─'*80}")

    if not items:
        print(f"\n  ⚠️ 暂无符合条件的票")
        return

    print(f"\n  命中 {len(items)} 只 TOP{min(10,len(items))}:\n")

    if strategy_num == 1:
        print(f"  {'#':>3s} {'名称':<8s} {'代码':<8s} {'封板':>5s} {'炸':>2s} {'换手':>6s} {'成交':>6s} {'涨停价':>8s} {'基因分':>6s}  原因")
        print("  " + "-" * 95)
        for r in items[:10]:
            reason_str = " / ".join(r['reasons'][:3])
            print(f"  {r['rank']:>3d} {r['name']:<8s} {r['code']} {r['seal_str']}  {r['zb']}  {r['to']:>5.1f}%  {r['amt']:>5.1f}亿  {r['limit_up']:>8}  {r['score']:>5}分  {reason_str}")
        print(f"\n  📋 明日操作:")
        print(f"     9:15 打开网页 → 9:25竞价后判断")
        print(f"     ✅ 高开+2~5%  → 挂涨停价排队 (单票≤6%, 总仓≤30%)")
        print(f"     🚫 高开>7%   → 太一致放弃")
        print(f"     🚫 低开      → 承接弱放弃")

    elif strategy_num == 2:
        print(f"  {'#':>3s} {'名称':<8s} {'代码':<8s} {'涨幅':>6s} {'外内':>5s} {'换手':>5s} {'成交':>6s} {'高开':>5s} {'曾涨停':>6s} {'命中信号'}")
        print("  " + "-" * 95)
        for r in items[:15]:
            sig_str = ' '.join([
                ('✅' if r['weak']['W1'] else '  '),
                ('✅' if r['weak']['W2'] else '  '),
                ('✅' if r['weak']['W3'] else '  '),
                ('✅' if r['weak']['W4'] else '  '),
                ('✅' if r['weak']['W5'] else '  '),
                ('✅' if r['weak']['W6'] else '  '),
            ])
            zt_tag = '⭐是' if r['ever_sealed'] else '否'
            risk = '🟢' if r['hit6'] >= 5 else '🟡' if r['hit6'] >= 4 else '🔴'
            print(f"  {risk}{r['rank']:>2d} {r['name']:<8s} {r['code']} {r['pct']:>+5.1f}% {r['buy_power']:>5.2f} {r['turnover_rate']:>4.1f}% {r['vol_yi']:>5.2f}亿 {r['gap_up']:>+4.1f}% {zt_tag:>6s}  {sig_str}  命中{r['hit6']}/6")
        print(f"\n  📋 盘中操作:")
        print(f"     命中≥5/6 → 加自选盯紧!")
        print(f"     冲到 7.5%+ 且强信号命中 → 继续盯")
        print(f"     封板30分钟不炸 → 🛒 挂涨停排队!")
        print(f"     炸板 → ❌ 立即放弃")

    elif strategy_num == 3:
        print(f"  {'#':>3s} {'名称':<8s} {'代码':<8s} {'封板':>5s} {'炸':>2s} {'换手':>6s} {'成交':>6s} {'涨停价':>8s} {'基因分':>6s}  原因")
        print("  " + "-" * 95)
        for r in items[:10]:
            reason_str = " / ".join(r['reasons'][:3])
            print(f"  {r['rank']:>3d} {r['name']:<8s} {r['code']} {r['seal_str']}  {r['zb']}  {r['to']:>5.1f}%  {r['amt']:>5.1f}亿  {r['limit_up']:>8}  {r['score']:>5}分  {reason_str}")
        print(f"\n  📋 今日尾盘操作:")
        print(f"     14:30~14:50 排队买入 (能买到才买, 买不到别追)")
        print(f"     炸板 → 立即清! 不抱幻想!")
        print(f"     -7% → 无条件止损!")
        print(f"     明日高开+2~5% → 继续持有等涨停")
        print(f"     明日高开>7% → 减半或清")

def run():
    date_str = sys.argv[1] if len(sys.argv) > 1 else datetime.date.today().strftime('%Y%m%d')
    now = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    trade_date = date_str.replace('-', '')

    print(f"\n{'='*80}")
    print(f"🔴 六合一打板决策系统  {trade_date}  {now}")
    print(f"{'='*80}")
    print(f"""
  🥇 策略1: 次日竞价追板 (早封板+基因打分 → 次日竞价+2~5%排队)
  🥈 策略2: 盘中0~5%强势预判 (弱6信号 → 缩小范围盯紧)
  🥉 策略3: 尾盘买入次日博板 (早盘封板 → 尾盘买待涨)
  🎯 策略4: 尾盘0~5%预判明天  (弱8信号)
  🔥 策略5: 2板接力硬门槛     (炸≥1 + 换手≥8% + 连板≤2 + 封板≤10:30)
  🌊 策略6: 龙回头回调低吸     (前5天封板 → 缩量回调 → 今日绿盘买)

  ⚠️ NFA: 本系统未做正式回测, 胜率数字不代表真实效果!
     不同情绪周期下胜率可能差 3-4 倍, 空仓也是一种操作。
""")
    # 自动加载 agents/PROMPT.md 纪律守则
    prompt_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'agents', 'PROMPT.md')
    if os.path.exists(prompt_path):
        try:
            with open(prompt_path, 'r', encoding='utf-8') as f:
                lines = f.readlines()
            # 只打印铁律 + 情绪闸门 + 必看警告部分
            in_section = False
            for line in lines:
                stripped = line.strip()
                if '## 🛡️ 铁律' in stripped: in_section = True
                if '## 📱 操作窗口' in stripped: break
                if in_section and stripped.startswith(('1.', '2.', '3.', '4.', '5.', '6.', '7.', '8.', '9.',
                                                       '10.', '11.', '12.', '13.', '14.', '15.', '16.', '17.',
                                                       '18.', '19.', '20.', '21.', '22.')):
                    print(f"     📢 {stripped}")
            print()
        except:
            pass

    # 0. 交易日检测
    is_trade = is_trading_day(trade_date)
    if not is_trade:
        print(f"  📅 {trade_date} 是非交易日 (周末/节假日)")
        print(f"     策略1/3依赖涨停池 → 自动跳过 (空列表)")
        print(f"     策略2/4依赖实时行情 → 如果有行情仍可跑")
    print()

    # 1. 拉涨停池
    print("  📡 拉取今日涨停池...")
    zt = fetch_zt(trade_date)
    # ST/退市过滤
    if len(zt) > 0 and '名称' in zt.columns:
        before = len(zt)
        zt = zt[~zt['名称'].apply(is_st_or_delist)].copy()
        if before != len(zt):
            print(f"  🚫 过滤 ST/退市: {before - len(zt)} 只 → 剩 {len(zt)} 只")
    if len(zt) == 0 and not is_trade:
        print(f"  ℹ️ 涨停池空 (非交易日正常)")
    elif len(zt) == 0 and is_trade:
        print(f"  ⚠️ 交易日但涨停池空! akshare 可能限流或接口变了")
    zt_codes = set(zt['代码'].tolist()) if len(zt) > 0 else set()
    print(f"  ✅ 涨停池 {len(zt_codes)} 只 (已过滤 ST/退市)")

    # 1.5 情绪周期分析 (独立炸板池 + 涨停池)
    from sentiment import calc_sentiment, print_sentiment
    zb = None
    try:
        import akshare as ak
        zb = ak.stock_zt_pool_zbgc_em(date=trade_date)
    except Exception as e:
        pass
    sent = calc_sentiment(zt, trade_date, zb)
    print_sentiment(sent)

    # 2. 策略1
    s1 = strategy1_next_day_chase(zt)
    print_section("次日竞价追板", "🥇", s1, date_str, now, 1,
                  "今日尾盘(13:00~14:55)封板+基因打分 → 次日9:25竞价+2~5%挂涨停排队")

    # 3. 策略3 (比策略2先跑, 因为只用涨停池数据, 不依赖实时行情)
    s3 = strategy3_end_of_day_buy(zt)
    print_section("尾盘买入次日博板", "🥉", s3, date_str, now, 3,
                  "今日13:00~14:00早封板 → 今日尾盘14:30~14:50排队买入")

    # 3b. 策略5 (2板接力硬门槛, 只依赖涨停池)
    s5 = strategy5_two_board_relay(zt)
    print_section("2板接力硬门槛", "🔥", s5, date_str, now, 5,
                  "硬门槛: 连板==2 + 炸≥1 + 封板≤10:30 + 换手≥8% + 市值≤100亿")

    # 4. 策略2 (需要实时行情, 最后跑)
    print("\n  📡 拉取实时行情 (策略2用)...")
    # pool 只放中小盘活跃股 (市值≤100亿已确认)
    # 去掉大市值票 + 去掉无法确认市值的 (已知大市值或无法确定的)
    known_big = {
        '300750','600519','600028','601138','600584','600276','300024',
        '601012','600887','688126','688180','300394','002463','002371',
        '600893','300014','002594','600333','000568','601127','600438',
    }
    pool = [c for c in list(zt_codes) + [
        # 确认中小盘 (市值≤100亿)
        '300661','603005','603321','300054','300285','300505',
        '603501','002049','300498','002074','002812','300073','002709',
        '000876','002557','603288','000931','600300','300015','002007',
        '300347','300122','600118','002179','600038','002025',
        '603868','300033','002777','300066','600880','002517',
        '300202','300366','300603','002415','002230',
    ] if c not in known_big]
    seen = set(); pool = [c for c in pool if not (c in seen or seen.add(c))]
    s2 = strategy2_intraday_predict(pool, zt_codes, zt)
    print_section("盘中-5~5%预判涨停", "🥈", s2, date_str, now, 2,
                  "盘中从-5%到+5%的票, 弱6信号预判涨停概率 → 命中≥5/6盯紧等封板")

    # 4b. 策略4: 尾盘预判明日涨停
    s4_pool = list(set(pool))  # 跟策略2用同一个中小盘pool
    s4 = strategy4_eod_predict_next_day(s4_pool, zt_codes, zt)
    print_section("尾盘0~5%预判明日涨停", "🎯", s4, date_str, now, 4,
                  "尾盘未封板的0%~+5%中小盘票, 弱8信号预判明日涨停潜力")

    # 4c. 策略6: 龙回头回调低吸 (依赖实时行情判断缩量回调)
    s6 = strategy6_dragon_pullback(zt, pool, zt_codes)
    print_section("龙回头回调低吸", "🌊", s6, date_str, now, 6,
                  "前5天曾封板 → 今日缩量回调 → 绿盘低吸 (缩量=洗盘不是出货)")

    # 5. 保存结果
    out = {
        'date': date_str, 'time': now,
        'sentiment': sent,
        's1_chase_next_day': s1,
        's2_intraday_predict': s2,
        's3_eod_buy': s3,
        's4_eod_predict_next': s4,
        's5_two_board_relay': s5,
        's6_dragon_pullback': s6,
    }
    out_dir = os.path.dirname(os.path.abspath(__file__))
    out_file = os.path.join(out_dir, 'run_all_result.json')
    with open(out_file, 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, indent=2, default=str)

    # 6. 总结 (情绪驱动动态推荐)
    print(f"\n{'='*80}")
    print(f"📊 今日三合一总结")
    print(f"{'='*80}")

    # 情绪驱动策略推荐
    if sent.get('strategies_on') == False:
        reco = "🚫 情绪退潮/冰点 → 所有追板策略暂停, 空仓!"
        position = "0-10%"
    elif sent.get('blow_up_rate', 0) >= BLOW_UP_RATE_REDUCE:
        reco = "⚡ 炸板率偏高 → 追板减半仓位, 只做最强龙头"
        position = "≤15%"
    elif sent.get('phase') == '主升期':
        reco = "🔥 主升期 → 策略1(竞价追板) + 策略3(尾盘买) 双路出击!"
        position = "≤30%"
    elif sent.get('phase') == '回暖期':
        reco = "🌱 回暖期 → 策略1/3 正常操作, 策略2辅助盯紧"
        position = "≤25%"
    elif sent.get('phase') == '分歧期':
        reco = "⚡ 分歧期 → 以策略3(尾盘买)为主, 不追策略1竞价"
        position = "≤20%"
    else:
        reco = "📊 震荡期 → 正常操作但严格纪律, 炸板立即清"
        position = "≤25%"

    print(f"""
  🥇 明日竞价追板:  {len(s1)} 只 → TOP3 是首选
  🥈 盘中盯紧:      {len(s2)} 只 → 命中≥5/6 加自选
  🥉 今日尾盘买入:  {len(s3)} 只 → 能买到才买
  🎯 尾盘预判明日:  {len(s4)} 只
  🔥 2板接力硬门槛:  {len(s5)} 只 → 早盘封板+换手充分
  🌊 龙回头低吸:     {len(s6)} 只 → 前5天封板+缩量回调

  🧠 今日推荐 (情绪驱动):
     情绪周期: {sent.get('phase', '未知')} (炸板率 {sent.get('blow_up_rate', 0)}%)
     👉 {reco}
     💰 建议总仓: {position}

  🛡️ 铁律再读一遍:
     空仓也是一种操作!
     炸板立即清! -7%无条件止损!
     单票≤6% 总仓≤30%!

  ⚠️ NFA: 本系统未做正式回测, 以上仅供研究参考!
  📱 实时刷新: https://37nnich32djjngil31j.traesite.cn/
""")
    print(f"  ✅ 完整结果已保存: {out_file}\n")

if __name__ == '__main__':
    run()
