"""cqs exam delete, with Canvas stood in for (#69)."""

import json
import os
import sys
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from canvasapi.exceptions import Forbidden, ResourceDoesNotExist

from handlers import config
from handlers.content_utils import load_sync_map, save_sync_map
from handlers.exam_sitting import find_sittings
from handlers.seb_link import box_lines, put_box
from tests.unit.test_exam_open_close import _run
from tests.unit.test_exam_sitting import EXAM_BLOCK, SITTING, _course, _page

TEST_STUDENT = 900
DRY_RUN = EXAM_BLOCK.replace("kind: exam", "kind: dry-run")


class _Obj(SimpleNamespace):
    """Something in Canvas. As in canvasapi, only what is not a page has an ``id``."""

    def delete(self):
        if self.key in self.canvas.refuses:
            raise Forbidden("user not authorized to perform that action")
        self.canvas.get(*self.key)
        del self.canvas.there[self.key]
        self.canvas.deleted.append(self.key)

    def get_submissions(self, **options):
        return self.submissions

    def get_module_items(self):
        return self.items


class _Canvas:
    """A course. What a module holds outlives it, and what is deleted is not found."""

    def __init__(self):
        self.there, self.deleted, self.refuses = {}, [], set()

    def add(self, what, number, **fields):
        number_as = {"page": {"page_id": number}}.get(what, {"id": number})
        self.there[what, number] = _Obj(canvas=self, key=(what, number), **number_as, **fields)
        return self.there[what, number]

    def get(self, what, number):
        if (what, int(number)) not in self.there:
            raise ResourceDoesNotExist("Not Found")
        return self.there[what, int(number)]

    def get_page(self, number):
        return self.get("page", number)

    def get_assignment(self, number):
        return self.get("assignment", number)

    def get_file(self, number):
        return self.get("file", number)

    def get_modules(self):
        return [obj for (what, _), obj in self.there.items() if what == "module"]

    def get_users(self, enrollment_type):
        assert enrollment_type == ["student_view"]
        return [SimpleNamespace(id=TEST_STUDENT)]

    def left(self):
        return sorted(self.there)


def _item(kind, title, **fields):
    return SimpleNamespace(type=kind, title=title, **fields)


def _submitted(*users, state="submitted"):
    return [SimpleNamespace(user_id=user, workflow_state=state) for user in users]


def _at(hours):
    return (datetime.now(timezone.utc) + timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")


MODULE, START, SEB_START, QUIZ, RECEIPT, SEB = (
    ("module", 7), ("page", 5), ("page", 11), ("assignment", 22), ("page", 33), ("file", 99))


def _synced(root):
    """The Canvas and the sync map of the sitting that _course writes, after a sync."""
    canvas = _Canvas()
    canvas.add("page", 5, url="start", title="Start")
    canvas.add("page", 11, url="seb-start", title="SEB-start")
    canvas.add("assignment", 22, name="Tentamen", published=False, unlock_at="2027-01-15T07:00:00Z",
               lock_at="2027-01-15T11:00:00Z", has_submitted_submissions=False,
               submissions=_submitted(1, 2, 3, state="unsubmitted"))
    canvas.add("page", 33, url="inlamnad", title="Inlämnad")
    canvas.add("file", 99, display_name="GM-Tentamen.seb")
    canvas.add("module", 7, name=SITTING, items=[
        _item("Page", "SEB-start", page_url="seb-start"), _item("Assignment", "Tentamen", content_id=22),
        _item("Page", "Inlämnad", page_url="inlamnad")])
    save_sync_map(str(root), {
        "Start.qmd": {"id": 5, "canvas_kind": "page"},
        f"{SITTING}/kvitto.qmd": {"id": 33, "canvas_kind": "page"},
        f"{SITTING}/tentaquiz.qmd": {"id": "22", "canvas_kind": "new_quiz"},     # a New Quiz's id is text
        f"{SITTING}/seb_start.qmd": {"id": 11, "canvas_kind": "page"},
        f"{SITTING}/GM-Tentamen.seb": {"id": 99}})
    return canvas


@pytest.fixture
def setup(tmp_path, monkeypatch):
    """A dry run that is synced, with its .seb file in Canvas too: (root, folder, Canvas)."""
    d = _course(tmp_path, block=DRY_RUN)
    (d / "GM-Tentamen.seb").write_bytes(b"<plist/>")
    canvas = _synced(tmp_path)
    from handlers import connection
    monkeypatch.setattr(connection, "connect_course", lambda *args: (canvas, []))
    monkeypatch.setenv("CANVAS_API_TOKEN", "x")
    yield tmp_path, d, canvas
    config.clear_active_course(str(tmp_path))


def _files(root):
    """Every file of the course and what is in it."""
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def _delete(monkeypatch, capsys, root, *options, sitting=SITTING):
    """As the Exams panel runs it: the one JSON object it gets back."""
    code = _run(monkeypatch, root, "delete", sitting, *options, "--json")
    line, = [x for x in capsys.readouterr().out.splitlines() if x.startswith("EXAM_RESULT_JSON:")]
    result = json.loads(line.partition(":")[2])
    assert code == (0 if result["success"] else 2)
    return result


def _exam(root, d, kind="exam"):
    """Make the dry run an exam."""
    text = (d / "_module.yml").read_text(encoding="utf-8")
    (d / "_module.yml").write_text(text.replace("kind: dry-run", f"kind: {kind}"), encoding="utf-8")


def _edit_map(root, change):
    sync_map = load_sync_map(str(root))
    change(sync_map)
    save_sync_map(str(root), sync_map)


class TestDelete:

    def test_all_of_it_and_nothing_else(self, setup, monkeypatch, capsys):
        root, d, canvas = setup
        (root / "_modules.yml").write_text(f'# Min ordning\n- "Start.qmd"\n- "{SITTING}"   # tentan\n- B\n',
                                           encoding="utf-8")
        result = _delete(monkeypatch, capsys, root, "--yes")
        assert result["success"]
        assert canvas.left() == [START]
        assert canvas.deleted[0] == MODULE          # first: students must not meet half an exam
        assert [k for k in load_sync_map(str(root)) if not k.startswith("_")] == ["Start.qmd"]
        assert (root / "_modules.yml").read_text(encoding="utf-8") == '# Min ordning\n- "Start.qmd"\n- B\n'
        # The folder is the panel's to move: Python has no Recycle Bin.
        assert result["folder"] == SITTING and (d / "tentaquiz.qmd").is_file()
        assert (result["pages"], result["used_by"]) == ([], [])

    def test_the_plan_says_what_and_changes_nothing(self, setup, monkeypatch, capsys):
        root, _, canvas = setup
        monkeypatch.setattr("exam._BIN", "Recycle Bin")
        before = _files(root)
        result = _delete(monkeypatch, capsys, root, "--dry-run")
        assert result["success"] and "folder" not in result
        assert result["plan"] == (
            "In Canvas, this is deleted:\n"
            f'  - the module "{SITTING}"\n'
            '  - the page "SEB-start"\n'
            '  - the quiz "Tentamen", which no student has submitted\n'
            '  - the page "Inlämnad"\n'
            '  - the file "GM-Tentamen.seb"\n'
            "\n"
            "On your computer:\n"
            f'  - the folder "{SITTING}" goes to the Recycle Bin, with the 6 files in it\n'
            "  - _modules.yml no longer lists the exam")
        assert canvas.deleted == [] and _files(root) == before

    def test_a_draft_needs_no_canvas(self, setup, monkeypatch, capsys):
        root, _, canvas = setup
        save_sync_map(str(root), {"Start.qmd": {"id": 5}})
        monkeypatch.setattr("handlers.connection.connect_course", lambda *args: pytest.fail("asked Canvas"))
        result = _delete(monkeypatch, capsys, root, "--yes")
        assert result["success"] and result["folder"] == SITTING and canvas.deleted == []
        assert result["plan"].startswith("In Canvas there is nothing of it to delete.\n")
        assert SITTING not in (root / "_modules.yml").read_text(encoding="utf-8")

    def test_takes_the_whole_name(self, setup, monkeypatch, capsys):
        """The same command twice must not find another exam that starts with the same words."""
        root, _, canvas = setup
        result = _delete(monkeypatch, capsys, root, "--yes", sitting=SITTING[:-1])
        assert "whole name" in result["error"] and canvas.deleted == []
        assert _delete(monkeypatch, capsys, root, "--yes", sitting=SITTING.upper() + "/")["success"]

    def test_what_others_use_too_is_kept(self, setup, monkeypatch, capsys):
        """Canvas has one copy of the picture of SEB's home button, for every exam that shows it."""
        root, d, canvas = setup
        for name in ("home.png", "own.png"):
            (d / name).write_bytes(b"png")
        (root / "Tentamen B").mkdir()
        (root / "Tentamen B" / "home.png").write_bytes(b"png")
        canvas.add("file", 70, display_name="home.png")
        canvas.add("file", 71, display_name="own.png")
        _edit_map(root, lambda m: m.update({
            f"{SITTING}/home.png": {"id": 70}, "Tentamen B/home.png": {"id": 70}, f"{SITTING}/own.png": {"id": 71},
            "Raderad/own.png": {"id": 71}}))        # its folder is gone: it needs nothing
        assert _delete(monkeypatch, capsys, root, "--yes")["success"]
        assert canvas.left() == [("file", 70), START]
        assert set(load_sync_map(str(root))) - {"_course_id"} == {"Start.qmd", "Tentamen B/home.png", "Raderad/own.png"}

    def test_a_page_that_has_been_moved_out_of_the_folder(self, setup, monkeypatch, capsys):
        """The map may still have it in the exam's folder as well. It is the course's page now."""
        root, _, canvas = setup
        (root / "Formler.qmd").write_text(_page("Formler"), encoding="utf-8")
        canvas.add("page", 44, url="formler", title="Formler")
        _edit_map(root, lambda m: m.update({"Formler.qmd": {"id": 44, "canvas_kind": "page"},
                                            f"{SITTING}/formler.qmd": {"id": 44, "canvas_kind": "page"}}))
        assert _delete(monkeypatch, capsys, root, "--yes")["success"]
        assert canvas.left() == [START, ("page", 44)]

    def test_another_exam_that_starts_with_the_same_name(self, setup, monkeypatch, capsys):
        root, _, canvas = setup
        other = f"{SITTING} sal B"
        (root / other).mkdir()
        (root / other / "kvitto.qmd").write_text(_page("Inlämnad"), encoding="utf-8")
        (root / "_modules.yml").write_text(f"- {SITTING}\n- {other}\n", encoding="utf-8")
        canvas.add("page", 44, url="inlamnad-2", title="Inlämnad")
        canvas.add("module", 8, name=other, items=[])
        _edit_map(root, lambda m: m.update({f"{other}/kvitto.qmd": {"id": 44, "canvas_kind": "page"}}))
        assert _delete(monkeypatch, capsys, root, "--yes")["success"]
        assert canvas.left() == [("module", 8), START, ("page", 44)]
        assert f"{other}/kvitto.qmd" in load_sync_map(str(root))
        assert (root / "_modules.yml").read_text(encoding="utf-8") == f"- {other}\n"

    def test_a_file_with_the_same_name_elsewhere_is_the_same_file(self, setup, monkeypatch, capsys):
        """The sync uploads by name, so the later upload replaced the earlier one in Canvas. Should it
        have got a number of its own, the page that shows the earlier one still needs it."""
        root, d, canvas = setup
        (d / "Home.png").write_bytes(b"png")
        (root / "home.png").write_bytes(b"png")
        canvas.add("file", 71, display_name="Home.png")
        _edit_map(root, lambda m: m.update({"home.png": {"id": 70}, f"{SITTING}/Home.png": {"id": 71}}))
        assert _delete(monkeypatch, capsys, root, "--yes")["success"]
        assert canvas.left() == [("file", 71), START]

    def test_a_study_guide_has_a_pdf_too(self, setup, monkeypatch, capsys):
        root, _, canvas = setup
        canvas.add("file", 72, display_name="SEB-start.pdf")
        _edit_map(root, lambda m: m[f"{SITTING}/seb_start.qmd"].update(pdf_file_id=72))
        result = _delete(monkeypatch, capsys, root, "--yes")
        assert '  - the file "SEB-start.pdf"\n' in result["plan"] and canvas.left() == [START]

    def test_a_subheader_goes_with_its_module(self, setup, monkeypatch, capsys):
        """It has the number of a row in the module, which could be some page's number."""
        root, d, canvas = setup
        canvas.add("page", 44, url="egen", title="Lärarens egen")
        (d / "rubrik.qmd").write_text('---\ncanvas:\n  type: subheader\n  title: "Före"\n---\n', encoding="utf-8")
        _edit_map(root, lambda m: m.update({
            f"{SITTING}/rubrik.qmd": {"module_item_id": 44, "canvas_kind": "subheader"}}))
        assert _delete(monkeypatch, capsys, root, "--yes")["success"]
        assert canvas.left() == [START, ("page", 44)] and f"{SITTING}/rubrik.qmd" not in load_sync_map(str(root))

    def test_a_teachers_own_page_in_the_module_is_kept_and_named(self, setup, monkeypatch, capsys):
        root, _, canvas = setup
        canvas.add("page", 44, url="hjalpmedel", title="Hjälpmedel")
        canvas.get(*MODULE).items += [_item("Page", "Hjälpmedel", page_url="hjalpmedel"),
                                      _item("SubHeader", "Före"), _item("ExternalUrl", "Zoom")]
        result = _delete(monkeypatch, capsys, root, "--yes")
        assert '"Hjälpmedel" is in the module too, but is not the exam\'s: it stays in Canvas' in result["plan"]
        assert "Före" not in result["plan"] and "Zoom" not in result["plan"]
        assert canvas.left() == [START, ("page", 44)]

    def test_what_is_gone_from_canvas_already(self, setup, monkeypatch, capsys):
        root, _, canvas = setup
        for key in (MODULE, SEB_START, SEB):
            del canvas.there[key]
        result = _delete(monkeypatch, capsys, root, "--yes")
        assert result["success"] and "SEB-start" not in result["plan"] and "module" not in result["plan"].split("\n\n")[0]
        assert canvas.left() == [START] and set(load_sync_map(str(root))) - {"_course_id"} == {"Start.qmd"}

    def test_somebody_deletes_it_at_the_same_time(self, setup, monkeypatch, capsys):
        root, _, canvas = setup
        page = canvas.get(*RECEIPT)
        delete_quiz = canvas.get(*QUIZ).delete
        canvas.get(*QUIZ).delete = lambda: (delete_quiz(), page.delete())
        assert _delete(monkeypatch, capsys, root, "--yes")["success"] and canvas.left() == [START]

    def test_an_error_halfway_and_once_more(self, setup, monkeypatch, capsys):
        root, d, canvas = setup
        canvas.refuses.add(QUIZ)
        result = _delete(monkeypatch, capsys, root, "--yes")
        assert not result["success"] and "folder" not in result
        assert 'Canvas did not delete the quiz "Tentamen"' in result["error"] and "Try again" in result["error"]
        # What is gone is forgotten. The rest is still known, so it can be deleted.
        assert canvas.left() == [QUIZ, SEB, START, RECEIPT]
        sync_map = load_sync_map(str(root))
        assert f"{SITTING}/seb_start.qmd" not in sync_map and f"{SITTING}/tentaquiz.qmd" in sync_map
        assert SITTING in (root / "_modules.yml").read_text(encoding="utf-8")
        canvas.refuses.clear()
        assert _delete(monkeypatch, capsys, root, "--yes")["success"] and canvas.left() == [START]

    def test_canvas_cannot_be_reached(self, setup, monkeypatch, capsys):
        root, _, _ = setup
        from handlers.connection import problem
        monkeypatch.setattr("handlers.connection.connect_course", lambda *args: (
            None, [problem("error", "connect_failed", "Could not reach Canvas: timeout", "Check the network.")]))
        before = _files(root)
        for options in (["--dry-run"], ["--yes"]):
            assert _delete(monkeypatch, capsys, root, *options)["error"] == (
                "Could not reach Canvas: timeout Check the network.")
        assert _files(root) == before

    def test_a_closed_exam_has_only_its_quiz(self, setup, monkeypatch, capsys):
        root, d, canvas = setup
        (d / "_module.yml").write_text(DRY_RUN.format(state="closed"), encoding="utf-8")
        (root / "_modules.yml").write_text(f'- Start.qmd\n- "{SITTING}/tentaquiz.qmd"   # tentan\n', encoding="utf-8")
        _edit_map(root, lambda m: [m.pop(f"{SITTING}/{name}") for name in ("seb_start.qmd", "kvitto.qmd")])
        result = _delete(monkeypatch, capsys, root, "--yes")
        assert result["success"] and "_modules.yml no longer lists the exam" in result["plan"]
        # A module with its name is another one now: this one's was deleted when it was closed.
        assert canvas.left() == [MODULE, START, SEB_START, RECEIPT]
        assert (root / "_modules.yml").read_text(encoding="utf-8") == "- Start.qmd\n"

    def test_no_sitting_is_left(self, setup, monkeypatch, capsys):
        """After the panel has moved the folder, nothing in the course speaks of the exam."""
        import shutil
        root, d, _ = setup
        assert _delete(monkeypatch, capsys, root, "--yes")["success"]
        shutil.rmtree(d)
        assert find_sittings(str(root)) == []
        assert not any(SITTING.encode() in text for text in _files(root).values())


class TestWhatStudentsHaveDone:

    @pytest.mark.parametrize("kind, submissions, whose", [
        ("exam", _submitted(1), "1 student"),
        ("exam", _submitted(1, 2, state="graded") + _submitted(3, state="unsubmitted"), "2 students"),
        ("re-exam", _submitted(1, TEST_STUDENT, state="pending_review"), "1 student")])
    def test_an_exam_with_attempts_is_never_deleted(self, setup, monkeypatch, capsys, kind, submissions, whose):
        root, d, canvas = setup
        _exam(root, d, kind)
        canvas.get(*QUIZ).submissions = submissions
        before = _files(root)
        for options in (["--dry-run"], ["--yes"], ["--yes", "--force"]):
            result = _delete(monkeypatch, capsys, root, *options)
            assert result["error"].startswith(f'The quiz "Tentamen" has the attempts or grades of {whose}. ')
            assert "closed, not deleted" in result["error"] and result["force"] is None
        assert canvas.deleted == [] and _files(root) == before

    def test_a_closed_exam_is_what_is_kept(self, setup, monkeypatch, capsys):
        root, d, canvas = setup
        (d / "_module.yml").write_text(EXAM_BLOCK.format(state="closed"), encoding="utf-8")
        canvas.get(*QUIZ).submissions = _submitted(1)
        error = _delete(monkeypatch, capsys, root, "--yes")["error"]
        assert "what is kept of a closed exam" in error and "delete the quiz in Canvas first" in error

    def test_a_dry_run_asks_once_more(self, setup, monkeypatch, capsys):
        root, _, canvas = setup
        canvas.get(*QUIZ).submissions = _submitted(1, 2)
        result = _delete(monkeypatch, capsys, root, "--yes")
        assert result["force"] == "to delete it anyway" and canvas.deleted == []
        assert result["error"] == ('The quiz "Tentamen" has the attempts or grades of 2 students, '
                                   "which are deleted with it.")
        result = _delete(monkeypatch, capsys, root, "--dry-run", "--force")
        assert 'the quiz "Tentamen", with the attempts or grades of 2 students' in result["plan"]
        assert _delete(monkeypatch, capsys, root, "--yes", "--force")["success"] and canvas.left() == [START]

    def test_the_teachers_own_try_in_student_view_does_not_count(self, setup, monkeypatch, capsys):
        root, d, canvas = setup
        _exam(root, d, "re-exam")
        canvas.get(*QUIZ).submissions = _submitted(TEST_STUDENT)
        canvas.get(*QUIZ).has_submitted_submissions = True
        assert _delete(monkeypatch, capsys, root, "--yes")["success"]

    def test_a_student_who_has_left_the_course(self, setup, monkeypatch, capsys):
        """Not in Canvas's list, but the quiz still says that somebody has submitted it."""
        root, d, canvas = setup
        _exam(root, d)
        canvas.get(*QUIZ).has_submitted_submissions = True
        assert "a student who has left the course" in _delete(monkeypatch, capsys, root, "--yes")["error"]
        assert canvas.deleted == []

    @pytest.mark.parametrize("published, opens, closes, stops", [
        (True, -1, 1, True), (True, None, None, True), (True, None, 1, True), (True, -1, None, True),
        (False, -1, 1, False), (True, 1, 2, False), (True, -2, -1, False)])
    def test_while_it_is_open(self, setup, monkeypatch, capsys, published, opens, closes, stops):
        """An attempt that somebody is in the middle of is not in Canvas's list."""
        root, d, canvas = setup
        quiz = canvas.get(*QUIZ)
        quiz.published, quiz.unlock_at, quiz.lock_at = published, *(h and _at(h) for h in (opens, closes))
        dry_run = _delete(monkeypatch, capsys, root, "--dry-run")
        _exam(root, d)
        exam = _delete(monkeypatch, capsys, root, "--dry-run", "--force")
        assert (dry_run["success"], exam["success"]) == (not stops, not stops)
        if stops:
            assert "somebody may be writing it" in dry_run["error"] and dry_run["force"] == "to delete it anyway"
            assert "unpublish it in Canvas first" in exam["error"] and exam["force"] is None

    def test_that_comes_before_a_file_that_is_open(self, setup, monkeypatch, capsys):
        root, d, canvas = setup
        _exam(root, d)
        canvas.get(*QUIZ).submissions = _submitted(1)
        with open(d / "kvitto.qmd"):
            assert "attempts" in _delete(monkeypatch, capsys, root, "--dry-run")["error"]


class TestTheRestOfTheCourse:

    def test_the_download_box_is_taken_out(self, setup, monkeypatch, capsys):
        root, _, _ = setup
        before = (root / "Start.qmd").read_bytes()
        put_box(str(root / "Start.qmd"), SITTING, box_lines("swedish", SITTING, SITTING, f"{SITTING}/GM-Tentamen.seb"))
        plan = _delete(monkeypatch, capsys, root, "--dry-run")["plan"]
        assert ("  - Start.qmd: the box with the download link is taken out, and the page is synced as it is in "
                "your folder") in plan and "take that out yourself" not in plan
        result = _delete(monkeypatch, capsys, root, "--yes")
        assert (result["pages"], result["used_by"]) == (["Start.qmd"], [])
        assert (root / "Start.qmd").read_bytes().replace(b"\r", b"") == before.replace(b"\r", b"")

    def test_a_link_of_the_teachers_own_is_named(self, setup, monkeypatch, capsys):
        root, _, _ = setup
        text = _page("Start", f"[Tentafilen]({SITTING}/GM-Tentamen.seb)")
        (root / "Start.qmd").write_text(text, encoding="utf-8")
        result = _delete(monkeypatch, capsys, root, "--yes")
        assert "  - Start.qmd uses a file in the folder: take that out yourself" in result["plan"]
        assert (result["pages"], result["used_by"]) == ([], ["Start.qmd"])
        assert (root / "Start.qmd").read_text(encoding="utf-8") == text

    def test_another_exam_lets_students_open_a_file_in_it(self, setup, monkeypatch, capsys):
        root, _, _ = setup
        other = root / "Omtentamen"
        other.mkdir()
        (other / "_module.yml").write_text(EXAM_BLOCK.format(state="open") + f'  also_allow: ["../{SITTING}/x.pdf"]\n',
                                           encoding="utf-8")
        result = _delete(monkeypatch, capsys, root, "--yes")
        assert result["used_by"] == ["Omtentamen/_module.yml"]

    def _choose(self, root, course):
        (root / "config.toml").write_text(f'course_id = "{course}"\n[courses]\nlive = 1\nsandbox = 74\n',
                                          encoding="utf-8")
        config._config_cache.clear()

    @pytest.fixture
    def two_courses(self, setup):
        """The folder belongs to a sandbox course too, where the exam has been synced as well."""
        root, d, canvas = setup
        self._choose(root, "live")
        ours = load_sync_map(str(root))
        for name, sync_map in ((".canvas_sync_map.json", {**ours, "_course_id": 1}),
                               (".canvas_sync_map.74.json", {**ours, "_course_id": 74})):
            (root / name).write_text(json.dumps(sync_map), encoding="utf-8")
        return root, d, canvas

    def test_a_course_without_a_name(self, two_courses, monkeypatch, capsys):
        root, _, _ = two_courses
        (root / "config.toml").write_text("course_id = 1\n", encoding="utf-8")
        config._config_cache.clear()
        assert "since the exam is in course 74 too." in _delete(monkeypatch, capsys, root, "--dry-run")["plan"]

    def test_an_exam_that_another_course_has_too(self, two_courses, monkeypatch, capsys):
        root, d, canvas = two_courses
        before = _files(root)
        result = _delete(monkeypatch, capsys, root, "--yes")
        assert result["success"] and "folder" not in result
        assert "On your computer nothing changes, since the exam is in sandbox (74) too." in result["plan"]
        assert canvas.left() == [START]
        after = _files(root)
        assert [name for name in before if after[name] != before[name]] == [".canvas_sync_map.json"]
        # What is left is in the other course, and is deleted from there.
        again = _delete(monkeypatch, capsys, root, "--yes")
        assert "not in this course in Canvas, but in sandbox (74)" in again["error"]
        self._choose(root, "sandbox")
        sandbox = _Canvas()
        sandbox.add("page", 11, url="seb-start", title="SEB-start")
        monkeypatch.setattr("handlers.connection.connect_course", lambda *args: (sandbox, []))
        assert _delete(monkeypatch, capsys, root, "--yes")["folder"] == SITTING
        assert sandbox.left() == [] and SITTING not in (root / "_modules.yml").read_text(encoding="utf-8")


class TestInATerminal:

    @pytest.mark.parametrize("answer, code", [("delete\n", 0), (" Delete \n", 0), ("yes\n", 1), ("\n", 1)])
    def test_asks_for_a_word(self, setup, monkeypatch, capsys, answer, code):
        root, d, canvas = setup
        assert _run(monkeypatch, root, "delete", SITTING, stdin=answer, tty=True) == code
        out = capsys.readouterr().out
        assert f'Deleting "{SITTING}":' in out and "stays: delete it yourself afterwards" in out
        assert (canvas.left() == [START]) == (code == 0)
        assert ("The folder is still on your computer." in out) == (code == 0) and d.is_dir()

    def test_does_not_go_ahead_unasked(self, setup, monkeypatch, capsys):
        root, _, canvas = setup
        assert _run(monkeypatch, root, "delete", SITTING) == 2
        assert "--yes" in capsys.readouterr().err and canvas.deleted == []

    def test_needs_a_name(self, setup, monkeypatch):
        """The other commands take the one exam that is open. This one never guesses."""
        root, _, canvas = setup
        with pytest.raises(SystemExit):
            _run(monkeypatch, root, "delete", "--yes")
        assert canvas.deleted == []

    def test_where_the_folder_itself_is_the_module(self, tmp_path, monkeypatch, capsys):
        """Without _modules.yml, the next sync would make the exam again from the folder."""
        d = _course(tmp_path, block=DRY_RUN)
        (tmp_path / "_modules.yml").unlink()
        d.rename(tmp_path / f"03_{SITTING}")
        assert _run(monkeypatch, tmp_path, "delete", SITTING, "--yes") == 0
        out = capsys.readouterr().out
        assert "before you sync, or the sync makes the exam again" in out and "_modules.yml" not in out

    def test_says_what_is_left_to_do(self, setup, monkeypatch, capsys):
        root, _, _ = setup
        (root / "Start.qmd").write_text(_page("Start", f"[Filen]({SITTING}/GM-Tentamen.seb)"), encoding="utf-8")
        put_box(str(root / "Start.qmd"), SITTING, box_lines("swedish", SITTING, SITTING, f"{SITTING}/GM-Tentamen.seb"))
        assert _run(monkeypatch, root, "delete", SITTING, "--yes") == 0
        out = capsys.readouterr().out
        assert "Sync Start.qmd: until then, Canvas still shows the download link." in out
        assert "Start.qmd: take out what uses a file in the exam's folder." in out


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows holds on to a folder with an open file")
class TestAFileThatIsOpen:
    """The panel could not move the folder. Said before anything is deleted, not after."""

    def test_is_named(self, setup, monkeypatch, capsys):
        root, d, canvas = setup
        before = _files(root)
        with open(d / "kvitto.qmd"):
            result = _delete(monkeypatch, capsys, root, "--yes")
        assert result["error"].startswith("kvitto.qmd is open in another program, so the folder cannot be moved.")
        assert canvas.deleted == [] and _files(root) == before

    def test_does_not_matter_in_a_terminal(self, setup, monkeypatch, capsys):
        root, d, canvas = setup
        with open(d / "kvitto.qmd"):
            assert _run(monkeypatch, root, "delete", SITTING, "--yes") == 0
        assert canvas.left() == [START]

    def test_a_program_that_only_stands_in_the_folder(self, setup, monkeypatch, capsys):
        import subprocess
        root, d, canvas = setup
        with subprocess.Popen([sys.executable, "-c", "print(1, flush=True); input()"], cwd=d, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE) as other:
            other.stdout.readline()
            result = _delete(monkeypatch, capsys, root, "--yes")
            other.communicate(b"\n")
        assert "is in use by another program" in result["error"] and canvas.deleted == []


def test_every_file_can_be_checked_without_changing_it(setup):
    from handlers.exam_delete import refuse_if_open
    _, d, _ = setup
    before = {p: (p.read_bytes(), os.stat(p).st_mtime_ns) for p in d.iterdir()}
    refuse_if_open(str(d))
    assert {p: (p.read_bytes(), os.stat(p).st_mtime_ns) for p in d.iterdir()} == before
