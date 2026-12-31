#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""位置 × 情绪 × 周期 —— 题材在"低位爆发 / 中位接龙 / 高位出货 / 退潮"哪一段。

解决的问题（用户 7 月光模块的例子）：
  同样是涨停，低位启动的板块和已经涨了 3 个月的板块，命运完全相反。
  只看"今天谁涨停"永远分不清"新主升"和"最后一棒"。

三个输入（全部来自已算好的数据，不额外取数）：
  位置 : 题材成员平均 R60、平均距 250 日高点回撤
  强度 : 同题材涨停家数、最高连板、平均炸板次数
  分歧 : 炸板占比、龙头与跟风的连板落差

四个阶段：
  L1 低位启动 : R60 低 + 回撤深 + 家数开始增多 → 可能爆发，等首板确认
  L2 中位加速 : R60 中等 + 有 2~3 板 + 家数扩张 → 接龙，做龙一/龙二分歧转一致
  L3 高位高潮 : R60 高 / 接近前高 + 板数高 + 炸板多 → 出货区，只减不加
  L4 退潮    : 家数收缩 + 龙头断板 + 炸板率高 → 清仓，不接飞刀

纪律：这是"阶段判断 + 情景概率"，不是价格预测；概率是规则映射，不构成收益承诺。
"""

LOW, MID, HIGH, EBB = 'L1低位启动', 'L2中位加速', 'L3高位高潮', 'L4退潮'


def _avg(vals):
    vals = [v for v in vals if v is not None]
    return sum(vals) / len(vals) if vals else None


def classify(theme, members):
    """theme: {'theme','zt_count','max_board'}；members: 含 chip.r60 / chip.dist_high / zbc"""
    ms = members or []
    r60 = _avg([(m.get('chip') or {}).get('r60') for m in ms])
    dist = _avg([(m.get('chip') or {}).get('dist_high') for m in ms])
    zt_n = theme.get('zt_count') or len(ms)
    max_lb = theme.get('max_board') or 1
    zbc_avg = _avg([m.get('zbc') for m in ms]) or 0
    lb_gap = max_lb - min([m.get('board') or 1 for m in ms] or [1])

    # 阶段判定（顺序即优先级：先看是不是退潮/高潮，再看启动/加速）
    if zt_n <= 2 or (max_lb >= 4 and zbc_avg >= 1):
        stage = EBB
    elif (r60 is not None and r60 >= 60) or (dist is not None and dist <= 10) or max_lb >= 5:
        stage = HIGH
    elif r60 is not None and r60 < 15 and (dist is None or dist >= 25):
        stage = LOW
    else:
        stage = MID

    if stage == LOW:
        scen = {'爆发': 45, '震荡': 40, '退潮': 15}
        buy = '等首板确认后打板/次日竞价高开2~7%；不做未涨停的低吸'
        sell = '首板后不封即走；3板不封减半'
        note = '低位 + 家数刚起来，赔率最好但需要确认，别抢跑'
    elif stage == MID:
        scen = {'加速': 40, '震荡': 40, '退潮': 20}
        buy = '只做龙一/龙二分歧转一致那天（回踩不破前日低点 + 缩量）'
        sell = '第3板放量不封减半；断板清仓；家数腰斩退'
        note = '中位接龙段，赚的是"接力"的钱，不是"启动"的钱'
    elif stage == HIGH:
        scen = {'继续冲高': 20, '震荡出货': 55, '退潮': 25}
        buy = '不新开仓；持仓只在龙一封板时持有'
        sell = '炸板/封单腰斩/换手>30% 立即减半，断板清仓'
        note = '高位高潮：涨的是情绪不是逻辑，这里是派发区'
    else:
        scen = {'反抽': 20, '继续退潮': 65, '二次启动': 15}
        buy = '不买；等下一轮低位新题材'
        sell = '持仓无条件清'
        note = '退潮段，任何"低吸"都是接飞刀'

    return {'stage': stage, 'r60_avg': None if r60 is None else round(r60, 1),
            'dist_avg': None if dist is None else round(dist, 1),
            'zt_count': zt_n, 'max_board': max_lb, 'zbc_avg': round(zbc_avg, 1),
            'lb_gap': lb_gap, 'scenarios': scen, 'buy_point': buy,
            'sell_point': sell, 'note': note,
            'basis': '位置(R60/距250日高) × 强度(家数/板数/炸板) × 分歧(龙头与跟风落差)'}
