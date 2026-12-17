#!/usr/bin/env python3
"""文档数字比对 — 把 md 里「文件名 + 行数」「lessons 条数」「策略数」与磁盘实际对齐.

扫描范围: INDEX.md / INDEX_MAP_V2.md / agents/PROMPT.md / HANDOFF.md
比对口径:
  - 行数: `wc -l`（换行符个数）
  - lessons 条数: `## #N` 标题数, 去作废条目, #52-A/#52-B 各计 1 条
  - 策略数: strategy_manifest.json 的 strategies 键数
不一致时逐条列出「文档写 X / 实际 Y」并 exit 1.
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCS = ["INDEX.md", "INDEX_MAP_V2.md", "agents/PROMPT.md", "HANDOFF.md"]
LESSONS = ROOT / "memory" / "lessons.md"
MANIFEST = ROOT / "strategy_manifest.json"

# 表格行: | `run_all.py` | 147K / 3066 行 | ...  /  | [SKILL.md](SKILL.md) | 10 行跳转页 | ...
LINE_CLAIM_BACKTICK = re.compile(r"\|\s*`([^`]+)`\s*\|\s*[^|]*?(\d[\d,]*)\s*行")
LINE_CLAIM_LINK = re.compile(r"\|\s*\[([^\]]+)\]\([^)]*\)\s*\|\s*(\d[\d,]*)\s*行")
LESSON_HEADING_RE = re.compile(r"^##\s+#(?P<number>\d+)(?P<suffix>(?:[-_][A-Za-z0-9]+)*)\b", re.MULTILINE)
LESSON_NUM_RE = re.compile(r"(\d+)\s*条")
LESSON_BOLD_RE = re.compile(r"\*\*(\d+)\s*条\*\*")
STRATEGY_COUNT_RES = [
    re.compile(r"(\d+)\s*个?策略"),
    re.compile(r"策略(?:地图|速查|数量|总数)[^|。，]{0,8}?(\d+)\s*个"),
]
STRATEGY_SKIP_MARKERS = ("replay", "不进统计", "胜率", "归因", "回测定位")
LESSONS_KEYWORDS = ("lesson", "教训", "条数")


def _lines(path):
    """按 wc -l 口径返回总行数."""
    return path.read_text(encoding="utf-8").count("\n")


def _lessons_actual():
    text = LESSONS.read_text(encoding="utf-8")
    matches = list(LESSON_HEADING_RE.finditer(text))
    active = 0
    for idx, match in enumerate(matches):
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
        head = "\n".join(text[match.start():end].splitlines()[:5])
        if "已作废" not in head:
            active += 1
    return active


def _strategy_actual():
    with MANIFEST.open(encoding="utf-8") as f:
        return len(json.load(f)["strategies"])


def _resolve(name):
    """把文档里的文件名解析到仓库内实际路径, 不存在返回 None."""
    candidate = (ROOT / name).resolve()
    try:
        candidate.relative_to(ROOT)
    except ValueError:
        return None
    return candidate if candidate.is_file() else None


def _line_number_claims(doc_name, text):
    claims = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        for regex in (LINE_CLAIM_BACKTICK, LINE_CLAIM_LINK):
            for match in regex.finditer(line):
                raw_name, raw_count = match.group(1), match.group(2)
                target = _resolve(raw_name)
                if target is None:
                    continue
                claims.append({
                    "doc": doc_name, "line": lineno, "kind": "行数",
                    "label": f"{raw_name} 行数",
                    "declared": int(raw_count.replace(",", "")),
                    "actual": _lines(target),
                })
    return claims


def _lessons_claims(doc_name, text):
    claims = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        if not any(key in line.lower() for key in LESSONS_KEYWORDS):
            continue
        bold = LESSON_BOLD_RE.search(line)
        if bold:
            declared = int(bold.group(1))
        else:
            found = {int(m.group(1)) for m in LESSON_NUM_RE.finditer(line)}
            if len(found) != 1:
                continue
            declared = found.pop()
        claims.append({
            "doc": doc_name, "line": lineno, "kind": "lessons 条数",
            "label": "lessons 条数", "declared": declared,
        })
    return claims


def _strategy_claims(doc_name, text):
    claims = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        if any(marker in line for marker in STRATEGY_SKIP_MARKERS):
            continue
        found = set()
        for regex in STRATEGY_COUNT_RES:
            found.update(int(m.group(1)) for m in regex.finditer(line))
        if len(found) != 1:
            continue
        claims.append({
            "doc": doc_name, "line": lineno, "kind": "策略数",
            "label": "策略数", "declared": found.pop(),
        })
    return claims


def collect():
    lessons_actual = _lessons_actual()
    strategy_actual = _strategy_actual()
    claims = []
    for doc_name in DOCS:
        path = ROOT / doc_name
        text = path.read_text(encoding="utf-8")
        claims += _line_number_claims(doc_name, text)
        for claim in _lessons_claims(doc_name, text):
            claim["actual"] = lessons_actual
            claims.append(claim)
        for claim in _strategy_claims(doc_name, text):
            claim["actual"] = strategy_actual
            claims.append(claim)
    return claims


def main(argv=None):
    claims = collect()
    if not claims:
        print("❌ 未从文档中提取到任何数字声明 — 检查提取规则是否失效")
        return 1

    stats = {}
    for claim in claims:
        stats[claim["kind"]] = stats.get(claim["kind"], 0) + 1

    bad = [c for c in claims if c["declared"] != c["actual"]]
    summary = " / ".join(f"{kind} {count} 处" for kind, count in stats.items())
    if bad:
        print(f"❌ 文档数字不一致 {len(bad)} 处（共比对 {len(claims)} 处: {summary}）")
        for claim in bad:
            print(f"  - {claim['doc']}:{claim['line']} {claim['label']}: "
                  f"文档写 {claim['declared']} / 实际 {claim['actual']}")
        return 1

    print(f"✅ 文档数字一致: 共比对 {len(claims)} 处（{summary}）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
