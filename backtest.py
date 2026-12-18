#!/usr/bin/env python3
"""
📊 打板系统 — P0 回测闭环

功能:
  archive_daily       归档 (--archive / --all)
  backfill_results     新浪日K回填 D+1/D+3/D+5 (--backfill / --all)
                       各持有期独立到期: 未到期写 status=pending, 终值 null, 不插值
  print_signal_health  按 策略×score×phase 统计 D+1 胜率/均盈/均亏/盈亏比 (--stats / --all)
  print_hold_stats     按策略统计 D+3/D+5 胜率/期望/跌破-7%/跌停/P10/中位 (--stats / --all)
                       (n<30 标「样本不足」; 口径与 D+1 回填完全一致, 只改持有终点)
  rule_diff            新旧规则候选集/phase 对比 (--rule-diff)
  export_weights       策略×phase×持有期 权重导出 (--weight)

用法:
  python3 backtest.py --archive
  python3 backtest.py --backfill
  python3 backtest.py --stats
  python3 backtest.py --rule-diff
  python3 backtest.py --weight
  python3 backtest.py --all
"""
import sys, os, json, time, argparse, glob
from datetime import datetime, timedelta

# 确保能 import run_all (同目录)
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from run_all import (fetch_realtime, scan_today_limit_up, is_mainboard,  # noqa: E402
                     CALIBER_V1, sentiment_caliber, RULES,
                     T1_MIN_SAMPLE, T1_DROP7_LINE, T1_LIMITDOWN_LINE)

# 策略注册表 — 单一源 strategy_manifest.json, 键序 = order 1..11
def _load_strategy_registry():
    with open(os.path.join(_HERE, 'strategy_manifest.json'), encoding='utf-8') as f:
        m = json.load(f)
    strats = sorted(m['strategies'], key=lambda s: s['order'])
    return ([s['short'] for s in strats], {s['short']: s['key'] for s in strats},
            [s['short'] for s in strats if s.get('shadow')])

STRATEGY_KEYS, STRATEGY_FULL, SHADOW_KEYS = _load_strategy_registry()

# ============================================================
# 0. 新浪日 K 线 (东财 push2his/push2 沙箱 RemoteDisconnected, 腾讯 ifzq 501)
# 新浪是唯一可用历史 K 线源. lessons #52
# ============================================================
def _to_sina_symbol(secid_or_code):
    """run_all 用 secid '1.600519' / '0.000001' → 新浪 'sh600519' / 'sz000001'.
    也接受纯 code 如 '600519' → 'sh600519', '000001' → 'sz000001'."""
    s = str(secid_or_code)
    if '.' in s:
        prefix, code = s.split('.', 1)
        return ('sh' if prefix == '1' else 'sz') + code
    if s.startswith(('60','68')): return 'sh' + s
    return 'sz' + s


def _kline_cache_path(code):
    cache_dir = os.path.join(_HERE, '.cache', 'kline')
    os.makedirs(cache_dir, exist_ok=True)
    return os.path.join(cache_dir, f'_kline_{code}.json')

def fetch_sina_kline(code, days=90, use_cache=True):
    """新浪日K. 本地缓存 _kline_{code}.json 避免重复拉 (lessons #53)."""
    cp = _kline_cache_path(code)
    cache_hit = False
    if use_cache and os.path.exists(cp):
        try:
            import datetime as _dt
            with open(cp) as f: cached = json.load(f)
            if (cached.get('ts', 0) + 3600) > _dt.datetime.now().timestamp():  # 1 小时有效
                cache_hit = True
        except: pass
    if cache_hit:
        return cached.get('data', [])
    # --- 拉新浪 ---
    import urllib.request, urllib.error
    url = ('https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/'
           'CN_MarketData.getKLineData?symbol={}&scale=240&ma=no&datalen={}').format(
               _to_sina_symbol(code), days)
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
    try:
        with urllib.request.urlopen(req, timeout=6) as resp:
            raw = resp.read().decode('utf-8', errors='ignore')
    except Exception:
        return []
    try:
        import re
        s = raw.strip()
        if s.startswith('var '):
            s = re.sub(r'^var \w+\s*=\s*', '', s)
        data = json.loads(s)
    except Exception:
        return []
    # 写缓存
    try:
        import datetime as _dt
        with open(cp, 'w') as f:
            json.dump({'ts': int(_dt.datetime.now().timestamp()), 'data': data}, f)
    except: pass
    return data


# 持有期常量 (豆包建议 3-5 天持有期, lessons #52)
HOLDS = [1, 3, 5]

# ============================================================
# 归档口径闸门 (2026-12-16 补, P0 后扩到 zb_pool_abcd_v1 新契约)
#   早期归档是开盘前/盘中快照, sentiment 只有旧的 blow_up_rate, 没有
#   blow_up_true_rate / zbd_count / blow_up_basis → phase 不可信.
#   新契约 (P0): caliber 必须是 zb_pool_abcd_v1, B 只认 zb_new_count
#   (不是 zbd_count), degraded 必须显式可识别 (bool).
#   legacy_pool_v0 / 缺字段归档保留在 history/legacy/ 便于追溯,
#   但不参与 --stats / --weight / --rule-diff.
# ============================================================
ARCHIVE_REQUIRED_SENTIMENT = ('blow_up_true_rate', 'zbd_count', 'blow_up_basis',
                              'zb_pool_count', 'zb_new_count', 'degraded')
# zb_qdate 可缺失: 盘前/池未更新时数据源 qdate 滞后, 拒绝按当日使用后写 None,
# 但必须带 zb_qdate_source 标注来源 (见 _archive_missing_fields), 不再静默丢快照.
ARCHIVE_QDATE_SOURCE_FIELD = 'zb_qdate_source'
# B (新增炸板只数) 只认这一个字段, 不回退 zbd_count (盘中跳水实测数语义不同)
ARCHIVE_B_FIELD = 'zb_new_count'


def _archive_missing_fields(data):
    """返回归档 sentiment 不合格原因列表 (空 list = 合格).

    不合格 = 口径版本不是 zb_pool_abcd_v1, 或必备字段缺失/类型不可识别.
    """
    sent = data.get('sentiment') or {}
    missing = [k for k in ARCHIVE_REQUIRED_SENTIMENT
               if sent.get(k) in (None, '') or (k == 'degraded' and not isinstance(sent.get(k), bool))]
    # zb_qdate 缺失不再阻断: 必须写 None 且带来源标注, 否则视为不明来源仍跳过
    if not sent.get('zb_qdate') and not sent.get(ARCHIVE_QDATE_SOURCE_FIELD):
        missing.append('zb_qdate(无来源标注)')
    # 口径版本: 旧档缺 caliber 按 legacy_pool_v0 处理, 一律跳过
    cal = sentiment_caliber(sent)
    if cal != CALIBER_V1:
        missing.insert(0, f'caliber={cal}')
    # B/池计数: 允许 0, 但必须是数字 (空串/非数字按不合格)
    for k in ('zb_pool_count', ARCHIVE_B_FIELD):
        v = sent.get(k)
        if v in (None, ''):
            continue
        try:
            int(v)
        except (TypeError, ValueError):
            missing.append(f'{k}非数字')
    return missing


def load_valid_archives(history_path=None):
    """读取 history/*.json, 只保留符合 zb_pool_abcd_v1 契约的归档.

    返回 (archives, skipped):
      archives = [(path, data), ...] 按文件名升序
      skipped  = [(path, reasons), ...]
    """
    if history_path is None:
        history_path = os.path.join(_HERE, 'history')
    if not os.path.isdir(history_path):
        return [], []
    files = sorted(glob.glob(os.path.join(history_path, '*.json')))
    files = [f for f in files if '_re' not in os.path.basename(f) and '_kline' not in os.path.basename(f)]
    archives, skipped = [], []
    for fp in files:
        try:
            with open(fp, 'r', encoding='utf-8') as f:
                data = json.load(f)
        except Exception:
            skipped.append((fp, ['unreadable']))
            continue
        missing = _archive_missing_fields(data)
        if missing:
            skipped.append((fp, missing))
        else:
            archives.append((fp, data))
    # history/legacy/ 里的原件只做追溯展示, 永远不计入统计 (逐份列出便于审计)
    legacy_dir = os.path.join(history_path, 'legacy')
    for fp in sorted(glob.glob(os.path.join(legacy_dir, '*.json'))):
        try:
            with open(fp, 'r', encoding='utf-8') as f:
                data = json.load(f)
        except Exception:
            skipped.append((fp, ['unreadable']))
            continue
        skipped.append((fp, _archive_missing_fields(data) or ['legacy 目录, 仅追溯']))
    return archives, skipped


def _archive_degraded(data):
    """归档是否走降级口径 (degraded=true 的那天, 炸板率带保守下限)."""
    return (data.get('sentiment') or {}).get('degraded') is True


def _skip_label(fp):
    """跳过项展示名: history/legacy/ 下的件加 legacy/ 前缀, 避免与当日同名档混淆."""
    parts = os.path.normpath(fp).split(os.sep)
    return ('legacy/' if 'legacy' in parts[:-1] else '') + parts[-1]


def _print_skipped(skipped):
    if not skipped:
        return
    detail = '; '.join(f"{_skip_label(p)} [{'/'.join(m)}]" for p, m in skipped)
    print(f"  ⏭️ 跳过 {len(skipped)} 份归档 (旧口径/字段缺失/legacy 目录, 不计入胜率/权重/规则对比): {detail}")


def _print_archive_summary(archives, skipped):
    """统一打印口径摘要: 合格天数 / 口径版本 / 降级日清单."""
    _print_skipped(skipped)
    if not archives:
        return
    degraded = [os.path.basename(fp).replace('.json', '') for fp, d in archives if _archive_degraded(d)]
    no_qdate = [os.path.basename(fp).replace('.json', '')
                for fp, d in archives if not (d.get('sentiment') or {}).get('zb_qdate')]
    line = f"  📚 合格归档 {len(archives)} 份 (caliber={CALIBER_V1})"
    if degraded:
        line += f"; 其中降级口径 {len(degraded)} 份: {','.join(degraded)}"
    if no_qdate:
        line += f"; zb_qdate=None 但已标来源 {len(no_qdate)} 份: {','.join(no_qdate)}"
    print(line)


# ============================================================
# 1. 归档当天 run_all 结果
# ============================================================
def archive_daily(sent=None, strategies=None, output_path=None):
    """
    把当天 run_all 结果归档到 history/YYYY-MM-DD.json.
    同日重复归档以最新结果为准覆盖; 旧版本转 _reN 备份 (保留追溯, 不参与统计).
    盘中预览 (hot_boards.session=preview) 拒绝归档并返回 None —— 归档基准是 D0 收盘.
    sent       = run_all analyze_sentiment() 的返回
    strategies = dict {'s1': [...], 's2': [...], ...}
    output_path = 默认 history/YYYY-MM-DD.json
    """
    # 读取 run_all 最新结果 (用户也可以传 sent/strategies 覆盖)
    run_json = os.path.join(_HERE, 'run_all_result.json')
    explicit_input = sent is not None or strategies is not None
    source_session = None
    if os.path.exists(run_json):
        try:
            with open(run_json, 'r', encoding='utf-8') as f:
                raw = json.load(f)
            source_session = (raw.get('hot_boards') or {}).get('session')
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

    # 盘中预览不归档: 归档口径的 D0 必须真是收盘价. 引擎在 15:05 前把
    # hot_boards.session 标成 preview (盘中实时价冒充收盘价会让日后的 d1_gain 全部偏).
    # 显式传 sent/strategies 的调用 (回测/用例) 由调用方保证口径, 不走这道闸门.
    if source_session == 'preview' and not explicit_input:
        print("  ⏸️ 盘中预览 (hot_boards.session=preview) → 跳过归档; 收盘后 (>=15:05) 再归档")
        return None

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

    # 炸板率 (A+B)/(C+D): B 只认 zb_new_count, 旧 sentiment 缺该字段不回退 zbd_count
    blow_up_basis = sent.get('blow_up_basis') or ('true' if sent.get('zbd_count') else 'pool')
    # 只有带新口径标记 (caliber=v1) 的入参才写 zb_*; 旧 JSON 原样透传, 不补 0/null
    is_new = sent.get('caliber') == CALIBER_V1

    sentiment_payload = {
        'phase':         sent.get('phase', '未知'),
        'blow_up_rate':  sent.get('blow_up_rate', 0),
        'blow_up_true_rate': sent.get('blow_up_true_rate', sent.get('blow_up_rate', 0)),
        # zbd_count = 盘中炸板跳水实测数, 与 B (zb_new_count) 语义分开
        'zbd_count':     sent.get('zbd_count', 0),
        'degraded':      bool(sent.get('degraded', False)),
        'blow_up_basis': blow_up_basis,
        'strategies_on': sent.get('strategies_on', True),
        'max_lianban':   sent.get('max_lianban', 0),
        # 涨停家数 = 热度分母 (run_all.load_zt_count_history 只认这个字段, 同义同类型 int)
        'limit_up_count': sent.get('limit_up_count'),
        # 口径版本: v1=主板口径(旧) / v2-fullmarket=全市场口径 + 72/67/61/≥7 阈值
        'phase_version': sent.get('phase_version') or 'v1',
        'rate_caliber':  sent.get('rate_caliber') or 'main_board',
    }
    if is_new:
        sentiment_payload['caliber'] = CALIBER_V1
        # zb_qdate 缺失写 None (不写空串, 也不拿滞后 qdate 冒充当日), 并标注来源
        zb_qdate = str(sent.get('zb_qdate') or '')
        zb_qdate_source = sent.get(ARCHIVE_QDATE_SOURCE_FIELD) or (
            'zb_pool' if zb_qdate else 'unavailable')
        sentiment_payload['zb_qdate'] = zb_qdate or None
        sentiment_payload[ARCHIVE_QDATE_SOURCE_FIELD] = zb_qdate_source
        if not zb_qdate:
            print(f"  ⚠️ zb_qdate 缺失 → 归档写 None (来源: {zb_qdate_source}), 不跳过快照")
        for key in ('zb_pool_count', 'zb_new_count'):
            if sent.get(key) is not None:
                sentiment_payload[key] = sent[key]

    payload = {
        'date': time.strftime('%Y-%m-%d'),
        'timestamp': time.strftime('%Y-%m-%d %H:%M:%S'),
        'sentiment': sentiment_payload,
        **slim,
    }

    # 覆盖当日快照 — 同名文件先转 _reN 备份 (保留追溯, 统计侧一律排除 _re),
    # 再写最新结果; 旧实现「不覆盖」导致同日最终版只落在 _reN 而不进统计 (12-16 断档)
    if os.path.exists(output_path):
        n = 1
        base = output_path
        backup = base
        while os.path.exists(backup):
            backup = base.replace('.json', f'_re{n}.json')
            n += 1
        os.replace(output_path, backup)
        print(f"  ♻️ 旧档转备份 {os.path.basename(backup)} (备份不计入统计)")

    with open(output_path, 'w', encoding='utf-8') as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    total = sum(len(v) for v in slim.values())
    print(f"  ✅ 已归档 {os.path.basename(output_path)}  共 {total} 只候选 "
          f"(s1={len(slim['s1'])} s3={len(slim['s3'])} s5={len(slim['s5'])} ...)")
    return output_path


# ============================================================
# 2. 回填 D+1 / D+3 / D+5 多持有期真实表现
#    用新浪日 K 线 (交易日) 计算真实收盘价收益
#    lessons #52: 回填不能只用 fetch_realtime 快照
#
#    口径 (2026-12-18 定, 与既有 d1_gain 完全一致, 只改持有终点):
#      买入价 = 归档日 D0 收盘 (buy_idx = K 线里第一个 >= 归档日的交易日)
#      卖出价 = 买入日之后第 h 个交易日收盘
#      不扣手续费、不剔一字板 (这两项与 D+1 现状一致, 迁移口径属「待定」,
#      见 docs/D+5回填-口径与结果-v1.md §2, 不在回填里自行加)
#    各持有期独立到期: D+1 已出而 D+5 未出时, D+5 写 pending (gain=None),
#    禁止用插值或提前的收盘价冒充终值.
# ============================================================
FILLED, PENDING, NO_KLINE, NO_ENTRY = 'filled', 'pending', 'no_kline', 'no_entry'
STATUS_FIELD = 'd{h}_status'


def _is_num(v):
    """bool 是 int 子类, 统计/回填一律排除 (lesson #56 类型契约)."""
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _fill_one_row(row, klines, fdate):
    """按持有期独立回填一行, 返回 (本次新回填条数, {hold: status}).

    已写入的终值冻结不重算 (口径变更必须另开 SPEC); 未到期的持有期只写
    None + status=pending, 不拿更早的收盘价顶替.
    """
    status = {}
    for h in HOLDS:
        if _is_num(row.get(f'd{h}_gain')):
            status[h] = FILLED
        else:
            # 先清成 None: 旧实现可能留下空串/非数字, 统一成 number|null 契约
            row[f'd{h}_gain'] = None
            row[f'd{h}_max_gain'] = None
            status[h] = None
    todo = [h for h in HOLDS if status[h] is None]
    filled = 0
    buy_idx = None
    if todo and klines:
        # 买入日索引 = 第一个 >= 归档日的交易日 (与既有 D+1 完全同一行代码)
        buy_idx = next((i for i, k in enumerate(klines) if k['day'] >= fdate), None)
    if todo and not klines:
        for h in todo:
            status[h] = NO_KLINE
    elif todo and buy_idx is None:
        for h in todo:
            status[h] = NO_ENTRY
    elif todo:
        buy_close = float(klines[buy_idx]['close'])
        for h in todo:
            sell_idx = buy_idx + h
            if sell_idx >= len(klines):
                status[h] = PENDING      # 第 h 个交易日还没走到 → 终值未出
                continue
            sc = float(klines[sell_idx]['close'])
            ph = max(float(klines[j]['high']) for j in range(buy_idx + 1, sell_idx + 1))
            row[f'd{h}_gain'] = round((sc / buy_close - 1) * 100, 2)
            row[f'd{h}_max_gain'] = round((ph / buy_close - 1) * 100, 2)
            row[f'd{h}_day'] = klines[sell_idx]['day']
            status[h] = FILLED
            filled += 1
    # 持有期内最高涨幅: 只统计已出终值的持有期, 未到期不参与
    mgs = [row.get(f'd{h}_max_gain') for h in HOLDS if _is_num(row.get(f'd{h}_max_gain'))]
    if mgs:
        row['d_max_gain_overall'] = round(max(mgs), 2)
    for h, st in status.items():
        row[STATUS_FIELD.format(h=h)] = st
    return filled, status


def backfill_results(history_path=None):
    if history_path is None:
        history_path = os.path.join(_HERE, 'history')
    if not os.path.isdir(history_path):
        print(f"  ℹ️ history/ 目录不存在, 跳过回填")
        return

    today = datetime.now().strftime('%Y-%m-%d')
    files = sorted(glob.glob(os.path.join(history_path, '*.json')))
    files = [f for f in files if '_re' not in os.path.basename(f) and '_kline' not in os.path.basename(f)]
    if not files:
        print(f"  ℹ️ history/ 里还没有归档文件, 跳过回填")
        return

    candidates = []
    for fp in files:
        name = os.path.basename(fp).replace('.json', '')
        try:
            datetime.strptime(name, '%Y-%m-%d')
        except ValueError:
            continue
        candidates.append((fp, name))

    print(f"  🔍 需要回填的归档文件: {len(candidates)} 个 (按持有期独立到期, 未到期标 pending)")

    all_codes = set()
    file_structure = []
    for fp, fdate in candidates:
        with open(fp, 'r', encoding='utf-8') as f:
            data = json.load(f)
        refs = []
        for short in STRATEGY_KEYS:
            full_key = STRATEGY_FULL.get(short, short)
            rows = data.get(full_key, data.get(short, []))
            for i, row in enumerate(rows):
                c = str(row.get('code', ''))
                if c:
                    all_codes.add(c)
                    refs.append((short, i, c, full_key))
        file_structure.append((fp, refs, data, fdate))

    if not all_codes:
        print(f"  ℹ️ 没有待回填的 code")
        return

    from concurrent.futures import ThreadPoolExecutor, as_completed
    print(f"  📡 拉 {len(all_codes)} 只票的新浪日K (并发 3 + 缓存)...")
    kc = {}
    codes_list = list(all_codes)
    with ThreadPoolExecutor(max_workers=3) as pool:
        futs = {pool.submit(fetch_sina_kline, c, 90): c for c in codes_list}
        for fut in as_completed(futs):
            c = futs[fut]
            try: kc[c] = fut.result()
            except Exception: kc[c] = []

    backfills = 0
    status_count = {}
    for fp, refs, data, fdate in file_structure:
        changed = False
        for short, idx, code, full_key in refs:
            rows = data[full_key] if full_key in data else data[short]
            row = rows[idx]
            n_fill, status = _fill_one_row(row, kc.get(code, []), fdate)
            backfills += n_fill
            for h, st in status.items():
                status_count[(h, st)] = status_count.get((h, st), 0) + 1
            changed = True
        if changed:
            with open(fp, 'w', encoding='utf-8') as f:
                json.dump(data, f, ensure_ascii=False, indent=2, default=str)

    detail = []
    for h in HOLDS:
        parts = [f'{st}={status_count.get((h, st), 0)}'
                 for st in (FILLED, PENDING, NO_KLINE, NO_ENTRY)
                 if status_count.get((h, st), 0)]
        detail.append(f"D+{h} " + ('/'.join(parts) if parts else '无样本'))
    print(f"  ✅ 回填完成: {backfills} 条新终值  (回填日={today})")
    print(f"  ⏳ 各持有期状态: {' | '.join(detail)}  (pending=未到期, 终值保持 null)")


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

    archives, skipped = load_valid_archives(history_path)
    _print_archive_summary(archives, skipped)
    if not archives:
        print(f"  ℹ️ history/ 里还没有字段完整的归档, 无统计数据")
        return

    print(f"\n{'═'*70}")
    print(f"📊 信号健康度统计  (基于 {len(archives)} 天归档, 已排除旧口径/字段缺失归档)")
    print(f"{'═'*70}")

    # key = (strategy_short, score_bucket, phase) → list of d1_gain (None 表示未回填)
    buckets = {}
    skipped_v1 = 0

    for fp, data in archives:
        sent = data.get('sentiment') or {}
        phase = sent.get('phase', '未知')
        # 主板口径 v1 档的 phase 与全市场口径不可比 → 单独记"未分桶", 不污染五档
        if (sent.get('phase_version') or 'v1') != 'v2-fullmarket':
            skipped_v1 += 1
            phase = 'v1-未分桶'
        for short in STRATEGY_KEYS:
            for row in data.get(short, []):
                score = row.get('score', 0) or 0
                if score < 50:   sb = '0-50'
                elif score < 70: sb = '50-70'
                else:            sb = '70+'
                key = (short, sb, phase)
                buckets.setdefault(key, []).append(row)

    # 输出 table
    if skipped_v1:
        print(f"  ℹ️ 已排除 {skipped_v1} 个 v1 归档出五档 (主板口径/旧阈值, 单独记为 v1-未分桶)")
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
# 3-B. 按策略输出 D+3 / D+5 持有期风险统计
#      口径 = 与 --backfill 的 D+1 完全一致 (只改持有终点):
#      买入 = 归档日 D0 收盘, 卖出 = 第 h 个交易日收盘, 未扣费/未剔一字板
#      (未扣费/未剔一字板与 D+1 现状一致; 迁移到合法 T+1 口径属「待定」,
#       见 docs/D+5回填-口径与结果-v1.md §2)
#      未到期 (pending) 不进分母, 不许当 0; n<30 一律「样本不足」不给结论
# ============================================================
def _p10(gains):
    """P10 = 10% 分位 (线性插值, statistics.quantiles inclusive); n<2 直接返回唯一值."""
    import statistics
    if len(gains) == 1:
        return gains[0]
    return statistics.quantiles(gains, n=10, method='inclusive')[0]


def print_hold_stats(history_path=None, holds=(3, 5)):
    if history_path is None:
        history_path = os.path.join(_HERE, 'history')
    archives, skipped = load_valid_archives(history_path)
    _print_archive_summary(archives, skipped)
    if not archives:
        print("  ℹ️ 无合格归档, 跳过持有期统计")
        return

    rows_by_short = {s: [] for s in STRATEGY_KEYS}
    for fp, data in archives:
        for short in STRATEGY_KEYS:
            full_key = STRATEGY_FULL.get(short, short)
            rows_by_short[short].extend(data.get(full_key, data.get(short, [])) or [])

    print(f"\n{'═'*96}")
    print(f"📈 持有期统计 D+{ '/D+'.join(str(h) for h in holds) }  (归档回填口径: D0 收盘买 → 第 h 日收盘卖; 未扣费/未剔一字板)")
    print(f"   n<{T1_MIN_SAMPLE} 一律「样本不足」; 未到期 (pending) 不进分母, 终值保持 null 不插值")
    print(f"{'═'*96}")
    header = (f"{'策略':<4} {'持有':<4} {'候选':>4} {'样本n':>5} {'未出终值':>7} "
              f"{'胜率':>7} {'期望%':>7} {'跌7%':>6} {'跌停%':>6} {'P10':>7} {'中位':>7} {'结论':<8}")
    print(header)
    print('-' * len(header))

    unfilled_detail = {}
    for short in STRATEGY_KEYS:
        rows = rows_by_short[short]
        for hold in holds:
            gains = [float(r[f'd{hold}_gain']) for r in rows if _is_num(r.get(f'd{hold}_gain'))]
            unfilled = [r for r in rows if not _is_num(r.get(f'd{hold}_gain'))]
            for r in unfilled:
                st = r.get(STATUS_FIELD.format(h=hold)) or 'unknown'
                unfilled_detail[(hold, st)] = unfilled_detail.get((hold, st), 0) + 1
            n = len(gains)
            if n == 0:
                cells = ['--'] * 7
                verdict = '样本不足'
            else:
                wr = sum(1 for g in gains if g > 0) / n
                avg = sum(gains) / n
                down7 = sum(1 for g in gains if g <= T1_DROP7_LINE) / n
                limitdown = sum(1 for g in gains if g <= T1_LIMITDOWN_LINE) / n
                cells = [f"{wr*100:.1f}%", f"{avg:+.2f}", f"{down7*100:.1f}%",
                         f"{limitdown*100:.1f}%", f"{_p10(gains):+.2f}",
                         f"{sorted(gains)[n//2]:+.2f}" if n % 2 else
                         f"{(sorted(gains)[n//2-1]+sorted(gains)[n//2])/2:+.2f}"]
                verdict = '样本不足' if n < T1_MIN_SAMPLE else '可参考'
            print(f"{short:<4} D+{hold:<2} {len(rows):>4} {n:>5} {len(unfilled):>7} "
                  f"{cells[0]:>7} {cells[1]:>7} {cells[2]:>6} {cells[3]:>6} "
                  f"{cells[4]:>7} {cells[5]:>7} {verdict:<8}")

    if unfilled_detail:
        parts = [f"D+{h} {st}={cnt}" for (h, st), cnt in sorted(unfilled_detail.items())]
        print(f"  ⏳ 未出终值明细: {' | '.join(parts)}  (pending=未到期, no_kline=拉不到日K)")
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
    archives, skipped = load_valid_archives(history_path)
    _print_archive_summary(archives, skipped)
    if not archives:
        print("  ℹ️ 无字段完整的归档, 跳过 rule-diff")
        return

    print(f"\n{'═'*60}")
    print(f"🔬 Rule-Diff 回测  (基于 {len(archives)} 天归档)")
    print(f"{'═'*60}")

    for fp, d in archives[-5:]:  # 只看最近 5 天
        date = os.path.basename(fp).replace('.json', '')
        sent = d.get('sentiment', {})
        # 与 phase 判定同源: 优先真实炸板率 (含盘中跳水), 旧归档回退 pool 口径
        new_blow = sent.get('blow_up_true_rate', sent.get('blow_up_rate', 0)) or 0
        new_phase = sent.get('phase', '')
        ver = sent.get('phase_version') or 'v1'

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
        ice_line = float(RULES['参数']['BLOW_UP_PAUSE'])
        if ver != 'v2-fullmarket':
            phase_changed = f'⚠️ v1 归档 (口径 {sent.get("rate_caliber") or "main_board"}), 与新线 {ice_line:.0f}% 不可直接比较'
        elif new_blow >= ice_line and new_phase != '冰点/退潮':
            phase_changed = f'⚠️ 新炸板率 {new_blow:.0f}% ≥{ice_line:.0f}% 本应冰点但归档 phase={new_phase}'

        print(f"  {date}: [{ver}] phase={new_phase} | 真实炸板率={new_blow:.2f}% | 旧MAX_MV候选={old_mv_pool} 新MAX_MV候选={new_mv_pool} {phase_changed}")
    print()


# ============================================================
# 5. 三层记忆: 输出策略×phase×持有期 胜率权重 (run_all 自动读)
#    lessons #52: 按持有期分别输出权重 (s3 尾盘买入适合 D+3, s1 竞价追板适合 D+1)
# ============================================================
def export_weights(history_path=None, out_path=None):
    if history_path is None:
        history_path = os.path.join(_HERE, 'history')
    if out_path is None:
        out_path = os.path.join(_HERE, 'strategy_weights.json')
    archives, skipped = load_valid_archives(history_path)
    _print_archive_summary(archives, skipped)
    if not archives:
        print("  ℹ️ 无符合 zb_pool_abcd_v1 契约的归档, 不覆盖现有权重文件, 跳过 weights")
        return {}

    # (short, phase, hold) → [gain, ...]
    buckets = {}
    skipped_v1 = 0   # 旧口径档计数 (v1 不与 v2 五档混算)
    for fp, d in archives:
        sent = d.get('sentiment') or {}
        phase = sent.get('phase', '未知')
        # 主板口径 v1 档的 phase 与全市场口径不可比 → 单独记"未分桶", 不污染五档
        if (sent.get('phase_version') or 'v1') != 'v2-fullmarket':
            skipped_v1 += 1
            phase = 'v1-未分桶'
        for short in STRATEGY_KEYS:
            if short in SHADOW_KEYS: continue   # 影子策略不进权重导出 (lessons #59)
            full_key = STRATEGY_FULL.get(short, short)
            rows = d.get(full_key, d.get(short, []))
            for row in rows:
                for hold in HOLDS:
                    g = row.get(f'd{hold}_gain')
                    if g is not None:
                        buckets.setdefault((short, phase, hold), []).append(g)

    if skipped_v1:
        print(f"  ℹ️ {skipped_v1} 个 v1 归档已放入「v1-未分桶」, 不与 v2 五档混算")
    weights = {}
    for (short, phase, hold), gains in sorted(buckets.items()):
        n = len(gains)
        if n < 1: continue
        wr = sum(1 for g in gains if g > 0) / n
        avg = sum(gains) / n
        # 样本 < 3 给默认 0.5, 样本 ≥ 3 权重 = 胜率^2
        w = round(wr ** 2, 2) if n >= 3 else 0.5
        weights.setdefault(short, {}).setdefault(phase, {})[hold] = {
            'win_rate': round(wr, 2),
            'avg_gain': round(avg, 4),
            'samples': n,
            'weight': w,
        }

    if not weights:
        # 没有合格回填样本时不覆盖现有权重文件, 避免把可追溯的历史权重清空
        print("  ⚠️ 无合格回填样本 (口径合格且已回填), 保留现有 strategy_weights.json 不覆盖")
        return {}
    with open(out_path, 'w', encoding='utf-8') as f:
        json.dump(weights, f, ensure_ascii=False, indent=2)
    total = sum(1 for s in weights.values() for p in s.values() for h in p.values())
    print(f"  ✅ 策略权重已输出: {out_path}")
    print(f"  📊 覆盖 {len(weights)} 策略 × {len(set((s,p) for s,v in weights.items() for p in v))} phase × {len(HOLDS)}持有期 = {total} 组合")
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
        print_hold_stats()

    if args.rule_diff:
        rule_diff()

    if args.weight or args.all:
        print("\n▶ export_weights (三层记忆)")
        export_weights()


if __name__ == '__main__':
    main()
