"""_module.yml and completion requirements (#64).

The rule that matters most: only what a file declares is sent. A module or an
item that declares nothing must never be edited, so requirements made by hand
in Canvas survive every sync.
"""

import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from handlers.module_settings import (
    NO_REQUIREMENT,
    ModuleRequirements,
    Requirement,
    apply_item_requirement,
    apply_module_settings,
    declared_requirement,
    load_module_settings,
    parse_requirement,
    requirement_for,
)


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# Parsing a declared requirement
# ---------------------------------------------------------------------------

class TestParseRequirement:

    @pytest.mark.parametrize("name", ["must_view", "must_mark_done", "must_contribute", "must_submit"])
    def test_type_names(self, name):
        req, err = parse_requirement(name)
        assert err is None and req == Requirement(name)

    def test_min_score(self):
        req, err = parse_requirement({"min_score": 8})
        assert err is None
        assert req.payload() == {"type": "min_score", "min_score": 8.0}

    @pytest.mark.parametrize("value", ["none", "None", " none ", False])
    def test_none_removes(self, value):
        assert parse_requirement(value) == (NO_REQUIREMENT, None)

    def test_no_requirement_is_sent_as_a_blank_value(self):
        # Canvas rejects {"type": ""}; a blank value removes the requirement.
        assert NO_REQUIREMENT.payload() == ""

    def test_bare_min_score_asks_for_a_score(self):
        req, err = parse_requirement("min_score")
        assert req is None and "{min_score: 8}" in err

    @pytest.mark.parametrize("value", ["must_read", 3, ["must_view"], {"min_score": "8"},
                                       {"min_score": True}, {"type": "must_view"}])
    def test_rejects_anything_else(self, value):
        req, err = parse_requirement(value)
        assert req is None and err


class TestMatches:

    def test_same_type(self):
        assert Requirement("must_submit").matches({"type": "must_submit", "completed": False})

    def test_other_type(self):
        assert not Requirement("must_submit").matches({"type": "must_view"})

    def test_none_matches_no_requirement(self):
        assert NO_REQUIREMENT.matches(None)
        assert NO_REQUIREMENT.matches({})
        assert not NO_REQUIREMENT.matches({"type": "must_view"})

    def test_min_score_compares_the_score(self):
        req = Requirement("min_score", 8.0)
        assert req.matches({"type": "min_score", "min_score": 8})
        assert not req.matches({"type": "min_score", "min_score": 7.5})
        assert not req.matches({"type": "min_score"})


# ---------------------------------------------------------------------------
# _module.yml
# ---------------------------------------------------------------------------

class TestLoadModuleSettings:

    def test_folder_without_file_declares_nothing(self, tmp_path):
        s = load_module_settings(str(tmp_path))
        assert not s.exists and not s.declares_anything and s.problems == []

    def test_reads_both_keys(self, tmp_path):
        _write(tmp_path / "_module.yml",
               "require_sequential_progress: true\n"
               "completion_requirements:\n  Kursplan.PDF: must_view\n  Quiz.json: {min_score: 5}\n")
        s = load_module_settings(str(tmp_path))
        assert s.require_sequential_progress is True
        assert s.completion_requirements == {"kursplan.pdf": Requirement("must_view"),
                                             "quiz.json": Requirement("min_score", 5.0)}
        assert s.names["kursplan.pdf"] == "Kursplan.PDF"
        assert s.problems == []

    def test_false_is_declared(self, tmp_path):
        _write(tmp_path / "_module.yml", "require_sequential_progress: false\n")
        assert load_module_settings(str(tmp_path)).require_sequential_progress is False

    def test_empty_file_declares_nothing(self, tmp_path):
        _write(tmp_path / "_module.yml", "# nothing yet\n")
        s = load_module_settings(str(tmp_path))
        assert s.exists and not s.declares_anything and s.problems == []

    def test_unknown_key_is_a_warning_with_a_suggestion(self, tmp_path):
        _write(tmp_path / "_module.yml", "require_sequential_progres: true\n")
        s = load_module_settings(str(tmp_path))
        assert s.require_sequential_progress is None
        (level, message), = s.problems
        assert level == "warning" and "require_sequential_progress" in message

    def test_wrong_type_is_an_error_and_not_used(self, tmp_path):
        _write(tmp_path / "_module.yml", "require_sequential_progress: yes please\n")
        s = load_module_settings(str(tmp_path))
        assert s.require_sequential_progress is None
        assert s.problems[0][0] == "error"

    def test_bad_requirement_is_skipped_others_kept(self, tmp_path):
        _write(tmp_path / "_module.yml",
               "completion_requirements:\n  a.pdf: must_read\n  b.pdf: must_view\n")
        s = load_module_settings(str(tmp_path))
        assert list(s.completion_requirements) == ["b.pdf"]
        assert "a.pdf" in s.problems[0][1]

    def test_not_a_mapping(self, tmp_path):
        _write(tmp_path / "_module.yml", "- require_sequential_progress\n")
        s = load_module_settings(str(tmp_path))
        assert not s.declares_anything and s.problems[0][0] == "error"

    def test_broken_yaml_never_raises(self, tmp_path):
        _write(tmp_path / "_module.yml", "require_sequential_progress: [true\n")
        s = load_module_settings(str(tmp_path))
        assert not s.declares_anything and s.problems[0][0] == "error"


# ---------------------------------------------------------------------------
# Which requirement an item gets
# ---------------------------------------------------------------------------

class TestRequirementFor:

    def test_frontmatter(self, tmp_path):
        f = _write(tmp_path / "q.qmd", "---\ncanvas:\n  type: new_quiz\n  completion_requirement: must_submit\n---\n")
        assert requirement_for(str(f), None) == Requirement("must_submit")

    def test_json_quiz(self, tmp_path):
        f = _write(tmp_path / "q.json", json.dumps({"canvas": {"completion_requirement": {"min_score": 3}}}))
        assert requirement_for(str(f), None) == Requirement("min_score", 3.0)

    def test_nothing_declared_leaves_the_item_alone(self, tmp_path):
        f = _write(tmp_path / "p.qmd", "---\ncanvas:\n  type: page\n---\n")
        assert requirement_for(str(f), load_module_settings(str(tmp_path))) is None

    def test_module_file_names_items_without_frontmatter(self, tmp_path):
        _write(tmp_path / "_module.yml", "completion_requirements:\n  Kursplan.pdf: must_view\n")
        pdf = _write(tmp_path / "kursplan.pdf", "%PDF")
        assert requirement_for(str(pdf), load_module_settings(str(tmp_path))) == Requirement("must_view")

    def test_frontmatter_wins_over_the_module_file(self, tmp_path):
        _write(tmp_path / "_module.yml", "completion_requirements:\n  p.qmd: must_view\n")
        f = _write(tmp_path / "p.qmd", "---\ncanvas:\n  type: page\n  completion_requirement: must_mark_done\n---\n")
        assert requirement_for(str(f), load_module_settings(str(tmp_path))) == Requirement("must_mark_done")

    def test_invalid_frontmatter_value_is_left_alone(self, tmp_path):
        f = _write(tmp_path / "p.qmd", "---\ncanvas:\n  type: page\n  completion_requirement: must_read\n---\n")
        assert requirement_for(str(f), None) is None

    def test_declared_requirement_ignores_files_without_frontmatter(self, tmp_path):
        assert declared_requirement(str(_write(tmp_path / "x.pdf", "%PDF"))) == (False, None)
        assert declared_requirement(str(_write(tmp_path / "y.qmd", "no frontmatter\n"))) == (False, None)


# ---------------------------------------------------------------------------
# Sending them to Canvas
# ---------------------------------------------------------------------------

def _settings(tmp_path, text):
    _write(tmp_path / "_module.yml", text)
    return load_module_settings(str(tmp_path))


class TestApplyModuleSettings:

    def test_turns_sequential_order_on(self, tmp_path):
        module = MagicMock(require_sequential_progress=False, requirement_count=None)
        assert apply_module_settings(module, _settings(tmp_path, "require_sequential_progress: true\n"))
        module.edit.assert_called_once_with(module={"require_sequential_progress": True})
        assert module.require_sequential_progress is True

    def test_no_edit_when_canvas_already_agrees(self, tmp_path):
        module = MagicMock(require_sequential_progress=True, requirement_count=None)
        assert not apply_module_settings(module, _settings(tmp_path, "require_sequential_progress: true\n"))
        module.edit.assert_not_called()

    def test_undeclared_is_never_sent(self, tmp_path):
        module = MagicMock(require_sequential_progress=True)
        assert not apply_module_settings(module, load_module_settings(str(tmp_path)))
        assert not apply_module_settings(module, None)
        module.edit.assert_not_called()

    def test_warns_when_canvas_asks_for_only_one_requirement(self, tmp_path):
        module = MagicMock(require_sequential_progress=True, requirement_count=1)
        with patch("handlers.module_settings.logger") as log:
            apply_module_settings(module, _settings(tmp_path, "require_sequential_progress: true\n"))
        assert "complete one of these requirements" in log.warning.call_args[0][0]


class TestApplyItemRequirement:

    def test_sets_a_requirement(self):
        item = SimpleNamespace(type="Assignment", title="Tentaquiz", edit=MagicMock())
        assert apply_item_requirement(item, Requirement("must_submit"))
        item.edit.assert_called_once_with(module_item={"completion_requirement": {"type": "must_submit"}})
        assert item.completion_requirement == {"type": "must_submit"}

    def test_no_edit_when_it_already_has_it(self):
        item = SimpleNamespace(type="Assignment", title="T", edit=MagicMock(),
                               completion_requirement={"type": "must_submit", "completed": False})
        assert not apply_item_requirement(item, Requirement("must_submit"))
        item.edit.assert_not_called()

    def test_none_clears_an_existing_requirement(self):
        item = SimpleNamespace(type="Page", title="P", edit=MagicMock(),
                               completion_requirement={"type": "must_view"})
        assert apply_item_requirement(item, NO_REQUIREMENT)
        item.edit.assert_called_once_with(module_item={"completion_requirement": ""})
        assert item.completion_requirement is None

    def test_none_on_an_item_without_one_does_nothing(self):
        item = SimpleNamespace(type="Page", title="P", edit=MagicMock())
        assert not apply_item_requirement(item, NO_REQUIREMENT)
        item.edit.assert_not_called()

    def test_undeclared_is_never_sent(self):
        item = SimpleNamespace(type="Page", title="P", edit=MagicMock(),
                               completion_requirement={"type": "must_view"})
        assert not apply_item_requirement(item, None)
        item.edit.assert_not_called()

    def test_text_header_is_skipped(self):
        item = SimpleNamespace(type="SubHeader", title="Week 1", edit=MagicMock())
        assert not apply_item_requirement(item, Requirement("must_view"))
        item.edit.assert_not_called()

    def test_min_score_change_is_sent(self):
        item = SimpleNamespace(type="Assignment", title="T", edit=MagicMock(),
                               completion_requirement={"type": "min_score", "min_score": 5.0})
        assert apply_item_requirement(item, Requirement("min_score", 8.0))
        item.edit.assert_called_once_with(
            module_item={"completion_requirement": {"type": "min_score", "min_score": 8.0}})


class TestModuleRequirements:
    """The per-module helper the sync uses."""

    def _module_dir(self, tmp_path):
        mod = tmp_path / "Tentaquiz"
        _write(mod / "_module.yml", "require_sequential_progress: true\n")
        _write(mod / "tentaquiz.qmd", "---\ncanvas:\n  type: new_quiz\n  completion_requirement: must_submit\n---\n")
        _write(mod / "kvitto.qmd", "---\ntitle: Kvitto\ncanvas:\n  type: page\n---\n")
        return mod

    def test_applies_module_and_items(self, tmp_path):
        mod = self._module_dir(tmp_path)
        module = MagicMock(require_sequential_progress=False, requirement_count=None, published=False)
        quiz = SimpleNamespace(type="Assignment", title="Tentaquiz", edit=MagicMock())
        page = SimpleNamespace(type="Page", title="Kvitto", edit=MagicMock())

        reqs = ModuleRequirements(module, str(mod))
        reqs.start()
        reqs.item(quiz, str(mod / "tentaquiz.qmd"))
        reqs.item(page, str(mod / "kvitto.qmd"))
        with patch("handlers.module_settings.logger") as log:
            reqs.finish()

        module.edit.assert_called_once_with(module={"require_sequential_progress": True})
        quiz.edit.assert_called_once()
        page.edit.assert_not_called()          # declares nothing: left alone
        log.warning.assert_not_called()        # unpublished: nothing to re-lock

    def test_changed_published_module_asks_for_a_relock(self, tmp_path):
        mod = self._module_dir(tmp_path)
        module = MagicMock(require_sequential_progress=True, requirement_count=None, published=True)
        module.name = "Tentaquiz"
        quiz = SimpleNamespace(type="Assignment", title="Tentaquiz", edit=MagicMock())
        reqs = ModuleRequirements(module, str(mod))
        reqs.start()
        reqs.item(quiz, str(mod / "tentaquiz.qmd"))
        with patch("handlers.module_settings.logger") as log:
            reqs.finish()
        assert "cqs relock" in log.warning.call_args[0][0]

    def test_unchanged_published_module_says_nothing(self, tmp_path):
        mod = self._module_dir(tmp_path)
        module = MagicMock(require_sequential_progress=True, requirement_count=None, published=True)
        quiz = SimpleNamespace(type="Assignment", title="Tentaquiz", edit=MagicMock(),
                               completion_requirement={"type": "must_submit"})
        reqs = ModuleRequirements(module, str(mod))
        reqs.start()
        reqs.item(quiz, str(mod / "tentaquiz.qmd"))
        with patch("handlers.module_settings.logger") as log:
            reqs.finish()
        log.warning.assert_not_called()

    def test_a_canvas_error_is_logged_not_raised(self, tmp_path):
        mod = self._module_dir(tmp_path)
        module = MagicMock(require_sequential_progress=False, requirement_count=None)
        module.edit.side_effect = RuntimeError("403")
        quiz = SimpleNamespace(type="Assignment", title="Q", edit=MagicMock(side_effect=RuntimeError("403")))
        reqs = ModuleRequirements(module, str(mod))
        reqs.start()
        reqs.item(quiz, str(mod / "tentaquiz.qmd"))
        assert reqs.changed is False
