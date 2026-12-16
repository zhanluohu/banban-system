"""文档索引一致性基线.

覆盖:
  - memory/lessons.md 的 `## #N` 编号唯一（重复编号如实报错）
  - INDEX.md 写的 lessons 条数与 lessons.md 实际标题数一致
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

LESSON_HEADING_RE = re.compile(r"^##\s+#(\d+)\b", re.MULTILINE)
LESSON_COUNT_CLAIM_RE = re.compile(r"(\d+)\s*条")
VERSION_RE = re.compile(r"v(\d+\.\d+)")
SKILL_COUNT_RE = re.compile(r"OpenClaw 资产（(\d+)\s*个")
SKILL_ROW_RE = re.compile(r"^\|\s*(?:Experience|Skill)\s*\|")


def _read(path):
    return path.read_text(encoding="utf-8")


def _collect_lessons():
    """返回 [(编号, 行号), ...]."""
    text = _read(LESSONS)
    return [
        (int(m.group(1)), text[: m.start()].count("\n") + 1)
        for m in LESSON_HEADING_RE.finditer(text)
    ]


class DocIndexConsistencyTest(unittest.TestCase):
    def test_lessons_numbers_are_unique(self):
        lessons = _collect_lessons()
        self.assertTrue(lessons, "lessons.md 未匹配到任何 `## #N` 标题")
        seen = {}
        for num, line in lessons:
            seen.setdefault(num, []).append(line)
        duplicates = {num: lines for num, lines in seen.items() if len(lines) > 1}
        self.assertEqual(
            duplicates,
            {},
            "lessons.md 存在重复编号: "
            + ", ".join(f"#{num} 出现在行 {lines}" for num, lines in sorted(duplicates.items()))
            + "；待把后一条重新编号（并同步 INDEX/PROMPT 引用）后转绿",
        )

    def test_index_lessons_count_matches_file(self):
        lessons = _collect_lessons()
        actual_entries = len(lessons)
        actual_unique = len({num for num, _ in lessons})
        claims = [
            int(m.group(1))
            for line in _read(INDEX).splitlines()
            if "lessons" in line and "条" in line
            for m in [LESSON_COUNT_CLAIM_RE.search(line)]
            if m
        ]
        self.assertTrue(claims, "INDEX.md 未找到形如「#N 条」的 lessons 条数声明")
        for claim in claims:
            self.assertEqual(
                claim,
                actual_entries,
                f"INDEX.md 声明 lessons {claim} 条，实际 {actual_entries} 个 `## #N` 标题"
                f"（唯一编号 {actual_unique} 个）；待 INDEX 条数与 lessons.md 对齐后转绿",
            )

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
