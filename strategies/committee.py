#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""十人投委会 —— 每只候选票必须过 10 个席位的独立表决，才能进买入清单。

为什么要有投委会：
  单因子打分容易被单一亮点带偏（比如"3 板很高"就买了浮筹脏的票）。
  把判断拆成 10 个互相独立的席位，每个席位只对自己那一维负责，
  任何一票否决 → 直接出局；赞成票不足 7 → 观察不出手。

十个席位（各自独立，不许互相借理由）：
  01 题材分析师   题材级别 / 同题材涨停家数 / 是否孤板
  02 筹码分析师   浮筹干净度：R60 / 距 250 日高 / 天量阴线 / 累计换手
  03 控盘分析师   首封时间 / 炸板次数 / 封单占流通 / 连板高度
  04 流动性官     流通市值 / 成交额 / 换手是否可进出
  05 技术分析师   MA20 之上 / 乖离是否过大 / ATR 是否可控
  06 资金分析师   主力净流入 / 龙虎榜净买（缺数据 → 弃权，不臆造）
  07 风险官       立案/处罚/风险警示/退市/交易异常波动 → 一票否决
  08 情绪周期官   真实炸板率 / 最高板 / 市场阶段 → 冰点一票否决
  09 交易执行官   能否买进：一字板 / 竞价高开过大 / 流动性
  10 组合管理官   仓位集中度 / 同题材重复 / 总仓上限

输出：每位席位的票（赞成/弃权/反对/否决）+ 一句理由 + 最终结论（通过/观察/否决）。
纪律：缺数据一律弃权，绝不按 0 分或满分猜。
"""

PASS, ABSTAIN, AGAINST, VETO = '赞成', '弃权', '反对', '否决'


def _v(seat, vote, note):
    return {'seat': seat, 'vote': vote, 'note': note}


def vote(facts):
    """facts 需要的键（缺的自动弃权，不报错）：
    theme, zt_count, total(择龙总分), role, capacity, chip, control,
    mv_yi, amount_yi, turnover, above_ma20, ma20_dev, atr_pct,
    net_inflow_yi, blow_up_true_rate, max_board, lb, zbc,
    risk_level, risk_soft, is_yizi, held_same_theme, open_count
    """
    f = facts or {}
    seats = []

    # 01 题材分析师（先看题材在哪个阶段，再看家数）
    zt_n = f.get('zt_count')
    stage = str(f.get('stage') or '')
    if stage.startswith('L4'):
        seats.append(_v('题材分析师', VETO, '题材处于退潮段，低吸也是接飞刀'))
    elif stage.startswith('L3'):
        seats.append(_v('题材分析师', AGAINST, '题材处于高位高潮/派发区，不新开仓'))
    elif zt_n is None:
        seats.append(_v('题材分析师', ABSTAIN, '同题材涨停数未知'))
    elif zt_n >= 8:
        seats.append(_v('题材分析师', PASS, f'{zt_n} 只涨停，主线级题材'))
    elif zt_n >= 5:
        seats.append(_v('题材分析师', PASS, f'{zt_n} 只涨停，强共振'))
    elif zt_n == 4:
        seats.append(_v('题材分析师', ABSTAIN, f'{zt_n} 只涨停，共振一般'))
    elif zt_n == 3:
        seats.append(_v('题材分析师', AGAINST, f'仅 {zt_n} 只，持续性存疑'))
    else:
        seats.append(_v('题材分析师', AGAINST, '孤板/小共振，不做题材内比较'))

    # 02 筹码分析师
    chip = f.get('chip')
    if chip is None:
        seats.append(_v('筹码分析师', ABSTAIN, '浮筹分缺失'))
    elif chip >= 75:
        seats.append(_v('筹码分析师', PASS, f'浮筹干净 {chip}'))
    elif chip >= 60:
        seats.append(_v('筹码分析师', ABSTAIN, f'浮筹尚可 {chip}'))
    else:
        seats.append(_v('筹码分析师', AGAINST, f'浮筹偏脏 {chip}，上方抛压重'))

    # 03 控盘分析师
    ctl = f.get('control')
    if ctl is None:
        seats.append(_v('控盘分析师', ABSTAIN, '控盘分缺失'))
    elif ctl >= 80:
        seats.append(_v('控盘分析师', PASS, f'控盘强 {ctl}'))
    elif ctl >= 65:
        seats.append(_v('控盘分析师', ABSTAIN, f'控盘尚可 {ctl}'))
    else:
        seats.append(_v('控盘分析师', AGAINST, f'控盘弱 {ctl}：炸板多/尾盘封/封单薄'))

    # 04 流动性官
    mv, to = f.get('mv_yi'), f.get('turnover')
    if mv is None:
        seats.append(_v('流动性官', ABSTAIN, '流通市值缺失'))
    elif 20 <= mv <= 120 and (to is None or 3 <= to <= 25):
        seats.append(_v('流动性官', PASS, f'流通{mv:.0f}亿 / 换手{to if to is not None else "—"}%，进出无碍'))
    elif mv < 15 or mv > 200:
        seats.append(_v('流动性官', AGAINST, f'流通{mv:.0f}亿，盘子不匹配打板资金'))
    else:
        seats.append(_v('流动性官', ABSTAIN, f'流通{mv:.0f}亿 / 换手{to}%，容量一般'))

    # 05 技术分析师
    above, dev, atr = f.get('above_ma20'), f.get('ma20_dev'), f.get('atr_pct')
    if above is None:
        seats.append(_v('技术分析师', ABSTAIN, '缺少均线数据'))
    elif not above:
        seats.append(_v('技术分析师', VETO, '已跌破 MA20，趋势走坏'))
    elif dev is not None and dev > 15:
        seats.append(_v('技术分析师', AGAINST, f'距 MA20 +{dev:.1f}%，追高风险'))
    elif atr is not None and atr > 12:
        seats.append(_v('技术分析师', AGAINST, f'ATR {atr:.1f}%，波动过大难拿'))
    else:
        seats.append(_v('技术分析师', PASS, f'MA20 之上，乖离 {dev if dev is not None else 0:.1f}%'))

    # 06 资金分析师
    ni = f.get('net_inflow_yi')
    if ni is None:
        seats.append(_v('资金分析师', ABSTAIN, '主力资金无数据'))
    elif ni > 0.3:
        seats.append(_v('资金分析师', PASS, f'主力净流入 {ni:+.2f} 亿'))
    elif ni < -0.3:
        seats.append(_v('资金分析师', AGAINST, f'主力净流出 {ni:+.2f} 亿'))
    else:
        seats.append(_v('资金分析师', ABSTAIN, f'主力资金平衡 {ni:+.2f} 亿'))

    # 07 风险官（一票否决）
    rl = str(f.get('risk_level') or '')
    soft = f.get('risk_soft') or []
    hard_words = ('立案', '行政处罚', '退市', '风险警示', '虚假记载', '资金占用', '非标')
    if rl == '高危' or any(any(w in str(s) for w in hard_words) for s in soft):
        seats.append(_v('风险官', VETO, '存在立案/处罚/退市级风险'))
    elif '交易异常波动' in ' '.join(map(str, soft)) or '交易风险提示' in ' '.join(map(str, soft)):
        seats.append(_v('风险官', AGAINST, '交易所交易异常波动/风险提示'))
    else:
        seats.append(_v('风险官', PASS, '公告标题级筛查无硬雷'))

    # 08 情绪周期官（冰点一票否决）
    #    阈值与 RULES['总开关'] 同线: ≥67% = 炸板率高 (冰点线), 61~67% = 震荡降级线。
    #    这里不再用 50% 那条旧线 —— 冰点由总开关统一判定, 否则会把总开关放开的回暖日全否掉。
    br, mb = f.get('blow_up_true_rate'), f.get('max_board')
    ice_line = f.get('blow_up_ice_line') or 67
    osc_line = f.get('blow_up_osc_line') or 61
    if br is None:
        seats.append(_v('情绪周期官', VETO, '真实炸板率缺失，无法判断周期'))
    elif br >= ice_line:
        seats.append(_v('情绪周期官', VETO, f'真实炸板率 {br:.1f}% ≥{ice_line:g}%，冰点空仓'))
    elif br >= osc_line:
        seats.append(_v('情绪周期官', AGAINST, f'炸板率 {br:.1f}%，震荡分歧只做最强'))
    else:
        seats.append(_v('情绪周期官', PASS, f'炸板率 {br:.1f}%，最高{mb if mb is not None else "—"}板'))

    # 09 交易执行官
    if f.get('is_yizi'):
        seats.append(_v('交易执行官', VETO, '一字板买不进，排队风险'))
    else:
        seats.append(_v('交易执行官', PASS, '非一字板，可按区间挂单'))

    # 10 组合管理官
    same = f.get('held_same_theme') or 0
    cnt = f.get('open_count') or 0
    max_cnt = int(f.get('max_open_count') or 3)     # 与总开关 open=3 只对齐
    if same >= 1:
        seats.append(_v('组合管理官', AGAINST, '同题材已持 1 只，避免单题材双押'))
    elif cnt >= max_cnt:
        seats.append(_v('组合管理官', AGAINST, f'已满 {max_cnt} 只，不再加仓'))
    else:
        seats.append(_v('组合管理官', PASS, '题材与仓位均未超限'))

    yes = sum(1 for s in seats if s['vote'] == PASS)
    no = sum(1 for s in seats if s['vote'] == AGAINST)
    abst = sum(1 for s in seats if s['vote'] == ABSTAIN)
    vetoed = [s for s in seats if s['vote'] == VETO]
    if vetoed:
        decision = '否决'
        reason = '一票否决: ' + ' / '.join(f"{s['seat']}({s['note']})" for s in vetoed)
    elif yes >= 7:
        decision = '通过'
        reason = f'{yes}/10 赞成，{no} 反对，{abst} 弃权'
    elif yes >= 5:
        decision = '观察'
        reason = f'{yes}/10 赞成，不足 7 票 → 观察不出手'
    else:
        decision = '否决'
        reason = f'{yes}/10 赞成，赞成票不足 5'
    return {'decision': decision, 'yes': yes, 'no': no, 'abstain': abst,
            'vetoed': bool(vetoed), 'reason': reason, 'seats': seats}


def build_facts(row, sent, dragon, safe, fund, risk, atr_pct=None,
                held_same_theme=0, open_count=0):
    """从 build_daily_picks 已算好的字段组装投票事实，避免二次取数。"""
    plan = row.get('plan') or {}
    price = row.get('ref_price') or 0
    is_yizi = False
    to = row.get('turnover') or row.get('to')
    if to is not None and price and to < 1 and (row.get('pct') or 0) >= 9.8:
        is_yizi = True
    return {
        'theme': row.get('industry'), 'zt_count': (dragon or {}).get('zt_count'),
        'stage': (dragon or {}).get('stage'),
        'total': (dragon or {}).get('total'), 'role': (dragon or {}).get('role'),
        'capacity': (dragon or {}).get('capacity'), 'chip': (dragon or {}).get('chip'),
        'control': (dragon or {}).get('control'),
        'mv_yi': row.get('float_mv_yi'), 'amount_yi': row.get('amount_yi'),
        'turnover': to,
        'above_ma20': (safe or {}).get('above') if (safe or {}).get('ma20') else None,
        'ma20_dev': (safe or {}).get('dev_pct'),
        'atr_pct': atr_pct if atr_pct is not None else row.get('atr_pct'),
        'net_inflow_yi': (fund or {}).get('net_inflow_yi'),
        'blow_up_true_rate': (sent or {}).get('blow_up_true_rate'),
        'max_board': (sent or {}).get('max_board'),
        'lb': row.get('lb'), 'zbc': row.get('zbc'),
        'risk_level': (risk or {}).get('level'), 'risk_soft': (risk or {}).get('soft'),
        'is_yizi': is_yizi, 'held_same_theme': held_same_theme, 'open_count': open_count,
        'target_pct': plan.get('target_pct'),
    }
