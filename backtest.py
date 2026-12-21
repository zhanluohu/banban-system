#!/usr/bin/env python3
"""
📊 打板系统 — P0 回测闭环

功能:
  archive_daily       归档 (--archive / --all)
  backfill_results     新浪日K回填 D+1/D+3/D+5 (--backfill / --all)
  print_signal_health  按 策略×score×phase 统计 D+1 胜率/均盈/均亏/盈亏比 (--stats / --all)
                       (持有期 D+1/D+3/D+5 的维度只在 --weight 导出时使用)
  rule_diff            归档 phase/炸板率复核 (--rule-diff; MAX_MV 候选代理已废弃)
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
                     CALIBER_V1, sentiment_caliber, RULES, T1_ENTRY_BASIS,
                     T1_ARCHIVE_CALIBER, WEIGHT_MIN_SAMPLES)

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
        except Exception:
            pass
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
    except Exception:
        pass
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
    raw_fusion = None
    if os.path.exists(run_json):
        try:
            with open(run_json, 'r', encoding='utf-8') as f:
                raw = json.load(f)
            source_session = (raw.get('hot_boards') or {}).get('session')
            raw_fusion = raw.get('fusion')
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

    # 归档字段: code/name/score/lb/zb/seal_min + reasons (2026-12-21 补)
    #   reasons 是当日信号「为什么选它」的唯一留存 —— 原先只在当日 JSON 里,
    #   归档被精简掉 → 复盘只能看盈亏, 不能按理由归因. 只存字符串列表,
    #   非列表/None 一律归一为空列表 (与 run_all 的 reasons 永不为 null 约定一致).
    slim = {}
    for short in STRATEGY_KEYS:
        arr = strategies.get(short, []) or []
        slim[short] = []
        for r in arr:
            raw_reasons = r.get('reasons')
            if isinstance(raw_reasons, str):
                reasons = [raw_reasons]
            elif isinstance(raw_reasons, (list, tuple)):
                reasons = [str(x) for x in raw_reasons if x is not None]
            else:
                reasons = []
            slim[short].append({
                'code':   str(r.get('code', '')),
                'name':   str(r.get('name', '')),
                'score':  r.get('score', 0),
                'lb':     r.get('lb', r.get('连板数', 1)),
                'zb':     r.get('zb', r.get('炸板次数', 0)),
                'seal_min': r.get('seal_min', r.get('首次封板时间', 9999)),
                'reasons': reasons,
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
    # 🔗 融合榜: 只读视图一起入库, 便于日后回测"共识"到底有没有用;
    #    不进 slim (slim 是策略键 → 候选列表), 也不参与 d1_gain 回填/权重统计.
    if isinstance(raw_fusion, dict) and raw_fusion.get('rows'):
        payload['fusion'] = raw_fusion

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
# ============================================================
def _gain_filled(row, hold):
    """该持有期是否已有数字收益 (None/缺失 = 未到期或上次没取到 K 线, 需重试)."""
    v = row.get(f'd{hold}_gain')
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def backfill_results(history_path=None):
    """回填 d1/d3/d5 (P0-5): 按各自到期日回填, 不再要求归档距今 ≥5 天.

    - D+1 收盘出来后即可回填 d1_gain (归档日早于今天即可入队);
    - d3/d5 各自等自己的第 3/5 个交易日 K 线出现才写, 未到期不写、不写 None,
      下次运行继续补 (旧实现统一卡 5 天, 且把未到期写成 None 后永久跳过);
    - 已有数字的持有期不重算, 只补缺的。
    """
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
            d = datetime.strptime(name, '%Y-%m-%d').date()
        except ValueError:
            continue
        if d >= datetime.now().date():
            print(f"  ⏩ 跳过 {name} (归档日不早于今天, D+1 收盘还没出)")
            continue
        candidates.append((fp, name))

    if not candidates:
        print(f"  ℹ️ 没有早于今天的归档可回填 (D+1 收盘出来后即可回填)")
        return

    print(f"  🔍 需要回填的归档文件: {len(candidates)} 个 (D+1 次日即可回填; d3/d5 按各自到期日)")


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
            except Exception:
                kc[c] = []

    backfills = 0
    skipped = 0
    pending = 0
    for fp, refs, data, fdate in file_structure:
        changed = False
        for short, idx, code, full_key in refs:
            rows = data[full_key] if full_key in data else data[short]
            row = rows[idx]
            # None / 缺失 = 未到期或上次没取到 K 线 → 本次重试; 只有数字才算已回填
            if all(_gain_filled(row, h) for h in HOLDS):
                continue
            klines = kc.get(code, [])
            if not klines:
                skipped += 1          # 不写 None: 下次运行继续补
                continue
            # 找买入日索引 (归档日或之后最近交易日)
            buy_idx = None
            for i, k in enumerate(klines):
                if k['day'] >= fdate:
                    buy_idx = i
                    break
            if buy_idx is None:
                skipped += 1; continue
            buy_close = float(klines[buy_idx]['close'])
            max_gain_overall = row.get('d_max_gain_overall', -999)
            if not isinstance(max_gain_overall, (int, float)) or isinstance(max_gain_overall, bool):
                max_gain_overall = -999
            wrote = False
            for hold in HOLDS:
                sell_idx = buy_idx + hold
                if sell_idx >= len(klines):
                    pending += 1      # 该持有期还没到期: 不写, 下次继续
                    continue
                if _gain_filled(row, hold):
                    continue          # 已回填过的持有期不重算
                sc = float(klines[sell_idx]['close'])
                gain = round((sc/buy_close - 1)*100, 2)
                ph = max(float(klines[j]['high']) for j in range(buy_idx+1, sell_idx+1))
                mg = round((ph/buy_close - 1)*100, 2)
                row[f'd{hold}_gain'] = gain
                row[f'd{hold}_max_gain'] = mg
                row[f'd{hold}_day'] = klines[sell_idx]['day']
                if mg > max_gain_overall:
                    max_gain_overall = mg
                backfills += 1
                wrote = True
            if wrote and max_gain_overall > -999:
                row['d_max_gain_overall'] = round(max_gain_overall, 2)
            changed = changed or wrote
        if changed:
            with open(fp, 'w', encoding='utf-8') as f:
                json.dump(data, f, ensure_ascii=False, indent=2, default=str)

    print(f"  ✅ 回填完成: {backfills} 条回填 | {skipped} 条缺K线跳过 | "
          f"{pending} 条持有期未到期 (下次继续)  (回填日={today})")


# ============================================================
# 3. 统计信号胜率
# ============================================================
def print_signal_health(history_path=None):
    """
    按 s1~s11 × score区间(未评分,0-50,50-70,70+) × phase(冰点/分歧/震荡/回暖/主升)
    输出: 胜率%, 平均盈利%, 平均亏损%, 盈亏比, 样本数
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
    print(f"口径: 本表 d1_gain = {T1_ARCHIVE_CALIBER['entry_basis_desc']} → "
          f"{T1_ARCHIVE_CALIBER['exit_desc']}, {T1_ARCHIVE_CALIBER['return_basis_desc']}; "
          f"与 backtest_history 的合法 T+1 净收益 (扣 0.3%) 不可混算")
    print("分组: entry_basis=d0_close 的归档基准与真实入场一致; d1_open/none 只作诊断")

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
                raw_score = row.get('score')
                if not isinstance(raw_score, (int, float)) or isinstance(raw_score, bool):
                    sb = '未评分'
                elif raw_score < 50:   sb = '0-50'
                elif raw_score < 70:   sb = '50-70'
                else:                  sb = '70+'
                key = (short, sb, phase)
                buckets.setdefault(key, []).append(row)

    # 输出 table (P0-4): 按 entry_basis 分组, d0_close 与 d1_open/none 不共表、不合计
    if skipped_v1:
        print(f"  ℹ️ 已排除 {skipped_v1} 个 v1 归档出五档 (主板口径/旧阈值, 单独记为 v1-未分桶)")
    groups = (
        ('d0_close',
         'A. d0_close 组 — 归档基准与真实入场一致 (D0 收盘买), 本组数字可直接引用',
         lambda s: T1_ENTRY_BASIS.get(s) == 'd0_close'),
        ('d1_open/none',
         'B. d1_open / none 组 — 真实入场不是 D0 收盘, 本组 d1_gain 只作诊断, 不得引用',
         lambda s: T1_ENTRY_BASIS.get(s) != 'd0_close'),
    )
    for _gname, title, keep in groups:
        items = [(k, v) for k, v in sorted(buckets.items()) if keep(k[0])]
        print(f"\n{title}")
        if not items:
            print('  (本组无归档样本)')
            continue
        header = (f"{'策略':<4} {'score':<7} {'phase':<10} {'样本':>5} {'已回填':>6} "
                  f"{'胜率':>7} {'均盈%':>7} {'均亏%':>7} {'盈亏比':>6} {'entry_basis':<11}")
        print(header)
        print('-' * len(header))

        total_rows = 0
        win_rows = 0
        total_win_n = 0
        total_loss_n = 0
        total_win_sum = 0.0
        total_loss_sum = 0.0
        for key, rows in items:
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
                total_win_n += len(wins)
                total_loss_n += len(losses)
                total_win_sum += sum(wins)
                total_loss_sum += sum(losses)
            basis = T1_ENTRY_BASIS.get(short, 'none')
            print(f"{short:<4} {sb:<7} {phase:<10} {len(rows):>5} {n_fill:>6} {win_rate:>7} "
                  f"{avg_gain:>7} {avg_loss:>7} {pf_ratio:>6} {basis:<11}")

        if total_rows > 0:
            overall_wr = f"{win_rows/total_rows*100:.1f}%"
            overall_gain = f"{total_win_sum/total_win_n:+.2f}" if total_win_n else '--'
            overall_loss = f"{total_loss_sum/total_loss_n:+.2f}" if total_loss_n else '--'
            overall_pf = (f"{(total_win_sum/total_win_n)/abs(total_loss_sum/total_loss_n):.2f}"
                          if total_win_n and total_loss_n and total_loss_sum != 0 else '--')
            print('-' * len(header))
            print(f"{'📌 合计':<34} {total_rows:>5} {total_rows:>6} {overall_wr:>7} "
                  f"{overall_gain:>7} {overall_loss:>7} {overall_pf:>6} {_gname:<11}")
    print()


# ============================================================
# 4. Rule-Diff 回测：对比新旧规则在历史归档上的差异
# ============================================================
def rule_diff(history_path=None):
    """
    复核归档 phase 与真实炸板率口径 (lessons #50/#51):
    - 旧/新炸板率口径差异: 归档只存结果, 旧口径无法离线重算
    - MAX_MV 新旧候选对比: 归档未存市值, 已下线 score≥50/≥30 的代理口径
    输出: 每日 phase 变更提示 + 归档候选数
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

        total_candidates = sum(len(d.get(short, []) or []) for short in STRATEGY_KEYS)

        phase_changed = ''
        ice_line = float(RULES['参数']['BLOW_UP_PAUSE'])
        if ver != 'v2-fullmarket':
            phase_changed = f'⚠️ v1 归档 (口径 {sent.get("rate_caliber") or "main_board"}), 与新线 {ice_line:.0f}% 不可直接比较'
        elif new_blow >= ice_line and new_phase != '冰点/退潮':
            phase_changed = f'⚠️ 新炸板率 {new_blow:.0f}% ≥{ice_line:.0f}% 本应冰点但归档 phase={new_phase}'

        print(f"  {date}: [{ver}] phase={new_phase} | 真实炸板率={new_blow:.2f}% | "
              f"归档候选={total_candidates} | MAX_MV候选对比=不可计算(归档无市值字段, score代理已废弃) {phase_changed}")
    print()


# ============================================================
# 5. 三层记忆: 输出策略×phase×持有期 胜率权重 (run_all 自动读)
#    lessons #52: 按持有期分别输出权重 (s3 尾盘买入适合 D+3, s1 竞价追板适合 D+1)
# ============================================================
def shrunk_weight(win_rate, n):
    """样本量收缩后的权重: 中性 0.5 ← 随样本量向「胜率²」靠拢 (lessons #79).

    n=0 → 0.5; n=WEIGHT_MIN_SAMPLES(30) 及以上 → 完全采用 win_rate².
    中间按置信度 n/30 线性插值, 避免 5 个样本 win_rate=1.0/0.0 直接变成 1.0/0 权重.
    """
    try:
        wr = float(win_rate)
    except (TypeError, ValueError):
        return 0.5
    sample_w = wr ** 2 if n >= 3 else 0.5
    conf = min(1.0, max(0.0, n / float(WEIGHT_MIN_SAMPLES)))
    return round(0.5 + (sample_w - 0.5) * conf, 2)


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
        # 样本不足 30 时向中性 0.5 收缩 (置信度 n/30), 30 及以上完全采用 胜率²
        w = shrunk_weight(wr, n)
        weights.setdefault(short, {}).setdefault(phase, {})[hold] = {
            'win_rate': round(wr, 2),
            'avg_gain': round(avg, 4),
            'samples': n,
            'weight': w,
            'weight_source': 'sample' if n >= WEIGHT_MIN_SAMPLES else 'shrunk',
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

    if args.rule_diff:
        rule_diff()

    if args.weight or args.all:
        print("\n▶ export_weights (三层记忆)")
        export_weights()


if __name__ == '__main__':
    main()
