#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""持仓盯盘 (10:00~14:30) —— 用户体系: "我只盯持仓股的封单和板块梯队"。

输入 state/holdings.json (与 tools/holdings_risk.py 同一份, 本地隐私文件, .gitignore):
  {"holdings": [{"code": "600000", "name": "示例", "cost": 10.0, "industry": "银行",
                 "yesterday_zt": true, "yesterday_seal": 1.2e8}]}
  · yesterday_zt   : 昨日是否涨停 (缺 → 无法判断"断板", 该项 unknown 不猜)
  · yesterday_seal : 昨日封单金额 (元, 可选; 有它才能算"封单腰斩")
  · industry       : 缺则用今日涨停池的行业字段反查

每题盘中要回答的三件事:
  ① 封单还在不在   : 今日封单 / 流通市值, 与昨日封单比较是否腰斩
  ② 炸没炸板       : 今日炸板次数 (≥1 = 卖一半; 炸后没回封 = 清仓)
  ③ 板块还有没有梯队: 所属行业今日涨停家数 + 板块内最高板是否还在 (龙头断板且无梯队 → 全走)

口径: 动作只按 RULES['出场规则'] 的持仓管理口径给建议, 不下单、不改选股。
数据源: 腾讯 gtimg 实时 + 东财涨停池; 取不到 → 该项 unknown (不按 0 猜)。

用法:
  python3 tools/positions_watch.py
  python3 tools/positions_watch.py --json
"""
import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

DEFAULT_PATH = os.path.join(ROOT, 'state', 'holdings.json')
ZT_PCT = 9.8          # 主板涨停判定
SEAL_HALVE = 0.5      # 封单 ≤ 昨日 × 0.5 视为腰斩


def _load(path):
    try:
        with open(path, encoding='utf-8') as f:
            doc = json.load(f)
    except (OSError, ValueError):
        return None, f'持仓文件不可读: {path}'
    rows = doc.get('holdings') if isinstance(doc, dict) else doc
    if not isinstance(rows, list):
        return None, '持仓文件格式不对 (需要 holdings 数组)'
    return rows, None


def _f(v, d=None):
    try:
        if v is None or v == '':
            return d
        return float(v)
    except (TypeError, ValueError):
        return d


def _tier(zt_by_ind, ind):
    """板块梯队: 该行业今日涨停家数与最高连板。"""
    nodes = zt_by_ind.get(ind) or []
    boards = [int(_f((z or {}).get('连板数'), 1) or 1) for z in nodes]
    return {'zt_count': len(nodes), 'max_board': max(boards) if boards else None}


def analyze(path=DEFAULT_PATH, quote_fn=None, zt_fn=None, zb_fn=None):
    """返回 {'holdings': [...], 'summary': {...}, 'errors': [...]}"""
    holds, err = _load(path)
    out = {'path': path, 'holdings': [], 'errors': [err] if err else [],
           'basis': '动作按 出场规则·持仓管理口径; 数据=腾讯实时+东财涨停池; 缺数据标 unknown 不猜'}
    if holds is None:
        out['summary'] = {'n': 0, 'unknown': 0}
        out['errors'].append('没有持仓数据 → 无法盯盘 (空仓也无需盯盘)')
        return out

    if quote_fn is None or zt_fn is None:
        try:
            import run_all as R
            quote_fn = quote_fn or R.fetch_realtime
            zt_fn = zt_fn or R.fetch_zt_pool
            zb_fn = zb_fn or R.fetch_zb_pool
        except (ImportError, OSError) as e:
            out['errors'].append(f'取数模块不可用: {type(e).__name__}: {e}')
            out['summary'] = {'n': 0, 'unknown': 0}
            return out

    zt_meta = {}
    try:
        zt_meta = zt_fn() or {}
    except (OSError, ValueError, TypeError, KeyError) as e:
        out['errors'].append(f'涨停池取不到: {type(e).__name__}: {e}')
    pool = zt_meta.get('pool') or []
    by_code = {str(z.get('代码') or ''): z for z in pool}
    # 炸板池: 收盘炸板未回封的票不在涨停池里, 只能从这里认 (取不到 → 该项 unknown)
    zb_codes = None
    if zb_fn is not None:
        try:
            zb_meta = zb_fn() or {}
            zb_codes = {str(z.get('代码') or '') for z in (zb_meta.get('pool') or [])}
        except (OSError, ValueError, TypeError, KeyError) as e:
            out['errors'].append(f'炸板池取不到 (炸板状态 unknown): {type(e).__name__}: {e}')
    zt_by_ind = {}
    for z in pool:
        ind = (z.get('行业') or '').strip()
        if ind:
            zt_by_ind.setdefault(ind, []).append(z)

    codes = [str(h.get('code') or '') for h in holds if h.get('code')]
    quotes = {}
    if codes:
        try:
            quotes = quote_fn(codes) or {}
        except (OSError, ValueError, TypeError, KeyError) as e:
            out['errors'].append(f'实时行情取不到: {type(e).__name__}: {e}')

    for h in holds:
        code = str(h.get('code') or '')
        name = h.get('name') or ''
        q = quotes.get(code) or {}
        z = by_code.get(code) or {}
        ind = (h.get('industry') or z.get('行业') or '').strip()
        pct = _f(q.get('pct'))
        zbc = _f(z.get('炸板次数'))
        mvyi = (_f(z.get('流通市值')) or 0) / 1e8 if z.get('流通市值') else None
        seal = _f(z.get('今日封单')) or 0
        seal_pct = (seal / (mvyi * 1e8) * 100) if (seal and mvyi) else None
        y_seal = _f(h.get('yesterday_seal'))
        tier = _tier(zt_by_ind, ind) if ind else {'zt_count': None, 'max_board': None}
        is_zt = (pct is not None and pct >= ZT_PCT) or bool(z)
        in_zb = bool(zb_codes and code in zb_codes)
        y_zt = h.get('yesterday_zt')

        acts, flags, clear = [], [], False
        if in_zb and not is_zt:
            acts.append('炸板未回封 → 清仓 (封板打开第二次无条件卖)')
            clear = True
        elif zbc is not None and zbc >= 1:
            if is_zt:
                acts.append('炸过板但已回封 → 卖一半落袋, 留一半看能否封死')
            else:
                acts.append('炸板未回封 → 清仓 (封板打开第二次无条件卖)')
                clear = True
        elif pct is None:
            flags.append('实时涨幅未知 → 不判封板状态')
        elif is_zt:
            acts.append('涨停封死 → 不动')
        if seal_pct is not None and seal_pct < 0.3:
            flags.append(f'封单仅占流通 {seal_pct:.2f}% (<0.3%) → 封板质量偏弱')
        if y_seal and seal:
            ratio = seal / y_seal
            if ratio <= SEAL_HALVE:
                acts.append(f'封单较昨日腰斩 ({ratio:.2f}×) → 减仓')
        if y_zt is True and is_zt is False and pct is not None:
            flags.append('昨日涨停今日断板')
            if tier['zt_count'] is not None and tier['zt_count'] <= 2:
                acts.append(f'断板 + 板块仅 {tier["zt_count"]} 只涨停 (无梯队) → 这只也走')
                clear = True
        if tier['zt_count'] is not None and tier['zt_count'] <= 2:
            flags.append(f'板块「{ind}」今日涨停 {tier["zt_count"]} 只 → 无梯队')
        if tier['max_board'] is not None and tier['max_board'] <= 1 and y_zt is True:
            flags.append('板块内已无连板 (龙头断板)')
        if not acts and pct is not None and not is_zt:
            # 没有任何离场触发时才给"持有观察" (避免和清仓动作同时出现在一张卡上)
            acts.append('未涨停但没触发离场条件 → 持有观察, 看是否重回均价线')

        status = 'unknown' if pct is None else ('zt' if is_zt else 'open')
        out['holdings'].append({
            'code': code, 'name': name, 'industry': ind, 'status': status,
            'pct': pct, 'price': _f(q.get('price')), 'cost': _f(h.get('cost')),
            'is_limit_up': is_zt, 'zbc': zbc, 'seal': seal or None,
            'seal_pct': round(seal_pct, 2) if seal_pct is not None else None,
            'tier': tier, 'actions': acts, 'flags': flags, 'clear': clear,
        })
    out['summary'] = {
        'n': len(out['holdings']),
        'unknown': sum(1 for r in out['holdings'] if r['status'] == 'unknown'),
        'zt': sum(1 for r in out['holdings'] if r['is_limit_up']),
        'dump': sum(1 for r in out['holdings'] if r.get('clear')),
    }
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description='持仓盯盘: 封单 / 炸板 / 板块梯队 → 动作建议')
    ap.add_argument('--path', default=DEFAULT_PATH)
    ap.add_argument('--json', action='store_true')
    a = ap.parse_args(argv)
    res = analyze(a.path)
    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    print(f"\n👀 持仓盯盘 ({res['summary']['n']} 只 · 涨停 {res['summary']['zt']} · "
          f"待清 {res['summary']['dump']} · 数据缺失 {res['summary']['unknown']})")
    for r in res['holdings']:
        pct = '—' if r['pct'] is None else f"{r['pct']:+.2f}%"
        seal_pct = '—' if r['seal_pct'] is None else f"{r['seal_pct']}%"
        zbc = '—' if r['zbc'] is None else f"{int(r['zbc'])}"
        ztn = '—' if r['tier']['zt_count'] is None else str(r['tier']['zt_count'])
        print(f"\n  {r['code']} {r['name']} [{r['industry'] or '行业未知'}] {pct} "
              f"封单 {seal_pct} 炸板 {zbc} 次 板块涨停 {ztn} 只")
        for act in r['actions']:
            print(f"     → {act}")
        for f in r['flags']:
            print(f"     · {f}")
    for e in res['errors']:
        print(f"  ⚠️ {e}")
    print(f"\n  口径: {res['basis']}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
