#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""每日「全策略综合最优」页 —— 按钧哥要求：把所有策略合成，每天给 1-5 个最优票。

主推荐 = best_select 的综合最优榜（量价左侧筑底 + 板块共振 + 落盘资金/筹码 + 排雷，
全部先过 ST/退市/1元面值/微市值/低流动性硬闸）。市场阶段作为「执行仓位纪律」如实标注，
未知=不当看多、按最保守处理；绝不用「空仓」把页面留白糊弄。

边界：只出候选与证据，不接券商、不下单、不承诺收益。未落盘票的资金确认/排雷已标注。
"""
import argparse
import datetime as _dt
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))

import best_select  # noqa: E402
import tdx_reader as tdx  # noqa: E402
from strategies import dragon, chip_fund  # noqa: E402
import phase_strategy as ps  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DISCLAIMER = "以上为纪律工具输出，不构成投资建议。不接券商、不下单、不承诺收益。"


def _map_phase(raw):
    s = raw or ""
    for k, v in (("冰点", "冰点"), ("退潮", "退潮"), ("亢奋", "亢奋"),
                 ("发酵", "发酵"), ("复苏", "复苏"), ("回暖", "复苏")):
        if k in s:
            return v
    return None  # 未知/未知阶段


def _authoritative():
    try:
        d = json.load(open(os.path.join(ROOT, "run_all_result.json"), encoding="utf-8"))
        raw = (d.get("sentiment") or {}).get("phase")
        dt = d.get("date")
        if dt and len(str(dt)) == 8:
            dt = f"{str(dt)[:4]}-{str(dt)[4:6]}-{str(dt)[6:]}"
        return raw, _map_phase(raw), dt
    except Exception:
        return None, None, None


def build(date=None, top=5):
    raw, phase, adate = _authoritative()
    date = date or adate or _dt.date.today().isoformat()
    bars_date = tdx.last_date("600519") or date
    # 未知 → 最保守（按冰点/退潮同等对待，仓位上限 0，如实说明，不假装复苏）
    eff_phase = phase or "未知→保守"
    cap = ps.PHASE_POS_CAP.get(phase) if phase else 0

    bs = best_select.rank(bars_date, top=top)
    buys = [{"rank": i + 1, "code": x["code"], "name": x.get("name") or "—",
             "score": x["final_score"], "close": x["close"], "mv_yi": x.get("mv_yi"),
             "dist_high_250": x["dist_high_250"], "turnover": x.get("turnover"),
             "tags": x["tags"], "notes": x["notes"]} for i, x in enumerate(bs["top"])]

    dg = dragon.build(bars_date, top_n=5, min_lianban=2)
    dragons = [{"code": x["code"], "name": x.get("name") or "—", "lianban": x["lianban"],
                "leader": x["is_sector_leader"], "amount_wan": x["amount_wan"]} for x in dg["tiers"]]

    # 已落盘可全量校验资金的票（筑底资金 + 席位 + 排雷都过了）
    safe_full = []
    for code in bs.get("landed", []):
        cf = chip_fund.scan([code], date, min_periods=1)
        v = best_select.event_veto.check(code, date)
        s = best_select.engine._seat_net(code, date)
        if not v["veto"]:
            safe_full.append({"code": code, "name": tdx.name_of(code) or "—",
                              "筑底资金": bool(cf), "席位净买万": (s or {}).get("net_wan"),
                              "排雷": "通过"})

    return {
        "date": date, "bars_date": bars_date,
        "phase_raw": raw or "—", "phase": eff_phase, "position_cap_pct": cap,
        "phase_note": ("市场阶段=未知，已按最保守处理（0 仓位），非漏选；"
                       "下列为全策略综合最优候选，供阶段确认后的执行优先级。")
                      if phase is None else
                      (f"当前阶段 {phase}：仓位上限 {cap}%。下列为最优候选，按此上限分步执行。"),
        "recommendation_count": len(buys),
        "buys": buys, "dragons": dragons, "safe_full_check": safe_full,
        "resonance": bs.get("resonance", []), "safe_pool_total": bs.get("safe_pool_total"),
        "safety": "已剔除：ST/退市名称、现价<2元(面值退市)、市值<20亿、日均成交额<3000万、仍贴60日最低",
        "disclaimer": DISCLAIMER,
    }


def to_html(r):
    def esc(s):
        return str(s).replace("<", "&lt;").replace(">", "&gt;")

    def buy_rows(items):
        if not items:
            return "<tr><td colspan='8'>今日全策略未给出满足条件的最优票</td></tr>"
        out = []
        for b in items:
            tg = "·".join(b["tags"]) or "—"
            nt = f"<div class='sub'>{esc('；'.join(b['notes']))}</div>" if b["notes"] else ""
            out.append(
                f"<tr><td><b>{b['rank']}</b></td><td><b>{b['code']}</b><div class='sub'>{esc(b['name'])}</div></td>"
                f"<td class='sc'>{b['score']}</td><td>{b['close']}</td><td>{b.get('mv_yi','—')}</td>"
                f"<td>{b['dist_high_250']}%</td><td>{b.get('turnover','—')}%</td>"
                f"<td>{esc(tg)}{nt}</td></tr>")
        return "".join(out)

    def dg_rows(items):
        if not items:
            return "<tr><td colspan='4'>—</td></tr>"
        return "".join(f"<tr><td>{x['code']}</td><td>{x['lianban']}板{' ★龙头' if x['leader'] else ''}</td>"
                       f"<td>{x['amount_wan']}</td><td>{esc(x['name'])}</td></tr>" for x in items)

    def sf_rows(items):
        if not items:
            return "<tr><td colspan='4'>仅少量票落盘（补全量落盘后这里会覆盖全部候选）</td></tr>"
        return "".join(f"<tr><td>{x['code']} {esc(x['name'])}</td><td>{'✓' if x['筑底资金'] else '—'}</td>"
                       f"<td>{x['席位净买万'] if x['席位净买万'] is not None else '—'}</td><td>{x['排雷']}</td></tr>"
                       for x in items)

    phase_color = "#e0a800" if r["phase"].startswith("未知") else ("#c0392b" if r["position_cap_pct"] == 0 else "#27ae60")
    reson = " · ".join(f"行业{x['key']}({x['count']}只)" for x in r["resonance"][:6]) or "—"

    return f"""<!doctype html><html lang=zh><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1">
<title>钧哥 · 全策略每日最优 {r['date']}</title>
<style>
body{{font:14px/1.6 system-ui,"Microsoft YaHei",sans-serif;max-width:860px;margin:18px auto;padding:0 14px;color:#1c1c1c;background:#f5f6f8}}
h1{{font-size:20px}} h3{{margin:0 0 8px}}
.top{{display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin:8px 0}}
.chip{{padding:3px 12px;border-radius:14px;font-size:13px;background:#111;color:#fff}}
.cap{{font-weight:700;color:{phase_color}}}
.card{{background:#fff;border:1px solid #e6e6e6;border-radius:12px;padding:14px 16px;margin:12px 0;box-shadow:0 1px 3px rgba(0,0,0,.04)}}
table{{width:100%;border-collapse:collapse;font-size:13px}}
th,td{{border-bottom:1px solid #eee;padding:8px 6px;text-align:left;vertical-align:top}}
th{{color:#666;font-weight:600;background:#fafafa}}
.sc{{color:#c0392b;font-weight:800;font-family:monospace}}
.sub{{color:#888;font-size:11px;margin-top:2px}}
.banner{{background:#fff8e6;border:1px solid #ffe08a;border-radius:10px;padding:10px 14px;font-size:13px;margin:10px 0}}
.safety{{color:#27ae60;font-size:12px}} .disc{{color:#999;font-size:12px;margin-top:16px;border-top:1px dashed #ddd;padding-top:10px}}
a.em{{color:#1a73e8;font-size:11px;text-decoration:none}}
</style></head><body>
<h1>🎯 钧哥 · 全策略综合最优 <span class=chip>{esc(r['phase_raw'])}</span></h1>
<div class=top>日期 {r['date']}（行情基准 {r['bars_date']}）·
 执行仓位上限 <span class=cap>{r['position_cap_pct']}%</span> ·
 今日最优 <b>{r['recommendation_count']}</b> 只（每天 1-5）</div>
<div class=banner>{esc(r['phase_note'])}</div>
<div class=card>
  <h3>① 全策略综合最优（Top {r['recommendation_count']}）</h3>
  <div class=safety>🛡 {esc(r['safety'])}</div>
  <table><tr><th>#</th><th>代码/名称</th><th>综合分</th><th>现价</th><th>市值亿</th><th>距250高</th><th>换手</th><th>命中策略 / 备注</th></tr>
  {buy_rows(r['buys'])}</table>
</div>
<div class=card><h3>② 龙头梯队（证据·非买入）</h3>
  <table><tr><th>代码</th><th>连板</th><th>成交额(万)</th><th>名称</th></tr>{dg_rows(r['dragons'])}</table></div>
<div class=card><h3>③ 已全量校验资金/排雷的落盘票</h3>
  <table><tr><th>代码/名称</th><th>筑底资金</th><th>席位净买(万)</th><th>排雷</th></tr>{sf_rows(r['safe_full_check'])}</table></div>
<div class=card><h3>④ 板块共振热点（题材发酵证据）</h3><div>{esc(reson)}</div></div>
<div class=disc>{esc(r['disclaimer'])}<br>综合分=量价左侧筑底+板块共振+换手适中+落盘资金/筹码+排雷，ST/退市/面值/微市值已硬剔。</div>
</body></html>"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date")
    ap.add_argument("--top", type=int, default=5)
    ap.add_argument("--json-out", default=os.path.join(ROOT, ".cache", "daily_picks", "picks.json"))
    ap.add_argument("--html-out", default=os.path.join(ROOT, "pages", "picks.html"))
    a = ap.parse_args()
    r = build(a.date, a.top)
    os.makedirs(os.path.dirname(a.json_out), exist_ok=True)
    os.makedirs(os.path.dirname(a.html_out), exist_ok=True)
    json.dump(r, open(a.json_out, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    open(a.html_out, "w", encoding="utf-8").write(to_html(r))
    print(f"[全策略最优] {r['date']} 阶段={r['phase_raw']}→{r['phase']} 仓位上限={r['position_cap_pct']}% 最优={r['recommendation_count']}只")
    print("  Top:", [f"{b['code']}{b['name']}({b['score']})" for b in r["buys"]])
    print(f"  页面: {a.html_out}")
    print("  " + r["disclaimer"])


if __name__ == "__main__":
    main()
