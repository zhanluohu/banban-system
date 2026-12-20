"""entry_plan 输出契约 v1 验收用例（契约稿: docs/输出契约-持有与预期收益-v1.md）.

契约未落地的现状: 所有「契约形状」用例 skip（不阻塞 CI），
落地后自动转为强校验 —— 字段缺失 / 类型漂移 / 口径不符 一律 fail。

覆盖（与验收清单逐条对应）:
  1. price 来源与空值            §3.1  ++  空值不许写 0 / 必须有 missing_price
  2. entry_plan 六字段           §3.2~3.6  hold_days / take_profit / stop_loss
                                 / expected_return / confidence / buy_reasons+support_count
  3. 位置分位与距前高            §3.6 #4 price_position 槽位（契约未定义独立字段,
                                 实现若新增 entry_plan.price_position 则加强校验）
  4. 行业位置与是否龙头          §3.7  rank / is_leader / is_core / position
  5. 未来空间                    §3.4 P90 上尾 + §3.3 tp2=+5%（不得拿涨停价当止盈）
  6. 理由 >=6 条且分 support/risk §3.6  strength ∈ {support,neutral,risk}
  7. n<30 标「样本不足」          §4    insufficient + 封顶 0.40 + 禁预测词
  8. reasons 等字段类型契约       §5.3 + lessons #56（同名字段类型一致）
  9. plan_meta / plan 不被占用    §5.1 §5.2（entry_plan 与 s11 的 plan 互不覆盖）

只读 run_all_result.json 与 strategy_manifest.json，不改业务代码、不联网。
"""
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RESULT_JSON = ROOT / "run_all_result.json"
MANIFEST = ROOT / "strategy_manifest.json"

PLAN_VERSION = "entry-plan-v1"
ENTRY_TYPES = {
    "first_board",
    "second_board_shrink",
    "second_board_unverified",
    "second_board_expand",
    "dip_buy",
    "high_board",
    "out_of_scope",
}
OUT_OF_SCOPE_TYPES = {"high_board", "out_of_scope"}
# §2.2 无校准样本时的固定持有窗口
DEFAULT_HOLD_WINDOW = {
    "first_board": (1, 3),
    "second_board_shrink": (2, 4),
    "second_board_unverified": (2, 4),
    "second_board_expand": (2, 4),
    "dip_buy": (3, 5),
}
SAMPLE_STATUSES = {
    "ok",
    "insufficient",
    "no_sample",
    "no_backtest",
    "out_of_scope",
    "no_calibration",
}
NO_SAMPLE_STATUSES = {"no_sample", "no_backtest", "out_of_scope"}
COHORT_LEVELS = {"exact", "partial", "entry_pooled", "strategy_mixed", "insufficient", "none"}
PRICE_SOURCES = {"zt_pool.最新价", "realtime.price", "row.price"}
PRICE_BASES = {"D0收盘", "盘中实时(非收盘)"}
EXIT_RULES = {"legal_t1": 1, "hold_d3": 3, "hold_d5": 5}
CONF_LEVELS = {"高", "中", "低", "很低"}
POSITIONS = {"core", "leader", "follower", "isolated", "unknown"}
STRENGTHS = {"support", "neutral", "risk"}
# §3.6 九个固定证据槽位
REASON_IDS = {
    "strategy",
    "board",
    "volume",
    "price_position",
    "industry",
    "liquidity",
    "capital",
    "compliance",
    "risk_gate",
}
MOODS = {"✅一致", "⚠️有分歧", "❌分歧大"}
BANNED_WORDS = ("大概率", "小概率", "稳赚")
# §5.2 每条候选 entry_plan 的必备 key（值为 null 也必须保留 key, lessons #56）
PLAN_KEYS = (
    "version",
    "entry_type",
    "entry_type_label",
    "entry_action",
    "entry_price_ref",
    "entry_price_basis",
    "entry_price_source",
    "hold_days",
    "take_profit",
    "stop_loss",
    "risk_reward",
    "expected_return",
    "confidence",
    "buy_reasons",
    "support_count",
    "buy_reasons_status",
    "industry",
    "warnings",
)
EXPECTED_RETURN_KEYS = (
    "horizon_days",
    "exit_rule",
    "p10",
    "median",
    "p90",
    "mean",
    "win_rate",
    "dd7",
    "limit_down",
    "n",
    "sample_range",
    "sample_status",
    "label",
    "cohort",
    "legal_t1",
    "caliber",
)
RETURN_STATS = ("p10", "median", "p90", "mean", "win_rate", "dd7", "limit_down")


# --------------------------------------------------------------------------
# 基础工具
# --------------------------------------------------------------------------
def _num(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _close(a, b, tol=1e-6):
    return _num(a) and _num(b) and abs(a - b) <= tol


def _need_keys(obj, keys, where, errs):
    """key 必须存在（null 也要保留 key）；返回是否可继续做值校验."""
    if not isinstance(obj, dict):
        errs.append(f"{where} 必须是 dict，实际 {type(obj).__name__}")
        return False
    missing = [k for k in keys if k not in obj]
    if missing:
        errs.append(f"{where} 缺 key: {','.join(missing)}（null 也必须保留 key, lessons #56）")
    return True


def _conf_level(score):
    if score >= 0.75:
        return "高"
    if score >= 0.55:
        return "中"
    if score >= 0.35:
        return "低"
    return "很低"


def _manifest_keys():
    with MANIFEST.open(encoding="utf-8") as f:
        return [s["key"] for s in json.load(f)["strategies"]]


def _load_rows(path=RESULT_JSON):
    """返回 (doc, [(strategy_key, index, row), ...])，只认 manifest 里的策略键."""
    with path.open(encoding="utf-8") as f:
        doc = json.load(f)
    rows = []
    for key in _manifest_keys():
        items = doc.get(key)
        if not isinstance(items, list):
            continue
        for index, row in enumerate(items):
            rows.append((key, index, row))
    return doc, rows


def _first(errs, limit=8):
    return "；\n".join(errs[:limit]) + (f"；... 共 {len(errs)} 处" if len(errs) > limit else "")


# --------------------------------------------------------------------------
# 校验器（契约条款逐条翻译成断言；夹具用例与线上 JSON 共用）
# --------------------------------------------------------------------------
def check_candidate_types(cand, where="候选"):
    """§5.3 / lessons #56: 同名字段类型一致，reasons 一律 list."""
    errs = []
    if not isinstance(cand, dict):
        return [f"{where} 必须是 dict，实际 {type(cand).__name__}"]
    code = cand.get("code")
    if not isinstance(code, str) or not re.fullmatch(r"\d{6}", code):
        errs.append(f"{where}.code 必须是 6 位数字字符串，实际 {code!r}")
    if "reasons" not in cand:
        errs.append(f"{where}.reasons 缺失（lessons #56 一律 list）")
    elif not isinstance(cand["reasons"], list) or not all(isinstance(x, str) for x in cand["reasons"]):
        errs.append(f"{where}.reasons 必须是 list[str]，实际 {type(cand['reasons']).__name__}")
    if "risk" in cand and not isinstance(cand["risk"], dict):
        errs.append(f"{where}.risk 必须是 dict（risk 只放 T+1 统计，不塞交易计划）")
    score = cand.get("score")
    if score is not None and not _int(score):
        errs.append(f"{where}.score 必须是 int|null，实际 {type(score).__name__}")
    for key in ("t1_flags", "risk_flags"):
        if key in cand and not isinstance(cand[key], list):
            errs.append(f"{where}.{key} 必须是 list，实际 {type(cand[key]).__name__}")
    if "t1_danger" in cand and not isinstance(cand["t1_danger"], bool):
        errs.append(f"{where}.t1_danger 必须是 bool，实际 {type(cand['t1_danger']).__name__}")
    if "price" in cand:
        price = cand["price"]
        if price is not None and (not _num(price) or price <= 0):
            errs.append(f"{where}.price 必须是 number>0 或 null（不写 0、不猜）")
    return errs


def check_plan_keys(plan):
    """§5.2 + §11.3-1/7: 结构、枚举、null 也保留 key."""
    errs = []
    if not _need_keys(plan, PLAN_KEYS, "entry_plan", errs):
        return errs
    if plan.get("version") != PLAN_VERSION:
        errs.append(f"entry_plan.version 必须是 {PLAN_VERSION!r}，实际 {plan.get('version')!r}")
    entry_type = plan.get("entry_type")
    if entry_type not in ENTRY_TYPES:
        errs.append(f"entry_plan.entry_type 越界: {entry_type!r}，允许 {sorted(ENTRY_TYPES)}")
    for key in ("entry_type_label", "entry_action"):
        if not isinstance(plan.get(key), str) or not plan[key].strip():
            errs.append(f"entry_plan.{key} 必须是非空 str")
    if not isinstance(plan.get("entry_price_basis"), str):
        errs.append("entry_plan.entry_price_basis 必须是 str")
    if not isinstance(plan.get("entry_price_source"), str):
        errs.append("entry_plan.entry_price_source 必须是 str（缺失写 'null'）")
    for key in ("hold_days", "take_profit", "stop_loss", "risk_reward", "confidence", "industry"):
        if not isinstance(plan.get(key), dict):
            errs.append(f"entry_plan.{key} 必须是 dict，实际 {type(plan.get(key)).__name__}")
    if not isinstance(plan.get("buy_reasons"), list):
        errs.append("entry_plan.buy_reasons 必须是 list")
    if not isinstance(plan.get("warnings"), list) or not all(
        isinstance(w, str) for w in plan.get("warnings", [])
    ):
        errs.append("entry_plan.warnings 必须是 list[str]")
    status = plan.get("buy_reasons_status")
    if status not in {"complete", "insufficient"}:
        errs.append(f"entry_plan.buy_reasons_status 越界: {status!r}")
    return errs


def check_price(plan, cand, where="entry_plan"):
    """§3.1: price 来源优先级 / 缺失写 null / 不写 0 / missing_price 告警."""
    errs = []
    ref = plan.get("entry_price_ref")
    basis = plan.get("entry_price_basis")
    source = plan.get("entry_price_source")
    tp = plan.get("take_profit") if isinstance(plan.get("take_profit"), dict) else {}
    sl = plan.get("stop_loss") if isinstance(plan.get("stop_loss"), dict) else {}
    warnings = plan.get("warnings") if isinstance(plan.get("warnings"), list) else []

    if ref is None:
        if basis != "缺失":
            errs.append(f"{where}.entry_price_basis 缺价时必须为 '缺失'，实际 {basis!r}")
        if source != "null":
            errs.append(f"{where}.entry_price_source 缺价时必须为 'null'，实际 {source!r}")
        for path, value in (
            ("take_profit.tp1", tp.get("tp1")),
            ("take_profit.tp2", tp.get("tp2")),
            ("stop_loss.price", sl.get("price")),
            ("risk_reward.rr_tp1", (plan.get("risk_reward") or {}).get("rr_tp1")),
            ("risk_reward.rr_tp2", (plan.get("risk_reward") or {}).get("rr_tp2")),
        ):
            if value is not None:
                errs.append(f"{path} 缺参考价时必须为 null，不得写 0/空串，实际 {value!r}")
        if "missing_price" not in warnings:
            errs.append(f"{where}.warnings 缺 'missing_price'（§3.1 缺价必须显式告警）")
        return errs

    if not _num(ref) or ref <= 0:
        errs.append(f"{where}.entry_price_ref 必须是 number>0 或 null，实际 {ref!r}")
        return errs
    if basis not in PRICE_BASES:
        errs.append(f"{where}.entry_price_basis 越界: {basis!r}，允许 {sorted(PRICE_BASES)}")
    if source not in PRICE_SOURCES:
        errs.append(f"{where}.entry_price_source 越界: {source!r}，允许 {sorted(PRICE_SOURCES)}")

    cand_price = cand.get("price")
    if cand_price is not None:
        if not _num(cand_price) or cand_price <= 0:
            errs.append(f"候选 price 必须是 number>0 或 null，实际 {cand_price!r}")
        elif not _close(ref, cand_price) or source != "row.price":
            errs.append(
                "§3.1 优先级 1：候选自身 price 存在时 "
                f"entry_price_ref 必须等于 price（{cand_price}），source='row.price'；"
                f"实际 ref={ref}, source={source!r}"
            )
    if "price_formula_invalid" in warnings:
        errs.append(f"{where}.warnings 出现 price_formula_invalid，价格公式异常")
    return errs


def check_hold_days(plan, where="entry_plan"):
    """§3.2 + §11.3-2: 1 <= min <= best <= max <= 5；越界全 null；默认窗口可复算."""
    errs = []
    entry_type = plan.get("entry_type")
    hd = plan.get("hold_days")
    if not _need_keys(hd, ("min", "max", "best", "calibrated", "basis", "early_exit"),
                      f"{where}.hold_days", errs):
        return errs
    for key in ("min", "max", "best"):
        value = hd.get(key)
        if value is not None and not _int(value):
            errs.append(f"{where}.hold_days.{key} 必须是 int|null，实际 {type(value).__name__}")
    if not isinstance(hd.get("calibrated"), bool):
        errs.append(f"{where}.hold_days.calibrated 必须是 bool")
    if "note" in hd and not isinstance(hd["note"], str):
        errs.append(f"{where}.hold_days.note 必须是 str")
    if not isinstance(hd.get("basis"), str) or not hd["basis"].strip():
        errs.append(f"{where}.hold_days.basis 必须是非空 str")
    if not isinstance(hd.get("early_exit"), str) or not hd["early_exit"].strip():
        errs.append(f"{where}.hold_days.early_exit 必须是非空 str")

    lo, mid, hi = hd.get("min"), hd.get("best"), hd.get("max")
    if entry_type in OUT_OF_SCOPE_TYPES:
        if any(v is not None for v in (lo, mid, hi)):
            errs.append(f"entry_type={entry_type} 时 hold_days.min/max/best 必须全 null")
        if hd.get("basis") != "out_of_scope":
            errs.append(f"entry_type={entry_type} 时 hold_days.basis 必须为 'out_of_scope'")
        return errs

    if not all(_int(v) for v in (lo, mid, hi)):
        errs.append(f"非越界候选 hold_days.min/max/best 必须是 int，实际 {lo}/{mid}/{hi}")
        return errs
    if not (1 <= lo <= mid <= hi <= 5):
        errs.append(f"hold_days 必须 1 <= min({lo}) <= best({mid}) <= max({hi}) <= 5")
    if hd.get("calibrated"):
        if lo != max(1, mid - 1) or hi != min(5, mid + 1):
            errs.append(f"calibrated 时区间必须 [best-1, best+1] 截断到 1..5，实际 {lo}~{hi}, best={mid}")
        if not str(hd.get("basis", "")).startswith("calibrated"):
            errs.append(f"calibrated=true 时 basis 必须以 'calibrated' 开头，实际 {hd.get('basis')!r}")
    else:
        expect = DEFAULT_HOLD_WINDOW.get(entry_type)
        if expect and (lo, hi) != expect:
            errs.append(
                f"{entry_type} 无校准样本时默认窗口必须是 {expect[0]}~{expect[1]}，实际 {lo}~{hi}"
            )
        if hd.get("basis") != "entry_type_default":
            errs.append(f"calibrated=false 时 basis 必须为 'entry_type_default'，实际 {hd.get('basis')!r}")
    return errs


def check_take_profit_stop_loss(plan, where="entry_plan"):
    """§3.3: +3%/+5% 止盈、-7% 止损、rr 公式、止损不低于跌停价；不得拿涨停价当止盈."""
    errs = []
    ref = plan.get("entry_price_ref")
    tp = plan.get("take_profit") if isinstance(plan.get("take_profit"), dict) else {}
    sl = plan.get("stop_loss") if isinstance(plan.get("stop_loss"), dict) else {}
    rr = plan.get("risk_reward") if isinstance(plan.get("risk_reward"), dict) else {}
    _need_keys(tp, ("tp1", "tp2", "pct1", "pct2", "basis"), f"{where}.take_profit", errs)
    _need_keys(sl, ("price", "pct", "basis"), f"{where}.stop_loss", errs)
    _need_keys(rr, ("rr_tp1", "rr_tp2"), f"{where}.risk_reward", errs)

    for path, value, expect in (
        ("take_profit.pct1", tp.get("pct1"), 3.0),
        ("take_profit.pct2", tp.get("pct2"), 5.0),
        ("stop_loss.pct", sl.get("pct"), -7.0),
    ):
        if not _close(value, expect, 1e-9):
            errs.append(f"{where}.{path} 必须是 {expect}，实际 {value!r}")
    for path, value in (("take_profit.basis", tp.get("basis")), ("stop_loss.basis", sl.get("basis"))):
        if not isinstance(value, str) or not value.strip():
            errs.append(f"{where}.{path} 必须是非空 str")
    if not _num(ref) or ref <= 0:
        return errs  # 缺价场景由 check_price 负责

    tp1, tp2, slp = tp.get("tp1"), tp.get("tp2"), sl.get("price")
    for name, value in (("take_profit.tp1", tp1), ("take_profit.tp2", tp2), ("stop_loss.price", slp)):
        if not _num(value) or value <= 0:
            errs.append(f"{where}.{name} 有参考价时必须是 number>0，实际 {value!r}")
            return errs
    if not _close(tp1, ref * 1.03, 0.011):
        errs.append(f"{where}.take_profit.tp1 必须是 ref×1.03≈{round(ref * 1.03, 2)}，实际 {tp1}")
    if not _close(tp2, ref * 1.05, 0.011):
        errs.append(f"{where}.take_profit.tp2 必须是 ref×1.05≈{round(ref * 1.05, 2)}，实际 {tp2}")
    if not _close(slp, ref * 0.93, 0.011):
        errs.append(f"{where}.stop_loss.price 必须是 ref×0.93≈{round(ref * 0.93, 2)}，实际 {slp}")
    if not (slp < ref < tp1 < tp2):
        errs.append(f"价格顺序必须 stop_loss({slp}) < ref({ref}) < tp1({tp1}) < tp2({tp2})")
    if slp < round(ref * 0.9, 2) - 1e-9:
        errs.append(f"止损价 {slp} 不得低于跌停价 {round(ref * 0.9, 2)}")
    if tp2 >= ref * 1.10:
        errs.append(f"止盈不得用涨停价(+10%)：tp2={tp2} >= ref×1.10={round(ref * 1.1, 2)}")
    if _num(rr.get("rr_tp1")) and not _close(rr["rr_tp1"], (tp1 - ref) / (ref - slp), 0.02):
        errs.append(f"risk_reward.rr_tp1 必须是 (tp1-p)/(p-sl)≈{round((tp1 - ref) / (ref - slp), 2)}")
    if _num(rr.get("rr_tp2")) and not _close(rr["rr_tp2"], (tp2 - ref) / (ref - slp), 0.02):
        errs.append(f"risk_reward.rr_tp2 必须是 (tp2-p)/(p-sl)≈{round((tp2 - ref) / (ref - slp), 2)}")
    return errs


def check_expected_return(plan, where="entry_plan"):
    """§3.4 + §4: 分布字段齐全、p10<=中位<=p90、n 与 sample_status 自洽、cohort/口径."""
    errs = []
    entry_type = plan.get("entry_type")
    er = plan.get("expected_return")
    if er is None:
        if entry_type not in OUT_OF_SCOPE_TYPES:
            errs.append(f"entry_type={entry_type} 不是越界类型，expected_return 不得整体为 null")
        return errs
    if not _need_keys(er, EXPECTED_RETURN_KEYS, f"{where}.expected_return", errs):
        return errs

    horizon = er.get("horizon_days")
    rule = er.get("exit_rule")
    if horizon not in (1, 3, 5):
        errs.append(f"{where}.expected_return.horizon_days 必须是 1/3/5，实际 {horizon!r}")
    if rule not in EXIT_RULES:
        errs.append(f"{where}.expected_return.exit_rule 越界: {rule!r}")
    elif horizon in (1, 3, 5) and EXIT_RULES[rule] != horizon:
        errs.append(f"horizon_days={horizon} 与 exit_rule={rule!r} 不匹配")
    hd_best = (plan.get("hold_days") or {}).get("best")
    if hd_best is not None and horizon != hd_best:
        errs.append(f"§3.4 expected_return.horizon_days({horizon}) 必须等于 hold_days.best({hd_best})")

    n = er.get("n")
    status = er.get("sample_status")
    label = er.get("label")
    if not _int(n) or n < 0:
        errs.append(f"{where}.expected_return.n 必须是 int>=0，实际 {n!r}")
    if status not in SAMPLE_STATUSES:
        errs.append(f"{where}.expected_return.sample_status 越界: {status!r}，允许 {sorted(SAMPLE_STATUSES)}")
    if not isinstance(label, str) or not label.strip():
        errs.append(f"{where}.expected_return.label 必须是非空 str（只写数字不写口径视为未完成）")

    for key in RETURN_STATS:
        value = er.get(key)
        if value is not None and not _num(value):
            errs.append(f"{where}.expected_return.{key} 必须是 number|null，实际 {type(value).__name__}")

    if _int(n) and n == 0:
        for key in RETURN_STATS:
            if er.get(key) is not None:
                errs.append(f"n=0 时 expected_return.{key} 必须为 null，不得写 0")
        if status == "insufficient":
            errs.append("n=0 不能标 insufficient（§4: insufficient 是 0<n<30）")
    if _int(n) and 0 < n < 30:
        if status != "insufficient":
            errs.append(f"0<n<30 必须 sample_status='insufficient'，实际 {status!r}（n={n}）")
        if "样本不足" not in str(label):
            errs.append(f"n<30 时 label 必须含「样本不足」，实际 {label!r}")
    if _int(n) and n >= 30:
        if status != "ok":
            errs.append(f"n>=30 必须 sample_status='ok'，实际 {status!r}（n={n}）")
        for key in RETURN_STATS:
            if not _num(er.get(key)):
                errs.append(f"n>=30 时 expected_return.{key} 必须有数字，实际 {er.get(key)!r}")
        if all(_num(er.get(k)) for k in ("p10", "median", "p90")):
            if not (er["p10"] <= er["median"] <= er["p90"]):
                errs.append(
                    f"分布必须 p10({er['p10']}) <= 中位({er['median']}) <= p90({er['p90']})"
                )
        for key in ("win_rate", "dd7", "limit_down"):
            if _num(er.get(key)) and not (0 <= er[key] <= 100):
                errs.append(f"expected_return.{key} 必须在 0~100，实际 {er[key]}")
        if not re.fullmatch(r"\d{8}-\d{8}", str(er.get("sample_range"))):
            errs.append(f"expected_return.sample_range 必须是 YYYYMMDD-YYYYMMDD，实际 {er.get('sample_range')!r}")
    if status in NO_SAMPLE_STATUSES:
        for key in RETURN_STATS:
            if er.get(key) is not None:
                errs.append(f"sample_status={status} 时 {key} 必须为 null")

    cohort = er.get("cohort")
    if _need_keys(cohort, ("key", "level", "entry_type", "strategy", "n", "match"),
                  f"{where}.expected_return.cohort", errs):
        if not isinstance(cohort.get("key"), str) or not cohort["key"]:
            errs.append("expected_return.cohort.key 必须是非空 str")
        for key in ("level", "match"):
            if cohort.get(key) not in COHORT_LEVELS:
                errs.append(f"expected_return.cohort.{key} 越界: {cohort.get(key)!r}")
        if cohort.get("entry_type") != entry_type:
            errs.append(
                f"expected_return.cohort.entry_type({cohort.get('entry_type')!r}) "
                f"必须等于 entry_plan.entry_type({entry_type!r})"
            )
        if cohort.get("strategy") is not None and not isinstance(cohort["strategy"], str):
            errs.append("expected_return.cohort.strategy 必须是 str|null")
        if not _int(cohort.get("n")):
            errs.append(f"expected_return.cohort.n 必须是 int，实际 {cohort.get('n')!r}")
        if entry_type in {"second_board_unverified", "second_board_expand"} and cohort.get("match") == "exact":
            errs.append(f"{entry_type} 用二板全样本时必须标 partial，不得标 exact（§3.4）")

    legal = er.get("legal_t1")
    if _need_keys(legal, ("p10", "median", "p90", "n", "win_rate"),
                  f"{where}.expected_return.legal_t1", errs) and status == "ok":
        for key in ("p10", "median", "p90", "win_rate"):
            if not _num(legal.get(key)):
                errs.append(f"§3.4 必须始终输出合法 T+1 基线：legal_t1.{key} 缺失数字")

    caliber = er.get("caliber")
    if _need_keys(caliber, ("entry", "cost_pct", "no_fill_excluded", "exclusion_rule", "exit", "source"),
                  f"{where}.expected_return.caliber", errs):
        if caliber.get("entry") != "executable":
            errs.append(f"caliber.entry 必须是 'executable'，实际 {caliber.get('entry')!r}")
        if not _close(caliber.get("cost_pct"), 0.3, 1e-9):
            errs.append(f"caliber.cost_pct 必须是 0.3，实际 {caliber.get('cost_pct')!r}")
        if caliber.get("no_fill_excluded") is not True:
            errs.append("caliber.no_fill_excluded 必须是 true（一字/封死不进分母）")
        rule_text = str(caliber.get("exclusion_rule"))
        if "limit_up" not in rule_text or "0.005" not in rule_text:
            errs.append(f"caliber.exclusion_rule 必须写明 limit_up - 0.005，实际 {rule_text!r}")
        if caliber.get("exit") != "close":
            errs.append(f"caliber.exit 必须是 'close'，实际 {caliber.get('exit')!r}")
        if caliber.get("source") != "strategy_calibration.json":
            errs.append(f"caliber.source 必须是 'strategy_calibration.json'，实际 {caliber.get('source')!r}")
    return errs


def check_confidence(plan, cand, where="entry_plan"):
    """§3.5: 公式可复算 + 四类封顶 + 分档 + 不得写成胜率."""
    errs = []
    conf = plan.get("confidence")
    if not _need_keys(conf, ("score", "level", "components", "note"), f"{where}.confidence", errs):
        return errs
    score = conf.get("score")
    if not _num(score) or not (0 <= score <= 1):
        errs.append(f"{where}.confidence.score 必须是 0~1 的数字，实际 {score!r}")
        return errs
    level = conf.get("level")
    if level not in CONF_LEVELS:
        errs.append(f"{where}.confidence.level 越界: {level!r}，允许 {sorted(CONF_LEVELS)}")
    elif level != _conf_level(score):
        errs.append(f"confidence.level 与 score 分档不符：score={score} 应为 {_conf_level(score)}，实际 {level!r}")
    note = conf.get("note")
    if not isinstance(note, str) or "不是上涨概率" not in note:
        errs.append(f"confidence.note 必须写明「不是上涨概率」，实际 {note!r}")

    comp = conf.get("components")
    if _need_keys(comp, ("sample", "cohort", "data", "risk"), f"{where}.confidence.components", errs):
        for key in ("sample", "cohort", "data", "risk"):
            if not _num(comp.get(key)):
                errs.append(f"confidence.components.{key} 必须是数字，实际 {comp.get(key)!r}")
                return errs
        allowed = {
            "sample": {0.0, 0.2, 0.4, 0.8, 1.0},
            "cohort": {0.0, 0.3, 0.5, 0.6, 0.8, 1.0},
            "data": {0.0, 0.25, 0.5, 0.75, 1.0},
            "risk": {0.2, 0.5, 1.0},
        }
        for key, values in allowed.items():
            if comp[key] not in values:
                errs.append(f"confidence.components.{key} 取值越界: {comp[key]!r}，允许 {sorted(values)}")
        base = 0.5 * comp["sample"] + 0.2 * comp["cohort"] + 0.2 * comp["data"] + 0.1 * comp["risk"]
        caps = [1.0]
        status = (plan.get("expected_return") or {}).get("sample_status")
        if status == "insufficient":
            caps.append(0.40)
        elif status in NO_SAMPLE_STATUSES:
            caps.append(0.20)
        if plan.get("entry_price_basis") == "盘中实时(非收盘)":
            caps.append(0.50)
        if cand.get("t1_danger") is True:
            caps.append(0.30)
        expect = min([base] + caps)
        if not _close(score, expect, 1e-6):
            errs.append(
                "confidence.score 必须等于 0.5×sample+0.2×cohort+0.2×data+0.1×risk"
                f"（并受 §3.5 封顶约束）≈{round(expect, 4)}，实际 {score}"
            )
    return errs


def check_buy_reasons(plan, where="entry_plan"):
    """§3.6 + §11.3-4: >=6 条、槽位合法、strength 三态、support_count 自洽."""
    errs = []
    reasons = plan.get("buy_reasons")
    if not isinstance(reasons, list):
        errs.append(f"{where}.buy_reasons 必须是 list")
        return errs
    if len(reasons) < 6:
        errs.append(f"{where}.buy_reasons 必须 >=6 条，实际 {len(reasons)} 条")
    if len(reasons) > 9:
        errs.append(f"{where}.buy_reasons 最多 9 个固定槽位，实际 {len(reasons)} 条")
    seen = []
    for index, item in enumerate(reasons):
        item_where = f"{where}.buy_reasons[{index}]"
        if not _need_keys(item, ("id", "label", "text", "strength", "source"), item_where, errs):
            continue
        if item.get("strength") not in STRENGTHS:
            errs.append(f"{item_where}.strength 越界: {item.get('strength')!r}，允许 {sorted(STRENGTHS)}")
        source = item.get("source")
        if not isinstance(source, list) or not source or not all(isinstance(s, str) for s in source):
            errs.append(f"{item_where}.source 必须是非空 list[str]（tooltip 溯源）")
        if not isinstance(item.get("text"), str) or not item["text"].strip():
            errs.append(f"{item_where}.text 必须是非空 str")
        if not isinstance(item.get("label"), str) or not item["label"].strip():
            errs.append(f"{item_where}.label 必须是非空 str")
        reason_id = item.get("id")
        if reason_id in seen:
            errs.append(f"{item_where}.id 重复: {reason_id!r}")
        seen.append(reason_id)
        if reason_id not in REASON_IDS:
            errs.append(f"{item_where}.id 不在契约槽位 {sorted(REASON_IDS)} 内: {reason_id!r}")

    support = sum(1 for item in reasons if isinstance(item, dict) and item.get("strength") == "support")
    count = plan.get("support_count")
    if not _int(count):
        errs.append(f"{where}.support_count 必须是 int，实际 {count!r}")
    elif count != support:
        errs.append(f"{where}.support_count({count}) 必须等于 strength=='support' 的条数({support})")
    status = plan.get("buy_reasons_status")
    expect_status = "complete" if support >= 6 else "insufficient"
    if status != expect_status:
        errs.append(f"support_count={support} 时 buy_reasons_status 必须是 {expect_status!r}，实际 {status!r}")

    n = (plan.get("expected_return") or {}).get("n")
    if _int(n) and 0 < n < 30:
        for item in reasons:
            text = str(item.get("text", ""))
            for word in BANNED_WORDS:
                if word in text:
                    errs.append(f"n<30 禁止预测表述：{item.get('id')} 文案出现「{word}」")
    return errs


def check_price_position(plan, cand, where="entry_plan"):
    """§3.6 #4 位置分位与距前高.

    契约只定义 price_position 证据槽位（距MA20 / 20日 / 60日），没有独立字段；
    若实现新增 entry_plan.price_position 块，则按 0~100 分位、距前高<=0 加强校验。
    """
    errs = []
    reasons = plan.get("buy_reasons")
    slot = None
    if isinstance(reasons, list):
        slot = next((x for x in reasons if isinstance(x, dict) and x.get("id") == "price_position"), None)
    if slot is None:
        errs.append(f"{where}.buy_reasons 缺 price_position 槽位（位置分位与距前高无可核对证据）")
    else:
        source = slot.get("source") if isinstance(slot.get("source"), list) else []
        if "ma20_dev" not in source:
            errs.append("price_position.source 必须包含 ma20_dev（距MA20 是位置基准）")
        if not ({"r20", "r60"} & set(source)):
            errs.append("price_position.source 必须包含 r20 或 r60（位置分位/区间涨幅）")
        text = str(slot.get("text", ""))
        if "MA20" not in text:
            errs.append(f"price_position 文案必须含「距MA20」，实际 {text!r}")
        raw = [cand.get("ma20_dev"), cand.get("r20"), cand.get("r60")]
        if all(v is None for v in raw):
            if slot.get("strength") != "neutral" or "数据缺失" not in text:
                errs.append("位置原始值全缺失时必须 strength='neutral' 且文案含「数据缺失」")
        elif slot.get("strength") == "neutral" and "数据缺失" in text:
            errs.append("位置原始值存在时不得标「数据缺失」")

    block = plan.get("price_position")
    if block is None:
        return errs
    if not isinstance(block, dict):
        errs.append(f"{where}.price_position 必须是 dict 或 null")
        return errs
    for key in ("pos20", "pos60"):
        value = block.get(key)
        if value is not None and (not _num(value) or not (0 <= value <= 100)):
            errs.append(f"{where}.price_position.{key} 必须是 0~100 的百分位或 null，实际 {value!r}")
    for key in ("dist_to_high_pct", "dist_to_high20_pct", "dist_to_high60_pct"):
        value = block.get(key)
        if value is not None and (not _num(value) or value > 0):
            errs.append(f"{where}.price_position.{key} 距前高必须是 <=0 的百分比或 null，实际 {value!r}")
    return errs


def check_industry(plan, where="entry_plan"):
    """§3.7: 行业位置枚举、is_leader / is_core 判定一致性、缺失写 unknown."""
    errs = []
    ind = plan.get("industry")
    if not _need_keys(
        ind,
        ("name", "rank", "total", "zt_count", "max_lb", "zb_rate", "mood", "watch",
         "declining", "stock_lb", "is_leader", "is_core", "position", "core_basis"),
        f"{where}.industry",
        errs,
    ):
        return errs
    name = ind.get("name")
    if name is not None and (not isinstance(name, str) or not name.strip()):
        errs.append(f"{where}.industry.name 必须是非空 str 或 null")
    total = ind.get("total")
    if not _int(total) or not (0 <= total <= 12):
        errs.append(f"{where}.industry.total 必须是 0~12 的 int（hybk_stats 只统计 Top12），实际 {total!r}")
    rank = ind.get("rank")
    if rank is not None:
        if not _int(rank) or not (1 <= rank <= 12):
            errs.append(f"{where}.industry.rank 必须是 1~12 的 int 或 null，实际 {rank!r}")
        elif _int(total) and rank > total:
            errs.append(f"{where}.industry.rank({rank}) 不得大于 total({total})")
    for key in ("zt_count", "max_lb"):
        value = ind.get(key)
        if value is not None and (not _int(value) or value < 1):
            errs.append(f"{where}.industry.{key} 必须是 int>=1 或 null，实际 {value!r}")
    if ind.get("zb_rate") is not None and not _num(ind.get("zb_rate")):
        errs.append(f"{where}.industry.zb_rate 必须是 number|null")
    if ind.get("mood") is not None and ind.get("mood") not in MOODS:
        errs.append(f"{where}.industry.mood 越界: {ind.get('mood')!r}")
    for key in ("is_leader", "is_core"):
        if not isinstance(ind.get(key), bool):
            errs.append(f"{where}.industry.{key} 必须是 bool")
    position = ind.get("position")
    if position not in POSITIONS:
        errs.append(f"{where}.industry.position 越界: {position!r}，允许 {sorted(POSITIONS)}")
    if not isinstance(ind.get("core_basis"), str) or not ind["core_basis"].strip():
        errs.append(f"{where}.industry.core_basis 必须是非空 str")

    if name is None:
        if position != "unknown":
            errs.append(f"行业缺失时 position 必须是 'unknown'，实际 {position!r}")
        if ind.get("is_core") or ind.get("is_leader"):
            errs.append("行业缺失时 is_core / is_leader 必须为 false")
    if ind.get("is_core") is True:
        if position != "core":
            errs.append(f"is_core=true 时 position 必须是 'core'，实际 {position!r}")
        if ind.get("is_leader") is not True:
            errs.append("is_core=true 必须先 is_leader=true")
        if ind.get("watch") is not True:
            errs.append("is_core=true 必须 watch=true（§3.7）")
        if _int(ind.get("zt_count")) and ind["zt_count"] < 2:
            errs.append("is_core=true 必须 zt_count>=2")
    if position == "core" and ind.get("is_core") is not True:
        errs.append("position='core' 时 is_core 必须为 true")
    if position == "leader":
        if ind.get("is_leader") is not True or ind.get("is_core") is True:
            errs.append("position='leader' 要求 is_leader=true 且 is_core=false")
    if ind.get("is_leader") is True:
        stock_lb, max_lb = ind.get("stock_lb"), ind.get("max_lb")
        if not (_int(stock_lb) and _int(max_lb) and stock_lb == max_lb):
            errs.append(f"is_leader=true 要求 stock_lb==max_lb，实际 {stock_lb}/{max_lb}")
    if _int(ind.get("zt_count")) and ind["zt_count"] == 1:
        if position != "isolated":
            errs.append(f"行业仅 1 只涨停时 position 必须是 'isolated'，实际 {position!r}")
        if ind.get("is_core") is True:
            errs.append("孤立行业（1 只涨停）不得标 is_core=true")
    return errs


def check_entry_plan(plan, cand, where="entry_plan"):
    errs = []
    errs += check_plan_keys(plan)
    errs += check_price(plan, cand, where)
    errs += check_hold_days(plan, where)
    errs += check_take_profit_stop_loss(plan, where)
    errs += check_expected_return(plan, where)
    errs += check_confidence(plan, cand, where)
    errs += check_buy_reasons(plan, where)
    errs += check_price_position(plan, cand, where)
    errs += check_industry(plan, where)
    return [f"[{where}] {e}" for e in errs]


def check_plan_meta(doc):
    """§5.1: 顶层单份 plan_meta + 校准来源与口径."""
    errs = []
    meta = doc.get("plan_meta")
    if not isinstance(meta, dict):
        return ["plan_meta 缺失或不是 dict（§5.1 顶层单份）"]
    if meta.get("version") != PLAN_VERSION:
        errs.append(f"plan_meta.version 必须是 {PLAN_VERSION!r}，实际 {meta.get('version')!r}")
    if not isinstance(meta.get("generated_at"), str) or not meta["generated_at"].strip():
        errs.append("plan_meta.generated_at 必须是非空 str")
    cal = meta.get("calibration")
    if cal is None:
        return errs  # §7.4 允许校准缺失（降级不阻塞主流程）
    if not isinstance(cal, dict):
        errs.append("plan_meta.calibration 必须是 dict 或 null")
        return errs
    for key in ("version", "built_at", "source_file", "source_report", "range",
                "entry", "fill_check", "exclusion_rule"):
        if not isinstance(cal.get(key), str) or not cal[key].strip():
            errs.append(f"plan_meta.calibration.{key} 必须是非空 str")
    if cal.get("entry") != "legal_t1":
        errs.append(f"plan_meta.calibration.entry 必须是 'legal_t1'，实际 {cal.get('entry')!r}")
    if not _close(cal.get("cost_pct"), 0.3, 1e-9):
        errs.append(f"plan_meta.calibration.cost_pct 必须是 0.3，实际 {cal.get('cost_pct')!r}")
    if cal.get("no_fill_excluded") is not True:
        errs.append("plan_meta.calibration.no_fill_excluded 必须是 true")
    if cal.get("min_sample") != 30:
        errs.append(f"plan_meta.calibration.min_sample 必须是 30，实际 {cal.get('min_sample')!r}")
    exit_rules = cal.get("exit_rules")
    if not isinstance(exit_rules, list) or set(exit_rules) != set(EXIT_RULES):
        errs.append(f"plan_meta.calibration.exit_rules 必须是 {sorted(EXIT_RULES)}，实际 {exit_rules!r}")
    cohorts = cal.get("cohorts")
    if isinstance(cohorts, bool) or not _int(cohorts) or cohorts <= 0:
        errs.append(f"plan_meta.calibration.cohorts 必须是正整数（数量，不是全量数据），实际 {cohorts!r}")
    return errs


# --------------------------------------------------------------------------
# 夹具: 一份合规样本（正例 + 变更后作为反例）
# --------------------------------------------------------------------------
def _fixture_cand(**overrides):
    cand = {
        "code": "600001",
        "name": "测试股份",
        "score": 80,
        "reasons": ["封板坚决", "换手充分"],
        "risk": {"d1_median": -1.2},
        "risk_flags": [],
        "t1_flags": [],
        "t1_danger": False,
        "ma20_dev": 5.0,
        "turnover": 8.0,
        "r20": 10.0,
        "r60": 20.0,
        "price": 10.0,
        "lhb_net": 0.5,
        "mv": 50.0,
        "amt": 2.0,
        "to": 8.0,
        "lb": 1,
    }
    cand.update(overrides)
    return cand


def _fixture_reasons():
    return [
        {"id": "strategy", "label": "策略命中", "text": "①首板 80分：封板坚决",
         "strength": "support", "source": ["score", "reasons"]},
        {"id": "board", "label": "板数", "text": "1板 · 炸1次 · 10:12封板",
         "strength": "support", "source": ["lb", "zb", "seal_min"]},
        {"id": "volume", "label": "量能", "text": "量比 0.9 · 换手 8.0%",
         "strength": "support", "source": ["vol_ratio", "to"]},
        {"id": "price_position", "label": "位置", "text": "距MA20 5.0% · 20日 10.0% · 60日 20.0%",
         "strength": "support", "source": ["ma20_dev", "r20", "r60"]},
        {"id": "industry", "label": "行业", "text": "专用设备 第2 · 涨停7只 · ⚠️有分歧",
         "strength": "support", "source": ["hybk_stats"]},
        {"id": "liquidity", "label": "流动性", "text": "市值50亿 · 成交2亿 · 换手8.0%",
         "strength": "support", "source": ["mv", "amt", "to"]},
        {"id": "capital", "label": "资金", "text": "龙虎榜净买0.5亿",
         "strength": "support", "source": ["lhb_net"]},
        {"id": "compliance", "label": "合规", "text": "主板600001 · 非ST · 市值50亿≤100",
         "strength": "support", "source": ["code", "name", "mv"]},
        {"id": "risk_gate", "label": "风险闸门", "text": "T+1 正常 · 样本2813(ok)",
         "strength": "neutral", "source": ["t1_status", "risk", "sample"]},
    ]


def _fixture_plan(**overrides):
    plan = {
        "version": PLAN_VERSION,
        "entry_type": "first_board",
        "entry_type_label": "一板",
        "entry_action": "D+1开盘买入",
        "entry_price_ref": 10.0,
        "entry_price_basis": "D0收盘",
        "entry_price_source": "row.price",
        "hold_days": {
            "min": 1, "max": 3, "best": 1, "calibrated": False,
            "basis": "entry_type_default",
            "early_exit": "触TP/SL或炸板第二次即离场",
            "note": "",
        },
        "take_profit": {
            "tp1": 10.3, "tp2": 10.5, "pct1": 3.0, "pct2": 5.0,
            "basis": "用户纪律 3%~5%（未入RULES，仅展示）",
        },
        "stop_loss": {"price": 9.3, "pct": -7.0, "basis": "铁律#2 -7% 无条件止损"},
        "risk_reward": {"rr_tp1": 0.43, "rr_tp2": 0.71},
        "expected_return": {
            "horizon_days": 1,
            "exit_rule": "legal_t1",
            "p10": -8.16, "median": -1.36, "p90": 6.30, "mean": -0.71,
            "win_rate": 41.5, "dd7": 14.3, "limit_down": 2.8,
            "n": 2813, "sample_range": "20251208-20261218",
            "sample_status": "ok", "label": "样本充足",
            "cohort": {"key": "first_board:s1", "level": "exact",
                       "entry_type": "first_board", "strategy": "s1",
                       "n": 2813, "match": "exact"},
            "legal_t1": {"p10": -8.16, "median": -1.36, "p90": 6.30,
                         "n": 2813, "win_rate": 41.5},
            "caliber": {
                "entry": "executable", "cost_pct": 0.3, "no_fill_excluded": True,
                "exclusion_rule": "entry_price >= limit_up(prev_close) - 0.005",
                "exit": "close", "source": "strategy_calibration.json",
            },
        },
        "confidence": {
            "score": 0.95, "level": "高",
            "components": {"sample": 1.0, "cohort": 1.0, "data": 0.75, "risk": 1.0},
            "note": "展示用可信度，不是上涨概率；不参与选股/仓位/推送",
        },
        "buy_reasons": _fixture_reasons(),
        "support_count": 8,
        "buy_reasons_status": "complete",
        "industry": {
            "name": "专用设备", "source": "zt_pool.行业", "rank": 2, "total": 12,
            "zt_count": 7, "max_lb": 3, "zb_rate": 28.6, "mood": "⚠️有分歧",
            "watch": True, "declining": False, "stock_lb": 1,
            "is_leader": False, "is_core": False, "position": "follower",
            "core_basis": "非行业最高板（最高3板）", "caveat": "",
        },
        "warnings": [],
    }
    plan.update(overrides)
    return plan


# --------------------------------------------------------------------------
# 夹具自检: 校验器本身不能松（正例必须零错，反例必须报错）
# --------------------------------------------------------------------------
class CheckerSelfTest(unittest.TestCase):
    def test_fixture_is_clean(self):
        errs = check_entry_plan(_fixture_plan(), _fixture_cand())
        self.assertEqual(errs, [], "合规夹具不应报错（防止校验器误报）：\n" + _first(errs))

    def test_fixture_candidate_types_clean(self):
        self.assertEqual(check_candidate_types(_fixture_cand()), [])

    def test_missing_nested_key_reports(self):
        plan = _fixture_plan()
        plan["confidence"]["components"].pop("data")
        errs = check_entry_plan(plan, _fixture_cand())
        self.assertTrue(any("components" in e and "data" in e for e in errs), _first(errs))

    def test_null_missing_key_reports(self):
        plan = _fixture_plan()
        plan.pop("entry_price_source")
        errs = check_entry_plan(plan, _fixture_cand())
        self.assertTrue(any("entry_price_source" in e and "缺 key" in e for e in errs), _first(errs))

    def test_entry_type_enum(self):
        plan = _fixture_plan(entry_type="second_board")
        errs = check_entry_plan(plan, _fixture_cand())
        self.assertTrue(any("entry_type 越界" in e for e in errs), _first(errs))

    def test_hold_days_order_and_window(self):
        plan = _fixture_plan()
        plan["hold_days"].update({"min": 3, "max": 1, "best": 2})
        errs = check_entry_plan(plan, _fixture_cand())
        self.assertTrue(any("1 <= min" in e for e in errs), _first(errs))
        plan = _fixture_plan()
        plan["hold_days"].update({"min": 2, "max": 4})
        errs = check_entry_plan(plan, _fixture_cand())
        self.assertTrue(any("默认窗口" in e for e in errs), _first(errs))

    def test_out_of_scope_hold_days_null(self):
        plan = _fixture_plan(entry_type="high_board")
        errs = check_hold_days(plan)
        self.assertTrue(any("必须全 null" in e for e in errs), _first(errs))

    def test_price_null_must_not_fill_zero(self):
        plan = _fixture_plan(entry_price_ref=None, entry_price_basis="缺失",
                             entry_price_source="null",
                             take_profit={"tp1": 0, "tp2": 10.5, "pct1": 3.0, "pct2": 5.0,
                                          "basis": "用户纪律 3%~5%（未入RULES，仅展示）"},
                             stop_loss={"price": 0, "pct": -7.0, "basis": "铁律#2 -7% 无条件止损"},
                             warnings=[])
        errs = check_price(plan, _fixture_cand())
        self.assertTrue(any("缺参考价时必须为 null" in e for e in errs), _first(errs))
        self.assertTrue(any("missing_price" in e for e in errs), _first(errs))

    def test_price_source_priority(self):
        plan = _fixture_plan(entry_price_source="zt_pool.最新价")
        errs = check_price(plan, _fixture_cand(price=10.0))
        self.assertTrue(any("优先级 1" in e for e in errs), _first(errs))

    def test_tp_sl_formula(self):
        plan = _fixture_plan()
        plan["take_profit"]["tp1"] = 10.8
        errs = check_take_profit_stop_loss(plan)
        self.assertTrue(any("ref×1.03" in e for e in errs), _first(errs))
        plan = _fixture_plan()
        plan["take_profit"]["tp2"] = 11.0
        errs = check_take_profit_stop_loss(plan)
        self.assertTrue(any("不得用涨停价" in e for e in errs), _first(errs))

    def test_distribution_order(self):
        plan = _fixture_plan()
        plan["expected_return"].update({"p10": 5.0, "median": -1.36, "p90": -9.0})
        errs = check_expected_return(plan)
        self.assertTrue(any("p10" in e and "p90" in e for e in errs), _first(errs))

    def test_n_lt_30_must_mark_insufficient(self):
        plan = _fixture_plan()
        plan["expected_return"].update({"n": 20, "sample_status": "ok", "label": "样本充足"})
        plan["confidence"]["score"] = 0.9
        errs = check_expected_return(plan) + check_confidence(plan, _fixture_cand())
        self.assertTrue(any("insufficient" in e for e in errs), _first(errs))
        self.assertTrue(any("样本不足" in e for e in errs), _first(errs))

    def test_confidence_cap_insufficient(self):
        plan = _fixture_plan()
        plan["expected_return"].update({"n": 20, "sample_status": "insufficient",
                                        "label": "样本不足 (n=20)，不作概率结论"})
        errs = check_confidence(plan, _fixture_cand())
        self.assertTrue(any("confidence.score" in e for e in errs), _first(errs))

    def test_confidence_level_band(self):
        plan = _fixture_plan()
        plan["confidence"].update({"score": 0.62, "level": "高",
                                   "components": {"sample": 0.8, "cohort": 1.0,
                                                  "data": 0.5, "risk": 1.0}})
        errs = check_confidence(plan, _fixture_cand())
        self.assertTrue(any("分档" in e for e in errs), _first(errs))

    def test_confidence_note_wording(self):
        plan = _fixture_plan()
        plan["confidence"]["note"] = "胜率 62%"
        errs = check_confidence(plan, _fixture_cand())
        self.assertTrue(any("不是上涨概率" in e for e in errs), _first(errs))

    def test_buy_reasons_count_and_strength(self):
        plan = _fixture_plan()
        plan["buy_reasons"] = _fixture_reasons()[:5]
        plan["support_count"] = 5
        plan["buy_reasons_status"] = "complete"
        errs = check_buy_reasons(plan)
        self.assertTrue(any(">=6" in e for e in errs), _first(errs))
        self.assertTrue(any("insufficient" in e for e in errs), _first(errs))

        plan = _fixture_plan()
        plan["buy_reasons"][0]["strength"] = "bullish"
        errs = check_buy_reasons(plan)
        self.assertTrue(any("strength 越界" in e for e in errs), _first(errs))

    def test_support_count_mismatch(self):
        plan = _fixture_plan()
        plan["support_count"] = 3
        errs = check_buy_reasons(plan)
        self.assertTrue(any("support_count" in e for e in errs), _first(errs))

    def test_n_lt_30_bans_prediction_words(self):
        plan = _fixture_plan()
        plan["expected_return"].update({"n": 12, "sample_status": "insufficient",
                                        "label": "样本不足 (n=12)"})
        plan["buy_reasons"][0]["text"] = "大概率上涨"
        errs = check_buy_reasons(plan)
        self.assertTrue(any("大概率" in e for e in errs), _first(errs))

    def test_price_position_slot_required(self):
        plan = _fixture_plan()
        plan["buy_reasons"] = [x for x in _fixture_reasons() if x["id"] != "price_position"]
        errs = check_price_position(plan, _fixture_cand())
        self.assertTrue(any("price_position" in e for e in errs), _first(errs))

    def test_price_position_missing_values_neutral(self):
        plan = _fixture_plan()
        errs = check_price_position(plan, _fixture_cand(ma20_dev=None, r20=None, r60=None))
        self.assertTrue(any("数据缺失" in e for e in errs), _first(errs))

    def test_price_position_block_range(self):
        plan = _fixture_plan(price_position={"pos20": 120, "pos60": 50,
                                             "dist_to_high_pct": 3.0})
        errs = check_price_position(plan, _fixture_cand())
        self.assertTrue(any("pos20" in e for e in errs), _first(errs))
        self.assertTrue(any("dist_to_high_pct" in e for e in errs), _first(errs))

    def test_industry_core_requires_leader(self):
        plan = _fixture_plan()
        plan["industry"].update({"is_core": True, "is_leader": False, "position": "follower"})
        errs = check_industry(plan)
        self.assertTrue(any("is_leader" in e for e in errs), _first(errs))

    def test_industry_isolated_and_unknown(self):
        plan = _fixture_plan()
        plan["industry"].update({"zt_count": 1, "position": "follower"})
        errs = check_industry(plan)
        self.assertTrue(any("isolated" in e for e in errs), _first(errs))

        plan = _fixture_plan()
        plan["industry"].update({"name": None, "rank": None, "position": "follower"})
        errs = check_industry(plan)
        self.assertTrue(any("unknown" in e for e in errs), _first(errs))

    def test_reasons_type_contract(self):
        errs = check_candidate_types(_fixture_cand(reasons="封板坚决"))
        self.assertTrue(any("reasons" in e for e in errs), _first(errs))
        errs = check_candidate_types(_fixture_cand(price=0))
        self.assertTrue(any("price" in e for e in errs), _first(errs))
        errs = check_candidate_types(_fixture_cand(score=80.5))
        self.assertTrue(any("score" in e for e in errs), _first(errs))

    def test_second_board_partial_not_exact(self):
        plan = _fixture_plan(entry_type="second_board_expand")
        plan["hold_days"].update({"min": 2, "max": 4})
        plan["expected_return"]["cohort"].update(
            {"entry_type": "second_board_expand", "match": "exact", "level": "exact"})
        errs = check_expected_return(plan)
        self.assertTrue(any("partial" in e for e in errs), _first(errs))

    def test_plan_meta(self):
        errs = check_plan_meta({})
        self.assertTrue(any("plan_meta" in e for e in errs), _first(errs))
        errs = check_plan_meta({"plan_meta": {
            "version": PLAN_VERSION, "generated_at": "20261218 18:03:21",
            "calibration": {"version": "entry-plan-cal-v1", "built_at": "2026-12-20",
                            "source_file": "backtest_out/hb.json", "source_report": "backtest_out/hb.md",
                            "range": "20251208-20261218", "entry": "legal_t1",
                            "cost_pct": 0.3, "fill_check": "PASS", "no_fill_excluded": True,
                            "exclusion_rule": "entry_price >= limit_up(prev_close) - 0.005",
                            "exit_rules": ["legal_t1", "hold_d3", "hold_d5"],
                            "min_sample": 30, "cohorts": 12}}})
        self.assertEqual(errs, [], _first(errs))


# --------------------------------------------------------------------------
# 线上 JSON: 契约落地后自动转为强校验（未落地时 skip）
# --------------------------------------------------------------------------
class LiveFieldTypeContractTest(unittest.TestCase):
    """§5.3 + lessons #56: 与 entry_plan 无关的类型契约，现在就必须成立."""

    def setUp(self):
        self.doc, self.rows = _load_rows()
        self.assertTrue(self.rows, "run_all_result.json 未解析到任何候选")

    def test_reasons_risk_score_types_stable(self):
        errs = []
        for key, index, row in self.rows:
            errs += check_candidate_types(row, f"{key}[{index}]")
        self.assertEqual(errs, [], _first(errs))

    def test_strategy_keys_match_manifest(self):
        for key in _manifest_keys():
            self.assertIsInstance(self.doc.get(key), list, f"{key} 必须是 list")


class LiveEntryPlanContractTest(unittest.TestCase):
    def setUp(self):
        self.doc, self.rows = _load_rows()
        if not any("entry_plan" in row for _, _, row in self.rows):
            self.skipTest(
                "entry_plan 契约未落地（docs/输出契约-持有与预期收益-v1.md 仍是设计稿）；"
                "实现后本类自动转为强校验"
            )

    def _assert_clean(self, checker, label):
        errs = []
        for key, index, row in self.rows:
            plan = row.get("entry_plan")
            where = f"{key}[{index}]"
            if not isinstance(plan, dict):
                errs.append(f"[{where}] entry_plan 必须是 dict，实际 {type(plan).__name__}")
                continue
            errs += checker(plan, row, where)
        self.assertEqual(errs, [], f"{label}:\n" + _first(errs, 10))

    def test_all_candidates_have_entry_plan(self):
        missing = [f"{k}[{i}]" for k, i, row in self.rows if "entry_plan" not in row]
        self.assertEqual(missing, [], f"§7.4 每条候选都要挂 entry_plan，缺 {len(missing)} 条: {missing[:10]}")

    def test_plan_meta(self):
        errs = check_plan_meta(self.doc)
        self.assertEqual(errs, [], _first(errs))

    def test_price_source_and_null(self):
        errs = []
        for key, index, row in self.rows:
            errs += check_price(row["entry_plan"], row, f"{key}[{index}]")
        self.assertEqual(errs, [], "price 来源/空值:\n" + _first(errs, 10))

    def test_six_fields_present(self):
        self._assert_clean(
            lambda plan, row, where: [f"[{where}] {e}" for e in check_plan_keys(plan)],
            "entry_plan 六字段结构",
        )

    def test_hold_days_window(self):
        self._assert_clean(
            lambda plan, row, where: [f"[{where}] {e}" for e in check_hold_days(plan)],
            "持有天数区间",
        )

    def test_take_profit_stop_loss(self):
        self._assert_clean(
            lambda plan, row, where: [f"[{where}] {e}" for e in check_take_profit_stop_loss(plan)],
            "止盈/止损",
        )

    def test_expected_return_distribution(self):
        self._assert_clean(
            lambda plan, row, where: [f"[{where}] {e}" for e in check_expected_return(plan)],
            "收益分布",
        )

    def test_confidence(self):
        self._assert_clean(
            lambda plan, row, where: [f"[{where}] {e}" for e in check_confidence(plan, row)],
            "置信度",
        )

    def test_buy_reasons_and_support_count(self):
        self._assert_clean(
            lambda plan, row, where: [f"[{where}] {e}" for e in check_buy_reasons(plan)],
            "买入依据 >=6 + support_count",
        )

    def test_price_position_percentile_and_prior_high(self):
        self._assert_clean(
            lambda plan, row, where: [f"[{where}] {e}" for e in check_price_position(plan, row)],
            "位置分位与距前高",
        )

    def test_industry_position_and_leader(self):
        self._assert_clean(
            lambda plan, row, where: [f"[{where}] {e}" for e in check_industry(plan)],
            "行业位置与是否龙头",
        )

    def test_future_upside_uses_p90_not_limit_up(self):
        """未来空间: 用 P90 上尾表达，止盈仍是 +5%，不得拿涨停价/目标价冒充（§3.3/§3.4）."""
        errs = []
        for key, index, row in self.rows:
            where = f"{key}[{index}]"
            plan = row["entry_plan"]
            er = plan.get("expected_return")
            if not isinstance(er, dict) or not _int(er.get("n")) or er["n"] <= 0:
                continue
            p90, median = er.get("p90"), er.get("median")
            if _num(p90) and _num(median) and p90 < median:
                errs.append(f"[{where}] 未来空间 P90({p90}) 必须 >= 中位({median})")
            ref = plan.get("entry_price_ref")
            tp2 = (plan.get("take_profit") or {}).get("tp2")
            if _num(ref) and _num(tp2) and tp2 >= ref * 1.10:
                errs.append(f"[{where}] tp2({tp2}) 不得用涨停价 +10%（ref={ref}）")
        self.assertEqual(errs, [], _first(errs, 10))

    def test_sample_insufficient_label(self):
        """§4: 0<n<30 必须 insufficient + 样本不足 + 置信度<=0.40 + 无预测词."""
        errs = []
        for key, index, row in self.rows:
            where = f"{key}[{index}]"
            plan = row["entry_plan"]
            er = plan.get("expected_return")
            n = (er or {}).get("n")
            if not (_int(n) and 0 < n < 30):
                continue
            if er.get("sample_status") != "insufficient":
                errs.append(f"[{where}] n={n} 未标 insufficient（实际 {er.get('sample_status')!r}）")
            if "样本不足" not in str(er.get("label")):
                errs.append(f"[{where}] n={n} label 未写「样本不足」（实际 {er.get('label')!r}）")
            score = (plan.get("confidence") or {}).get("score")
            if _num(score) and score > 0.40 + 1e-9:
                errs.append(f"[{where}] n={n} 置信度 {score} 超过 0.40 封顶")
            for item in plan.get("buy_reasons") or []:
                text = str((item or {}).get("text", ""))
                for word in BANNED_WORDS:
                    if word in text:
                        errs.append(f"[{where}] n={n} 出现预测表述「{word}」")
        self.assertEqual(errs, [], _first(errs, 10))

    def test_s7_is_out_of_scope(self):
        """§2.1: s7 的 lb 是量比不是连板数 → 只能越界，不得硬套三类."""
        errs = []
        for key, index, row in self.rows:
            if key != "s7_charge_alert":
                continue
            plan = row.get("entry_plan") or {}
            if plan.get("entry_type") != "out_of_scope":
                errs.append(
                    f"[{key}[{index}]] s7 entry_type 必须是 'out_of_scope'，实际 {plan.get('entry_type')!r}"
                )
        self.assertEqual(errs, [], _first(errs))

    def test_entry_plan_does_not_overwrite_s11_plan(self):
        """§5.2: plan 保留给 s11 五档挂单；entry_plan 是独立键."""
        for key, index, row in self.rows:
            if "plan" not in row:
                continue
            plan = row["plan"]
            self.assertIsInstance(plan, dict, f"{key}[{index}].plan 必须是 dict")
            self.assertIn("levels", plan, f"{key}[{index}].plan 仍是 s11 五档结构")
            self.assertNotIn(
                "hold_days", plan, f"{key}[{index}].plan 不得被 entry_plan 字段污染"
            )


if __name__ == "__main__":
    unittest.main()
