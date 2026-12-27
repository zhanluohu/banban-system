"""文档索引一致性基线.

覆盖:
  - memory/lessons.md 的 `## #N` / `## #N-A` 编号唯一（完整编号重复如实报错）
  - 标题或条目前 5 行标「已作废」的条目不参与重复/条数统计
  - INDEX.md / lessons.md 头部写的 lessons 条数与非作废实际条目数一致
  - agents/PROMPT.md 的版本号与 INDEX.md 一致

只读文档，不改业务代码。
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LESSONS = ROOT / "memory" / "lessons.md"
INDEX = ROOT / "INDEX.md"
PROMPT = ROOT / "agents" / "PROMPT.md"

LESSON_HEADING_RE = re.compile(
    r"^##\s+#(?P<number>\d+)(?P<suffix>(?:[-_][A-Za-z0-9]+)*)\b(?P<title>.*)$",
    re.MULTILINE,
)
LESSON_COUNT_CLAIM_RE = re.compile(r"(\d+)\s*条")
OBSOLETE_MARKER = "已作废"
VERSION_RE = re.compile(r"v(\d+\.\d+)")


def _read(path):
    return path.read_text(encoding="utf-8")


def _collect_lessons(text=None):
    """返回条目 dict 列表.

    编号口径:
      - `## #52-A` / `## #52-B` 完整编号不同，是两条，不算重复；
      - 标题或条目前 5 行含「已作废」的条目，obsolete=True，不参与重复/条数统计。
    """
    if text is None:
        text = _read(LESSONS)
    matches = list(LESSON_HEADING_RE.finditer(text))
    entries = []
    for idx, match in enumerate(matches):
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
        block = text[match.start():end]
        number = int(match.group("number"))
        suffix = (match.group("suffix") or "").lstrip("-_").upper()
        head = "\n".join(block.splitlines()[:5])
        entries.append({
            "number": number,
            "suffix": suffix,
            "id": f"{number}-{suffix}" if suffix else str(number),
            "line": text[:match.start()].count("\n") + 1,
            "obsolete": OBSOLETE_MARKER in head,
            "heading": match.group(0).strip(),
        })
    return entries


def _active_lessons(entries):
    return [e for e in entries if not e["obsolete"]]


def _duplicate_lesson_ids(entries):
    """完整编号（数字 + 可选后缀）重复才算重复；作废条目不参与."""
    seen = {}
    for entry in _active_lessons(entries):
        seen.setdefault(entry["id"], []).append(entry["line"])
    return {lesson_id: lines for lesson_id, lines in seen.items() if len(lines) > 1}


def _count_claims(text, require_lessons=True):
    """提取形如「lessons ... N 条」的条数声明，返回 [(N, 原行), ...]."""
    claims = []
    for line in text.splitlines():
        if require_lessons and "lessons" not in line.lower():
            continue
        if "条" not in line:
            continue
        match = LESSON_COUNT_CLAIM_RE.search(line)
        if match:
            claims.append((int(match.group(1)), line.strip()))
    return claims


class DocIndexConsistencyTest(unittest.TestCase):
    def test_lessons_numbers_are_unique(self):
        lessons = _collect_lessons()
        self.assertTrue(lessons, "lessons.md 未匹配到任何 `## #N` 标题")
        duplicates = _duplicate_lesson_ids(lessons)
        self.assertEqual(
            duplicates,
            {},
            "lessons.md 存在重复编号: "
            + ", ".join(f"#{lesson_id} 出现在行 {lines}" for lesson_id, lines in sorted(duplicates.items()))
            + "；#52-A/#52-B 这类后缀算不同条目，已作废条目不参与，待真正重复的编号修正",
        )

        # 规则自检：后缀不误报、作废不参与、真重复仍必须报错。
        sample = "\n".join([
            "## #52-A: 拆分条目一",
            "## #52-B: 拆分条目二",
            "## #24: 已废弃的旧条目",
            "**状态**: 已作废",
            "## #7: 真重复一",
            "## #7: 真重复二",
        ])
        sample_duplicates = _duplicate_lesson_ids(_collect_lessons(sample))
        self.assertEqual(
            set(sample_duplicates),
            {"7"},
            f"编号规则自检失败，应只报 #7 重复，实际: {sample_duplicates}",
        )
        same_suffix = "## #52-A: 一\n## #52-A: 二\n"
        self.assertEqual(
            set(_duplicate_lesson_ids(_collect_lessons(same_suffix))),
            {"52-A"},
            "同一后缀编号重复仍必须报错",
        )

    def test_index_lessons_count_matches_file(self):
        entries = _collect_lessons()
        active = _active_lessons(entries)
        actual_entries = len(active)
        actual_numbers = len({entry["number"] for entry in active})
        obsolete_count = len(entries) - actual_entries
        claims = _count_claims(_read(INDEX))
        # lessons.md 头部若也写条数，一并纳入；只看前 8 行避免正文误匹配。
        claims += _count_claims(
            "\n".join(_read(LESSONS).splitlines()[:8]),
            require_lessons=False,
        )
        self.assertTrue(claims, "INDEX.md / lessons.md 头部未找到形如「lessons ... N 条」的条数声明")
        for claim, line in claims:
            self.assertEqual(
                claim,
                actual_entries,
                f"文档声明 lessons {claim} 条（{line}），实际 {actual_entries} 条"
                f"（非作废标题；唯一基础编号 {actual_numbers} 个，作废 {obsolete_count} 条）。"
                "口径：A/B 后缀各算 1 条，已作废不计数；待文档条数按此口径对齐",
            )

        # 口径自检：#52-A + #52-B 算 2 条；#24 作废不计；基础编号只用于诊断。
        sample = "\n".join([
            "## #52-A: 拆分条目一",
            "## #52-B: 拆分条目二",
            "## #24: 已废弃的旧条目",
            "**状态**: 已作废",
        ])
        sample_active = _active_lessons(_collect_lessons(sample))
        self.assertEqual(len(sample_active), 2, "A/B 后缀应各算 1 条，作废条目应排除")
        self.assertEqual(len({entry["number"] for entry in sample_active}), 1, "A/B 应共用基础编号 52")

    def test_prompt_version_matches_index(self):
        index_versions = VERSION_RE.findall(_read(INDEX))
        prompt_versions = VERSION_RE.findall(_read(PROMPT))
        self.assertTrue(index_versions, "INDEX.md 未找到版本号 vX.Y")
        self.assertTrue(prompt_versions, "agents/PROMPT.md 未找到版本号 vX.Y")
        self.assertEqual(
            prompt_versions[0],
            index_versions[0],
            f"版本不一致: INDEX=v{index_versions[0]}, PROMPT=v{prompt_versions[0]}；"
            "待 PROMPT 抬头同步到 INDEX 版本后转绿",
        )
