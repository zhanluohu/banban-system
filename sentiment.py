#!/usr/bin/env python3
"""
🎭 情绪周期指标模块

输入: 涨停池 DataFrame (zt) + 日期
输出: 情绪指标字典, 含阶段判定和操作建议

用法:
    from sentiment import calc_sentiment
    sent = calc_sentiment(zt, '20261211')
    print(sent['phase'], sent['advice'])
"""
import pandas as pd


def calc_sentiment(zt, date_str, zb=None):
    """
    计算情绪周期指标

    Args:
        zt: akshare 涨停池 DataFrame (需含 '连板数', '代码')
        date_str: 'YYYYMMDD' 日期
        zb: akshare 独立炸板池 DataFrame (stock_zt_pool_zbgc_em), 可选

    Returns:
        dict: 情绪指标 + 阶段 + 建议 + 晋级率
    """
    result = {
        'date': date_str,
        'limit_up_count': 0,
        'limit_down_count': 0,
        'zb_pool_count': 0,      # 独立炸板池 (真正没封住)
        'blow_up_count': 0,      # 涨停池里盘中炸过的票
        'blow_up_times': 0,      # 总炸板次数
        'blow_up_rate': 0.0,     # 炸板率 = 独立炸板池 / (涨停池 + 独立炸板池)
        'jinji_rate': 0.0,       # 晋级率 = 连板≥2 / 涨停总数
        'max_lianban': 0,
        'lianban_count': 0,      # 连板≥2 的票数
        'lb_5+': 0,              # 5板以上高度
        'phase': '未知',
        'phase_color': '#9ca3af',
        'advice': '',
        'strategies_on': True,   # 追板类策略是否启用
    }

    if zt is None or len(zt) == 0:
        result['phase'] = '空仓'
        result['advice'] = '涨停池空 → 空仓等信号'
        return result

    # 基础指标
    result['limit_up_count'] = len(zt)
    result['max_lianban'] = int(zt['连板数'].max()) if '连板数' in zt.columns else 0
    result['lianban_count'] = int((zt['连板数'] >= 2).sum()) if '连板数' in zt.columns else 0
    result['lb_5+'] = int((zt['连板数'] >= 5).sum()) if '连板数' in zt.columns else 0

    # 涨停池内部炸板次数 (盘中炸过但最后封住)
    zb_col = '炸板次数' if '炸板次数' in zt.columns else None
    if zb_col:
        result['blow_up_times'] = int(zt[zb_col].sum())
        result['blow_up_count'] = int((zt[zb_col] > 0).sum())

    # 独立炸板池 (真正没封住的) — 优先用这个算炸板率
    if zb is not None and len(zb) > 0:
        result['zb_pool_count'] = len(zb)
        total_attempts = len(zt) + len(zb)
        result['blow_up_rate'] = round(len(zb) / max(total_attempts, 1) * 100, 1)
    elif zb_col:
        # 降级: 用涨停池内部字段算
        total_attempts = len(zt) + result['blow_up_count']
        result['blow_up_rate'] = round(result['blow_up_count'] / max(total_attempts, 1) * 100, 1)

    # 晋级率: 连板≥2 的票占涨停总数比例
    if len(zt) > 0:
        result['jinji_rate'] = round(result['lianban_count'] / len(zt) * 100, 1)

    # 跌停数 (能拉就拉, 拉不到就 0)
    try:
        import akshare as ak
        df_down = ak.stock_zt_pool_dtgc_em(date=date_str)
        result['limit_down_count'] = len(df_down)
    except Exception:
        pass

    # ============ 情绪阶段判定 ============
    zt_count = result['limit_up_count']
    zb_rate = result['blow_up_rate']
    lb_max = result['max_lianban']
    ld_count = result['limit_down_count']

    # 退潮期: 炸板率极高 或 跌停数远大于涨停
    if zb_rate >= 50 or (ld_count > 0 and ld_count >= zt_count * 0.5):
        result['phase'] = '退潮期'
        result['phase_color'] = '#ef4444'
        result['advice'] = f'⚠️ 炸板率{zb_rate}% 跌停{ld_count}只 → 追板策略全面暂停, 空仓!'
        result['strategies_on'] = False

    # 冰点: 涨停很少 且 炸板率不低
    elif zt_count < 20 and zb_rate >= 30:
        result['phase'] = '冰点期'
        result['phase_color'] = '#6b7280'
        result['advice'] = f'❄️ 仅{zt_count}只涨停 + 炸板{zb_rate}% → 等回暖信号, 不追板'
        result['strategies_on'] = False

    # 主升期: 涨停多 + 炸板率低 + 连板高度够
    elif zt_count >= 50 and zb_rate <= 20 and lb_max >= 3:
        result['phase'] = '主升期'
        result['phase_color'] = '#22c55e'
        result['advice'] = f'🔥 主升! {zt_count}只涨停 炸板{zb_rate}% 最高{lb_max}板 → 追板策略全力出击!'
        result['strategies_on'] = True

    # 分歧期: 炸板率偏高但涨停还可以
    elif zb_rate >= 35:
        result['phase'] = '分歧期'
        result['phase_color'] = '#f59e0b'
        result['advice'] = f'⚡ 炸板{zb_rate}% 多空博弈 → 追板减半仓位, 只做龙头'
        result['strategies_on'] = True

    # 回暖期: 涨停回升 + 炸板下降 (介于冰点和主升之间)
    elif zt_count >= 25 and zb_rate <= 30:
        result['phase'] = '回暖期'
        result['phase_color'] = '#06b6d4'
        result['advice'] = f'🌱 {zt_count}只涨停 炸板{zb_rate}% → 可试错小仓位追板'
        result['strategies_on'] = True

    # 震荡期 (默认兜底)
    else:
        result['phase'] = '震荡期'
        result['phase_color'] = '#9ca3af'
        result['advice'] = f'📊 {zt_count}只涨停 炸板{zb_rate}% 最高{lb_max}板 → 正常操作, 严格纪律'
        result['strategies_on'] = True

    return result


def print_sentiment(sent):
    """打印情绪卡片"""
    lines = [
        f"",
        f"  ┌──────────────────────────────────────────────────────────────┐",
        f"  │ 🎭 情绪周期: {sent['phase']}  (炸板率 {sent['blow_up_rate']}%)         │",
        f"  │   涨停 {sent['limit_up_count']} | 跌停 {sent['limit_down_count']} | 炸板 {sent['zb_pool_count']}    │",
        f"  │   最高板 {sent['max_lianban']} | 连板≥2 共 {sent['lianban_count']} | 晋级率 {sent['jinji_rate']}%  │",
        f"  │   盘中炸过 {sent['blow_up_count']} 只 / 共炸 {sent['blow_up_times']} 次                        │",
        f"  │                                                              │",
        f"  │   💡 {sent['advice'][:54]:<54}│",
        f"  │   追板策略: {'✅ 启用' if sent['strategies_on'] else '❌ 暂停'}                     │",
        f"  └──────────────────────────────────────────────────────────────┘",
    ]
    print('\n'.join(lines))


if __name__ == '__main__':
    # 独立运行测试
    import sys
    import akshare as ak
    date = sys.argv[1] if len(sys.argv) > 1 else '20261211'
    print(f'📡 拉取 {date} 涨停池...')
    zt = ak.stock_zt_pool_em(date=date)
    print(f'📡 拉取 {date} 独立炸板池...')
    zb = ak.stock_zt_pool_zbgc_em(date=date)
    print_sentiment(calc_sentiment(zt, date, zb))
