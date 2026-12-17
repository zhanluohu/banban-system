#!/usr/bin/env python3
"""评审统计 — 读 docs/评审记录.jsonl, 输出度量（不是台账）.

每行字段: pr / date / verdict / issues_total / issues_blocking /
          false_positive / missed / fixed_before_merge
未知一律 null, 统计只对非 null 项取分母, 不猜.
"""
import argparse
import json
import sys
from collections import OrderedDict
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_FILE = ROOT / "docs" / "评审记录.jsonl"
FIELDS = ("pr", "date", "verdict", "issues_total", "issues_blocking",
          "false_positive", "missed", "fixed_before_merge")
REJECT_VERDICT = "需修改"


def load(path):
    records = []
    with open(path, encoding="utf-8") as f:
        for lineno, line in enumerate(f, start=1):
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{lineno} 不是合法 JSON: {exc}") from exc
            missing = [key for key in FIELDS if key not in record]
            if missing:
                raise ValueError(f"{path}:{lineno} 缺少字段: {', '.join(missing)}")
            records.append(record)
    return sorted(records, key=lambda r: r["pr"])


def _sum(records, key):
    values = [r[key] for r in records if isinstance(r[key], int) and not isinstance(r[key], bool)]
    return (sum(values), len(values)) if values else (None, 0)


def _rate(numerator, denominator):
    if numerator is None or not denominator:
        return None
    return numerator / denominator


def _pct(value):
    return "—" if value is None else f"{value * 100:.1f}%"


def _week(record):
    day = date.fromisoformat(record["date"])
    year, week, _ = day.isocalendar()
    return f"{year}-W{week:02d}"


def summarize(records):
    issues_total, issues_known = _sum(records, "issues_total")
    # 阻断率只用「总数与阻断数都已知」的记录, 避免不同分母混算
    pairs = [
        (r["issues_total"], r["issues_blocking"])
        for r in records
        if isinstance(r["issues_total"], int) and isinstance(r["issues_blocking"], int)
        and not isinstance(r["issues_total"], bool) and not isinstance(r["issues_blocking"], bool)
    ]
    blocking = sum(b for _, b in pairs) if pairs else None
    blocking_rate = _rate(blocking, sum(t for t, _ in pairs)) if pairs else None
    verdicts = [r["verdict"] for r in records if r["verdict"] is not None]
    rejected = sum(1 for v in verdicts if v == REJECT_VERDICT)
    average = issues_total / issues_known if issues_known else None

    weeks = OrderedDict()
    for record in records:
        weeks.setdefault(_week(record), []).append(record)
    trend = []
    for week, rows in weeks.items():
        week_total, week_known = _sum(rows, "issues_total")
        week_verdicts = [r["verdict"] for r in rows if r["verdict"] is not None]
        trend.append({
            "week": week,
            "records": len(rows),
            "issues_total": week_total,
            "issues_known": week_known,
            "verdicts": len(week_verdicts),
            "rejected": sum(1 for v in week_verdicts if v == REJECT_VERDICT),
        })

    return {
        "records": len(records),
        "issues_total": issues_total,
        "issues_known": issues_known,
        "issues_blocking": blocking,
        "blocking_rate": blocking_rate,
        "verdicts": len(verdicts),
        "rejected": rejected,
        "rejection_rate": _rate(rejected, len(verdicts)),
        "average_issues": average,
        "trend": trend,
    }


def render_text(stats):
    lines = [
        f"📊 评审统计: {stats['records']} 条记录 | issue 合计 "
        f"{'—' if stats['issues_total'] is None else stats['issues_total']}"
        f"（有数 {stats['issues_known']} 条） | 阻断率 {_pct(stats['blocking_rate'])} | "
        f"驳回率 {_pct(stats['rejection_rate'])} | 平均问题数 "
        f"{'—' if stats['average_issues'] is None else f'{stats['average_issues']:.1f}'}",
    ]
    lines.append("按周趋势:")
    for week in stats["trend"]:
        week_reject = _rate(week["rejected"], week["verdicts"])
        lines.append(
            f"  {week['week']}  {week['records']} 条  issue 合计 "
            f"{'—' if week['issues_total'] is None else week['issues_total']}"
            f"  驳回率 {_pct(week_reject)}"
        )
    return "\n".join(lines)


def render_markdown(stats):
    lines = [
        "# 评审统计",
        "",
        "| 指标 | 值 |",
        "|------|-----|",
        f"| 记录数 | {stats['records']} |",
        f"| issue 总数 | {'—' if stats['issues_total'] is None else stats['issues_total']} |",
        f"| 阻断率 | {_pct(stats['blocking_rate'])} |",
        f"| 驳回率（verdict=需修改） | {_pct(stats['rejection_rate'])} |",
        f"| 平均问题数 | {'—' if stats['average_issues'] is None else f'{stats['average_issues']:.1f}'} |",
        "",
        "## 按周趋势",
        "",
        "| 周 | 记录数 | issue 合计 | 驳回率 |",
        "|----|--------|-----------|--------|",
    ]
    for week in stats["trend"]:
        lines.append(
            f"| {week['week']} | {week['records']} | "
            f"{'—' if week['issues_total'] is None else week['issues_total']} | "
            f"{_pct(_rate(week['rejected'], week['verdicts']))} |"
        )
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description="评审记录统计")
    parser.add_argument("--file", default=str(DEFAULT_FILE), help="评审记录 jsonl 路径")
    parser.add_argument("--markdown", action="store_true", help="输出 markdown 表格")
    args = parser.parse_args(argv)

    try:
        records = load(args.file)
    except (OSError, ValueError) as exc:
        print(f"❌ 无法读取评审记录: {exc}")
        return 1

    stats = summarize(records)
    print(render_markdown(stats) if args.markdown else render_text(stats))
    return 0


if __name__ == "__main__":
    sys.exit(main())
