"""Exam sittings: the exam: block, the sitting's shape, seb:quit (#68)."""

import plistlib
from types import SimpleNamespace

import pytest

from handlers.content_utils import process_content
from handlers.course_layout import load_layout
from handlers.exam_sitting import (ExamError, course_sitting_problems, find_sitting,
                                   find_sittings, parse_exam_block, quit_url,
                                   sitting_problems)
from handlers.module_settings import load_module_settings

SITTING = "Tentamen 2027-01-15"
EXAM_BLOCK = ("require_sequential_progress: true\n"
              "exam:\n  kind: exam\n  quit_token: k7f3q9xa\n"
              "  seb_file: GM-Tentamen.seb\n  state: {state}\n")
QUIZ = ('---\ncanvas:\n  type: new_quiz\n  title: "Tentamen"\n  allowed_attempts: 1\n'
        '  time_limit: 14400\n  unlock_at: "2027-01-15T08:00"\n  lock_at: "2027-01-15T12:00"\n'
        '  completion_requirement: must_submit\n---\n')


def _page(title, body=""):
    return f'---\ntitle: "{title}"\ncanvas:\n  type: page\n---\n\n{body}\n'


def _course(root, *, state="open", order=("seb_start.qmd", "tentaquiz.qmd", "kvitto.qmd"),
            quiz=QUIZ, block=EXAM_BLOCK, start_body="", listed=True):
    (root / "config.toml").write_text('course_id = 1\n', encoding="utf-8")
    entries = ["Start.qmd"] + ([SITTING] if listed else [f"{SITTING}/tentaquiz.qmd"])
    (root / "_modules.yml").write_text("".join(f'- "{e}"\n' for e in entries), encoding="utf-8")
    (root / "Start.qmd").write_text(_page("Start", start_body), encoding="utf-8")
    d = root / SITTING
    d.mkdir()
    (d / "_module.yml").write_text(block.format(state=state), encoding="utf-8")
    (d / "_order.yml").write_text("".join(f"- {f}\n" for f in order), encoding="utf-8")
    (d / "seb_start.qmd").write_text(_page("SEB-start", "[Öppna tentan](tentaquiz.qmd)"), encoding="utf-8")
    (d / "tentaquiz.qmd").write_text(quiz, encoding="utf-8")
    (d / "kvitto.qmd").write_text(_page("Inlämnad", "[Avsluta SEB](seb:quit)"), encoding="utf-8")
    return d


def _problems(root, sync_map=None):
    return course_sitting_problems(str(root), load_layout(str(root)), sync_map)


def _messages(problems, level=None):
    return [m for lv, m in problems if level in (None, lv)]


class TestExamBlock:

    def test_a_full_block(self):
        block, problems = parse_exam_block({"kind": "re-exam", "quit_token": "abc123xyz",
                                            "seb_file": "x.seb", "also_allow": ["../F.qmd"],
                                            "state": "closed"})
        assert problems == []
        assert block.kind == "re-exam" and block.closed and block.also_allow == ["../F.qmd"]

    @pytest.mark.parametrize("value, fragment", [
        ({"quit_token": "abc123", "kind": "final"}, "kind"),
        ({"quit_token": "AB C"}, "quit_token"),
        ({}, "quit_token is missing"),
        ({"quit_token": "abc123", "seb_file": "files/x.seb"}, "seb_file"),
        ({"quit_token": "abc123", "also_allow": [1]}, "also_allow"),
    ])
    def test_bad_values_are_errors(self, value, fragment):
        _, problems = parse_exam_block(value)
        assert any(lv == "error" and fragment in m for lv, m in problems), problems

    def test_an_unknown_key_is_a_warning(self):
        _, problems = parse_exam_block({"quit_token": "abc123", "password": "x"})
        assert problems == [("warning", "exam: 'password' is not an exam setting and is ignored.")]

    def test_module_settings_carry_it(self, tmp_path):
        (tmp_path / "_module.yml").write_text("exam:\n  quit_token: abc123\n", encoding="utf-8")
        settings = load_module_settings(str(tmp_path))
        assert settings.exam.quit_token == "abc123" and settings.problems == []

    def test_quit_url(self):
        assert (quit_url("https://ju.instructure.com/", 19147, "k7f3q9xa")
                == "https://ju.instructure.com/courses/19147/pages/seb-quit-k7f3q9xa")


class TestFinding:

    def test_roles_come_from_the_shape(self, tmp_path):
        _course(tmp_path)
        s = find_sitting(str(tmp_path), SITTING)
        assert (s.start_page, s.quiz, s.receipt_page) == ("seb_start.qmd", "tentaquiz.qmd", "kvitto.qmd")

    def test_by_prefix_and_by_default(self, tmp_path):
        _course(tmp_path)
        assert find_sitting(str(tmp_path), "tentamen").dir == SITTING
        assert find_sitting(str(tmp_path)).dir == SITTING

    def test_no_such_sitting(self, tmp_path):
        _course(tmp_path)
        with pytest.raises(ExamError, match="no sitting called"):
            find_sitting(str(tmp_path), "Omtenta")

    def test_a_closed_sitting_is_found_outside_the_modules(self, tmp_path):
        _course(tmp_path, state="closed", listed=False)
        s, = find_sittings(str(tmp_path))
        assert s.exam.closed and not s.is_module and s.quiz == "tentaquiz.qmd"


class TestChecks:

    def test_a_correct_sitting_has_no_problems(self, tmp_path):
        _course(tmp_path)
        assert _problems(tmp_path) == {}

    def test_sequential_order_is_required(self, tmp_path):
        _course(tmp_path, block=EXAM_BLOCK.replace("require_sequential_progress: true\n", ""))
        msgs = _messages(_problems(tmp_path)[f"{SITTING}/_module.yml"], "error")
        assert any("require_sequential_progress" in m for m in msgs)

    def test_receipt_before_the_quiz(self, tmp_path):
        _course(tmp_path, order=("seb_start.qmd", "kvitto.qmd", "tentaquiz.qmd"))
        msgs = _messages(_problems(tmp_path)[f"{SITTING}/_module.yml"], "error")
        assert any("comes before the quiz" in m for m in msgs)

    def test_quiz_must_declare_must_submit(self, tmp_path):
        _course(tmp_path, quiz=QUIZ.replace("  completion_requirement: must_submit\n", ""))
        msgs = _messages(_problems(tmp_path)[f"{SITTING}/_module.yml"], "error")
        assert any("must_submit" in m for m in msgs)

    def test_start_page_must_come_first(self, tmp_path):
        _course(tmp_path, order=("tentaquiz.qmd", "seb_start.qmd", "kvitto.qmd"))
        msgs = _messages(_problems(tmp_path)[f"{SITTING}/_module.yml"], "error")
        assert any("must be the start page" in m for m in msgs)

    def test_missing_quiz_settings_are_warnings(self, tmp_path):
        _course(tmp_path, quiz='---\ncanvas:\n  type: new_quiz\n  completion_requirement: must_submit\n---\n')
        msgs = _messages(_problems(tmp_path)[f"{SITTING}/_module.yml"], "warning")
        assert any("allowed_attempts: 1" in m for m in msgs)
        assert any("time_limit, unlock_at, lock_at" in m for m in msgs)

    def test_seb_quit_elsewhere_is_an_error(self, tmp_path):
        _course(tmp_path, start_body="[Avsluta](seb:quit)")
        msgs = _messages(_problems(tmp_path)["Start.qmd"], "error")
        assert any("way out of SEB" in m for m in msgs)

    def test_a_synced_quiz_needs_its_seb_file(self, tmp_path):
        _course(tmp_path)
        sync_map = {f"{SITTING}/tentaquiz.qmd": {"id": 900}}
        msgs = _messages(_problems(tmp_path, sync_map)[f"{SITTING}/_module.yml"], "warning")
        assert any("cqs exam seb" in m for m in msgs)

    def _seb(self, d, quiz_id, token="k7f3q9xa"):
        data = {"quitURL": f"https://x/courses/1/pages/seb-quit-{token}",
                "URLFilterRules": [{"action": 1, "active": True, "regex": False,
                                    "expression": f"x/courses/1/assignments/{quiz_id}"}]}
        (d / "GM-Tentamen.seb").write_bytes(plistlib.dumps(data))

    def test_a_matching_seb_file(self, tmp_path):
        d = _course(tmp_path)
        self._seb(d, 900)
        assert _problems(tmp_path, {f"{SITTING}/tentaquiz.qmd": {"id": 900}}) == {}

    def test_a_seb_file_for_another_quiz(self, tmp_path):
        d = _course(tmp_path)
        self._seb(d, 899)
        msgs = _messages(_problems(tmp_path, {f"{SITTING}/tentaquiz.qmd": {"id": 900}})
                         [f"{SITTING}/_module.yml"], "error")
        assert any("lets another quiz through" in m for m in msgs)

    def test_a_seb_file_with_another_quit_url(self, tmp_path):
        d = _course(tmp_path)
        self._seb(d, 900, token="other123")
        msgs = _messages(_problems(tmp_path, {f"{SITTING}/tentaquiz.qmd": {"id": 900}})
                         [f"{SITTING}/_module.yml"], "error")
        assert any("another quit URL" in m for m in msgs)

    def test_a_link_to_a_closed_sittings_seb(self, tmp_path):
        _course(tmp_path, state="closed", listed=False,
                start_body=f"[Tentafilen]({SITTING}/GM-Tentamen.seb)")
        msgs = _messages(_problems(tmp_path)["Start.qmd"], "warning")
        assert any("closed sitting" in m for m in msgs)

    def test_a_closed_sitting_still_listed_as_a_module(self, tmp_path):
        _course(tmp_path, state="closed")
        msgs = _messages(_problems(tmp_path)[f"{SITTING}/_module.yml"], "warning")
        assert any("still lists this folder" in m for m in msgs)

    def test_cqs_check_reports_them(self, tmp_path):
        from validate_content import validate_path
        _course(tmp_path, start_body="[Avsluta](seb:quit)")
        reports = validate_path(str(tmp_path))
        sitting = [r for r in reports if r.kind == "exam sitting"]
        assert sitting and any("way out of SEB" in i.message for r in sitting for i in r.issues)

    def test_seb_quit_outside_a_sitting_folder_in_a_single_file_check(self, tmp_path):
        from validate_content import validate_path
        _course(tmp_path, start_body="[Avsluta](seb:quit)")
        report, = validate_path(str(tmp_path / "Start.qmd"), str(tmp_path))
        assert any("seb:quit works only" in i.message for i in report.issues)

    def test_the_receipt_page_passes_a_single_file_check(self, tmp_path):
        from validate_content import validate_path
        d = _course(tmp_path)
        report, = validate_path(str(d / "kvitto.qmd"), str(tmp_path))
        assert not any("seb:quit" in i.message or "not found" in i.message for i in report.issues)


class TestSyncLink:

    def _course_obj(self):
        return SimpleNamespace(id=19147, _requester=SimpleNamespace(
            original_url="https://ju.instructure.com"))

    def test_seb_quit_becomes_the_sittings_quit_url(self, tmp_path):
        d = _course(tmp_path)
        out = process_content("[Avsluta SEB](seb:quit)", str(d), self._course_obj(), str(tmp_path))
        assert out == "[Avsluta SEB](https://ju.instructure.com/courses/19147/pages/seb-quit-k7f3q9xa)"

    def test_outside_a_sitting_it_is_left_alone(self, tmp_path):
        _course(tmp_path)
        out = process_content("[Avsluta](seb:quit)", str(tmp_path), self._course_obj(), str(tmp_path))
        assert out == "[Avsluta](seb:quit)"
