#!/usr/bin/env python3
"""run_all_result.json 结构闸门 — 部署前只校验 JSON 契约, 不碰业务逻辑.

校验项:
  - 顶层必需字段: date / time / sentiment / hot_boards
  - 策略键由 strategy_manifest.json 派生（不写死清单）
  - 每个候选条目: code=6 位数字字符串, reasons=list, score=int|null
  - plan 存在时: p / levels.* / stops.* 必须为正数

只报第一处错误（字段路径 + 期望类型）, exit 1; 全过 exit 0.
"""
import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_FILE = ROOT / "run_all_result.json"
DEFAULT_MANIFEST = ROOT / "strategy_manifest.json"
CODE_RE = re.compile(r"^\d{6}$")
DATE_RE = re.compile(r"^\d{8}$")


class SchemaError(Exception):
    """第一处结构错误: 字段路径 + 期望类型 + 实际值."""

    def __init__(self, path, expected, actual):
        super().__init__(f"{path}: 期望 {expected}, 实际 {actual}")
        self.path = path
        self.expected = expected
        self.actual = actual


def _type_name(value):
    if value is None:
        return "null"
    return type(value).__name__


def _describe(value):
    text = repr(value)
    if len(text) > 60:
        text = text[:57] + "..."
    return f"{_type_name(value)} {text}"


def _require_dict(doc, path, expected):
    if path not in doc:
        raise SchemaError(path, expected, "缺失")
    value = doc[path]
    if not isinstance(value, dict):
        raise SchemaError(path, expected, _describe(value))
    return value


def _require_str(doc, path, pattern=None, expected="str"):
    if path not in doc:
        raise SchemaError(path, expected, "缺失")
    value = doc[path]
    if not isinstance(value, str):
        raise SchemaError(path, expected, _describe(value))
    if pattern is not None and not pattern.match(value):
        raise SchemaError(path, expected, _describe(value))
    return value


def _check_positive(path, value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        raise SchemaError(path, "正数 (int/float > 0)", _describe(value))


def _check_plan(base, plan):
    if not isinstance(plan, dict):
        raise SchemaError(f"{base}.plan", "dict", _describe(plan))
    if "p" in plan:
        _check_positive(f"{base}.plan.p", plan["p"])
    for group in ("levels", "stops"):
        if group not in plan:
            continue
        tiers = plan[group]
        if not isinstance(tiers, dict):
            raise SchemaError(f"{base}.plan.{group}", "dict", _describe(tiers))
        for tier, price in tiers.items():
            _check_positive(f"{base}.plan.{group}.{tier}", price)


def _check_item(strategy_key, index, item):
    base = f"{strategy_key}[{index}]"
    if not isinstance(item, dict):
        raise SchemaError(base, "dict", _describe(item))

    if "code" not in item:
        raise SchemaError(f"{base}.code", "6 位数字字符串", "缺失")
    code = item["code"]
    if not isinstance(code, str) or not CODE_RE.match(code):
        raise SchemaError(f"{base}.code", "6 位数字字符串", _describe(code))

    if "reasons" not in item:
        raise SchemaError(f"{base}.reasons", "list", "缺失")
    if not isinstance(item["reasons"], list):
        raise SchemaError(f"{base}.reasons", "list", _describe(item["reasons"]))

    if "score" not in item:
        raise SchemaError(f"{base}.score", "int|null", "缺失")
    score = item["score"]
    if score is not None and (isinstance(score, bool) or not isinstance(score, int)):
        raise SchemaError(f"{base}.score", "int|null", _describe(score))

    plan = item.get("plan")
    if plan is not None:
        _check_plan(base, plan)

    # T+1 风险闸门字段 (SPEC-T1-risk-gate-v1.md): 类型必须稳定, 缺失允许 (旧快照)
    if "t1_danger" in item and not isinstance(item["t1_danger"], bool):
        raise SchemaError(f"{base}.t1_danger", "bool", _describe(item["t1_danger"]))
    if "risk" in item and not isinstance(item["risk"], dict):
        raise SchemaError(f"{base}.risk", "dict", _describe(item["risk"]))

    # 🚫 可成交性预判 (台账 #30 选股侧): no_fill 三态 bool|null, 缺失/老快照允许
    if "no_fill" in item and item["no_fill"] is not None and not isinstance(item["no_fill"], bool):
        raise SchemaError(f"{base}.no_fill", "bool|null", _describe(item["no_fill"]))
    if ("no_fill_label" in item and item["no_fill_label"] is not None
            and not isinstance(item["no_fill_label"], str)):
        raise SchemaError(f"{base}.no_fill_label", "str|null", _describe(item["no_fill_label"]))
    for key in ("no_fill_dist_pct", "no_fill_limit", "no_fill_close"):
        if key not in item or item[key] is None:
            continue
        v = item[key]
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise SchemaError(f"{base}.{key}", "number|null", _describe(v))


def load_manifest(path):
    with open(path, encoding="utf-8") as f:
        manifest = json.load(f)
    keys = [s["key"] for s in manifest["strategies"]]
    if not keys:
        raise ValueError("strategy_manifest.json 的 strategies 为空")
    return keys


def validate(doc, strategy_keys):
    _require_str(doc, "date", DATE_RE, "8 位数字字符串 (YYYYMMDD)")
    _require_str(doc, "time", expected="str")
    _require_dict(doc, "sentiment", "dict")
    _require_dict(doc, "hot_boards", "dict")
    if "counts" in doc and not isinstance(doc["counts"], dict):
        raise SchemaError("counts", "dict", _describe(doc["counts"]))

    # 🛡️ T+1 闸门: 熔断列表与个股统计必须可渲染
    if "t1_risk" in doc:
        t1 = _require_dict(doc, "t1_risk", "dict")
        if "circuit" in t1 and not isinstance(t1["circuit"], list):
            raise SchemaError("t1_risk.circuit", "list", _describe(t1["circuit"]))
        if "stocks" in t1 and not isinstance(t1["stocks"], dict):
            raise SchemaError("t1_risk.stocks", "dict", _describe(t1["stocks"]))
        if "by_strategy" in t1 and not isinstance(t1["by_strategy"], dict):
            raise SchemaError("t1_risk.by_strategy", "dict", _describe(t1["by_strategy"]))
        if "circuit_status" in t1 and not isinstance(t1["circuit_status"], str):
            raise SchemaError("t1_risk.circuit_status", "str", _describe(t1["circuit_status"]))
        # 个股级依据 (页面就近标注口径): 区间/n/买入价/两个数字必须齐全且为数字
        if "danger_stats" in t1:
            ds = _require_dict(t1, "danger_stats", "dict")
            for key in ("range", "basis"):
                if not isinstance(ds.get(key), str) or not ds.get(key):
                    raise SchemaError(f"t1_risk.danger_stats.{key}", "非空 str", _describe(ds.get(key)))
            for key in ("n_unique", "n_rows"):
                v = ds.get(key)
                if isinstance(v, bool) or not isinstance(v, int) or v < 0:
                    raise SchemaError(f"t1_risk.danger_stats.{key}", "int >= 0", _describe(v))
            for key in ("d5_median", "d1_limitdown", "d1_loss", "d3_loss", "d5_loss"):
                v = ds.get(key)
                if isinstance(v, bool) or not isinstance(v, (int, float)):
                    raise SchemaError(f"t1_risk.danger_stats.{key}", "number", _describe(v))

    # 🚫 可成交性预判: 顶层汇总结构与计数 (旧快照缺失允许)
    if "no_fill_precheck" in doc:
        nf = _require_dict(doc, "no_fill_precheck", "dict")
        if "threshold_pct" in nf:
            v = nf["threshold_pct"]
            if isinstance(v, bool) or not isinstance(v, (int, float)) or v <= 0:
                raise SchemaError("no_fill_precheck.threshold_pct", "正数 (int/float > 0)", _describe(v))
        for key in ("version", "label", "action", "basis"):
            if key in nf and not isinstance(nf[key], str):
                raise SchemaError(f"no_fill_precheck.{key}", "str", _describe(nf[key]))
        if "counts" in nf:
            c = _require_dict(nf, "counts", "dict")
            for key in ("total", "flagged", "unknown"):
                v = c.get(key)
                if isinstance(v, bool) or not isinstance(v, int) or v < 0:
                    raise SchemaError(f"no_fill_precheck.counts.{key}", "int >= 0", _describe(v))
        if "by_strategy" in nf and not isinstance(nf["by_strategy"], dict):
            raise SchemaError("no_fill_precheck.by_strategy", "dict", _describe(nf["by_strategy"]))
        if "codes" in nf and not isinstance(nf["codes"], list):
            raise SchemaError("no_fill_precheck.codes", "list", _describe(nf["codes"]))

    # 🕒 s3 尾盘时间窗: 预判版只在这里, 必须是 dict + rows list
    if "s3_preview_1445" in doc:
        pv = _require_dict(doc, "s3_preview_1445", "dict")
        if not isinstance(pv.get("rows", []), list):
            raise SchemaError("s3_preview_1445.rows", "list", _describe(pv.get("rows")))
        if "status" in pv and not isinstance(pv["status"], str):
            raise SchemaError("s3_preview_1445.status", "str", _describe(pv["status"]))

    if "strategies" in doc:
        container = _require_dict(doc, "strategies", "dict")
    else:
        container = doc

    total = 0
    for key in strategy_keys:
        if key not in container:
            raise SchemaError(key, "list (策略候选列表, 键由 strategy_manifest.json 派生)", "缺失")
        entries = container[key]
        if not isinstance(entries, list):
            raise SchemaError(key, "list", _describe(entries))
        for index, item in enumerate(entries):
            _check_item(key, index, item)
        total += len(entries)
    return len(strategy_keys), total


def main(argv=None):
    parser = argparse.ArgumentParser(description="校验 run_all_result.json 结构")
    parser.add_argument("--file", default=str(DEFAULT_FILE), help="待校验的 JSON 路径")
    parser.add_argument("--manifest", default=str(DEFAULT_MANIFEST), help="策略清单路径")
    args = parser.parse_args(argv)

    try:
        with open(args.file, encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"❌ 无法读取 {args.file}: {exc}")
        return 1
    try:
        strategy_keys = load_manifest(args.manifest)
    except (OSError, json.JSONDecodeError, KeyError, ValueError) as exc:
        print(f"❌ 无法读取策略清单 {args.manifest}: {exc}")
        return 1

    try:
        strategy_count, candidate_count = validate(doc, strategy_keys)
    except SchemaError as exc:
        print("❌ run_all_result.json 结构校验失败（只报第一处）")
        print(f"   文件: {args.file}")
        print(f"   路径: {exc.path}")
        print(f"   期望: {exc.expected}")
        print(f"   实际: {exc.actual}")
        return 1

    print(f"✅ run_all_result.json 结构校验通过: "
          f"{strategy_count} 策略 / {candidate_count} 条候选 / hot_boards 存在")
    return 0


if __name__ == "__main__":
    sys.exit(main())
