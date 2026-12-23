"""Exam sittings: the exam: block, the sitting's shape, seb:quit (#68)."""

import json
import plistlib
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
import yaml

from handlers.content_utils import load_sync_map, process_content, save_sync_map
from handlers.course_layout import load_layout
from handlers.exam_sitting import (ExamError, course_sitting_problems, find_sitting,
                                   find_sittings, parse_exam_block, quit_url,
                                   sitting_problems)
from handlers.module_settings import load_module_settings
from handlers.module_structure import _current_fingerprint, _local_changed
from handlers.page_handler import PageHandler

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
                                            "quit_password": "kolv42", "seb_file": "x.seb",
                                            "also_allow": ["../F.qmd"], "computers": "loan",
                                            "state": "closed"})
        assert problems == []
        assert block.kind == "re-exam" and block.closed and block.also_allow == ["../F.qmd"]
        assert (block.quit_password, block.computers) == ("kolv42", "loan")

    @pytest.mark.parametrize("written, read", [(None, None), ("", ""), (4711, "4711"), (" kolv42 ", "kolv42")])
    def test_no_quit_password_yet_is_not_the_same_as_none_wanted(self, written, read):
        block, problems = parse_exam_block({"quit_token": "abc123", "quit_password": written})
        assert (block.quit_password, problems) == (read, [])

    def test_what_the_cover_sheet_needs(self):
        """Text or numbers, as the teacher writes them. Empty until they are known."""
        block, problems = parse_exam_block({"quit_token": "abc123", "room": " E2 401 ", "students": 14,
                                            "extended_time": None, "pass_points": "32,5", "credits": 4.5})
        assert [block.cover[k] for k in ("room", "students", "extended_time", "pass_points")] == ["E2 401", "14", "", "32,5"]
        assert block.cover["credits"] == "4.5"
        assert problems == []

    def test_people_of_its_own(self):
        """Empty: the ones in config.toml."""
        block, problems = parse_exam_block({"quit_token": "abc123", "examiner": " Bo Ek ", "contact": None,
                                            "contact_phone": "070-174 06 06"})
        assert (block.examiner, block.contact, block.contact_phone, problems) == ("Bo Ek", "", "070-174 06 06", [])

    @pytest.mark.parametrize("value, fragment", [
        ({"quit_token": "abc123", "kind": "final"}, "kind"),
        ({"quit_token": "AB C"}, "quit_token"),
        ({}, "quit_token is missing"),
        ({"quit_token": "abc123", "seb_file": "files/x.seb"}, "seb_file"),
        ({"quit_token": "abc123", "also_allow": [1]}, "also_allow"),
        ({"quit_token": "abc123", "quit_password": False}, "quit_password"),
        ({"quit_token": "abc123", "computers": "borrowed"}, "own or loan or both"),
        ({"quit_token": "abc123", "room": ["E2 401"]}, "room: expected text or a number"),
        ({"quit_token": "abc123", "extended_time": False}, "extended_time"),
        ({"quit_token": "abc123", "credits": ["4 hp"]}, "credits: expected text or a number"),
        ({"quit_token": "abc123", "pass_points": "80 %"}, "pass_points: expected a number such as 32"),
        # What YAML makes of 0701740605 without quotes: another number than the one written.
        ({"quit_token": "abc123", "contact_phone": yaml.safe_load("0701740605")},
         'contact_phone: expected a phone number such as "070-174 06 05", in quotes'),
        ({"quit_token": "abc123", "examiner": ["Bo Ek"]}, 'examiner: expected a name such as "Anna Berg"'),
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

    def _seb(self, d, quiz_id, token="k7f3q9xa", more=()):
        data = {"quitURL": f"https://x/courses/1/pages/seb-quit-{token}",
                "URLFilterRules": [{"action": 1, "active": True, "regex": False, "expression": rule}
                                   for rule in (f"x/courses/1/assignments/{quiz_id}", *more)]}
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

    def test_a_quiz_allowed_after_the_seb_file_was_made(self, tmp_path):
        """The file is made at the first sync, so what the teacher adds later is not in it."""
        d = _course(tmp_path, block=EXAM_BLOCK.replace("  state:", '  also_allow: ["../Formelquiz.qmd"]\n  state:'))
        (tmp_path / "Formelquiz.qmd").write_text(QUIZ, encoding="utf-8")
        self._seb(d, 900)
        sync_map = {f"{SITTING}/tentaquiz.qmd": {"id": 900}}
        assert _problems(tmp_path, sync_map) == {}                  # cqs exam seb says it is not synced
        sync_map["Formelquiz.qmd"] = {"id": 901}
        message, = _messages(_problems(tmp_path, sync_map)[f"{SITTING}/_module.yml"], "error")
        assert "does not let through ../Formelquiz.qmd" in message and "Make the file again" in message
        self._seb(d, 900, more=["x/courses/1/assignments/901"])
        assert _problems(tmp_path, sync_map) == {}

    def test_a_login_host_added_after_the_seb_file_was_made(self, tmp_path):
        """The first file is often made before login_hosts is set: cqs exam seb warns about it."""
        d = _course(tmp_path)
        (tmp_path / "config.toml").write_text('course_id = 1\n[seb]\nlogin_hosts = ["Login.example.com"]\n',
                                              encoding="utf-8")
        self._seb(d, 900)
        sync_map = {f"{SITTING}/tentaquiz.qmd": {"id": 900}}
        message, = _messages(_problems(tmp_path, sync_map)[f"{SITTING}/_module.yml"], "error")
        assert "does not let through Login.example.com" in message
        self._seb(d, 900, more=["login.example.com"])
        assert _problems(tmp_path, sync_map) == {}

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


class TestTheTotalPoints:
    """Canvas shows ``points`` in the quiz file as the exam's total, and adds nothing up itself. The
    number is the teacher's: the sync sends it as it is, and cqs check says when it looks wrong."""

    def _found(self, root, points, *worth, block=EXAM_BLOCK, state="open", extra=""):
        """What cqs check says of an exam's quiz: with this total, and questions worth this."""
        from validate_content import validate_file
        quiz = QUIZ.replace("  allowed_attempts", ("" if points is None else f"  points: {points}\n") + extra
                            + "  allowed_attempts")
        for i, points_possible in enumerate(worth):
            says = "" if points_possible is None else f' points_possible="{points_possible}"'
            quiz += f'\n:::: {{.question name="Q{i}"{says}}}\nT\n\n- [x] Ja\n- [ ] Nej\n::::\n'
        d = _course(root, quiz=quiz, block=block, state=state)
        return [(i.level, i.message) for i in validate_file(str(d / "tentaquiz.qmd"), str(root)).issues]

    @pytest.mark.parametrize("points, worth, says", [
        (None, (1, 2), "no points line under canvas:, so the sync gives Canvas no total for it. "
                       "The questions add up to 3: write points: 3 there"),
        ("", (1, 2), "write points: 3 there"),
        (None, (None, "0.5"), "write points: 1.5 there"),
        (None, (0, 0), "All its questions are worth 0: give them their points, write the total there"),
        (0, (1, 2), "Canvas gets points: 0 as this exam's total, but the questions add up to 3."),
        (40, (20, "19.5"), "Canvas gets points: 40 as this exam's total, but the questions add up to 39.5."),
        (40, (0, 0), "but the questions add up to 0."),
        (1234, (1234, "0.567"), "but the questions add up to 1234.567."),
    ])
    def test_a_total_that_is_missing_or_another_is_a_warning(self, tmp_path, points, worth, says):
        (level, message), = self._found(tmp_path, points, *worth)
        assert level == "WARN" and says in message and message.endswith(", then sync."), message

    @pytest.mark.parametrize("points, worth", [
        (3, (1, 2)), ("3.0", (1, 2)), (0.3, ("0.1", "0.1", "0.1")), (1234.567, (1234, "0.567")), (0, (0, 0))])
    def test_the_same_total_is_no_problem(self, tmp_path, points, worth):
        assert self._found(tmp_path, points, *worth) == []

    @pytest.mark.parametrize("kind, state, warned", [
        ("exam", "open", True), ("re-exam", "open", True), ("dry-run", "open", False), ("exam", "closed", False)])
    @pytest.mark.parametrize("points", [None, 0])
    def test_only_in_a_real_exam_that_is_not_over(self, tmp_path, points, kind, state, warned):
        """A dry run is worth 0 on purpose, whatever its questions are worth."""
        block = EXAM_BLOCK.replace("kind: exam", f"kind: {kind}")
        assert bool(self._found(tmp_path, points, 1, 2, block=block, state=state)) is warned

    def test_a_quiz_that_is_no_exam_is_left_alone(self, tmp_path):
        assert self._found(tmp_path, None, 1, 2, block="# state: {state}\n") == []

    def test_a_classic_quiz_gets_its_total_from_its_questions(self, tmp_path, monkeypatch):
        monkeypatch.setitem(globals(), "QUIZ", '---\ncanvas:\n  type: quiz\n  title: "Q"\n  allowed_attempts: 1\n---\n')
        assert self._found(tmp_path, None, 1, 2) == []

    @pytest.mark.parametrize("points, worth, extra, says", [
        (3, (1, "0,5"), "", "got '0,5'"),
        ('"ten"', (1, 2), "", "canvas.points: expected a number"),
        ("true", (1, 2), "", "canvas.points: expected a number"),
        (None, (), "", "no questions"),
        (None, (1, 2), "  hide_in_gradebook: true\n", "total 3 points"),
    ])
    def test_a_mistake_that_is_said_already_is_said_once(self, tmp_path, points, worth, extra, says):
        (level, message), = self._found(tmp_path, points, *worth, extra=extra)
        assert level == "ERROR" and says in message

    def test_a_hidden_exam_needs_no_total(self, tmp_path):
        assert self._found(tmp_path, None, 0, 0, extra="  hide_in_gradebook: true\n") == []

    def test_a_quiz_in_json(self, tmp_path):
        from validate_content import validate_file
        d = _course(tmp_path)
        answers = [{"answer_text": "Ja", "answer_weight": 100}, {"answer_text": "Nej", "answer_weight": 0}]
        quiz = {"canvas": {"quiz_engine": "new", "title": "Q"}, "questions": [
            {"question_name": "A", "question_text": "T", "answers": answers, "points_possible": 2},
            {"question_name": "B", "question_text": "T", "answers": answers}]}
        for points, found in ((None, ["write points: 3"]), (2, ["add up to 3"]), (3, [])):
            if points is not None:
                quiz["canvas"]["points"] = points
            (d / "tentaquiz.json").write_text(json.dumps(quiz), encoding="utf-8")
            issues = validate_file(str(d / "tentaquiz.json"), str(tmp_path)).issues
            assert len(issues) == len(found) and all(f in i.message for f, i in zip(found, issues))


class TestANewTitle:
    """Canvas makes a page's address from its title. When a page of a sitting gets a new
    one, the start page's link to it leads to the old address, which SEB blocks. The source
    of the start page is the same, so the sync would not send it again by itself."""

    @pytest.fixture
    def synced(self, tmp_path):
        d = _course(tmp_path, start_body=f"[Kvittot]({SITTING}/kvitto.qmd)")
        (d / "seb_start.qmd").write_text(_page("SEB-start", "[Jag har lämnat in](kvitto.qmd)"), encoding="utf-8")
        (d / "formler.qmd").write_text(_page("Formler", "Här finns ingen länk."), encoding="utf-8")
        files = ["Start.qmd", *(f"{SITTING}/{n}" for n in ("seb_start.qmd", "kvitto.qmd", "formler.qmd"))]
        save_sync_map(str(tmp_path), {f: {"id": i, "source_hash": _current_fingerprint(str(tmp_path / f), str(tmp_path))}
                                      for i, f in enumerate(files, 11)})
        return tmp_path

    def _sync(self, root, rel, address):
        """Sync ``rel`` after an edit; Canvas then says its address is ``address``."""
        with open(root / rel, "a", encoding="utf-8") as f:
            f.write("\nMer text.\n")
        page = MagicMock(page_id=load_sync_map(str(root))[rel]["id"], url="before", title="x", body="<p>x</p>",
                         updated_at="2026-12-22T09:00:00Z")
        page.edit.side_effect = lambda **sent: setattr(page, "url", address)
        course = MagicMock()
        course.get_page.return_value = page
        with patch("handlers.page_handler.process_content", side_effect=lambda text, *a, **k: text), \
                patch.object(PageHandler, "render_quarto_document", return_value="<p>x</p>"):
            PageHandler().sync(str(root / rel), course, module=None, content_root=str(root))
        assert page.edit.called

    def _to_sync(self, root):
        return [rel for rel, entry in load_sync_map(str(root)).items() if _local_changed(str(root), rel, entry)]

    def test_the_page_that_links_it_is_sent_again(self, synced):
        self._sync(synced, f"{SITTING}/kvitto.qmd", "after")
        assert self._to_sync(synced) == [f"{SITTING}/seb_start.qmd"]

    def test_the_same_title_is_the_same_address(self, synced):
        self._sync(synced, f"{SITTING}/kvitto.qmd", "before")
        assert self._to_sync(synced) == []

    def test_outside_a_sitting_nothing_changes(self, synced):
        (synced / "Meny.qmd").write_text(_page("Meny", "[Start](Start.qmd)"), encoding="utf-8")
        sync_map = load_sync_map(str(synced))
        sync_map["Meny.qmd"] = {"id": 20, "source_hash": _current_fingerprint(str(synced / "Meny.qmd"), str(synced))}
        save_sync_map(str(synced), sync_map)
        self._sync(synced, "Start.qmd", "after")
        assert self._to_sync(synced) == []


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
