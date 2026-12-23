"""Tests for the offline content validator."""

import json
import os

import pytest

from validate_content import (
    CANVAS_SCHEMA,
    detect_kind,
    validate_file,
    validate_path,
)


def _write(tmp_path, relname, content):
    """Write a content file inside a module folder and return its path."""
    p = tmp_path / relname
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return str(p)


def _messages(report):
    return " | ".join(i.message for i in report.issues)


def _errors(report):
    return " | ".join(i.message for i in report.errors)


# --- Type detection ---------------------------------------------------------

class TestDetectKind:

    @pytest.mark.parametrize("canvas_type,expected", [
        ("page", "page"),
        ("assignment", "assignment"),
        ("subheader", "subheader"),
        ("new_quiz", "new_quiz"),
    ])
    def test_detects_declared_type(self, tmp_path, canvas_type, expected):
        path = _write(tmp_path, f"01_X.qmd", f"---\ncanvas:\n  type: {canvas_type}\n---\n")
        assert detect_kind(path) == expected

    def test_detects_classic_quiz_from_question_blocks(self, tmp_path):
        path = _write(tmp_path, "01_Q.qmd",
                      "---\ntitle: Q\n---\n:::: {.question name=\"A\"}\nText\n\n- [x] Yes\n::::\n")
        assert detect_kind(path) == "quiz"

    def test_unknown_type_is_unclaimed(self, tmp_path):
        path = _write(tmp_path, "01_X.qmd", "---\ncanvas:\n  type: webinar\n---\n")
        assert detect_kind(path) == "unclaimed"


# --- Naming -----------------------------------------------------------------

class TestNaming:

    def test_missing_nn_prefix_is_an_error(self, tmp_path):
        path = _write(tmp_path, "Welcome.qmd", "---\ncanvas:\n  type: page\n---\n")
        report = validate_file(path, str(tmp_path))
        assert "NN_ prefix" in _errors(report)

    def test_prefixed_file_passes(self, tmp_path):
        path = _write(tmp_path, "01_Welcome.qmd", "---\ncanvas:\n  type: page\n---\n")
        assert validate_file(path, str(tmp_path)).errors == []

    def test_unprefixed_parent_folder_is_an_error(self, tmp_path):
        path = _write(tmp_path, "drafts/01_Welcome.qmd", "---\ncanvas:\n  type: page\n---\n")
        report = validate_file(path, str(tmp_path))
        assert "parent folder" in _errors(report)

    def test_file_without_canvas_metadata_is_not_flagged(self, tmp_path):
        """Description files and templates legitimately have no prefix."""
        path = _write(tmp_path, "Quiz_Description.qmd", "---\ntitle: Intro\n---\nText")
        assert validate_file(path, str(tmp_path)).errors == []


# --- Frontmatter ------------------------------------------------------------

class TestFrontmatter:

    def test_unknown_key_warns_with_suggestion(self, tmp_path):
        path = _write(tmp_path, "01_P.qmd", "---\ncanvas:\n  type: page\n  publish: true\n---\n")
        report = validate_file(path, str(tmp_path))
        assert "Did you mean 'published'" in _messages(report)

    def test_invalid_date_is_an_error(self, tmp_path):
        path = _write(tmp_path, "01_A.qmd",
                      "---\ncanvas:\n  type: assignment\n  due_at: \"next tuesday\"\n---\n")
        assert "ISO 8601" in _errors(validate_file(path, str(tmp_path)))

    def test_iso_date_accepted(self, tmp_path):
        path = _write(tmp_path, "01_A.qmd",
                      "---\ncanvas:\n  type: assignment\n  due_at: 2026-03-15T23:59:00Z\n---\n")
        assert validate_file(path, str(tmp_path)).errors == []

    def test_invalid_enum_lists_valid_choices(self, tmp_path):
        path = _write(tmp_path, "01_A.qmd",
                      "---\ncanvas:\n  type: assignment\n  grading_type: stars\n---\n")
        errors = _errors(validate_file(path, str(tmp_path)))
        assert "stars" in errors and "pass_fail" in errors

    def test_indent_out_of_range(self, tmp_path):
        path = _write(tmp_path, "01_P.qmd", "---\ncanvas:\n  type: page\n  indent: 9\n---\n")
        assert "between 0 and 5" in _errors(validate_file(path, str(tmp_path)))

    def test_wrong_value_type(self, tmp_path):
        path = _write(tmp_path, "01_A.qmd",
                      "---\ncanvas:\n  type: assignment\n  points: \"ten\"\n---\n")
        assert "expected a number" in _errors(validate_file(path, str(tmp_path)))

    def test_external_url_requires_url(self, tmp_path):
        path = _write(tmp_path, "01_L.qmd", "---\ncanvas:\n  type: external_url\n---\n")
        assert "canvas.url" in _errors(validate_file(path, str(tmp_path)))

    def test_quiz_title_at_top_level_warns(self, tmp_path):
        path = _write(tmp_path, "01_Q.qmd",
                      "---\ntitle: My Quiz\ncanvas:\n  type: new_quiz\n---\n"
                      ":::: {.question name=\"A\"}\nT\n\n- [x] Yes\n::::\n")
        assert "canvas.title" in _messages(validate_file(path, str(tmp_path)))

    def test_hide_in_gradebook_with_points_is_an_error(self, tmp_path):
        path = _write(tmp_path, "01_Q.qmd",
                      "---\ncanvas:\n  type: new_quiz\n  title: Q\n  points: 5\n"
                      "  hide_in_gradebook: true\n---\n"
                      ":::: {.question name=\"A\"}\nT\n\n- [x] Yes\n::::\n")
        assert "hide_in_gradebook" in _errors(validate_file(path, str(tmp_path)))

    def test_assignment_hide_in_gradebook_with_points_is_an_error(self, tmp_path):
        path = _write(tmp_path, "01_A.qmd",
                      "---\ntitle: A\ncanvas:\n  type: assignment\n  points: 5\n"
                      "  hide_in_gradebook: true\n---\n")
        assert "hide_in_gradebook" in _errors(validate_file(path, str(tmp_path)))

    def test_assignment_hide_in_gradebook_with_zero_points_is_fine(self, tmp_path):
        path = _write(tmp_path, "01_A.qmd",
                      "---\ntitle: A\ncanvas:\n  type: assignment\n  points: 0\n"
                      "  omit_from_final_grade: true\n  hide_in_gradebook: true\n---\n")
        assert not validate_file(path, str(tmp_path)).issues

    def test_classic_quiz_hide_in_gradebook_is_an_error(self, tmp_path):
        """Not supported there, and the message has to say what to use instead."""
        path = _write(tmp_path, "01_Q.qmd",
                      "---\ncanvas:\n  type: quiz\n  title: Q\n  hide_in_gradebook: true\n---\n"
                      ":::: {.question name=\"A\"}\nT\n\n- [x] Yes\n::::\n")
        report = validate_file(path, str(tmp_path))
        assert "practice_quiz" in _errors(report)
        # Exactly one message: the generic "unknown setting" warning must not
        # fire alongside the specific explanation.
        assert len([i for i in report.issues if "hide_in_gradebook" in i.message]) == 1

    def test_classic_quiz_omit_on_practice_quiz_warns(self, tmp_path):
        path = _write(tmp_path, "01_Q.qmd",
                      "---\ncanvas:\n  type: quiz\n  title: Q\n"
                      "  omit_from_final_grade: true\n---\n"
                      ":::: {.question name=\"A\"}\nT\n\n- [x] Yes\n::::\n")
        report = validate_file(path, str(tmp_path))
        assert "omit_from_final_grade" in _messages(report)
        assert not report.errors

    def test_classic_quiz_omit_on_graded_quiz_is_fine(self, tmp_path):
        path = _write(tmp_path, "01_Q.qmd",
                      "---\ncanvas:\n  type: quiz\n  title: Q\n  quiz_type: assignment\n"
                      "  omit_from_final_grade: true\n---\n"
                      ":::: {.question name=\"A\"}\nT\n\n- [x] Yes\n::::\n")
        assert not validate_file(path, str(tmp_path)).issues

    def test_new_quiz_hide_with_scoring_questions_is_an_error(self, tmp_path):
        """Item points count too — and they default to 1 when unstated."""
        path = _write(tmp_path, "01_Q.qmd",
                      "---\ncanvas:\n  type: new_quiz\n  title: Q\n"
                      "  hide_in_gradebook: true\n---\n"
                      ":::: {.question name=\"A\"}\nT\n\n- [x] Yes\n::::\n")
        errors = _errors(validate_file(path, str(tmp_path)))
        assert "total 1 points" in errors, errors

    def test_new_quiz_hide_with_zero_point_questions_is_fine(self, tmp_path):
        path = _write(tmp_path, "01_Q.qmd",
                      "---\ncanvas:\n  type: new_quiz\n  title: Q\n  points: 0\n"
                      "  hide_in_gradebook: true\n---\n"
                      ":::: {.question name=\"A\" points_possible=\"0\"}\n"
                      "T\n\n- [x] Yes\n::::\n")
        assert not validate_file(path, str(tmp_path)).issues

    def test_new_quiz_without_hide_ignores_item_points(self, tmp_path):
        path = _write(tmp_path, "01_Q.qmd",
                      "---\ncanvas:\n  type: new_quiz\n  title: Q\n---\n"
                      ":::: {.question name=\"A\"}\nT\n\n- [x] Yes\n::::\n")
        assert not validate_file(path, str(tmp_path)).issues

    def test_nested_result_view_keys_checked(self, tmp_path):
        path = _write(tmp_path, "01_Q.qmd",
                      "---\ncanvas:\n  type: new_quiz\n  title: Q\n  result_view:\n"
                      "    show_responses_frequency: sometimes\n---\n"
                      ":::: {.question name=\"A\"}\nT\n\n- [x] Yes\n::::\n")
        assert "show_responses_frequency" in _errors(validate_file(path, str(tmp_path)))

    @pytest.mark.parametrize("value,ok", [("after_last_attempt", True), ("always", True),
                                          ("once_per_attempt", False)])
    def test_correctness_frequency_values(self, tmp_path, value, ok):
        path = _write(tmp_path, "01_Q.qmd",
                      "---\ncanvas:\n  type: new_quiz\n  title: Q\n  result_view:\n"
                      f"    show_correctness: true\n    show_correctness_frequency: {value}\n---\n"
                      ":::: {.question name=\"A\"}\nT\n\n- [x] Yes\n::::\n")
        report = validate_file(path, str(tmp_path))
        assert ("show_correctness_frequency" in _messages(report)) is not ok

    @pytest.mark.parametrize("attempts,warned", [(None, True), (1, True), (3, False), (-1, False)])
    def test_cooling_period_needs_more_than_one_attempt(self, tmp_path, attempts, warned):
        line = "" if attempts is None else f"  allowed_attempts: {attempts}\n"
        path = _write(tmp_path, "01_Q.qmd",
                      "---\ncanvas:\n  type: new_quiz\n  title: Q\n"
                      f"{line}  cooling_period_seconds: 600\n---\n"
                      ":::: {.question name=\"A\"}\nT\n\n- [x] Yes\n::::\n")
        report = validate_file(path, str(tmp_path))
        assert ("cooling_period_seconds has no effect" in _messages(report)) is warned


# --- Quizzes ----------------------------------------------------------------

class TestQuizzes:

    def test_mixed_answer_styles_is_an_error(self, tmp_path):
        path = _write(tmp_path, "01_Q.qmd",
                      "---\ncanvas:\n  type: new_quiz\n  title: Q\n---\n"
                      ":::: {.question name=\"A\"}\nText\n\n- [x] Yes\n\n"
                      "::: {.answer correct=true}\nAlso yes\n:::\n::::\n")
        assert "mixes checklist answers" in _errors(validate_file(path, str(tmp_path)))

    def test_numeric_question_on_classic_engine_is_an_error(self, tmp_path):
        path = _write(tmp_path, "01_Q.qmd",
                      "---\ncanvas:\n  type: quiz\n  title: Q\n---\n"
                      ":::: {.question name=\"A\" type=\"numeric_question\"}\nValue?\n\n"
                      "::: {.answer value=\"5\"}\n:::\n::::\n")
        assert "New Quizzes engine" in _errors(validate_file(path, str(tmp_path)))

    def test_multiple_choice_needs_exactly_one_correct(self, tmp_path):
        path = _write(tmp_path, "01_Q.qmd",
                      "---\ncanvas:\n  type: new_quiz\n  title: Q\n---\n"
                      ":::: {.question name=\"A\"}\nText\n\n- [ ] No\n- [ ] Also no\n::::\n")
        assert "exactly one correct answer" in _errors(validate_file(path, str(tmp_path)))

    @pytest.mark.parametrize("kind", ["quiz", "new_quiz"])
    def test_points_that_are_no_number_are_an_error(self, tmp_path, kind):
        """The sync of the quiz stops at 0,5, so it has to be said before that."""
        path = _write(tmp_path, "01_Q.qmd",
                      f"---\ncanvas:\n  type: {kind}\n  title: Q\n---\n"
                      ":::: {.question name=\"A\" points=\"0.5\"}\nText\n\n- [x] Yes\n::::\n"
                      ":::: {.question name=\"B\" points=\"0,5\"}\nText\n\n- [x] Yes\n::::\n")
        assert _errors(validate_file(path, str(tmp_path))) == (
            "B: points should be a number such as 2 or 0.5, got '0,5'.")

    def test_a_question_in_json_without_points_is_worth_one(self, tmp_path):
        question = {"question_text": "T", "answers": [{"answer_text": "Yes", "answer_weight": 100}]}
        quiz = {"canvas": {"quiz_engine": "new", "title": "Q"}, "questions": [question]}
        path = _write(tmp_path, "01_Q.json", json.dumps(quiz))
        assert not validate_file(path, str(tmp_path)).issues
        quiz["canvas"]["hide_in_gradebook"] = True
        path = _write(tmp_path, "01_Q.json", json.dumps(quiz))
        assert "total 1 points" in _errors(validate_file(path, str(tmp_path)))

    def test_quiz_with_no_questions_is_an_error(self, tmp_path):
        path = _write(tmp_path, "01_Q.qmd", "---\ncanvas:\n  type: new_quiz\n  title: Q\n---\n")
        assert "no questions" in _errors(validate_file(path, str(tmp_path)))

    def test_formula_divide_by_zero_is_caught(self, tmp_path):
        path = _write(tmp_path, "01_Q.qmd",
                      "---\ncanvas:\n  type: new_quiz\n  title: Q\n---\n"
                      ":::: {.question name=\"D\" type=\"formula_question\"}\n"
                      "Compute [A] over [B].\n\n"
                      "::: {.formula}\nformula: A / B\n:::\n\n"
                      "::: {.variable name=\"A\"}\nmin: 1\nmax: 10\n:::\n\n"
                      "::: {.variable name=\"B\"}\nmin: 0\nmax: 0\n:::\n::::\n")
        assert "does not evaluate" in _errors(validate_file(path, str(tmp_path)))

    def test_valid_formula_question_passes(self, tmp_path):
        path = _write(tmp_path, "01_Q.qmd",
                      "---\ncanvas:\n  type: new_quiz\n  title: Q\n---\n"
                      ":::: {.question name=\"S\" type=\"formula_question\"}\n"
                      "Compute [F] over [A].\n\n"
                      "::: {.formula}\nformula: F / A\nmargin: 2\n:::\n\n"
                      "::: {.variable name=\"F\"}\nmin: 10\nmax: 100\n:::\n\n"
                      "::: {.variable name=\"A\"}\nmin: 5\nmax: 50\n:::\n::::\n")
        assert validate_file(path, str(tmp_path)).errors == []

    def test_undeclared_placeholder_warns(self, tmp_path):
        path = _write(tmp_path, "01_Q.qmd",
                      "---\ncanvas:\n  type: new_quiz\n  title: Q\n---\n"
                      ":::: {.question name=\"S\" type=\"formula_question\"}\n"
                      "Compute [F] over [Z].\n\n"
                      "::: {.formula}\nformula: F / 2\n:::\n\n"
                      "::: {.variable name=\"F\"}\nmin: 10\nmax: 100\n:::\n::::\n")
        assert "[Z]" in _messages(validate_file(path, str(tmp_path)))

    def test_invalid_json_is_reported(self, tmp_path):
        path = _write(tmp_path, "01_Q.json", '{"canvas": {"quiz_engine": "new",}}')
        assert "invalid JSON" in _errors(validate_file(path, str(tmp_path)))

    def test_description_file_with_prefix_warns(self, tmp_path):
        _write(tmp_path, "01_Desc.qmd", "---\ntitle: D\n---\nIntro")
        path = _write(tmp_path, "02_Q.qmd",
                      "---\ncanvas:\n  type: quiz\n  title: Q\n"
                      "  description_file: 01_Desc.qmd\n---\n"
                      ":::: {.question name=\"A\"}\nT\n\n- [x] Yes\n::::\n")
        assert "NN_ prefix" in _messages(validate_file(path, str(tmp_path)))

    @pytest.mark.parametrize("quiz_type", ["quiz", "new_quiz"])
    @pytest.mark.parametrize("value", [
        '"193.10.0.1-193.10.255.255"',
        '"193.10.0.0/16, 10.0.0.1"',
        '["193.10.0.0/16", "10.0.0.1 - 10.0.0.9"]',
    ])
    def test_valid_ip_filter_passes(self, tmp_path, quiz_type, value):
        path = _write(tmp_path, "01_Q.qmd",
                      f"---\ncanvas:\n  type: {quiz_type}\n  title: Q\n"
                      f"  ip_filter: {value}\n---\n"
                      ":::: {.question name=\"A\"}\nT\n\n- [x] Yes\n::::\n")
        assert validate_file(path, str(tmp_path)).issues == []

    @pytest.mark.parametrize("value,fragment", [
        ('"193.10.255.255-193.10.0.1"', "starts after it ends"),
        ('"193.10.0.300"', "not a valid IPv4 address"),
        ('""', "no addresses"),
        ('', "expected a string or a list"),
    ])
    def test_bad_ip_filter_is_an_error(self, tmp_path, value, fragment):
        path = _write(tmp_path, "01_Q.qmd",
                      "---\ncanvas:\n  type: new_quiz\n  title: Q\n"
                      f"  ip_filter: {value}\n---\n"
                      ":::: {.question name=\"A\"}\nT\n\n- [x] Yes\n::::\n")
        errors = _errors(validate_file(path, str(tmp_path)))
        assert "canvas.ip_filter" in errors and fragment in errors

    def test_ip_filter_of_wrong_type_is_reported_once(self, tmp_path):
        path = _write(tmp_path, "01_Q.qmd",
                      "---\ncanvas:\n  type: quiz\n  title: Q\n  ip_filter: 42\n---\n"
                      ":::: {.question name=\"A\"}\nT\n\n- [x] Yes\n::::\n")
        report = validate_file(path, str(tmp_path))
        assert len(report.errors) == 1
        assert "expected text or a list" in _errors(report)


# --- Links ------------------------------------------------------------------

class TestLinks:

    def test_missing_image_is_an_error(self, tmp_path):
        path = _write(tmp_path, "01_P.qmd",
                      "---\ncanvas:\n  type: page\n---\n![x](nope.png)\n")
        assert "image not found" in _errors(validate_file(path, str(tmp_path)))

    def test_existing_image_passes(self, tmp_path):
        (tmp_path / "pic.png").write_bytes(b"\x89PNG")
        path = _write(tmp_path, "01_P.qmd",
                      "---\ncanvas:\n  type: page\n---\n![x](pic.png)\n")
        assert validate_file(path, str(tmp_path)).errors == []

    def test_external_urls_ignored(self, tmp_path):
        path = _write(tmp_path, "01_P.qmd",
                      "---\ncanvas:\n  type: page\n---\n[x](https://example.com)\n")
        assert validate_file(path, str(tmp_path)).errors == []

    def test_links_inside_code_blocks_ignored(self, tmp_path):
        path = _write(tmp_path, "01_P.qmd",
                      "---\ncanvas:\n  type: page\n---\n```\n![x](nope.png)\n```\n")
        assert validate_file(path, str(tmp_path)).errors == []

    def test_cross_link_without_canvas_metadata_warns(self, tmp_path):
        _write(tmp_path, "01_Target.qmd", "---\ntitle: T\n---\nBody")
        path = _write(tmp_path, "02_P.qmd",
                      "---\ncanvas:\n  type: page\n---\n[go](01_Target.qmd)\n")
        assert "downloadable file" in _messages(validate_file(path, str(tmp_path)))


# --- Walking ----------------------------------------------------------------

class TestValidatePath:

    def test_directory_walk_skips_ignored_dirs(self, tmp_path):
        _write(tmp_path, "01_Mod/01_P.qmd", "---\ncanvas:\n  type: page\n---\n")
        _write(tmp_path, ".claude/skills/canvas-content/SKILL.md", "---\nname: x\n---\n")
        _write(tmp_path, "CLAUDE.md", "# notes")
        reports = validate_path(str(tmp_path))
        assert [os.path.basename(r.path) for r in reports] == ["01_P.qmd"]

    def test_single_file_accepted(self, tmp_path):
        path = _write(tmp_path, "01_Mod/01_P.qmd", "---\ncanvas:\n  type: page\n---\n")
        assert len(validate_path(path)) == 1


# --- Real content -----------------------------------------------------------

def test_shipped_fixture_content_is_clean(fixtures_dir):
    """The E2E fixture syncs correctly, so the validator must not flag it."""
    reports = validate_path(os.path.join(fixtures_dir, "e2e_content"))
    problems = {os.path.basename(r.path): _errors(r) for r in reports if r.errors}
    assert problems == {}


def test_example_content_is_clean():
    """Example/ is what new users copy from - it must validate cleanly."""
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    reports = validate_path(os.path.join(root, "Example"))
    problems = {os.path.basename(r.path): _errors(r) for r in reports if r.errors}
    assert problems == {}


class TestDaylightSavingWarnings:
    """Advisory only — a DST oddity never fails a file, it just gets flagged.

    Requires a timezone in config.toml; the validator is offline, so a course
    relying on the Canvas course timezone simply gets no check here.
    """

    def _course(self, tmp_path, timezone=None):
        toml = 'course_id = 1\n'
        if timezone:
            toml += f'timezone = "{timezone}"\n'
        (tmp_path / "config.toml").write_text(toml, encoding="utf-8")
        from handlers.config import _config_cache
        _config_cache.clear()

    def test_nonexistent_time_is_flagged(self, tmp_path):
        self._course(tmp_path, "Europe/Stockholm")
        # Clocks jump 02:00 -> 03:00 on 2026-03-29, so 02:30 never happens.
        path = _write(tmp_path, "01_Mod/01_A.qmd",
                      '---\ncanvas:\n  type: assignment\n  due_at: "2026-03-29T02:30:00"\n---\n')
        report = validate_file(path, str(tmp_path))
        assert report.errors == []
        assert "never happens" in _messages(report)

    def test_ambiguous_time_is_flagged(self, tmp_path):
        self._course(tmp_path, "Europe/Stockholm")
        path = _write(tmp_path, "01_Mod/01_A.qmd",
                      '---\ncanvas:\n  type: assignment\n  due_at: "2026-10-25T02:30:00"\n---\n')
        report = validate_file(path, str(tmp_path))
        assert report.errors == []
        assert "happens twice" in _messages(report)

    def test_ordinary_time_is_silent(self, tmp_path):
        self._course(tmp_path, "Europe/Stockholm")
        path = _write(tmp_path, "01_Mod/01_A.qmd",
                      '---\ncanvas:\n  type: assignment\n  due_at: "2026-08-17T09:00:00"\n---\n')
        report = validate_file(path, str(tmp_path))
        assert report.errors == []
        assert "daylight" not in _messages(report).lower()

    def test_explicit_utc_is_never_ambiguous(self, tmp_path):
        self._course(tmp_path, "Europe/Stockholm")
        path = _write(tmp_path, "01_Mod/01_A.qmd",
                      '---\ncanvas:\n  type: assignment\n  due_at: "2026-10-25T02:30:00Z"\n---\n')
        report = validate_file(path, str(tmp_path))
        assert "happens twice" not in _messages(report)

    def test_no_configured_timezone_means_no_check(self, tmp_path):
        self._course(tmp_path)
        path = _write(tmp_path, "01_Mod/01_A.qmd",
                      '---\ncanvas:\n  type: assignment\n  due_at: "2026-10-25T02:30:00"\n---\n')
        report = validate_file(path, str(tmp_path))
        assert report.errors == []
        assert "happens twice" not in _messages(report)

    def test_naive_dates_still_validate_clean(self, tmp_path):
        """A local wall-clock time is a first-class value, not an error."""
        self._course(tmp_path, "Europe/Stockholm")
        path = _write(tmp_path, "01_Mod/01_A.qmd",
                      '---\ncanvas:\n  type: assignment\n  due_at: 2026-11-17T09:00:00\n---\n')
        assert validate_file(path, str(tmp_path)).errors == []


class TestBareDateWarnings:
    """A bare date means midnight, which is rarely what a deadline wants."""

    def test_bare_due_date_is_flagged(self, tmp_path):
        path = _write(tmp_path, "01_Mod/01_A.qmd",
                      '---\ncanvas:\n  type: assignment\n  due_at: "2026-08-17"\n---\n')
        report = validate_file(path, str(tmp_path))
        assert report.errors == []
        assert "midnight" in _messages(report)
        assert "2026-08-17T23:59:00" in _messages(report)

    def test_unquoted_bare_due_date_is_flagged(self, tmp_path):
        """PyYAML makes this a datetime.date, not a string."""
        path = _write(tmp_path, "01_Mod/01_A.qmd",
                      '---\ncanvas:\n  type: assignment\n  due_at: 2026-08-17\n---\n')
        assert "midnight" in _messages(validate_file(path, str(tmp_path)))

    def test_bare_lock_date_is_flagged(self, tmp_path):
        path = _write(tmp_path, "01_Mod/01_A.qmd",
                      '---\ncanvas:\n  type: assignment\n  lock_at: "2026-08-17"\n---\n')
        assert "midnight" in _messages(validate_file(path, str(tmp_path)))

    def test_bare_unlock_date_is_not_flagged(self, tmp_path):
        """'Available from the 17th' genuinely does mean midnight."""
        path = _write(tmp_path, "01_Mod/01_A.qmd",
                      '---\ncanvas:\n  type: assignment\n  unlock_at: "2026-08-17"\n---\n')
        assert "midnight" not in _messages(validate_file(path, str(tmp_path)))

    def test_due_date_with_a_time_is_not_flagged(self, tmp_path):
        path = _write(tmp_path, "01_Mod/01_A.qmd",
                      '---\ncanvas:\n  type: assignment\n  due_at: "2026-08-17T23:59:00"\n---\n')
        assert "midnight" not in _messages(validate_file(path, str(tmp_path)))


# --- Links carrying a #fragment ---------------------------------------------
#
# The fragment is not part of the filename, so it must come off before the
# existence check. Without this every link to a section of another page is
# reported as broken, and a checker that cries wolf is a checker people learn
# to ignore.

def _page(body):
    """Minimal valid page with the given body."""
    return PAGE_TEMPLATE.format(body=body)


PAGE_TEMPLATE = """---
title: "T"
canvas:
  type: page
---

{body}
"""


def test_link_with_fragment_to_existing_file_is_clean(tmp_path):
    _write(tmp_path, "01_Mod/02_Target.qmd", _page("Target page."))
    _write(tmp_path, "01_Mod/01_Source.qmd",
           _page("See [KursPM](02_Target.qmd#projektredovisning)."))

    reports = validate_path(str(tmp_path))
    source = next(r for r in reports if r.path.endswith("01_Source.qmd"))
    assert _errors(source) == ""


def test_link_with_fragment_to_missing_file_still_errors(tmp_path):
    _write(tmp_path, "01_Mod/01_Source.qmd",
           _page("See [Gone](99_Missing.qmd#anchor)."))

    reports = validate_path(str(tmp_path))
    source = next(r for r in reports if r.path.endswith("01_Source.qmd"))
    # The message shows the link as the author wrote it, fragment included,
    # so it can be found in the file.
    assert "99_Missing.qmd#anchor" in _errors(source)


def test_bare_anchor_is_not_treated_as_a_file(tmp_path):
    _write(tmp_path, "01_Mod/01_Source.qmd",
           _page("See [below](#projektredovisning)."))

    reports = validate_path(str(tmp_path))
    source = next(r for r in reports if r.path.endswith("01_Source.qmd"))
    assert _errors(source) == ""


def test_drift_temp_files_are_not_validated(tmp_path):
    """--check-drift writes candidate .qmd files into .canvas_diff_temp/.

    They are the tool's own scratch output, not course content, so walking them
    reports the drift feature's temp files as broken pages. .canvas_snapshots
    was already ignored; this is its sibling.
    """
    (tmp_path / "01_Intro").mkdir()
    (tmp_path / "01_Intro" / "01_Welcome.qmd").write_text(
        '---\ntitle: "Welcome"\ncanvas:\n  type: page\n---\n\nHello.\n', encoding="utf-8"
    )
    temp_dir = tmp_path / ".canvas_diff_temp"
    temp_dir.mkdir()
    # Named the way check_all_drift names them: path separators flattened, so it
    # has no NN_ prefix and would otherwise be reported as unsyncable.
    (temp_dir / "canvas__01_Intro__01_Welcome.qmd").write_text(
        '---\ntitle: "Welcome"\ncanvas:\n  type: page\n---\n\nFrom Canvas.\n', encoding="utf-8"
    )

    reports = validate_path(str(tmp_path))
    seen = [os.path.basename(r.path) for r in reports]
    assert "canvas__01_Intro__01_Welcome.qmd" not in seen
    assert "01_Welcome.qmd" in seen


# --- Cross-references -------------------------------------------------------

def _single(tmp_path, body, images=()):
    """Validate one page with the given body; images listed exist on disk."""
    for name in images:
        _write(tmp_path, f"01_Mod/{name}", "")
    path = _write(tmp_path, "01_Mod/01_Page.qmd", _page(body))
    return validate_file(path, content_root=str(tmp_path))


def _xref_errors(report):
    return [i.message for i in report.errors
            if "cross-reference" in i.message or "not alone" in i.message]


class TestCrossRefs:

    def test_reference_with_a_target_is_clean(self, tmp_path):
        r = _single(tmp_path, "See @fig-a.\n\n![Alpha](a.png){#fig-a}\n", images=["a.png"])
        assert _xref_errors(r) == []

    def test_reference_without_a_target_is_an_error(self, tmp_path):
        r = _single(tmp_path, "See @fig-missing below.\n")
        msgs = _xref_errors(r)
        assert len(msgs) == 1
        assert "@fig-missing" in msgs[0] and "?@fig-missing" in msgs[0]

    def test_same_missing_label_is_reported_once(self, tmp_path):
        r = _single(tmp_path, "See @fig-x and again @fig-x.\n")
        assert len(_xref_errors(r)) == 1

    def test_stacked_images_are_not_figures(self, tmp_path):
        # The Lab 1 shape: three images on adjacent lines. None becomes a
        # float, so every reference to them comes out as '?@fig-...'.
        body = ("See @fig-a, @fig-b and @fig-c.\n\n"
                "![A](a.png){#fig-a}\n"
                "![B](b.png){#fig-b}\n"
                "![C](c.png){#fig-c}\n")
        r = _single(tmp_path, body, images=["a.png", "b.png", "c.png"])
        msgs = _xref_errors(r)
        assert len(msgs) == 3
        assert all("not alone in its paragraph" in m for m in msgs)
        # Line numbers count from the top of the file, frontmatter included.
        assert "line 9: figure fig-a" in msgs[0]

    def test_images_between_blank_lines_are_clean(self, tmp_path):
        body = ("See @fig-a and @fig-b.\n\n"
                "![A](a.png){#fig-a}\n\n"
                "![B](b.png){#fig-b}\n")
        r = _single(tmp_path, body, images=["a.png", "b.png"])
        assert _xref_errors(r) == []

    def test_text_on_the_image_line_is_flagged(self, tmp_path):
        body = "See @fig-a.\n\n![A](a.png){#fig-a} as shown\n"
        r = _single(tmp_path, body, images=["a.png"])
        assert len(_xref_errors(r)) == 1

    def test_subfigure_div_may_stack_images(self, tmp_path):
        body = ("See @fig-panel, @fig-l and @fig-r.\n\n"
                "::: {#fig-panel layout-ncol=2}\n"
                "![Left](l.png){#fig-l}\n"
                "![Right](r.png){#fig-r}\n\n"
                "Two views\n"
                ":::\n")
        r = _single(tmp_path, body, images=["l.png", "r.png"])
        assert _xref_errors(r) == []

    def test_cell_label_defines_a_figure(self, tmp_path):
        body = ("See @fig-plot.\n\n"
                "```{python}\n#| label: fig-plot\n#| fig-cap: A plot\nplot()\n```\n")
        r = _single(tmp_path, body)
        assert _xref_errors(r) == []

    def test_equation_and_section_labels_resolve(self, tmp_path):
        body = ("## Theory {#sec-theory}\n\n"
                "$$\n\\sigma = F/A\n$$ {#eq-stress}\n\n"
                "@eq-stress is derived in @sec-theory.\n")
        r = _single(tmp_path, body)
        assert _xref_errors(r) == []

    def test_capitalised_prefix_and_citation_syntax_resolve(self, tmp_path):
        body = ("@Fig-a at the start, then [@fig-a; -@fig-b], then @fig-b.\n\n"
                "![A](a.png){#fig-a}\n\n"
                "![B](b.png){#fig-b}\n")
        r = _single(tmp_path, body, images=["a.png", "b.png"])
        assert _xref_errors(r) == []

    def test_references_in_code_and_comments_are_ignored(self, tmp_path):
        body = ("Write `@fig-x` to reference a figure.\n\n"
                "```\nSee @fig-y\n```\n\n"
                "<!-- @fig-z is discussed later -->\n")
        r = _single(tmp_path, body)
        assert _xref_errors(r) == []

    def test_email_addresses_are_not_references(self, tmp_path):
        r = _single(tmp_path, "Mail lab@fig-dept.example.\n")
        assert _xref_errors(r) == []


# --- Table styling (#47) ------------------------------------------------------

def _table_warnings(report):
    return [i.message for i in report.warnings
            if "cqs-table" in i.message or "table setting" in i.message]


WRAPPED_TABLE = """::: {{.cqs-table {attrs}}}

| A | B |
|---|---|
| 1 | 2 |

: {{.striped}}

:::
"""


class TestTableWrappers:

    def test_a_wrapper_around_a_table_is_clean(self, tmp_path):
        r = _single(tmp_path, WRAPPED_TABLE.format(
            attrs='stripe="#eef3f8" border="#999" header-bg="rgb(0, 56, 101)" header-fg="white"'))
        assert _table_warnings(r) == []

    def test_a_wrapper_with_no_table_does_nothing(self, tmp_path):
        r = _single(tmp_path, '::: {.cqs-table stripe="#eef3f8"}\nJust text.\n:::\n')
        assert _table_warnings(r) == [
            "line 7: this .cqs-table wrapper has no table inside, so it does nothing."]

    def test_an_unknown_setting_is_named_with_the_real_ones(self, tmp_path):
        r = _single(tmp_path, WRAPPED_TABLE.format(attrs='strip="#eef3f8"'))
        msgs = _table_warnings(r)
        assert len(msgs) == 1
        assert "strip= is not a table setting" in msgs[0]
        assert "stripe, border, header-bg, header-fg" in msgs[0]

    def test_a_value_that_is_not_a_colour_is_reported(self, tmp_path):
        r = _single(tmp_path, WRAPPED_TABLE.format(attrs='border="1px solid"'))
        assert _table_warnings(r) == [
            "line 7: .cqs-table border=: '1px solid' is not a colour such as #003865, "
            "rgb(0, 56, 101) or white; the sync ignores it."]

    def test_a_brand_colour_from_branding_css_is_accepted(self, tmp_path):
        (tmp_path / "config.toml").write_text('[branding]\ncss = "branding.css"\n', encoding="utf-8")
        (tmp_path / "branding.css").write_text(":root { --brand-heading: #003865; }", encoding="utf-8")
        r = _single(tmp_path, WRAPPED_TABLE.format(attrs='header-bg="var(--brand-heading)"'))
        assert _table_warnings(r) == []

    def test_a_table_in_a_nested_div_counts(self, tmp_path):
        body = ('::: {.cqs-table stripe="#eef3f8"}\n'
                '::: {.column-margin}\n\n| A |\n|---|\n| 1 |\n\n:::\n:::\n')
        assert _table_warnings(_single(tmp_path, body)) == []

    def test_ordinary_divs_and_code_are_not_wrappers(self, tmp_path):
        body = ("::: {.callout-note}\nNo table here.\n:::\n\n"
                "```\n::: {.cqs-table strip=\"x\"}\n:::\n```\n")
        assert _table_warnings(_single(tmp_path, body)) == []


class TestTableSettingsInTheCourse:

    def _course(self, tmp_path, config, css=""):
        (tmp_path / "config.toml").write_text(
            '[branding]\ncss = "branding.css"\n' + config, encoding="utf-8")
        (tmp_path / "branding.css").write_text(css, encoding="utf-8")
        _write(tmp_path, "01_Mod/01_Page.qmd", _page("Text."))

    def test_settings_the_sync_cannot_use_are_reported_once_per_file(self, tmp_path):
        self._course(tmp_path, '[tables]\nstyle = ["stripes"]\n',
                     ":root { --table-strip: #eee; }")
        reports = {os.path.basename(r.path): r for r in validate_path(str(tmp_path))
                   if r.kind == "table styling"}
        assert set(reports) == {"config.toml", "branding.css"}
        assert "'stripes' is not an option" in _messages(reports["config.toml"])
        assert "--table-strip is not a table setting" in _messages(reports["branding.css"])
        assert all(i.level == "WARN" for r in reports.values() for i in r.issues)

    def test_good_settings_report_nothing(self, tmp_path):
        self._course(tmp_path, '[tables]\nstyle = ["striped", "hover"]\n',
                     ":root { --table-stripe: #eef3f8; }\n.schema { --table-border: #999; }")
        assert not [r for r in validate_path(str(tmp_path)) if r.kind == "table styling"]


# --- Module settings and completion requirements (#64) -------------------------

def _course(tmp_path, files, modules=("Exam",)):
    """An order-file course: _modules.yml listing ``modules``, plus ``files``."""
    (tmp_path / "config.toml").write_text("course_id = 1\n", encoding="utf-8")
    (tmp_path / "_modules.yml").write_text("".join(f"- {m}\n" for m in modules), encoding="utf-8")
    for rel, text in files.items():
        _write(tmp_path, rel, text)
    return str(tmp_path)


def _report_for(reports, name):
    return [r for r in reports if os.path.basename(r.path) == name]


_QUIZ = "---\ncanvas:\n  type: new_quiz\n  completion_requirement: must_submit\n---\n"
_PAGE = "---\ntitle: Kvitto\ncanvas:\n  type: page\n---\n"


class TestCompletionRequirement:

    def test_valid_requirement_passes(self, tmp_path):
        root = _course(tmp_path, {"Exam/quiz.qmd": _QUIZ})
        report = validate_file(os.path.join(root, "Exam", "quiz.qmd"), root)
        assert "completion_requirement" not in _messages(report)   # (it has no questions, which is another matter)

    def test_invalid_value_is_an_error(self, tmp_path):
        root = _course(tmp_path, {"Exam/p.qmd": "---\ncanvas:\n  type: page\n  completion_requirement: must_read\n---\n"})
        report = validate_file(os.path.join(root, "Exam", "p.qmd"), root)
        assert "completion_requirement" in _errors(report)

    def test_type_canvas_does_not_offer_is_a_warning(self, tmp_path):
        root = _course(tmp_path, {"Exam/p.qmd": "---\ncanvas:\n  type: page\n  completion_requirement: must_submit\n---\n"})
        report = validate_file(os.path.join(root, "Exam", "p.qmd"), root)
        assert report.errors == [] and "offers no 'must_submit' for a page" in _messages(report)

    def test_subheader_cannot_have_one(self, tmp_path):
        root = _course(tmp_path, {"Exam/h.qmd": "---\ncanvas:\n  type: subheader\n  completion_requirement: must_view\n---\n"})
        report = validate_file(os.path.join(root, "Exam", "h.qmd"), root)
        assert "unknown setting" in _messages(report)

    def test_root_item_has_no_module_to_live_in(self, tmp_path):
        root = _course(tmp_path, {"Start.qmd": "---\ncanvas:\n  type: page\n  completion_requirement: must_view\n---\n"},
                       modules=("Start.qmd",))
        report = validate_file(os.path.join(root, "Start.qmd"), root)
        assert "outside any module" in _messages(report)

    def test_none_is_accepted_anywhere(self, tmp_path):
        root = _course(tmp_path, {"Exam/p.qmd": "---\ncanvas:\n  type: page\n  completion_requirement: none\n---\n"})
        assert validate_file(os.path.join(root, "Exam", "p.qmd"), root).issues == []


class TestModuleSettingsCheck:

    def test_sequential_order_with_a_requirement_is_clean(self, tmp_path):
        root = _course(tmp_path, {"Exam/_module.yml": "require_sequential_progress: true\n",
                                  "Exam/quiz.qmd": _QUIZ, "Exam/kvitto.qmd": _PAGE})
        assert _report_for(validate_path(root), "_module.yml") == []

    def test_sequential_order_without_requirements_warns(self, tmp_path):
        root = _course(tmp_path, {"Exam/_module.yml": "require_sequential_progress: true\n",
                                  "Exam/kvitto.qmd": _PAGE})
        report, = _report_for(validate_path(root), "_module.yml")
        assert "nothing to put in order" in _messages(report)

    def test_requirement_from_the_module_file_counts(self, tmp_path):
        root = _course(tmp_path, {"Exam/_module.yml": "require_sequential_progress: true\n"
                                                      "completion_requirements:\n  kvitto.qmd: must_view\n",
                                  "Exam/kvitto.qmd": _PAGE})
        assert _report_for(validate_path(root), "_module.yml") == []

    def test_unknown_key_and_bad_value(self, tmp_path):
        root = _course(tmp_path, {"Exam/_module.yml": "sequential: true\nrequire_sequential_progress: 1\n",
                                  "Exam/quiz.qmd": _QUIZ})
        report, = _report_for(validate_path(root), "_module.yml")
        assert "'sequential' is not a module setting" in _messages(report)
        assert "expected true/false" in _errors(report)

    def test_names_a_file_not_in_the_module(self, tmp_path):
        root = _course(tmp_path, {"Exam/_module.yml": "completion_requirements:\n  gone.pdf: must_view\n",
                                  "Exam/quiz.qmd": _QUIZ})
        report, = _report_for(validate_path(root), "_module.yml")
        assert "'gone.pdf' is not an item of this module" in _messages(report)

    def test_declared_twice(self, tmp_path):
        root = _course(tmp_path, {"Exam/_module.yml": "completion_requirements:\n  quiz.qmd: must_view\n",
                                  "Exam/quiz.qmd": _QUIZ})
        report, = _report_for(validate_path(root), "_module.yml")
        assert "which wins" in _messages(report)

    def test_requirement_a_file_cannot_have(self, tmp_path):
        root = _course(tmp_path, {"Exam/_module.yml": "completion_requirements:\n  plan.pdf: must_submit\n",
                                  "Exam/_order.yml": "- plan.pdf\n", "Exam/plan.pdf": "%PDF"})
        report, = _report_for(validate_path(root), "_module.yml")
        assert "offers no 'must_submit' for a file" in _messages(report)

    def test_module_file_at_the_root(self, tmp_path):
        root = _course(tmp_path, {"_module.yml": "require_sequential_progress: true\n", "Exam/quiz.qmd": _QUIZ})
        report, = _report_for(validate_path(root), "_module.yml")
        assert "belongs inside a module folder" in _messages(report)

    def test_module_list_inside_a_module_folder(self, tmp_path):
        root = _course(tmp_path, {"Exam/_modules.yml": "require_sequential_progress: true\n",
                                  "Exam/quiz.qmd": _QUIZ})
        report, = _report_for(validate_path(root), "_modules.yml")
        assert "only means something at the course root" in _messages(report)

    def test_module_file_is_never_an_item(self, tmp_path):
        root = _course(tmp_path, {"Exam/_module.yml": "require_sequential_progress: true\n",
                                  "Exam/quiz.qmd": _QUIZ})
        from handlers.course_layout import load_layout
        assert load_layout(root).module("Exam").items == ["quiz.qmd"]
