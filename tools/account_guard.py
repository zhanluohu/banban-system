#!/usr/bin/env python3
"""账户权益台账 + 回撤硬规则入口（人工录入，规则判定在 run_all.account_drawdown_guard）。

为什么需要它：`RULES['账户回撤']` 已经写进代码（峰值回撤 ≥10% → 归零观察 5 个交易日、
期间停推），但规则要生效必须先有一份**真实账户权益**。没有这份文件时闸门一律
`unknown`（不拦、也不按 0 猜），所以要有个录入入口，别让人手写 JSON。

用法:
  python3 tools/account_guard.py --show                       # 看当前状态
  python3 tools/account_guard.py --current 88000              # 记当前权益(峰值自动取 max)
  python3 tools/account_guard.py --current 88000 --peak 100000  # 手工覆盖峰值(重置账户时用)
  python3 tools/account_guard.py --current 120000 --reset      # 新账户/入金: 峰值重置为当前

文件: state/account.json
  {"peak_equity": 100000.0, "current_equity": 120000.0,
   "updated_at": "2026-12-21", "history": [{"date": "2026-12-21", "equity": 120000.0}]}
"""
import argparse
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

STATE_DIR = os.path.join(ROOT, 'state')
DEFAULT_PATH = os.path.join(STATE_DIR, 'account.json')
KEEP_HISTORY = 250


def load(path=DEFAULT_PATH):
    if not os.path.exists(path):
        return {}
    try:
        with open(path, encoding='utf-8') as f:
            doc = json.load(f)
        return doc if isinstance(doc, dict) else {}
    except (OSError, ValueError):
        return {}


def save(doc, path=DEFAULT_PATH):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(doc, f, ensure_ascii=False, indent=2)
    return path


def record(current, peak=None, reset=False, path=DEFAULT_PATH, today=None):
    """录入当前权益，返回写入后的文档。峰值只增不减（除非 --peak / --reset 显式重置）。"""
    cur = float(current)
    if cur <= 0:
        raise ValueError('current 必须为正数')
    doc = load(path)
    old_peak = doc.get('peak_equity')
    old_peak = float(old_peak) if isinstance(old_peak, (int, float)) and old_peak > 0 else None
    if peak is not None:
        new_peak = float(peak)
    elif reset or old_peak is None:
        new_peak = cur
    else:
        new_peak = max(old_peak, cur)
    day = today or time.strftime('%Y-%m-%d')
    hist = [h for h in (doc.get('history') or [])
            if isinstance(h, dict) and h.get('date') != day]
    hist.append({'date': day, 'equity': round(cur, 2)})
    hist = sorted(hist, key=lambda h: str(h.get('date')))[-KEEP_HISTORY:]
    doc = {'peak_equity': round(new_peak, 2), 'current_equity': round(cur, 2),
           'updated_at': day, 'history': hist}
    save(doc, path)
    return doc


def status(path=DEFAULT_PATH):
    """返回 (status_dict, 人类可读行)；规则判定复用 run_all 的唯一实现。"""
    try:
        from run_all import account_drawdown_guard
        st = account_drawdown_guard(path=path)
    except Exception as e:                                   # noqa: BLE001
        st = {'status': 'unknown', 'breached': False, 'drawdown_pct': None,
              'action': f'无法加载规则 ({type(e).__name__}: {e})', 'source': path}
    dd = st.get('drawdown_pct')
    line = (f"账户: 峰值 {st.get('peak_equity')} / 当前 {st.get('current_equity')} "
            f"/ 回撤 {dd}% / 阈值 -{st.get('threshold_pct')}% "
            f"/ 状态 {st.get('status')}")
    return st, line


def main(argv=None):
    ap = argparse.ArgumentParser(description='账户权益台账（回撤硬规则的数据来源）')
    ap.add_argument('--current', type=float, help='当前账户总权益（元）')
    ap.add_argument('--peak', type=float, help='手工指定峰值（重置账户/入金时用）')
    ap.add_argument('--reset', action='store_true', help='峰值重置为当前值')
    ap.add_argument('--show', action='store_true', help='只查看状态，不写入')
    ap.add_argument('--path', default=DEFAULT_PATH, help=f'文件路径（默认 {DEFAULT_PATH}）')
    a = ap.parse_args(argv)

    if a.current is not None:
        doc = record(a.current, peak=a.peak, reset=a.reset, path=a.path)
        print(f"✅ 已写入 {a.path}: 峰值 {doc['peak_equity']} / 当前 {doc['current_equity']}")
    st, line = status(a.path)
    print(line)
    if st.get('action'):
        print(f"   {st['action']}")
    if st.get('status') == 'breached':
        print('   ⚠️ 硬规则已触发: 该状态会让 run_all 停推并给出 0 仓位')
    return 0


if __name__ == '__main__':
    sys.exit(main())
