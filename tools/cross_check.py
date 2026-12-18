#!/usr/bin/env python3
"""旁路自检工具 — audit: 纯规则核对 run_all_result.json 的自洽性 (离线、不调模型).

不进策略逻辑、不加第三方依赖、不接 CI / 定时任务; 收盘链路里由 start.sh 以
`python3 tools/cross_check.py audit --write || true` 调用, **只报不拦**:
自检自身失败绝不允许阻断部署 (历史上部署假成功与闸门误拦两头都出过).

用法
----
    # 手动核对: 默认读仓库根 run_all_result.json; 有异常 exit 1, 全过 exit 0
    python3 tools/cross_check.py audit
    python3 tools/cross_check.py audit --file /path/run_all_result.json
    python3 tools/cross_check.py audit --pool /path/zt_20261218.json   # 可重复

    # 链路自检: 核对后把结果写回 JSON 顶层 cross_check (start.sh 的用法)
    python3 tools/cross_check.py audit --write

核对项 (逐条候选)
------------------
1. `code` 必须是 6 位数字, 且真实存在于池快照 (不新接数据源):
   - `--pool` 指定快照文件; 不给则自动读 `.cache/hist/<YYYYMMDD>/{zt,qs,zb}.json`
     (backtest_history.py 已有的东财池缓存, 只是本地文件), 取结果日及之前最近
     `--pool-days` 个快照日的并集 —— s2/s4/s6/s8 候选本就来自 D-1 池、s10 来自
     龙虎榜, 只看当日池会误报, 所以按「近若干日池快照」判定;
   - 一个快照都没有时打印「池快照不可用, 跳过代码存在性核对」, 不算异常
     (生成快照: `python3 backtest_history.py --days 5`, 联网抓池, 只写 .cache/).
2. `r20` / `r60` 必须存在且为数值 (null 视为「日K缺失·未知」, 沿用 run_all 语义不报警),
   并与 `reasons` / `risk_flags` 文本里出现的「20日涨幅 X%」「60日涨幅 X%」逐项对账.
3. `reasons` 必须是 list; `suggest_pos_pct` 出现时必须是数值 (只有 s1/s3/s5 带该字段).
4. 带 `plan` 的行 (s11) 按 run_all 的常量验算: 档位价 = P×比例、止损价 =
   负档 max(成本×0.93, 0.905P) / 正档 max(成本×0.95, 0.990P)、每档仓位 1.2%、止盈幅度.
   出现 `rr` / `risk_reward` / `stop_loss` 字段时校验数值类型与正负 (当前策略不产出).

输出: 一张异常清单, 每行「策略名 / 代码 / 异常类型 / 实际值」, 正常项不打印.

写入契约 (`--write`)
--------------------
只在原文件上补一个顶层字段, 不动任何既有字段:

    "cross_check": {
      "ok": true,                # 无异常 = true
      "checked": 37,             # 本次核对的候选条数
      "issues": 0,               # 异常条数
      "items": [                 # 最多保留 20 条
        {"strategy": "s3_eod_buy", "code": "000572", "name": "海马汽车",
         "kind": "r20类型", "actual": "'31.58'"}
      ]
    }

退出码
------
  0 无异常 / 1 有异常 / 2 输入文件或快照读写失败
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Mapping, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import run_all  # noqa: E402  s11 档位/止损/仓位常量的唯一事实源, 不复制规则

DEFAULT_FILE = ROOT / "run_all_result.json"
DEFAULT_MANIFEST = ROOT / "strategy_manifest.json"
POOL_CACHE_DIR = ROOT / ".cache" / "hist"
CODE_RE = re.compile(r"^\d{6}$")
DATE_RE = re.compile(r"^\d{8}$")
# 「20日涨幅 +31.58%」/「60日涨幅 -9.26%」: 只认带 r20/r60 前缀的涨幅, 换手/振幅不算
RETURN_CLAIM_RE = re.compile(r"(20|60)\s*日涨幅\s*([+-]?\d+(?:\.\d+)?)\s*%")
# 涨幅文本与 JSON 数值的对账容差 (两侧都保留 2 位小数)
RETURN_TOL = 0.011
# 价位是 2 位小数, 只容忍四舍五入误差
PRICE_TOL = 0.005
# 写进 JSON 的异常明细上限
ITEMS_LIMIT = 20


# ============================================================
# 通用小工具
# ============================================================
def _is_num(value) -> bool:
    """bool 是 int 子类, 不算数值."""
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _describe(value) -> str:
    text = repr(value)
    return text if len(text) <= 60 else text[:57] + "..."


def load_manifest_keys(path: Path = DEFAULT_MANIFEST) -> list[str]:
    with open(path, encoding="utf-8") as f:
        manifest = json.load(f)
    keys = [s["key"] for s in manifest["strategies"]]
    if not keys:
        raise ValueError("strategy_manifest.json 的 strategies 为空")
    return keys


def load_result(path: Path) -> dict:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


# ============================================================
# 池快照 (本地文件, 不联网)
# ============================================================
def discover_pool_files(date_str: str, days: int = 5) -> list[Path]:
    """取结果日及之前最近 days 个快照日的 zt/qs/zb 缓存文件."""
    if not POOL_CACHE_DIR.is_dir():
        return []
    dates = sorted(
        (p.name for p in POOL_CACHE_DIR.iterdir()
         if p.is_dir() and DATE_RE.match(p.name) and p.name <= date_str),
        reverse=True,
    )[:days]
    files: list[Path] = []
    for ymd in sorted(dates):
        for kind in ("zt", "qs", "zb"):
            candidate = POOL_CACHE_DIR / ymd / f"{kind}.json"
            if candidate.is_file():
                files.append(candidate)
    return files


def _codes_from_rows(rows: Iterable) -> set[str]:
    codes: set[str] = set()
    for row in rows:
        if isinstance(row, str):
            code = row
        elif isinstance(row, dict):
            code = row.get("c") or row.get("code") or row.get("SECURITY_CODE")
        else:
            continue
        if isinstance(code, str) and CODE_RE.match(code):
            codes.add(code)
    return codes


def _codes_from_obj(obj) -> set[str]:
    """兼容: backtest_history 缓存 {pool:[...]} / 东财原始 {data:{pool:[...]}} / 纯代码列表."""
    if isinstance(obj, list):
        return _codes_from_rows(obj)
    if not isinstance(obj, dict):
        return set()
    if isinstance(obj.get("pool"), list):
        return _codes_from_rows(obj["pool"])
    data = obj.get("data")
    if isinstance(data, dict) and isinstance(data.get("pool"), list):
        return _codes_from_rows(data["pool"])
    for key in ("codes", "zt_excluded_codes", "stocks"):
        if isinstance(obj.get(key), list):
            return _codes_from_rows(obj[key])
    return set()


@dataclass
class PoolUniverse:
    codes: set[str]
    sources: list[str]

    def describe(self) -> str:
        return f"{len(self.sources)} 份快照共 {len(self.codes)} 只代码均未命中"


def load_pool_universe(files: Sequence[Path]) -> PoolUniverse:
    codes: set[str] = set()
    sources: list[str] = []
    for path in files:
        with open(path, encoding="utf-8") as f:
            codes |= _codes_from_obj(json.load(f))
        sources.append(path.name if path.parent.name == "" else f"{path.parent.name}/{path.name}")
    return PoolUniverse(codes=codes, sources=sources)


# ============================================================
# audit — 纯规则核对
# ============================================================
@dataclass(frozen=True)
class Anomaly:
    strategy: str
    code: str
    kind: str
    actual: str
    name: str = ""


def collect_candidates(doc: Mapping, strategy_keys: Sequence[str]):
    """按 manifest 顺序产出 (策略键, 下标, 条目)."""
    for key in strategy_keys:
        rows = doc.get(key)
        if not isinstance(rows, list):
            continue
        for index, row in enumerate(rows):
            if isinstance(row, dict):
                yield key, index, row


def _check_pool(code: str, pool: PoolUniverse | None, strategy: str, name: str,
                out: list[Anomaly]) -> None:
    if pool is None:
        return
    if code not in pool.codes:
        out.append(Anomaly(strategy, code, "代码不在池快照", pool.describe(), name))


def _return_claims(row: Mapping) -> list[tuple[str, float]]:
    """从 reasons / risk_flags 文本里抽 (r20|r60, 百分比数值)."""
    claims: list[tuple[str, float]] = []
    for field in ("reasons", "risk_flags"):
        texts = row.get(field)
        if not isinstance(texts, list):
            continue
        for text in texts:
            if not isinstance(text, str):
                continue
            for match in RETURN_CLAIM_RE.finditer(text):
                claims.append((f"r{match.group(1)}", float(match.group(2))))
    return claims


def _check_returns(strategy: str, code: str, name: str, row: Mapping,
                   out: list[Anomaly]) -> None:
    bad: set[str] = set()
    for field in ("r20", "r60"):
        if field not in row:
            out.append(Anomaly(strategy, code, f"{field}缺失", "字段不存在", name))
            bad.add(field)
        elif row[field] is not None and not _is_num(row[field]):
            out.append(Anomaly(strategy, code, f"{field}类型", _describe(row[field]), name))
            bad.add(field)

    for field, claimed in _return_claims(row):
        if field in bad:            # 类型/缺失已单列, 不再就同一字段重复报文本对账
            continue
        actual = row.get(field)
        if not _is_num(actual):
            out.append(Anomaly(strategy, code, f"{field}与reasons不一致",
                               f"{field}={_describe(actual)} / 文本 {claimed:+.2f}%", name))
        elif abs(float(actual) - claimed) > RETURN_TOL:
            out.append(Anomaly(strategy, code, f"{field}与reasons不一致",
                               f"{field}={actual:+.2f}% / 文本 {claimed:+.2f}%", name))


def _check_field_types(strategy: str, code: str, name: str, row: Mapping,
                       out: list[Anomaly]) -> None:
    if not isinstance(row.get("reasons"), list):
        out.append(Anomaly(strategy, code, "reasons类型",
                           _describe(row.get("reasons")), name))
    if "suggest_pos_pct" in row:
        value = row["suggest_pos_pct"]
        if not _is_num(value):
            out.append(Anomaly(strategy, code, "suggest_pos_pct类型", _describe(value), name))


def _check_plan(strategy: str, code: str, name: str, plan, out: list[Anomaly]) -> None:
    """s11 D+1 计划: 档位价 / 止损价 / 每档仓位 / 止盈幅度 按 run_all 常量验算."""
    if not isinstance(plan, dict):
        out.append(Anomaly(strategy, code, "plan类型", _describe(plan), name))
        return
    p = plan.get("p")
    if not _is_num(p) or p <= 0:
        out.append(Anomaly(strategy, code, "plan.p类型", _describe(p), name))
        return

    ratios = dict(run_all.S11_LEVELS)
    levels = plan.get("levels")
    stops = plan.get("stops")
    sizes = plan.get("size_pct")
    tps = plan.get("tp_pct")
    for group, value in (("levels", levels), ("stops", stops),
                         ("size_pct", sizes), ("tp_pct", tps)):
        if value is not None and not isinstance(value, dict):
            out.append(Anomaly(strategy, code, f"plan.{group}类型", _describe(value), name))

    if not isinstance(levels, dict):
        return
    for tier, price in levels.items():
        ratio = ratios.get(tier)
        if ratio is None:
            out.append(Anomaly(strategy, code, "plan.levels未知档位", str(tier), name))
            continue
        if not _is_num(price) or price <= 0:
            out.append(Anomaly(strategy, code, "plan.levels类型",
                               f"{tier}={_describe(price)}", name))
            continue
        expect = run_all.s11_price(p * ratio)
        if abs(price - expect) > PRICE_TOL:
            out.append(Anomaly(strategy, code, "plan.levels与公式不一致",
                               f"{tier}={price} / 公式 {expect} (P={p}×{ratio})", name))
        if isinstance(stops, dict) and tier in stops:
            stop = stops[tier]
            expect_stop = run_all.s11_stop_price(price, p, tier)
            if not _is_num(stop):
                out.append(Anomaly(strategy, code, "plan.stops类型",
                                   f"{tier}={_describe(stop)}", name))
            elif abs(stop - expect_stop) > PRICE_TOL:
                out.append(Anomaly(strategy, code, "plan.stops与公式不一致",
                                   f"{tier}={stop} / 公式 {expect_stop} (成本={price}, P={p})",
                                   name))
        if isinstance(sizes, dict) and tier in sizes:
            size = sizes[tier]
            if not _is_num(size) or abs(size - run_all.S11_TRANCHE_PCT) > 1e-9:
                out.append(Anomaly(strategy, code, "plan.size_pct与公式不一致",
                                   f"{tier}={_describe(size)} / 公式 {run_all.S11_TRANCHE_PCT}",
                                   name))
        if isinstance(tps, dict) and tier in tps:
            tp = tps[tier]
            expect_tp = run_all.S11_TP_POS if str(tier).startswith("M") else run_all.S11_TP_NEG
            if not _is_num(tp) or abs(tp - expect_tp) > 1e-9:
                out.append(Anomaly(strategy, code, "plan.tp_pct与公式不一致",
                                   f"{tier}={_describe(tp)} / 公式 {expect_tp}", name))


def _audit_row(strategy: str, row: Mapping, pool: PoolUniverse | None,
               out: list[Anomaly]) -> None:
    code = row.get("code")
    display_code = code if isinstance(code, str) else _describe(code)
    name = str(row.get("name") or "")
    if not isinstance(code, str) or not CODE_RE.match(code):
        out.append(Anomaly(strategy, display_code, "代码格式", display_code, name))
    else:
        _check_pool(code, pool, strategy, name, out)
    _check_field_types(strategy, display_code, name, row, out)
    _check_returns(strategy, display_code, name, row, out)
    for field in ("stop_loss", "rr", "risk_reward"):
        if field in row and (not _is_num(row[field]) or row[field] <= 0):
            out.append(Anomaly(strategy, display_code, f"{field}类型",
                               _describe(row[field]), name))
    if "plan" in row:
        _check_plan(strategy, display_code, name, row["plan"], out)


def audit(doc: Mapping, strategy_keys: Sequence[str],
          pool: PoolUniverse | None = None) -> list[Anomaly]:
    """返回异常清单 (正常项不产出), 顺序 = manifest 策略序 + 候选序."""
    anomalies: list[Anomaly] = []
    for strategy in strategy_keys:
        if strategy not in doc:
            anomalies.append(Anomaly(strategy, "-", "策略键缺失", "字段不存在"))
            continue
        rows = doc[strategy]
        if not isinstance(rows, list):
            anomalies.append(Anomaly(strategy, "-", "策略列表类型", _describe(rows)))
            continue
        for row in rows:
            if not isinstance(row, dict):
                anomalies.append(Anomaly(strategy, "-", "候选条目类型", _describe(row)))
                continue
            _audit_row(strategy, row, pool, anomalies)
    return anomalies


def _display_width(text: str) -> int:
    """东亚宽字符按 2 列算, 保证表格对齐."""
    return sum(2 if ord(ch) > 0x2E80 else 1 for ch in str(text))


def _pad(text: str, width: int) -> str:
    return str(text) + " " * max(0, width - _display_width(text))


def _print_anomalies(anomalies: Sequence[Anomaly]) -> None:
    if not anomalies:
        return
    rows = [("策略", "代码", "异常类型", "实际值")]
    rows += [(a.strategy, a.code, a.kind, a.actual) for a in anomalies]
    widths = [max(_display_width(r[i]) for r in rows) for i in range(4)]
    for index, row in enumerate(rows):
        cells = [_pad(cell, widths[i]) for i, cell in enumerate(row)]
        print("  " + "  ".join(cells).rstrip())
        if index == 0:
            print("  " + "  ".join("-" * w for w in widths))


def build_block(anomalies: Sequence[Anomaly], checked: int,
                limit: int = ITEMS_LIMIT) -> dict:
    """写进 JSON 的 cross_check 区块 (字段契约固定, items 最多 limit 条)."""
    items = [{"strategy": a.strategy, "code": a.code, "name": a.name,
              "kind": a.kind, "actual": a.actual} for a in anomalies[:limit]]
    return {"ok": not anomalies, "checked": checked,
            "issues": len(anomalies), "items": items}


def write_cross_check(path: Path, doc: Mapping, block: Mapping) -> None:
    """只补一个顶层字段, 其余原样写回 (indent=2 与 run_all.py 一致)."""
    updated = dict(doc)
    updated["cross_check"] = block
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(updated, f, ensure_ascii=False, indent=2, default=str)
    os.replace(tmp, path)


# ============================================================
# CLI
# ============================================================
def _resolve_pool(args, date_str: str) -> tuple[PoolUniverse | None, bool]:
    """返回 (池快照, 是否可继续). 显式 --pool 文件缺失按输入错误处理, 不静默跳过."""
    files = [Path(p) for p in (args.pool or [])]
    if files:
        missing = [str(p) for p in files if not p.is_file()]
        if missing:
            print(f"❌ 池快照文件不存在: {', '.join(missing)}")
            return None, False
    else:
        files = discover_pool_files(date_str, getattr(args, "pool_days", 5))
    if not files:
        print("⚠️ 池快照不可用, 跳过代码存在性核对 "
              "(生成: python3 backtest_history.py --days 5, 或 --pool 指定快照)")
        return None, True
    universe = load_pool_universe(files)
    print(f"🪣 池快照: {len(files)} 份 / {len(universe.codes)} 只代码 "
          f"({', '.join(universe.sources)})")
    return universe, True


def cmd_audit(args) -> int:
    path = Path(args.file)
    try:
        doc = load_result(path)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"❌ 无法读取 {args.file}: {exc}")
        return 2
    try:
        strategy_keys = load_manifest_keys(Path(args.manifest))
    except (OSError, json.JSONDecodeError, KeyError, ValueError) as exc:
        print(f"❌ 无法读取策略清单 {args.manifest}: {exc}")
        return 2

    date_str = str(doc.get("date") or "")
    print(f"📋 audit — {args.file} (date {date_str or '缺失'}, {len(strategy_keys)} 策略)")
    pool = None
    if DATE_RE.match(date_str):
        pool, ok = _resolve_pool(args, date_str)
        if not ok:
            return 2
    else:
        print("⚠️ 结果文件缺少合法 date, 跳过代码存在性核对")

    anomalies = audit(doc, strategy_keys, pool)
    checked = sum(1 for _ in collect_candidates(doc, strategy_keys))
    print(f"🧮 已核对 {checked} 条候选")

    if args.write:
        block = build_block(anomalies, checked)
        try:
            write_cross_check(path, doc, block)
        except OSError as exc:
            print(f"❌ 写入 cross_check 失败: {exc}")
            return 2
        print(f"💾 已写入 cross_check: ok={block['ok']} checked={block['checked']} "
              f"issues={block['issues']} items={len(block['items'])}")

    if not anomalies:
        print("✅ 无异常 (0 处) → 退出码 0")
        return 0
    _print_anomalies(anomalies)
    print(f"❌ 共 {len(anomalies)} 处异常 → 退出码 1")
    return 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="旁路自检: audit (离线规则核对 run_all_result.json), 只报不拦")
    sub = parser.add_subparsers(dest="command", required=True)

    audit_p = sub.add_parser("audit", help="纯规则核对: 代码/类型/涨幅口径/止损公式")
    audit_p.add_argument("--file", default=str(DEFAULT_FILE), help="run_all_result.json 路径")
    audit_p.add_argument("--manifest", default=str(DEFAULT_MANIFEST), help="策略清单路径")
    audit_p.add_argument("--pool", action="append", default=None,
                         help="池快照文件 (可重复); 不给则读 .cache/hist 缓存")
    audit_p.add_argument("--pool-days", type=int, default=5,
                         help="自动发现池快照时取最近几个交易日 (默认 5)")
    audit_p.add_argument("--write", action="store_true",
                         help="把结果写回 JSON 顶层 cross_check (start.sh 用法)")
    audit_p.set_defaults(func=cmd_audit)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
