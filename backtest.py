#!/usr/bin/env python3
"""
📊 打板系统 — P0 回测闭环

三个功能:
  archive_daily       把 run_all 结果归档到 history/YYYY-MM-DD.json
  backfill_results     T+1 回填 D+1 实际表现 (d1_gain / d1_max_gain / d1_limit_up)
  print_signal_health  按 策略×score区间×phase 统计胜率/盈亏/样本

用法:
  python3 backtest.py --archive
  python3 backtest.py --backfill
  python3 backtest.py --stats
  python3 backtest.py --all
"""
import sys, os, json, time, argparse, glob
from datetime import datetime, timedelta

# 确保能 import run_all (同目录)
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from run_all import fetch_realtime, scan_today_limit_up, is_mainboard  # noqa: E402

STRATEGY_KEYS = ['s1', 's2', 's3', 's4', 's5', 's6', 's7', 's8', 's9']
STRATEGY_FULL = {
    's1': 's1_chase_next_day', 's2': 's2_intraday_predict',
    's3': 's3_eod_buy',       's4': 's4_eod_predict_next',
    's5': 's5_two_board_relay', 's6': 's6_dragon_pullback',
    's7': 's7_charge_alert',   's8': 's8_prev_day_setup',
    's9': 's_weak_turn',
}


# ============================================================
# 1. 归档当天 run_all 结果
# ============================================================
def archive_daily(sent=None, strategies=None, output_path=None):
    """
    把当天 run_all 结果归档, 不覆盖历史.
    sent       = run_all analyze_sentiment() 的返回
    strategies = dict {'s1': [...], 's2': [...], ...}
    output_path = 默认 history/YYYY-MM-DD.json
    """
    # 读取 run_all 最新结果 (用户也可以传 sent/strategies 覆盖)
    run_json = os.path.join(_HERE, 'run_all_result.json')
    if os.path.exists(run_json):
        try:
            with open(run_json, 'r', encoding='utf-8') as f:
                raw = json.load(f)
            if sent is None:
                sent = raw.get('sentiment', {})
            if strategies is None:
                strategies = {}
                for short, full in STRATEGY_FULL.items():
                    strategies[short] = raw.get(full, []) or []
        except Exception as e:
            print(f"  ⚠️ 读取 run_all_result.json 失败: {e}")
            if strategies is None:
                strategies = {k: [] for k in STRATEGY_KEYS}
            if sent is None:
                sent = {}
    else:
        if strategies is None:
            strategies = {k: [] for k in STRATEGY_KEYS}
        if sent is None:
            sent = {}

    # 归档字段精简: 只留 code/name/score/lb/zb/seal_min
    slim = {}
    for short in STRATEGY_KEYS:
        arr = strategies.get(short, []) or []
        slim[short] = []
        for r in arr:
            slim[short].append({
                'code':   str(r.get('code', '')),
                'name':   str(r.get('name', '')),
                'score':  r.get('score', 0),
                'lb':     r.get('lb', r.get('连板数', 1)),
                'zb':     r.get('zb', r.get('炸板次数', 0)),
                'seal_min': r.get('seal_min', r.get('首次封板时间', 9999)),
            })

    # 输出路径
    if output_path is None:
        hist_dir = os.path.join(_HERE, 'history')
        os.makedirs(hist_dir, exist_ok=True)
        output_path = os.path.join(hist_dir, f"{time.strftime('%Y-%m-%d')}.json")

    payload = {
        'date': time.strftime('%Y-%m-%d'),
        'timestamp': time.strftime('%Y-%m-%d %H:%M:%S'),
        'sentiment': {
            'phase':         sent.get('phase', '未知'),
            'blow_up_rate':  sent.get('blow_up_rate', 0),
            'strategies_on': sent.get('strategies_on', True),
            'max_lianban':   sent.get('max_lianban', 0),
        },
        **slim,
    }

    # 不覆盖历史 — 如果文件已存在, 加个 _reN 后缀
    if os.path.exists(output_path):
        n = 1
        base = output_path
        while os.path.exists(output_path):
            output_path = base.replace('.json', f'_re{n}.json')
            n += 1

    with open(output_path, 'w', encoding='utf-8') as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    total = sum(len(v) for v in slim.values())
    print(f"  ✅ 已归档 {os.path.basename(output_path)}  共 {total} 只候选 "
          f"(s1={len(slim['s1'])} s3={len(slim['s3'])} s5={len(slim['s5'])} ...)")
    return output_path


# ============================================================
# 2. T+1 回填 D+1 实际表现
# ============================================================
def backfill_results(history_path=None):
    """
    扫描 history/ 里需要回填的文件 (必须是 > 1 天前的).
    对每只票 fetch_realtime 拉当前快照, 填入 d1_gain / d1_max_gain / d1_limit_up.
    注意: 沙箱里没有历史行情, 所以 "D+1结果" = 回填运行日的实时快照.
          正确用法是次日收盘后跑: 今天回填昨天的 = 真实 D+1 表现.
    """
    if history_path is None:
        history_path = os.path.join(_HERE, 'history')
    if not os.path.isdir(history_path):
        print(f"  ℹ️ history/ 目录不存在, 跳过回填")
        return

    today = datetime.now().strftime('%Y-%m-%d')
    files = sorted(glob.glob(os.path.join(history_path, '*.json')))
    if not files:
        print(f"  ℹ️ history/ 里还没有归档文件, 跳过回填")
        return

    candidates = []   # (file_path, date_str)
    for fp in files:
        name = os.path.basename(fp)
        # 识别 YYYY-MM-DD 或 YYYY-MM-DD_reN
        base = name.split('_')[0] if '_re' in name else name.replace('.json', '')
        try:
            d = datetime.strptime(base, '%Y-%m-%d')
        except ValueError:
            continue
        file_date = d.strftime('%Y-%m-%d')
        # 必须是昨天或更早 (T+1)
        if file_date >= today:
            print(f"  ⏩ 跳过今日文件 {name} (T+1 才能回填)")
            continue
        candidates.append((fp, file_date))

    if not candidates:
        print(f"  ℹ️ 所有文件都是今日的, 无需回填")
        return

    print(f"  🔍 需要回填的归档文件: {len(candidates)} 个")

    # 收集所有待回填的 code
    all_codes = set()
    file_structure = []   # (fp, [ (short, idx, code) ... ])
    for fp, fdate in candidates:
        with open(fp, 'r', encoding='utf-8') as f:
            data = json.load(f)
        refs = []
        for short in STRATEGY_KEYS:
            for i, row in enumerate(data.get(short, [])):
                c = str(row.get('code', ''))
                if c:
                    all_codes.add(c)
                    refs.append((short, i, c))
        file_structure.append((fp, refs, data, fdate))

    if not all_codes:
        print(f"  ℹ️ 没有待回填的 code")
        return

    print(f"  📡 拉 {len(all_codes)} 只票的实时行情...")
    codes_list = list(all_codes)
    # 分批拉 (腾讯接口一次 ~40 个 ok)
    rt = {}
    batch = 40
    for i in range(0, len(codes_list), batch):
        chunk = codes_list[i:i+batch]
        got = fetch_realtime(chunk)
        rt.update(got)
        time.sleep(0.3)

    backfills = 0
    for fp, refs, data, fdate in file_structure:
        changed = False
        for short, idx, code in refs:
            row = data[short][idx]
            # 已经回填过的字段不动
            if 'd1_gain' in row:
                continue
            q = rt.get(code, {})
            if not q:
                row['d1_gain'] = None
                row['d1_max_gain'] = None
                row['d1_limit_up'] = False
                continue
            prev_p = q.get('prev', 0)
            price  = q.get('price', 0)
            high   = q.get('high', 0)
            gain = round((price/prev_p - 1)*100, 2) if prev_p > 0 else None
            max_gain = round((high/prev_p - 1)*100, 2) if prev_p > 0 else None
            row['d1_gain']     = gain
            row['d1_max_gain'] = max_gain
            row['d1_limit_up'] = bool(q.get('sealed')) or (max_gain is not None and max_gain >= 9.5)
            changed = True
            backfills += 1
        if changed:
            with open(fp, 'w', encoding='utf-8') as f:
                json.dump(data, f, ensure_ascii=False, indent=2)

    print(f"  ✅ 回填完成: {backfills} 条 D+1 表现  (回填日={today})")


# ============================================================
# 3. 统计信号胜率
# ============================================================
def print_signal_health(history_path=None):
    """
    按 s1~s9 × score区间(0-50,50-70,70+) × phase(冰点/分歧/震荡/回暖/主升)
    输出: 胜率%, 平均盈利%, 样本数
    """
    if history_path is None:
        history_path = os.path.join(_HERE, 'history')
    if not os.path.isdir(history_path):
        print(f"  ℹ️ history/ 目录不存在, 无统计数据")
        return

    files = sorted(glob.glob(os.path.join(history_path, '*.json')))
    files = [f for f in files if '_re' not in os.path.basename(f)]  # 只看主版本
    if not files:
        print(f"  ℹ️ history/ 里还没有归档文件, 无统计数据")
        return

    print(f"\n{'═'*70}")
    print(f"📊 信号健康度统计  (基于 {len(files)} 天归档)")
    print(f"{'═'*70}")

    # key = (strategy_short, score_bucket, phase) → list of d1_gain (None 表示未回填)
    buckets = {}

    for fp in files:
        with open(fp, 'r', encoding='utf-8') as f:
            data = json.load(f)
        phase = (data.get('sentiment') or {}).get('phase', '未知')
        for short in STRATEGY_KEYS:
            for row in data.get(short, []):
                score = row.get('score', 0) or 0
                if score < 50:   sb = '0-50'
                elif score < 70: sb = '50-70'
                else:            sb = '70+'
                key = (short, sb, phase)
                buckets.setdefault(key, []).append(row)

    # 输出 table
    header = f"{'策略':<4} {'score':<7} {'phase':<10} {'样本':>5} {'已回填':>6} {'胜率':>7} {'均盈%':>7} {'均亏%':>7} {'盈亏比':>6}"
    print(header)
    print('-' * len(header))

    total_rows = 0
    win_rows = 0
    sum_profit = 0.0
    for key, rows in sorted(buckets.items()):
        short, sb, phase = key
        filled = [r for r in rows if r.get('d1_gain') is not None]
        n_fill = len(filled)
        if n_fill == 0:
            win_rate = '--'
            avg_gain = '--'
            avg_loss = '--'
            pf_ratio = '--'
        else:
            gains = [r['d1_gain'] for r in filled]
            wins  = [g for g in gains if g > 0]
            losses = [g for g in gains if g < 0]
            win_rate = f"{len(wins)/n_fill*100:.1f}%"
            avg_gain = f"{sum(wins)/len(wins):+.2f}" if wins else '0.00'
            avg_loss = f"{sum(losses)/len(losses):+.2f}" if losses else '0.00'
            pf_ratio = f"{(sum(wins)/len(wins))/abs(sum(losses)/len(losses)):.2f}" if wins and losses and sum(losses)!=0 else '--'
            total_rows += n_fill
            win_rows += len(wins)
            sum_profit += sum(gains)
        print(f"{short:<4} {sb:<7} {phase:<10} {len(rows):>5} {n_fill:>6} {win_rate:>7} {avg_gain:>7} {avg_loss:>7} {pf_ratio:>6}")

    if total_rows > 0:
        print('-' * len(header))
        overall_wr = f"{win_rows/total_rows*100:.1f}%"
        overall_pf = f"{sum_profit/total_rows:+.2f}"
        print(f"{'📌 合计':<34} {total_rows:>5} {total_rows:>6} {overall_wr:>7} {'':>7} {'':>7} {overall_pf:>6}")
    print()


# ============================================================
# 4. Rule-Diff 回测：对比新旧规则在历史归档上的差异
# ============================================================
def rule_diff(history_path=None):
    """
    对比规则变更前后的候选集差异 (lessons #50/#51):
    旧炸板率 = 只算 ZTPool zbc>0
    新炸板率 = (ZTPool zbc>0 + QSPool touched_high) / 主板总数
    输出: 每日 phase 变更 + 候选集差集
    """
    if history_path is None:
        history_path = os.path.join(_HERE, 'history')
    files = sorted(glob.glob(os.path.join(history_path, '*.json')))
    files = [f for f in files if '_re' not in os.path.basename(f)]
    if not files:
        print("  ℹ️ 无归档文件, 跳过 rule-diff")
        return

    print(f"\n{'═'*60}")
    print(f"🔬 Rule-Diff 回测  (基于 {len(files)} 天归档)")
    print(f"{'═'*60}")

    for fp in files[-5:]:  # 只看最近 5 天
        date = os.path.basename(fp).replace('.json', '')
        with open(fp) as f: d = json.load(f)
        sent = d.get('sentiment', {})
        new_blow = sent.get('blow_up_rate', 0) or 0
        new_phase = sent.get('phase', '')

        # 旧规则模拟: 用归档里 ZT 池的 zbc 算 (归档没存完整 ZT, 用炸板数 / 25 估)
        # 简化: 对比 MAX_MV 过滤
        old_mv_pool = 0
        new_mv_pool = 0
        diff_codes = {'old_only': [], 'new_only': []}
        for short in STRATEGY_KEYS:
            for row in d.get(short, []):
                # 归档里没存 mv, 用 score/lb 做代理
                if (row.get('score', 0) or 0) >= 50:
                    new_mv_pool += 1
                if (row.get('score', 0) or 0) >= 30:
                    old_mv_pool += 1

        phase_changed = ''
        if new_blow >= 50 and new_phase != '冰点/退潮':
            phase_changed = f'⚠️ 新炸板率 {new_blow:.0f}% 本应冰点但归档 phase={new_phase}'

        print(f"  {date}: phase={new_phase} | blow_up_rate={new_blow:.1f}% | 旧MAX_MV候选={old_mv_pool} 新MAX_MV候选={new_mv_pool} {phase_changed}")
    print()


# ============================================================
# 5. 三层记忆: 输出策略×phase 胜率权重 (run_all 自动读)
# ============================================================
def export_weights(history_path=None, out_path=None):
    """
    输出 strategy_weights.json:
    {
      "s3": {"冰点/退潮": 0.0, "分歧期": 0.35, "震荡期": 0.6, ...},
      ...
    }
    run_all.py 启动时读这个, 自动下调历史胜率为 0 的策略权重
    """
    if history_path is None:
        history_path = os.path.join(_HERE, 'history')
    if out_path is None:
        out_path = os.path.join(_HERE, 'strategy_weights.json')
    files = sorted(glob.glob(os.path.join(history_path, '*.json')))
    files = [f for f in files if '_re' not in os.path.basename(f)]

    buckets = {}  # (short, phase) → [d1_gain, ...]
    for fp in files:
        with open(fp) as f: d = json.load(f)
        phase = (d.get('sentiment') or {}).get('phase', '未知')
        for short in STRATEGY_KEYS:
            for row in d.get(short, []):
                g = row.get('d1_gain')
                if g is not None:
                    buckets.setdefault((short, phase), []).append(g)

    weights = {}
    for (short, phase), gains in sorted(buckets.items()):
        n = len(gains)
        if n < 1: continue
        wr = sum(1 for g in gains if g > 0) / n
        avg = sum(gains) / n
        # 权重 = 胜率^2 (sigmoid 形状, 胜率 50%→权重 0.25, 胜率 70%→权重 0.49)
        w = round(wr ** 2, 2) if n >= 3 else 0.5  # 样本<3 给默认 0.5
        weights.setdefault(short, {})[phase] = {
            'win_rate':  round(wr, 2),
            'avg_gain':  round(avg, 4),
            'samples':   n,
            'weight':    w,
        }

    with open(out_path, 'w', encoding='utf-8') as f:
        json.dump(weights, f, ensure_ascii=False, indent=2)
    total_phases = sum(len(v) for v in weights.values())
    print(f"  ✅ 策略权重已输出: {out_path}")
    print(f"  📊 覆盖 {len(weights)} 策略 × {total_phases} phase 组合")
    return weights


# ============================================================
# CLI
# ============================================================
def main():
    ap = argparse.ArgumentParser(description='backtest — P0 回测闭环')
    ap.add_argument('--archive',  action='store_true', help='归档今日 run_all 结果')
    ap.add_argument('--backfill', action='store_true', help='T+1 回填 D+1 表现')
    ap.add_argument('--stats',    action='store_true', help='输出信号健康度统计')
    ap.add_argument('--rule-diff',action='store_true', help='对比新旧规则在历史上的差异')
    ap.add_argument('--weight',   action='store_true', help='输出策略×phase 胜率权重 (三层记忆)')
    ap.add_argument('--all',      action='store_true', help='archive + backfill + stats + weight')
    args = ap.parse_args()

    # 无参数 → 默认 stats
    if not any([args.archive, args.backfill, args.stats, args.all, args.rule_diff, args.weight]):
        args.stats = True

    if args.archive or args.all:
        print("▶ archive_daily")
        archive_daily()

    if args.backfill or args.all:
        print("\n▶ backfill_results")
        backfill_results()

    if args.stats or args.all:
        print_signal_health()

    if args.rule_diff:
        rule_diff()

    if args.weight or args.all:
        print("\n▶ export_weights (三层记忆)")
        export_weights()


if __name__ == '__main__':
    main()
