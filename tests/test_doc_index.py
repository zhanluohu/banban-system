"""文档索引一致性基线.

覆盖:
  - memory/lessons.md 的 `## #N` / `## #N-A` 编号唯一（完整编号重复如实报错）
  - 标题或条目前 5 行标「已作废」的条目不参与重复/条数统计
  - INDEX.md / lessons.md 头部写的 lessons 条数与非作废实际条目数一致
  - agents/PROMPT.md 的版本号与 INDEX.md 一致
  - INDEX.md 的 OpenClaw 资产清单与 skills/ 实际目录、.metadata.json 版本吻合

只读文档与目录，不改业务代码。
"""
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LESSONS = ROOT / "memory" / "lessons.md"
INDEX = ROOT / "INDEX.md"
PROMPT = ROOT / "agents" / "PROMPT.md"
SKILLS_DIR = ROOT / "skills"

LESSON_HEADING_RE = re.compile(
    r"^##\s+#(?P<number>\d+)(?P<suffix>(?:[-_][A-Za-z0-9]+)*)\b(?P<title>.*)$",
    re.MULTILINE,
)
LESSON_COUNT_CLAIM_RE = re.compile(r"(\d+)\s*条")
OBSOLETE_MARKER = "已作废"
VERSION_RE = re.compile(r"v(\d+\.\d+)")
SKILL_COUNT_RE = re.compile(r"OpenClaw 资产（(\d+)\s*个")
SKILL_ROW_RE = re.compile(r"^\|\s*(?:Experience|Skill)\s*\|")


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

    def test_skills_inventory_matches_directories(self):
        index_text = _read(INDEX)
        count_match = SKILL_COUNT_RE.search(index_text)
        self.assertIsNotNone(count_match, "INDEX.md 未找到「OpenClaw 资产（N 个」声明")
        declared_count = int(count_match.group(1))

        rows = []
        for line in index_text.splitlines():
            if not SKILL_ROW_RE.match(line):
                continue
            cells = [c.strip().replace("*", "") for c in line.split("|")]
            # ['', 类型, 名称, 版本, 用途, 迁移状态, '']
            if len(cells) >= 5:
                rows.append({"type": cells[1], "name": cells[2], "version": cells[3]})

        skill_dirs = sorted(p.name for p in SKILLS_DIR.iterdir() if p.is_dir())
        self.assertEqual(
            declared_count,
            len(skill_dirs),
            f"INDEX 声明 {declared_count} 个资产，skills/ 实际 {len(skill_dirs)} 个目录: {skill_dirs}",
        )
        self.assertEqual(
            len(rows),
            len(skill_dirs),
            f"INDEX 表格列出 {len(rows)} 个资产，skills/ 实际 {len(skill_dirs)} 个目录",
        )

        skills = {}
        for dirname in skill_dirs:
            meta_path = SKILLS_DIR / dirname / ".metadata.json"
            self.assertTrue(meta_path.is_file(), f"{dirname} 缺少 .metadata.json")
            with meta_path.open(encoding="utf-8") as f:
                meta = json.load(f)
            skills[dirname] = {
                "name": str(meta.get("name", "")),
                "display": str(meta.get("displayName", "")),
                "version": str(meta.get("semver", "")),
            }

        used = {}
        for row in rows:
            resolved = self._resolve_skill(row["name"], skills)
            self.assertIsNotNone(
                resolved,
                f"INDEX 列出的资产 {row['name']!r} 在 skills/ 下找不到对应目录；"
                f"实际目录: {skill_dirs}",
            )
            dirname = resolved
            self.assertNotIn(
                dirname, used, f"{dirname} 被 INDEX 中多行重复引用: {used.get(dirname)!r} 与 {row['name']!r}"
            )
            used[dirname] = row["name"]
            self.assertEqual(
                row["version"],
                skills[dirname]["version"],
                f"{row['name']!r} 版本不一致: INDEX={row['version']}, "
                f"{dirname}/.metadata.json semver={skills[dirname]['version']}",
            )

        self.assertEqual(
            set(used),
            set(skills),
            f"INDEX 未覆盖的 skills 目录: {sorted(set(skills) - set(used))}；"
            f"INDEX 多出的条目: {sorted(set(used) - set(skills))}",
        )

    @staticmethod
    def _resolve_skill(listed_name, skills):
        """把 INDEX 的中文别名/英文名映射到 skills/ 目录名."""
        name = listed_name.split("（")[0].strip()
        exact = [d for d, m in skills.items() if name in (m["name"], m["display"])]
        if len(exact) == 1:
            return exact[0]
        contains = [
            d
            for d, m in skills.items()
            if name and (name in m["name"] or name in m["display"] or m["name"] in name)
        ]
        return contains[0] if len(contains) == 1 else None
