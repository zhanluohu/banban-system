"""下行风险口径快照 (纯函数, 不联网).

数据源: `backtest_out/hb_*.md` 的 §3「结果统计」逐策略表 + 文件末尾「合成组合」段.
产物:
  - `strategies[short][caliber]` — caliber ∈ {'legal_t1','d3','d5'};
    字段: n / win_rate / mean / median / p10 / down7_pct / limit_down_pct /
    avg_win / avg_loss / profit_factor. 合法 T+1 = D+1 开盘买 → D+2 收盘卖
    (s6 为 D 收盘买 → D+1 收盘卖), 逐笔已扣双边 0.3% 成本.
  - `synthetic` — 同日同票去重 / 等权 / 已扣成本后的组合层面统计
    (n=8099, 胜率 40.8%, 均值/中位 -0.72%/-1.16%, P10 -7.89%,
    跌破 -7% 12.7%, 跌停 4.2%).

用途: run_all.run() 给每条候选挂 `row['downside']` 与输出 `downside_risk` 块;
只读展示/审计, 不参与选股/排序/仓位/推送. 缺报告或缺该策略 → None, 不猜.
"""
import os
import re

REPORT_DIRNAME = 'backtest_out'
_REPORT_RE = re.compile(r'^hb_(\d{8})_(\d{8})\.md$')
_CALIBER_KEY = {'合法T+1': 'legal_t1', 'D+3诊断': 'd3', 'D+5诊断': 'd5'}
CALIBER_DESC = {
    'legal_t1': '合法T+1 (D+1开盘买→D+2收盘卖; s6=D收盘买→D+1收盘卖), 已扣双边0.3%',
    'd3': 'D+3诊断持有期, 已扣双边0.3%',
    'd5': 'D+5诊断持有期, 已扣双边0.3%',
}

_METRIC_PATTERNS = {
    'n': r'\bn=(\d+)',
    'win_rate': r'胜率=(-?\d+(?:\.\d+)?)%',
    'mean': r'均值=(-?\d+(?:\.\d+)?)%',
    'median': r'中位=(-?\d+(?:\.\d+)?)%',
    'p10': r'P10=(-?\d+(?:\.\d+)?)%',
    'down7_pct': r'跌破-7%=(-?\d+(?:\.\d+)?)%',
    'limit_down_pct': r'跌停=(-?\d+(?:\.\d+)?)%',
    'avg_win': r'均盈=(-?\d+(?:\.\d+)?)%',
    'avg_loss': r'均亏=(-?\d+(?:\.\d+)?)%',
    'profit_factor': r'盈亏比=(-?\d+(?:\.\d+)?)',
}


def _repo_root():
    return os.path.dirname(os.path.abspath(__file__))


def pick_latest_report(out_dir=None):
    """选最新结束日 + 同结束日里交易日最多 (起始日最早) 的 hb_*.md; 没有 → None."""
    base = os.path.join(out_dir, REPORT_DIRNAME) if out_dir else os.path.join(_repo_root(), REPORT_DIRNAME)
    if not os.path.isdir(base):
        return None
    best = None
    try:
        names = os.listdir(base)
    except OSError:
        return None
    for name in names:
        m = _REPORT_RE.match(name)
        if not m:
            continue
        start, end = m.group(1), m.group(2)
        key = (end, -int(start))
        if best is None or key > best[0]:
            best = (key, os.path.join(base, name))
    return best[1] if best else None


def parse_metric_line(text):
    """解析 `n=156 胜率=37.8% 均值=-0.98% ...` 一行; 缺项为 None."""
    res = {}
    for field, pat in _METRIC_PATTERNS.items():
        m = re.search(pat, text or '')
        if not m:
            res[field] = None
        elif field == 'n':
            res[field] = int(m.group(1))
        else:
            res[field] = float(m.group(1))
    return res


def _parse_synthetic(text):
    def grab(pat, cast=float):
        m = re.search(pat, text)
        return cast(m.group(1)) if m else None

    out = {
        'raw_n': grab(r'\|\s*逐笔样本\s*\|\s*(\d+)', int),
        'n': grab(r'\|\s*去重后 n\s*\|\s*(\d+)', int),
        'dedup_removed': grab(r'\|\s*去重后 n\s*\|\s*\d+（去掉重复 (\d+) 笔）', int),
        'win_rate': grab(r'\|\s*胜率\s*\|\s*(-?\d+(?:\.\d+)?)%'),
        'mean': None,
        'median': None,
        'p10': grab(r'\|\s*P10\s*\|\s*(-?\d+(?:\.\d+)?)%'),
        'down7_pct': None,
        'limit_down_pct': None,
        'negative_strategies': grab(r'\|\s*净负策略\s*\|\s*(\d+/\d+)', str),
    }
    m = re.search(r'\|\s*均值 / 中位\s*\|\s*(-?\d+(?:\.\d+)?)%\s*/\s*(-?\d+(?:\.\d+)?)%', text)
    if m:
        out['mean'], out['median'] = float(m.group(1)), float(m.group(2))
    m = re.search(r'\|\s*跌破\s*-7%\s*/\s*跌停\s*\|\s*(-?\d+(?:\.\d+)?)%\s*/\s*(-?\d+(?:\.\d+)?)%', text)
    if m:
        out['down7_pct'], out['limit_down_pct'] = float(m.group(1)), float(m.group(2))
    if out['n'] is None and out['win_rate'] is None and out['down7_pct'] is None:
        return None
    return out


def _parse_window(text, synthetic):
    m = re.search(r'\|\s*样本窗口\s*\|\s*(\d{8})\s*~\s*(\d{8})（(\d+)\s*个可用交易日）', text)
    if not m:
        m2 = re.search(r'^#.*?\((\d{8})\s*~\s*(\d{8})\)', text, re.M)
        if m2:
            return {'start': m2.group(1), 'end': m2.group(2), 'trading_days': None}
        return {'start': None, 'end': None, 'trading_days': None}
    return {'start': m.group(1), 'end': m.group(2), 'trading_days': int(m.group(3))}


def parse_report_stats(path):
    """解析一份 hb_*.md; 返回 {source, name, window, strategies, synthetic}."""
    with open(path, encoding='utf-8') as f:
        text = f.read()
    strategies = {}
    for line in text.splitlines():
        if not line.startswith('|'):
            continue
        cells = [c.strip() for c in line.strip().strip('|').split('|')]
        if len(cells) < 3:
            continue
        short, caliber = cells[0], cells[1]
        if not re.fullmatch(r's\d+', short):
            continue
        ck = _CALIBER_KEY.get(caliber)
        if not ck:
            continue
        metrics = parse_metric_line(cells[2])
        if metrics['n'] is None and metrics['down7_pct'] is None:
            continue
        strategies.setdefault(short, {})[ck] = metrics
    synthetic = _parse_synthetic(text)
    return {
        'source': os.path.abspath(path),
        'name': os.path.basename(path),
        'window': _parse_window(text, synthetic),
        'strategies': strategies,
        'synthetic': synthetic,
    }


def load_snapshot(out_dir=None):
    """最新报告的解析结果; 没有报告 / 解析失败 → None (调用方标 unavailable)."""
    path = pick_latest_report(out_dir)
    if not path:
        return None
    try:
        return parse_report_stats(path)
    except (OSError, ValueError):
        return None


def _short_base(short, strategies):
    if short in strategies:
        return short
    base = str(short).split('_', 1)[0]
    return base if base in strategies else None


def attach_downside_risk(strategy_vars, snapshot=None, out_dir=None):
    """给每条候选写 `row['downside']` (策略级历史下行统计, 非个股预测), 返回输出块.

    - 有该策略 → row['downside'] = {caliber, source, window, legal_t1, d3, d5}
    - 报告里没有该策略 (s2/s4/s7/s11) 或字段缺失 → row['downside'] = None
    - 没有报告 → 全部 None, 块 status='unavailable', 不猜
    """
    if snapshot is None:
        snapshot = load_snapshot(out_dir)
    if not snapshot:
        block = {
            'status': 'unavailable',
            'caliber': 'legal_t1_net',
            'source': None,
            'window': None,
            'strategies': {},
            'synthetic': None,
            'no_report_strategies': sorted(strategy_vars),
            'note': '无回测报告 backtest_out/hb_*.md → 下行风险 unknown, 不猜',
        }
        for rows in strategy_vars.values():
            for row in (rows or []):
                if isinstance(row, dict):
                    row['downside'] = None
        return block
    strategies = snapshot.get('strategies') or {}
    window = snapshot.get('window') or {}
    name = snapshot.get('name')
    attached, missing = 0, set()
    for short, rows in strategy_vars.items():
        base = _short_base(short, strategies)
        st = strategies.get(base) if base else None
        legal = (st or {}).get('legal_t1')
        for row in (rows or []):
            if not isinstance(row, dict):
                continue
            if not st or not legal:
                row['downside'] = None
                missing.add(short)
                continue
            row['downside'] = {
                'caliber': 'legal_t1_net',
                'source': name,
                'window': window,
                'legal_t1': legal,
                'd3': st.get('d3'),
                'd5': st.get('d5'),
                'note': '策略级历史统计 (合法T+1 已扣双边0.3%成本), 不是个股预测',
            }
            attached += 1
    return {
        'status': 'ok',
        'caliber': 'legal_t1_net',
        'source': name,
        'window': window,
        'strategies': strategies,
        'synthetic': snapshot.get('synthetic'),
        'attached': attached,
        'no_report_strategies': sorted(missing),
        'note': ('策略级历史统计来自最新回测报告; 合法T+1 已扣双边0.3%成本, '
                 '不是个股预测; 报告未覆盖的策略为 None'),
    }
