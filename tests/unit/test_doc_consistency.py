"""
Guards against documentation drift.

The kit reference is authoritative for authors and the user guide stays complete
for human readers, so the same canvas.* settings are described in two places.
validate_content.CANVAS_SCHEMA is the machine-readable source of truth; these
tests assert both documents agree with it.

If one of these fails you added or renamed a setting. Update all three:
  - validate_content.py            CANVAS_SCHEMA
  - content_kit/.../frontmatter.md the table row
  - Guides/Canvas_Sync_User_Guide.md

Table styling works the same way, with handlers/table_styles.py as the source
of truth and content_kit/.../recipes.md as the kit's half. So do the course's own
exam settings, with handlers/exam_settings.py and content_kit/starter/config.toml.
"""

import os
import re
import tomllib

import pytest
import yaml

from handlers.exam_guides import CODES, CONDITIONS, VALUES
from handlers.exam_settings import SETTINGS as EXAM_SETTINGS
from handlers.exam_sitting import EXAM_KEYS, parse_exam_block
from handlers.module_settings import MODULE_KEYS
from handlers.table_styles import TABLE_FEATURES, TABLE_VALUES
from validate_content import (CANVAS_SCHEMA, PDF_KEYS, RESULT_VIEW_KEYS,
                              ROLLUP_KEYS)

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
KIT_REFERENCE = os.path.join(
    PROJECT_ROOT, "content_kit", "skills", "canvas-content", "reference", "frontmatter.md")
KIT_RECIPES = os.path.join(
    PROJECT_ROOT, "content_kit", "skills", "canvas-content", "reference", "recipes.md")
KIT_CONFIG = os.path.join(PROJECT_ROOT, "content_kit", "starter", "config.toml")
USER_GUIDE = os.path.join(PROJECT_ROOT, "Guides", "Canvas_Sync_User_Guide.md")


def _schema_keys():
    """Every canvas.* setting name, including nested blocks, every _module.yml
    setting (handlers/module_settings.py), and the exam settings in config.toml."""
    keys = set()
    for type_schema in CANVAS_SCHEMA.values():
        keys |= set(type_schema)
    keys |= set(PDF_KEYS) | set(RESULT_VIEW_KEYS) | set(ROLLUP_KEYS)
    keys |= set(MODULE_KEYS) | set(EXAM_KEYS)
    keys |= {key for table in EXAM_SETTINGS.values() for key in table}
    return keys


def _read(path):
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


def _documented_in_kit():
    """Setting names from the leading `| \\`key\\` |` column of every table row."""
    return set(re.findall(r"^\|\s*`([a-z0-9_]+)`", _read(KIT_REFERENCE), re.MULTILINE))


class TestKitReference:

    def test_documents_every_schema_key(self):
        missing = sorted(_schema_keys() - _documented_in_kit())
        assert not missing, (
            f"Settings in CANVAS_SCHEMA with no table row in frontmatter.md: {missing}"
        )

    def test_does_not_invent_keys(self):
        extra = sorted(_documented_in_kit() - _schema_keys())
        assert not extra, (
            f"frontmatter.md documents settings the validator doesn't know: {extra}"
        )


class TestUserGuide:

    def test_mentions_every_schema_key(self):
        """The guide stays complete for humans reading it instead of the kit."""
        text = _read(USER_GUIDE)
        missing = sorted(k for k in _schema_keys()
                         if not re.search(rf"\b{re.escape(k)}\b", text))
        assert not missing, (
            f"Settings missing from Canvas_Sync_User_Guide.md: {missing}"
        )


class TestKitIsShippable:

    def test_skill_has_frontmatter_with_description(self):
        skill = _read(os.path.join(
            PROJECT_ROOT, "content_kit", "skills", "canvas-content", "SKILL.md"))
        assert skill.startswith("---"), "SKILL.md needs YAML frontmatter"
        head = skill.split("---")[1]
        assert "description:" in head, "SKILL.md needs a description for auto-invocation"

    def test_every_referenced_file_exists(self):
        """SKILL.md points at reference files; none may be dangling."""
        skill_dir = os.path.join(PROJECT_ROOT, "content_kit", "skills", "canvas-content")
        skill = _read(os.path.join(skill_dir, "SKILL.md"))
        for rel in set(re.findall(r"`(reference/[\w.-]+\.md)`", skill)):
            assert os.path.exists(os.path.join(skill_dir, rel)), f"missing {rel}"

    @pytest.mark.parametrize("name", [
        "frontmatter.md", "quizzes.md", "recipes.md", "linking.md",
        "study-guide.md", "calendar.md", "gotchas.md",
    ])
    def test_reference_file_is_listed_in_skill(self, name):
        skill = _read(os.path.join(
            PROJECT_ROOT, "content_kit", "skills", "canvas-content", "SKILL.md"))
        assert f"reference/{name}" in skill, f"{name} is not indexed in SKILL.md"

    def test_tool_lookup_is_the_same_in_every_launcher(self):
        """The lookup is copied into each .bat so a course folder needs no
        helper file. The copies must not drift: compare from the lookup's
        first line to its end, with each script's message prefix removed."""
        names = ["check_content", "update_kit", "run_sync_here"]
        blocks = {}
        for name in names:
            path = os.path.join(PROJECT_ROOT, "content_kit", name + ".bat")
            if not os.path.exists(path):
                path = os.path.join(PROJECT_ROOT, name + ".bat")
            text = _read(path).replace("\r\n", "\n")
            block = text[text.index("\n:find_tool\n"):]
            blocks[name] = block.replace(f"[{name}]", "[*]")
        reference = blocks[names[0]]
        for name, block in blocks.items():
            assert block == reference, f"{name}.bat lookup differs from {names[0]}.bat"


class TestExamSettingsDocumented:
    """What a teacher can choose for the course's exams is found in two places: the user
    guide's example, and the starter config.toml, commented out. Both must have every
    setting, no other, and values that work when they are copied (#79, #80)."""

    @staticmethod
    def _guide_example():
        blocks = re.findall(r"^```toml\n(.*?)^```", _read(USER_GUIDE), re.M | re.S)
        example, = [b for b in blocks if "[exam]" in b]
        return example

    @staticmethod
    def _starter_example():
        """The commented block with each line's "# " taken away, as an editor does."""
        lines = _read(KIT_CONFIG).splitlines()
        block = lines[lines.index("# [exam]"):]
        assert all(line.startswith("# ") for line in block)
        return "\n".join(line[2:] for line in block)

    @pytest.mark.parametrize("example", ["_guide_example", "_starter_example"])
    def test_every_setting_with_a_value_that_works(self, example):
        tables = tomllib.loads(getattr(self, example)())
        assert {name: set(table) for name, table in tables.items()} \
            == {name: set(table) for name, table in EXAM_SETTINGS.items()}
        for name, table in tables.items():
            for key, value in table.items():
                assert EXAM_SETTINGS[name][key].usable(value), f"[{name}] {key} = {value!r}"


class TestASittingsOwnSettingsDocumented:
    """``exam:`` in _module.yml. Some of its names are settings in config.toml too, so finding the
    name somewhere in the document says nothing."""

    def test_the_user_guides_example(self):
        blocks = re.findall(r"^```yaml\n(.*?)^```", _read(USER_GUIDE), re.M | re.S)
        example, = [b for b in blocks if "\nexam:\n" in b]
        block = yaml.safe_load(example)["exam"]
        assert set(block) == set(EXAM_KEYS) and parse_exam_block(block)[1] == []

    def test_the_kits_table(self):
        text = _read(KIT_REFERENCE)
        table = text[text.index("### Exam sittings (`exam:`"):text.index("What holds for every sitting")]
        assert set(re.findall(r"^\|\s*`([a-z0-9_]+)`", table, re.M)) == set(EXAM_KEYS)


class TestExamGuideTextsDocumented:
    """A teacher who writes their own text for a paper to hand out finds what can be filled in
    at the top of the file, which the tool writes, and in the user guide, which must keep up."""

    def test_every_value_and_condition(self):
        text = _read(USER_GUIDE)
        section = text[text.index("\n#### The papers to hand out"):]
        section = section[:section.index("\n#### What you choose once")]
        rows = re.findall(r"^\| (`[a-z0-9_]+`(?:, `[a-z0-9_]+`)*) \|", section, re.M)
        assert sorted(re.findall(r"[a-z0-9_]+", " ".join(rows))) == sorted([*VALUES, *CODES])
        missing = [name for name in CONDITIONS if f"`{name}`" not in section]
        assert not missing, f"conditions missing from the user guide: {missing}"


class TestTableStylesDocumented:
    """A table option or value added to handlers/table_styles.py is usable
    at once, so the kit and the user guide must say it exists, and neither may
    describe one that does not."""

    @pytest.mark.parametrize("path", [KIT_RECIPES, USER_GUIDE])
    def test_documents_every_option_and_value(self, path):
        text = _read(path)
        missing = [f".{n}" for n in TABLE_FEATURES if f"`.{n}`" not in text]
        missing += [v.prop for v in TABLE_VALUES.values() if f"`{v.prop}`" not in text]
        missing += [f"{n}=" for n in TABLE_VALUES if f"`{n}=`" not in text]
        assert not missing, f"{os.path.basename(path)} does not document: {missing}"

    @pytest.mark.parametrize("path", [KIT_RECIPES, USER_GUIDE])
    def test_does_not_invent_values(self, path):
        documented = set(re.findall(r"--table-[a-z]+(?:-[a-z]+)*", _read(path)))
        extra = sorted(documented - {v.prop for v in TABLE_VALUES.values()})
        assert not extra, f"{os.path.basename(path)} describes values that don't exist: {extra}"
