#!/usr/bin/env python3
"""旁路交叉核对工具 — 不进主流程、不加第三方依赖、不接 CI / 定时任务.

两块逻辑, 各自独立:
  audit  纯规则自洽核对 (离线, 不联网、不调模型)
  vote   多模型投票 (手动触发, 只有 ≥2 家选中同一代码才进共识)

用法
----
    # 1) 规则核对: 默认读仓库根 run_all_result.json; 有异常 exit 1, 全过 exit 0
    python3 tools/cross_check.py audit
    python3 tools/cross_check.py audit --file /path/run_all_result.json
    python3 tools/cross_check.py audit --pool /path/zt_20261218.json      # 可重复

    # 2) 多模型投票: 先跑 audit, 通过后才把名单发给三家; 缺 Key exit 2
    python3 tools/cross_check.py vote
    python3 tools/cross_check.py vote --min-votes 3 --timeout 90

audit 核对项 (逐条候选)
----------------------
1. `code` 必须是 6 位数字, 且真实存在于当日池快照 (不再接数据源):
   - 未指定 `--pool` 时自动读 `.cache/hist/<YYYYMMDD>/{zt,qs,zb}.json`
     (backtest_history.py 已有缓存, 同一批东财池, 只是本地文件), 取结果日及之前
     最近 `--pool-days` 个快照日的并集 —— s2/s4/s6/s8 候选本就来自 D-1 池,
     s10 来自龙虎榜, 只看当日池会误报, 所以按「近若干日池快照」判定;
   - 一个快照都没有时打印「池快照不可用, 跳过代码存在性核对」, 不算异常
     (生成快照: `python3 backtest_history.py --days 5`, 联网抓池, 只写 .cache/).
2. `r20` / `r60` 必须存在且为数值 (null 视为「日K缺失·未知」, 沿用 run_all 语义不报警),
   并与 `reasons` / `risk_flags` 文本里出现的「20日涨幅 X%」「60日涨幅 X%」逐项对账.
3. `reasons` 必须是 list; `suggest_pos_pct` 出现时必须是数值 (只有 s1/s3/s5 带该字段).
4. 带 `plan` 的行 (s11) 按 run_all 的常量验算: 档位价 = P×比例、止损价 =
   负档 max(成本×0.93, 0.905P) / 正档 max(成本×0.95, 0.990P)、每档仓位 1.2%、止盈幅度.
   出现 `rr` / `risk_reward` / `stop_loss` 字段时只校验数值类型与正负 (当前策略不产出).

输出: 一张异常清单, 每行「策略名 / 代码 / 异常类型 / 实际值」, 正常项不打印.

vote 规则
---------
- Key 只从环境变量 `BANBAN_LLM_KEYS` (JSON) 或 `~/.banban_keys.json` 读取,
  不落盘、不进日志、不进异常信息 (所有输出前统一脱敏);
- 两家以上选中同一代码才输出, 只输出这些代码与票数;
- 缺 Key: 逐家打印「缺少 X 的 Key」并 exit 2, 不伪造、不降级;
- 三家全部调用失败: 打印失败原因并 exit 3, 不产出任何名单;
- HTTP 只用标准库 urllib, 无 requests/openai.

Key 文件格式 (两家写法都支持):
    {
      "deepseek": "sk-xxx",
      "zhipu":    {"api_key": "xxx", "base_url": "https://open.bigmodel.cn/api/paas/v4/chat/completions", "model": "glm-4-flash"},
      "kimi":     {"api_key": "xxx", "model": "moonshot-v1-8k"}
    }

退出码
------
  audit: 0 无异常 / 1 有异常 / 2 输入文件读不了
  vote : 0 已投票 (含「无 ≥2 票」) / 1 audit 未通过或无候选 / 2 缺 Key / 3 三家全失败
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Mapping, Sequence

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

PROVIDERS: dict[str, dict] = {
    "deepseek": {
        "base_url": "https://api.deepseek.com/v1/chat/completions",
        "model": "deepseek-chat",
    },
    "zhipu": {
        "base_url": "https://open.bigmodel.cn/api/paas/v4/chat/completions",
        "model": "glm-4-flash",
    },
    "kimi": {
        "base_url": "https://api.moonshot.cn/v1/chat/completions",
        "model": "moonshot-v1-8k",
    },
}
DEFAULT_MIN_VOTES = 2
DEFAULT_TIMEOUT = 60

# 运行时收集到的 Key 明文, 打印前统一脱敏 (绝不进 stdout/stderr)
_SECRETS: set[str] = set()


# ============================================================
# 通用小工具
# ============================================================
def _is_num(value) -> bool:
    """bool 是 int 子类, 不算数值."""
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _describe(value) -> str:
    text = repr(value)
    return text if len(text) <= 60 else text[:57] + "..."


def redact(text: str) -> str:
    """把已知 Key 明文换成 *** — 任何要打印的字符串都先过这一层."""
    out = str(text)
    for secret in _SECRETS:
        if secret:
            out = out.replace(secret, "***")
    return out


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


def collect_candidates(doc: Mapping, strategy_keys: Sequence[str]):
    """按 manifest 顺序产出 (策略键, 下标, 条目)."""
    for key in strategy_keys:
        rows = doc.get(key)
        if not isinstance(rows, list):
            continue
        for index, row in enumerate(rows):
            if isinstance(row, dict):
                yield key, index, row


def _check_pool(code, pool: PoolUniverse | None, strategy: str, out: list[Anomaly]) -> None:
    if pool is None or not isinstance(code, str):
        return
    if code not in pool.codes:
        out.append(Anomaly(strategy, code, "代码不在池快照", pool.describe()))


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


def _check_returns(strategy: str, code: str, row: Mapping, out: list[Anomaly]) -> None:
    bad: set[str] = set()
    for field in ("r20", "r60"):
        if field not in row:
            out.append(Anomaly(strategy, code, f"{field}缺失", "字段不存在"))
            bad.add(field)
        elif row[field] is not None and not _is_num(row[field]):
            out.append(Anomaly(strategy, code, f"{field}类型", _describe(row[field])))
            bad.add(field)

    for field, claimed in _return_claims(row):
        if field in bad:            # 类型问题已单列, 不再就同一字段重复报文本对账
            continue
        actual = row.get(field)
        if not _is_num(actual):
            out.append(Anomaly(strategy, code, f"{field}与reasons不一致",
                               f"{field}={_describe(actual)} / 文本 {claimed:+.2f}%"))
        elif abs(float(actual) - claimed) > RETURN_TOL:
            out.append(Anomaly(strategy, code, f"{field}与reasons不一致",
                               f"{field}={actual:+.2f}% / 文本 {claimed:+.2f}%"))


def _check_field_types(strategy: str, code: str, row: Mapping, out: list[Anomaly]) -> None:
    if not isinstance(row.get("reasons"), list):
        out.append(Anomaly(strategy, code, "reasons类型", _describe(row.get("reasons"))))
    if "suggest_pos_pct" in row:
        value = row["suggest_pos_pct"]
        if not _is_num(value):
            out.append(Anomaly(strategy, code, "suggest_pos_pct类型", _describe(value)))


def _check_plan(strategy: str, code: str, plan, out: list[Anomaly]) -> None:
    """s11 D+1 计划: 档位价 / 止损价 / 每档仓位 / 止盈幅度 按 run_all 常量验算."""
    if not isinstance(plan, dict):
        out.append(Anomaly(strategy, code, "plan类型", _describe(plan)))
        return
    p = plan.get("p")
    if not _is_num(p) or p <= 0:
        out.append(Anomaly(strategy, code, "plan.p类型", _describe(p)))
        return

    ratios = dict(run_all.S11_LEVELS)
    levels = plan.get("levels")
    stops = plan.get("stops")
    sizes = plan.get("size_pct")
    tps = plan.get("tp_pct")
    for group, value in (("levels", levels), ("stops", stops),
                         ("size_pct", sizes), ("tp_pct", tps)):
        if value is not None and not isinstance(value, dict):
            out.append(Anomaly(strategy, code, f"plan.{group}类型", _describe(value)))

    if not isinstance(levels, dict):
        return
    for tier, price in levels.items():
        ratio = ratios.get(tier)
        if ratio is None:
            out.append(Anomaly(strategy, code, "plan.levels未知档位", str(tier)))
            continue
        if not _is_num(price) or price <= 0:
            out.append(Anomaly(strategy, code, "plan.levels类型", f"{tier}={_describe(price)}"))
            continue
        expect = run_all.s11_price(p * ratio)
        if abs(price - expect) > PRICE_TOL:
            out.append(Anomaly(strategy, code, "plan.levels与公式不一致",
                               f"{tier}={price} / 公式 {expect} (P={p}×{ratio})"))
        if isinstance(stops, dict) and tier in stops:
            stop = stops[tier]
            expect_stop = run_all.s11_stop_price(price, p, tier)
            if not _is_num(stop):
                out.append(Anomaly(strategy, code, "plan.stops类型", f"{tier}={_describe(stop)}"))
            elif abs(stop - expect_stop) > PRICE_TOL:
                out.append(Anomaly(strategy, code, "plan.stops与公式不一致",
                                   f"{tier}={stop} / 公式 {expect_stop} (成本={price}, P={p})"))
        if isinstance(sizes, dict) and tier in sizes:
            size = sizes[tier]
            if not _is_num(size) or abs(size - run_all.S11_TRANCHE_PCT) > 1e-9:
                out.append(Anomaly(strategy, code, "plan.size_pct与公式不一致",
                                   f"{tier}={_describe(size)} / 公式 {run_all.S11_TRANCHE_PCT}"))
        if isinstance(tps, dict) and tier in tps:
            tp = tps[tier]
            expect_tp = run_all.S11_TP_POS if str(tier).startswith("M") else run_all.S11_TP_NEG
            if not _is_num(tp) or abs(tp - expect_tp) > 1e-9:
                out.append(Anomaly(strategy, code, "plan.tp_pct与公式不一致",
                                   f"{tier}={_describe(tp)} / 公式 {expect_tp}"))


def _audit_row(strategy: str, row: Mapping, pool: PoolUniverse | None,
               out: list[Anomaly]) -> None:
    code = row.get("code")
    display_code = code if isinstance(code, str) else _describe(code)
    if not isinstance(code, str) or not CODE_RE.match(code):
        out.append(Anomaly(strategy, display_code, "代码格式", display_code))
    else:
        _check_pool(code, pool, strategy, out)
    _check_field_types(strategy, display_code, row, out)
    _check_returns(strategy, display_code, row, out)
    for field in ("stop_loss", "rr", "risk_reward"):
        if field in row and (not _is_num(row[field]) or row[field] <= 0):
            out.append(Anomaly(strategy, display_code, f"{field}类型",
                               _describe(row[field])))
    if "plan" in row:
        _check_plan(strategy, display_code, row["plan"], out)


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


def _display_width(text: str) -> int:
    """东亚宽字符按 2 列算, 保证表格对齐."""
    return sum(2 if ord(ch) > 0x2E80 else 1 for ch in str(text))


def _pad(text: str, width: int) -> str:
    return str(text) + " " * max(0, width - _display_width(text))


def audit_dataset(doc: Mapping, strategy_keys: Sequence[str],
                  pool: PoolUniverse | None) -> tuple[list[Anomaly], int]:
    anomalies = audit(doc, strategy_keys, pool)
    total = sum(1 for _ in collect_candidates(doc, strategy_keys))
    return anomalies, total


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
    try:
        doc = load_result(Path(args.file))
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

    anomalies, total = audit_dataset(doc, strategy_keys, pool)
    print(f"🧮 已核对 {total} 条候选")
    if not anomalies:
        print("✅ 无异常 (0 处) → 退出码 0")
        return 0
    _print_anomalies(anomalies)
    print(f"❌ 共 {len(anomalies)} 处异常 → 退出码 1")
    return 1


# ============================================================
# vote — 三家模型投票 (标准库 urllib, Key 只读环境变量 / 家目录)
# ============================================================
class MissingKeys(Exception):
    def __init__(self, providers: Sequence[str], note: str = ""):
        super().__init__("缺少 Key: " + ", ".join(providers))
        self.providers = list(providers)
        self.note = note


class ProviderError(Exception):
    """单家调用失败 — 消息里绝不含 Key."""


def _provider_config(name: str, value) -> dict:
    cfg = dict(PROVIDERS[name])
    if isinstance(value, str):
        cfg["api_key"] = value
    elif isinstance(value, dict):
        cfg["api_key"] = value.get("api_key") or value.get("key") or ""
        if value.get("base_url"):
            cfg["base_url"] = value["base_url"]
        if value.get("model"):
            cfg["model"] = value["model"]
    else:
        cfg["api_key"] = ""
    return cfg


def load_provider_keys(env_value: str | None = None,
                       home_file: Path | None = None) -> tuple[dict[str, dict], str]:
    """读 Key: 先环境变量 BANBAN_LLM_KEYS(JSON), 再 ~/.banban_keys.json.

    返回 ({provider: cfg}, 来源说明); 缺任何一家都抛 MissingKeys, 不降级.
    """
    raw = (env_value if env_value is not None
           else os.environ.get("BANBAN_LLM_KEYS", "")).strip()
    source = "环境变量 BANBAN_LLM_KEYS"
    if not raw:
        path = home_file or (Path.home() / ".banban_keys.json")
        source = str(path)
        if not path.is_file():
            raise MissingKeys(list(PROVIDERS))
        raw = path.read_text(encoding="utf-8")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        raise MissingKeys(list(PROVIDERS), note=f"{source} 不是合法 JSON") from None
    if not isinstance(data, dict):
        raise MissingKeys(list(PROVIDERS), note=f"{source} 必须是 JSON 对象")

    configs: dict[str, dict] = {}
    for name in PROVIDERS:
        configs[name] = _provider_config(name, data.get(name))
        if configs[name]["api_key"]:
            _SECRETS.add(configs[name]["api_key"])
    missing = [name for name in PROVIDERS if not configs[name]["api_key"]]
    if missing:
        raise MissingKeys(missing)
    return configs, source


def build_prompt(candidates: Sequence[Mapping], date_str: str) -> str:
    lines = [
        "你是 A 股短线选股的复核员。下面是 banban-system 今日通过自洽核对的候选股名单。",
        f"交易日: {date_str}",
        "请从中选出你认为次日最值得关注的 3 只。只能使用名单里的代码, 不要新增、不要改写。",
        "名单 (代码 名称 策略 分数):",
    ]
    for row in candidates:
        lines.append(f"- {row['code']} {row['name']} {row['strategy']} score={row['score']}")
    lines.append('只输出 JSON 数组, 例如 ["600001","000002"], 不要任何解释。')
    return "\n".join(lines)


def parse_codes(text: str, allowed: Iterable[str]) -> list[str]:
    """从模型回复里取代码, 只保留名单内的 (幻觉代码一律丢弃), 按出现顺序去重."""
    allow = set(allowed)
    found: list[str] = []
    seen: set[str] = set()
    try:
        payload = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        payload = None
    if isinstance(payload, list):
        for item in payload:
            code = item.get("code") if isinstance(item, dict) else item
            if isinstance(code, str) and code in allow and code not in seen:
                found.append(code)
                seen.add(code)
    if found:
        return found
    for match in re.finditer(r"(?<!\d)(\d{6})(?!\d)", text or ""):
        code = match.group(1)
        if code in allow and code not in seen:
            found.append(code)
            seen.add(code)
    return found


def http_chat(cfg: Mapping, prompt: str, timeout: float = DEFAULT_TIMEOUT) -> str:
    """一次 chat/completions 调用 (OpenAI 兼容). 失败抛 ProviderError, 消息已脱敏."""
    body = json.dumps({
        "model": cfg["model"],
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0,
        "stream": False,
    }).encode("utf-8")
    req = urllib.request.Request(
        cfg["base_url"], data=body, method="POST",
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {cfg['api_key']}"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", "replace")[:200]
        except Exception:  # noqa: BLE001 读响应体失败不影响错误分类
            detail = ""
        raise ProviderError(redact(f"HTTP {exc.code} {detail}".strip())) from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ProviderError(redact(f"网络错误 {type(exc).__name__}")) from None
    try:
        data = json.loads(raw)
        content = data["choices"][0]["message"]["content"]
    except (json.JSONDecodeError, KeyError, IndexError, TypeError):
        raise ProviderError("返回结构异常 (缺 choices[0].message.content)") from None
    if not isinstance(content, str) or not content.strip():
        raise ProviderError("返回内容为空")
    return content


def build_clients(configs: Mapping[str, Mapping],
                  timeout: float = DEFAULT_TIMEOUT) -> dict[str, Callable[[str], str]]:
    return {name: (lambda prompt, cfg=cfg: http_chat(cfg, prompt, timeout))
            for name, cfg in configs.items()}


def vote_codes(candidates: Sequence[Mapping],
               clients: Mapping[str, Callable[[str], str]],
               min_votes: int = DEFAULT_MIN_VOTES,
               date_str: str = "",
               ) -> tuple[dict[str, list[str]], dict[str, str], dict[str, list[str]]]:
    """按代码计票. 返回 (≥min_votes 的 {code: [provider]}, 失败原因, 每家原始选择)."""
    prompt = build_prompt(candidates, date_str)
    allowed = [row["code"] for row in candidates]
    votes: dict[str, list[str]] = {code: [] for code in allowed}
    picks: dict[str, list[str]] = {}
    errors: dict[str, str] = {}
    for name in PROVIDERS:
        client = clients.get(name)
        if client is None:
            errors[name] = "未配置客户端"
            continue
        try:
            text = client(prompt)
        except Exception as exc:  # noqa: BLE001 单家失败不影响其余两家
            errors[name] = redact(str(exc)) or type(exc).__name__
            continue
        codes = parse_codes(text, allowed)
        if not codes:
            errors[name] = "回复里没有名单内的代码"
            continue
        picks[name] = codes
        for code in codes:
            votes[code].append(name)
    consensus = {code: names for code, names in votes.items() if len(names) >= min_votes}
    return consensus, errors, picks


def _print_vote_result(consensus: Mapping[str, Sequence[str]],
                       names_by_code: Mapping[str, str], min_votes: int) -> None:
    if not consensus:
        print(f"🗳️ 无 ≥{min_votes} 票标的 (没有任何代码被 {min_votes} 家以上同时选中)")
        return
    ordered = sorted(consensus.items(), key=lambda kv: (-len(kv[1]), kv[0]))
    rows = [("代码", "名称", "票数", "支持模型")]
    rows += [(code, names_by_code.get(code, ""), str(len(models)), ",".join(models))
             for code, models in ordered]
    widths = [max(_display_width(r[i]) for r in rows) for i in range(4)]
    for index, row in enumerate(rows):
        print("  " + "  ".join(_pad(c, widths[i]) for i, c in enumerate(row)).rstrip())
        if index == 0:
            print("  " + "  ".join("-" * w for w in widths))
    print(f"🗳️ 共识 {len(ordered)} 只 (阈值 ≥{min_votes} 票)")


def cmd_vote(args, clients: Mapping[str, Callable[[str], str]] | None = None) -> int:
    try:
        doc = load_result(Path(args.file))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"❌ 无法读取 {args.file}: {exc}")
        return 1
    try:
        strategy_keys = load_manifest_keys(Path(args.manifest))
    except (OSError, json.JSONDecodeError, KeyError, ValueError) as exc:
        print(f"❌ 无法读取策略清单 {args.manifest}: {exc}")
        return 1

    date_str = str(doc.get("date") or "")
    pool = None
    if DATE_RE.match(date_str):
        pool, ok = _resolve_pool(args, date_str)
        if not ok:
            return 1
    anomalies, total = audit_dataset(doc, strategy_keys, pool)
    if anomalies:
        print(f"❌ audit 未通过 ({len(anomalies)}/{total} 条异常), 不发起投票")
        _print_anomalies(anomalies)
        return 1

    candidates: list[dict] = []
    seen: set[str] = set()
    for strategy, _index, row in collect_candidates(doc, strategy_keys):
        code = row.get("code")
        if not isinstance(code, str) or code in seen:
            continue
        seen.add(code)
        candidates.append({"code": code, "name": str(row.get("name") or ""),
                           "strategy": strategy, "score": row.get("score")})
    if not candidates:
        print("❌ audit 通过但候选为空, 无可投票名单")
        return 1
    print(f"✅ audit 通过: {len(candidates)} 只候选 (按代码去重) → 发给 deepseek / zhipu / kimi")

    if clients is None:
        try:
            configs, source = load_provider_keys()
        except MissingKeys as exc:
            for name in exc.providers:
                print(f"❌ 缺少 {name} 的 Key")
            if exc.note:
                print(f"   {exc.note}")
            print("   配置方式: 环境变量 BANBAN_LLM_KEYS (JSON) 或 ~/.banban_keys.json")
            return 2
        print(f"🔑 Key 来源: {source} ({len(configs)} 家)")
        clients = build_clients(configs, args.timeout)

    consensus, errors, picks = vote_codes(
        candidates, clients, min_votes=args.min_votes, date_str=date_str)

    for name in PROVIDERS:
        if name in errors:
            print(f"⚠️ {name} 调用失败: {errors[name]}")
        else:
            print(f"✅ {name} 返回 {len(picks.get(name, []))} 只: "
                  f"{','.join(picks.get(name, []))}")
    if len(errors) == len(PROVIDERS):
        print("❌ 三家全部失败 → 不产出任何名单 (不伪造结果)")
        return 3

    names_by_code = {row["code"]: row["name"] for row in candidates}
    _print_vote_result(consensus, names_by_code, args.min_votes)
    return 0


# ============================================================
# CLI
# ============================================================
def _common_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--file", default=str(DEFAULT_FILE), help="run_all_result.json 路径")
    common.add_argument("--manifest", default=str(DEFAULT_MANIFEST), help="策略清单路径")
    common.add_argument("--pool", action="append", default=None,
                        help="池快照文件 (可重复); 不给则读 .cache/hist 缓存")
    common.add_argument("--pool-days", type=int, default=5,
                        help="自动发现池快照时取最近几个交易日 (默认 5)")
    return common


def _min_votes_type(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError("必须是整数") from None
    if value < DEFAULT_MIN_VOTES:
        raise argparse.ArgumentTypeError(f"共识阈值必须 ≥{DEFAULT_MIN_VOTES} 票")
    return value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="旁路交叉核对: audit (离线规则) / vote (三家模型投票)")
    sub = parser.add_subparsers(dest="command", required=True)
    common = _common_parser()

    audit_p = sub.add_parser("audit", parents=[common],
                             help="纯规则核对 (离线): 代码/类型/涨幅口径/止损公式")
    audit_p.set_defaults(func=cmd_audit)

    vote_p = sub.add_parser("vote", parents=[common],
                            help="多模型投票 (手动触发): 只输出 ≥2 票")
    vote_p.add_argument("--min-votes", type=_min_votes_type, default=DEFAULT_MIN_VOTES,
                        help="共识阈值 (默认 2, 最小 2)")
    vote_p.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT,
                        help="单家 HTTP 超时秒数 (默认 60)")
    vote_p.set_defaults(func=cmd_vote)
    return parser


def main(argv: Sequence[str] | None = None,
         clients: Mapping[str, Callable[[str], str]] | None = None) -> int:
    """clients 仅供测试注入假客户端 (不联网); 生产路径一律走 Key + urllib."""
    args = build_parser().parse_args(argv)
    if args.command == "vote":
        return cmd_vote(args, clients)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
