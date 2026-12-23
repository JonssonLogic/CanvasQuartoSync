"""Where a sitting stands and what comes next: cqs exam status and --json (#69)."""

import json
import plistlib
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from canvasapi.exceptions import ResourceDoesNotExist

import exam
from handlers import exam_status as es
from handlers.content_utils import load_sync_map, save_sync_map
from handlers.fingerprint import file_fingerprint
from handlers.module_structure import _current_fingerprint
from tests.unit.test_exam_sitting import QUIZ, SITTING, _course
from tests.unit.test_exam_word import _change_in_word, _p, _run, _write_form

NAMES = ("seb_start.qmd", "tentaquiz.qmd", "kvitto.qmd")
SEB = f"{SITTING}/GM-Tentamen.seb"
QUESTION = ('\n:::: {.question name="Addition" points_possible="1"}\n\nWhat is 1 + 1?\n\n'
            '- [x] 2\n- [ ] 3\n\n::::\n')


def _quiz_at(start, end, extra=""):
    """The quiz with its window ``start`` to ``end`` hours from now."""
    now = datetime.now()
    text = QUIZ
    for key, hours in (("unlock_at", start), ("lock_at", end)):
        text = re.sub(rf'\b{key}: "[^"]*"', f'{key}: "{now + timedelta(hours=hours):%Y-%m-%dT%H:%M}"', text)
    return text.replace("  completion_requirement", extra + "  completion_requirement")


BEFORE, DURING, AFTER = (24, 28), (-1, 3), (-28, -24)
HIDDEN = "  result_view:\n    restricted: true\n"


class _Course:
    """Canvas with the sitting's module in it, or without."""
    id = 1
    name = "Mekanik"
    _requester = SimpleNamespace(original_url="https://x.instructure.com")

    def __init__(self, module=None, files=(), pages=None):
        self.modules = [module] if module else []
        self.files = files
        self.pages = {11: "seb-start", 33: "inlamnad"} if pages is None else pages
        self.asked = []

    def get_modules(self):
        self.asked.append("modules")
        return self.modules

    def get_pages(self, **options):
        self.asked.append("pages")
        return [SimpleNamespace(page_id=pid, url=url) for pid, url in self.pages.items()]

    def get_file(self, file_id):
        self.asked.append(file_id)
        if file_id not in self.files:
            raise ResourceDoesNotExist("gone")
        return SimpleNamespace(id=file_id)


def _module(published=False, hidden=NAMES, sequential=True, requirement="must_submit"):
    items = [SimpleNamespace(title=n, published=n not in hidden, content_id=cid,
                             completion_requirement={"type": requirement} if cid == 22 and requirement else None)
             for n, cid in zip(NAMES, (None, 22, None))]
    return SimpleNamespace(id=7, name=SITTING, published=published,
                           require_sequential_progress=sequential, get_module_items=lambda: items)


@pytest.fixture(autouse=True)
def _fresh():
    from handlers import config, dates
    import validate_content
    config._config_cache.clear()
    dates.reset_cache()
    validate_content._LAYOUTS.clear()
    yield
    config._config_cache.clear()
    dates.reset_cache()
    validate_content._LAYOUTS.clear()


@pytest.fixture
def make(tmp_path):
    """Build the course with a sitting. ``synced``: in the sync map as it is now.
    ``seb``: the .seb file is made; ``uploaded``: and Canvas has it, with the page."""
    def build(when=BEFORE, extra=HIDDEN, state="open", synced=True, seb=False, uploaded=False,
              link=True, config="", listed=True):
        d = _course(tmp_path, quiz=_quiz_at(*when, extra), state=state, listed=listed,
                    start_body=f"[Tentafilen]({SEB})" if link else "")
        (tmp_path / "config.toml").write_text(
            'course_id = 1\ntimezone = "Europe/Stockholm"\n' + config, encoding="utf-8")
        if seb:
            _write_seb(d)
        if synced:
            sync_map = {f"{SITTING}/{n}": {"id": i, "source_hash": _current_fingerprint(str(d / n), str(tmp_path))}
                        for n, i in zip(NAMES, (11, 22, 33))}
            if uploaded:
                sync_map["Start.qmd"] = {
                    "id": 5, "source_hash": _current_fingerprint(str(tmp_path / "Start.qmd"), str(tmp_path))}
                sync_map[SEB] = {"id": 99, "source_hash": file_fingerprint(str(d / "GM-Tentamen.seb"))}
            save_sync_map(str(tmp_path), sync_map)
        return d
    return build


def _write_seb(d, quiz_id=22, more=()):
    lets_through = ["pages/seb-start", "pages/inlamnad", f"assignments/{quiz_id}", *more]
    (d / "GM-Tentamen.seb").write_bytes(plistlib.dumps({
        "quitURL": "https://x/courses/1/pages/seb-quit-k7f3q9xa",
        "URLFilterRules": [{"action": 1, "expression": f"x/courses/1/{path}"} for path in lets_through]}))


def _status(root, course=None, findings=()):
    return es.exam_status(str(root), course, (), findings)


def _one(root, course=None, findings=()):
    return _status(root, course, findings)["sittings"][0]


def _finding(message, file=f"{SITTING}/tentaquiz.qmd", level="error"):
    return {"level": level, "message": message, "file": file}


class TestStates:

    def test_draft_never_synced(self, tmp_path, make):
        make(synced=False)
        d = _one(tmp_path, _Course())
        assert (d["state"], d["next"]) == ("draft", "sync")
        assert "students see nothing" in d["hint"]

    def test_a_new_sitting_starts_with_its_questions(self, tmp_path, make):
        """cqs check calls a quiz without questions an error. In a new sitting it is the
        first thing to do, not something that has gone wrong."""
        make(synced=False)
        import validate_content
        findings = [{"level": "error", "message": i.message, "file": f"{SITTING}/tentaquiz.qmd"}
                    for r in validate_content.validate_exams(str(tmp_path)) for i in r.issues]
        d = _one(tmp_path, _Course(), findings)
        assert (d["state"], d["next"], d["problems"]) == ("draft", "write", [])

    @pytest.mark.parametrize("link, rest", [
        (False, "sync the sitting and build the SEB file."),
        (True, "sync the sitting, build the SEB file and sync Start.qmd.")])
    def test_a_synced_quiz_without_questions_still_needs_them(self, tmp_path, make, link, rest):
        """The user's own dry run: synced before the questions were written. The card said
        "Correct the errors below", and not whether that was all that was left."""
        make(link=link)
        d = _one(tmp_path, _Course(_module()), [_finding(es.NO_QUESTIONS)])
        assert (d["state"], d["next"], d["problems"]) == ("synced", "write", [])
        assert d["hint"] == f"Write the questions in tentaquiz.qmd, or paste them in. After that: {rest}"

    def test_in_an_open_sitting_it_is_an_error(self, tmp_path, make):
        make(when=DURING, seb=True, uploaded=True)
        d = _one(tmp_path, _Course(_module(published=True, hidden=())), [_finding(es.NO_QUESTIONS)])
        assert d["state"] == "open" and len(d["problems"]) == 1

    def test_draft_when_its_module_was_deleted_in_canvas(self, tmp_path, make):
        make()
        d = _one(tmp_path, _Course())
        assert (d["state"], d["next"]) == ("draft", "sync") and "any more" in d["hint"]

    def test_synced_needs_the_seb_file(self, tmp_path, make):
        make()
        d = _one(tmp_path, _Course(_module()))
        assert (d["state"], d["next"]) == ("synced", "seb")
        assert d["module_id"] == 7
        assert d["quiz_url"] == "https://x.instructure.com/courses/1/assignments/22"

    def test_synced_when_the_seb_file_is_for_an_earlier_quiz(self, tmp_path, make):
        d = make()
        _write_seb(d, quiz_id=21)
        got = _one(tmp_path, _Course(_module()))
        assert (got["state"], got["next"]) == ("synced", "seb") and "does not fit" in got["hint"]

    def test_ready_once_the_page_with_the_link_is_synced(self, tmp_path, make):
        make(seb=True, uploaded=True)
        d = _one(tmp_path, _Course(_module()))
        assert (d["state"], d["next"]) == ("ready", None)
        assert "Detect multiple sessions" in d["hint"] and "hand out the SEB file" in d["hint"]
        assert "open" in d["steps"]

    def test_exam_day_is_when_opening_comes_next(self, tmp_path, make):
        """Offered before, but not as the step to take now: students would see the module
        for weeks."""
        make(when=DURING, seb=True, uploaded=True)
        d = _one(tmp_path, _Course(_module()))
        assert (d["state"], d["next"], d["today"]) == ("ready", "open", True)

    def test_open(self, tmp_path, make):
        make(when=DURING, seb=True, uploaded=True)
        d = _one(tmp_path, _Course(_module(published=True, hidden=())))
        assert (d["state"], d["next"], d["phase"]) == ("open", None, "during")
        assert "relock" in d["steps"] and "close" not in d["steps"]

    def test_closed(self, tmp_path, make):
        make(when=AFTER, state="closed", listed=False)
        d = _one(tmp_path, _Course())
        assert (d["state"], d["next"]) == ("closed", "results") and "log" in d["hint"]
        assert d["sync_files"] == [f"{SITTING}/tentaquiz.qmd"]

    def test_a_folder_outside_the_course(self, tmp_path, make):
        make(synced=False, listed=False)
        d = _one(tmp_path, _Course())
        assert (d["state"], d["steps"]) == ("draft", []) and "_modules.yml" in d["hint"]

    def test_partly_published_is_not_open(self, tmp_path, make):
        make(seb=True, uploaded=True)
        d = _one(tmp_path, _Course(_module(published=True, hidden=("kvitto.qmd",))))
        assert (d["state"], d["next"]) == ("ready", "open") and "kvitto.qmd" in d["hint"]


class TestOffline:
    """No connection: the files alone say it, and Canvas is never claimed to agree."""

    def test_the_states_come_from_the_files(self, tmp_path, make):
        d = make(seb=True, uploaded=True)
        assert _one(tmp_path)["state"] == "ready"
        for n in NAMES:
            text = (d / n).read_text(encoding="utf-8")
            (d / n).write_text(text.replace("canvas:\n", "canvas:\n  published: true\n"), encoding="utf-8")
        assert _one(tmp_path)["state"] == "open"

    def test_no_links_to_canvas(self, tmp_path, make):
        make()
        status = _status(tmp_path)
        assert status["connected"] is False
        assert status["sittings"][0]["quiz_url"] == "" and status["sittings"][0]["module_id"] is None

    def test_canvas_failing_on_the_way_is_a_problem_not_a_crash(self, tmp_path, make):
        make()
        course = _Course()
        course.get_modules = lambda: 1 / 0
        status = _status(tmp_path, course)
        assert status["connected"] is False and status["problems"][0]["code"] == "connect_failed"
        assert status["sittings"][0]["state"] == "synced"


class TestNextStep:

    def test_a_changed_file_is_synced_first(self, tmp_path, make):
        d = make(seb=True, uploaded=True)
        with open(d / "tentaquiz.qmd", "a", encoding="utf-8") as f:
            f.write("\nEn fråga till.\n")
        got = _one(tmp_path, _Course(_module()))
        assert (got["state"], got["next"], got["changed"]) == ("synced", "sync", ["tentaquiz.qmd"])

    def test_the_page_with_the_link_must_be_synced(self, tmp_path, make):
        make(seb=True)
        d = _one(tmp_path, _Course(_module()))
        assert (d["state"], d["next"]) == ("synced", "sync_pages") and "Start.qmd" in d["hint"]
        assert d["seb"]["linked_by"] == ["Start.qmd"]

    def test_ready_without_a_link_on_any_page(self, tmp_path, make):
        """Handing the file out in another way is as good, so the sitting is ready with the
        file. The card still offers the link: to copy, or to put on a page."""
        make(seb=True, link=False)
        d = _one(tmp_path, _Course(_module()))
        assert (d["state"], d["next"], d["seb"]["linked_by"]) == ("ready", None, [])
        assert d["seb"]["link"] == f"[Download the SEB file]({SEB})"

    @pytest.mark.parametrize("config, front_page, page, offered", [
        ("", True, "Start.qmd", True),
        ("", False, None, True),                                # it says why there is no page
        ('[exam]\nlink_page = "Start.qmd"\n', False, "Start.qmd", True),
        ("[exam]\nlink_page = false\n", True, None, False),     # this course never wants it
    ])
    def test_where_the_card_offers_to_put_the_link(self, tmp_path, make, config, front_page, page, offered):
        make(seb=True, link=False, config=config)
        if front_page:
            start = tmp_path / "Start.qmd"
            start.write_text(start.read_text(encoding="utf-8").replace(
                "  type: page\n", "  type: page\n  front_page: true\n"), encoding="utf-8")
        seb = _one(tmp_path)["seb"]
        assert (seb["page"], seb["offer_link"]) == (page, offered)
        assert bool(seb["no_page"]) is (page is None)

    def test_errors_come_before_everything(self, tmp_path, make):
        make(seb=True, uploaded=True)
        d = _one(tmp_path, _Course(_module()), [_finding("Question 2 has no correct answer.")])
        assert (d["state"], d["next"]) == ("synced", None) and "Correct the errors" in d["hint"]
        assert "open" not in d["steps"]
        assert d["problems"][0]["file"] == f"{SITTING}/tentaquiz.qmd"

    def test_nothing_that_is_left_stops_exam_day(self, tmp_path, make):
        """What is left is said, but a sitting in Canvas can always be opened on the day."""
        d = make(when=DURING, seb=True, uploaded=True)
        got = _one(tmp_path, _Course(_module()), [_finding("Question 2 has no correct answer.")])
        assert got["next"] is None and "open" in got["steps"]
        with open(d / "tentaquiz.qmd", "a", encoding="utf-8") as f:
            f.write("\nEn fråga till.\n")
        got = _one(tmp_path, _Course(_module()))
        assert got["next"] == "sync" and "open" in got["steps"]

    def test_warnings_do_not_stop_it(self, tmp_path, make):
        make(seb=True, uploaded=True)
        d = _one(tmp_path, _Course(_module()), [_finding("a detail", level="warning")])
        assert d["state"] == "ready" and len(d["problems"]) == 1

    def test_the_missing_seb_file_is_a_step_not_a_problem(self, tmp_path, make):
        d = make(extra="  points: 1\n")
        with open(d / "tentaquiz.qmd", "a", encoding="utf-8") as f:
            f.write(QUESTION)
        import validate_content
        findings = [{"level": "warning", "message": i.message, "file": f"{SITTING}/_module.yml"}
                    for r in validate_content.validate_exams(str(tmp_path)) for i in r.issues]
        assert any("does not exist yet" in f["message"] for f in findings)
        assert _one(tmp_path, _Course(_module()), findings)["problems"] == []

    @pytest.mark.parametrize("module, fragment", [
        (_module(sequential=False), "no sequential order"),
        (_module(requirement=None), "no requirement to submit"),
    ])
    def test_canvas_without_the_lock(self, tmp_path, make, module, fragment):
        """Sequential order and the Submit requirement together keep the way out of SEB
        locked. Someone can change either in Canvas, and the files still look right."""
        make(seb=True, uploaded=True)
        d = _one(tmp_path, _Course(module))
        assert d["next"] == "sync" and fragment in d["canvas_problems"][0]

    def test_close_is_offered_when_the_exam_is_over(self, tmp_path, make):
        make(when=AFTER, seb=True, uploaded=True)
        d = _one(tmp_path, _Course(_module(published=True, hidden=())))
        assert (d["phase"], d["next"]) == ("after", "close")

    @pytest.mark.parametrize("synced, seb, steps", [
        (False, False, ["write", "sync"]), (True, False, ["sync", "close"]), (True, True, ["sync", "close"])])
    def test_an_exam_that_was_never_held(self, tmp_path, make, synced, seb, steps):
        """Its time has passed: no step towards opening it makes sense any more."""
        make(when=AFTER, synced=synced, seb=seb, uploaded=seb)
        d = _one(tmp_path, _Course(_module() if synced else None))
        assert (d["next"], d["steps"]) == (None, steps) and "never opened" in d["hint"]

    def test_one_that_was_partly_published_and_is_over_is_closed(self, tmp_path, make):
        make(when=AFTER, seb=True, uploaded=True)
        d = _one(tmp_path, _Course(_module(published=True, hidden=("kvitto.qmd",))))
        assert d["next"] == "close" and "never opened" not in d["hint"]

    def test_before_the_exam_it_is_not(self, tmp_path, make):
        make(when=BEFORE, seb=True, uploaded=True)
        d = _one(tmp_path, _Course(_module(published=True, hidden=())))
        assert d["phase"] == "before" and "close" not in d["steps"]

    def test_after_close_the_course_is_synced(self, tmp_path, make):
        make(when=AFTER, state="closed", listed=False, seb=True, uploaded=True)
        assert _one(tmp_path, _Course(files=(99,)))["next"] == "sync_course"
        assert _one(tmp_path, _Course())["next"] == "results"       # the sync deleted the file

    def test_released_results(self, tmp_path, make):
        d = make(when=AFTER, state="closed", listed=False)
        text = (d / "tentaquiz.qmd").read_text(encoding="utf-8").replace("restricted: true", "restricted: false")
        (d / "tentaquiz.qmd").write_text(text, encoding="utf-8")
        assert _one(tmp_path, _Course())["next"] == "sync_quiz"
        sync_map = load_sync_map(str(tmp_path))
        sync_map[f"{SITTING}/tentaquiz.qmd"]["source_hash"] = _current_fingerprint(
            str(d / "tentaquiz.qmd"), str(tmp_path))
        save_sync_map(str(tmp_path), sync_map)
        got = _one(tmp_path, _Course())
        assert got["next"] is None and got["released"] is True


def _todo(d, state):
    """What the panel shows under a state, as ``{text: done}``."""
    got, = [x for x in d["track"] if x["id"] == state]
    return {item["text"]: item["done"] for item in got["todo"]}


class TestTrack:
    """The five states on the card, each with what it takes to get there. "Ready" used to
    be a word in grey, and nothing said what was missing."""

    def test_every_state_says_what_it_means(self, tmp_path, make):
        make()
        track = _one(tmp_path)["track"]
        assert [(x["id"], x["label"]) for x in track] == [
            ("draft", "Draft"), ("synced", "Synced"), ("ready", "Ready"), ("open", "Open"),
            ("closed", "Closed")]
        assert all(x["about"].endswith(".") for x in track)

    def test_what_is_left_before_ready(self, tmp_path, make):
        """The user's dry run once more: all of it, not only the first thing."""
        make()
        assert _todo(_one(tmp_path, _Course(_module()), [_finding(es.NO_QUESTIONS)]), "ready") == {
            "Write the questions in tentaquiz.qmd": False, "No errors in the files": True,
            "Sync the sitting": False,
            "Build the SEB file. The Exams panel does it for you after the sync": False,
            "Sync Start.qmd, which links the SEB file: the file goes to Canvas with the page": False}

    def test_the_list_and_the_state_agree(self, tmp_path, make):
        d = make(seb=True, uploaded=True)
        got = _one(tmp_path, _Course(_module()))
        assert got["state"] == "ready" and set(_todo(got, "ready").values()) == {True}
        with open(d / "tentaquiz.qmd", "a", encoding="utf-8") as f:
            f.write("\nEn fråga till.\n")
        got = _one(tmp_path, _Course(_module()))
        left = [text for text, done in _todo(got, "ready").items() if not done]
        assert got["state"] == "synced"
        assert left == ["Sync the sitting: tentaquiz.qmd changed since the last sync"]

    @pytest.mark.parametrize("number, text", [
        (1, "Correct the error below"), (3, "Correct the 3 errors below")])
    def test_errors_are_counted(self, tmp_path, make, number, text):
        make(seb=True, uploaded=True)
        d = _one(tmp_path, _Course(_module()), [_finding(f"error {n}") for n in range(number)])
        assert _todo(d, "ready")[text] is False

    def test_what_only_the_teacher_can_know(self, tmp_path, make):
        """Whether the students have the file, and a setting the sync cannot read."""
        make(seb=True, uploaded=True)
        todo = _todo(_one(tmp_path, _Course(_module())), "open")
        assert todo["Everything under Ready"] is True
        assert [text.split(" ")[0] for text, done in todo.items() if done is None] == ["Give", "Give", "Turn"]
        assert [done for text, done in todo.items() if text.startswith("On exam day (")] == [False]

    def test_a_folder_that_is_not_listed(self, tmp_path, make):
        make(synced=False, listed=False)
        assert _todo(_one(tmp_path), "synced") == {
            "List the folder in _modules.yml": False, "Sync the sitting": False}

    def test_closed_waits_for_the_exam_to_end(self, tmp_path, make):
        make(when=DURING, seb=True, uploaded=True)
        todo = _todo(_one(tmp_path, _Course(_module(published=True, hidden=()))), "closed")
        assert list(todo.values()) == [True, False, False]


class TestTheSebFileIsMadeWhenItCanBe:
    """``make_seb``: the panel makes the file without being asked. It needs the quiz's
    address in Canvas, so the first sync is the earliest."""

    def test_after_the_first_sync(self, tmp_path, make):
        make(synced=False)
        assert _one(tmp_path, _Course())["make_seb"] is False
        save_sync_map(str(tmp_path), {f"{SITTING}/{n}": {"id": i} for n, i in zip(NAMES, (11, 22, 33))})
        assert _one(tmp_path, _Course(_module()))["make_seb"] is True

    def test_it_does_not_wait_for_the_questions(self, tmp_path, make):
        make()
        d = _one(tmp_path, _Course(_module()), [_finding(es.NO_QUESTIONS)])
        assert d["next"] == "write" and d["make_seb"] is True

    def test_one_that_exists_is_never_made_again_by_itself(self, tmp_path, make):
        """Students may have it already."""
        d = make()
        _write_seb(d, quiz_id=21)
        got = _one(tmp_path, _Course(_module()))
        assert got["seb"]["fits"] is False and got["make_seb"] is False

    def test_not_for_a_sitting_the_command_would_refuse(self, tmp_path, make):
        d = make()
        (d / "_order.yml").write_text("- seb_start.qmd\n- kvitto.qmd\n- tentaquiz.qmd\n", encoding="utf-8")
        assert _one(tmp_path, _Course(_module()))["make_seb"] is False

    def test_not_when_the_exam_is_over(self, tmp_path, make):
        make(when=AFTER)
        assert _one(tmp_path, _Course(_module()))["make_seb"] is False


class TestASebFileThatNoLongerFits:
    """It is made at the first sync, often long before the exam. What changes after that is
    not in it, and SEB would be the one to say so, to the students."""

    @pytest.mark.parametrize("page, address, file", [
        (33, "jag-har-lamnat-in", "kvitto.qmd"),        # SEB blocks it: no way out but the password
        (11, "start", "seb_start.qmd"),                 # the page SEB opens first is not there
    ])
    def test_a_page_with_a_new_title(self, tmp_path, make, page, address, file):
        make(seb=True, uploaded=True)
        course = _Course(_module())
        assert _one(tmp_path, course)["state"] == "ready"
        course.pages[page] = address
        d = _one(tmp_path, course)
        assert (d["state"], d["next"]) == ("synced", "seb") and "does not fit" in d["hint"]
        assert _todo(d, "ready")["Build the SEB file again: it does not fit this sitting any more"] is False
        problem, = d["problems"]
        assert problem["file"] == f"{SITTING}/{file}" and "from its title" in problem["message"]

    def test_a_page_added_to_also_allow(self, tmp_path, make):
        d = make(seb=True, uploaded=True)
        module = (d / "_module.yml").read_text(encoding="utf-8")
        (d / "_module.yml").write_text(module.replace("  state:", '  also_allow: ["../Formler.qmd"]\n  state:'),
                                       encoding="utf-8")
        (tmp_path / "Formler.qmd").write_text('---\ntitle: "Formler"\ncanvas:\n  type: page\n---\n', encoding="utf-8")
        sync_map = load_sync_map(str(tmp_path))
        sync_map["Formler.qmd"] = {"id": 44}
        save_sync_map(str(tmp_path), sync_map)
        course = _Course(_module(), pages={11: "seb-start", 33: "inlamnad", 44: "formler"})
        got = _one(tmp_path, course)
        assert not got["seb"]["fits"] and [p["file"] for p in got["problems"]] == ["Formler.qmd"]
        _write_seb(d, more=["pages/formler"])
        assert _one(tmp_path, course)["seb"]["fits"]

    def test_canvas_not_saying_is_no_problem(self, tmp_path, make):
        make(seb=True, uploaded=True)
        course = _Course(_module())
        course.get_pages = lambda **options: 1 / 0
        assert _one(tmp_path, course)["state"] == "ready"
        assert _one(tmp_path)["state"] == "ready"       # and offline nothing can say it

    def test_canvas_is_asked_only_when_there_is_a_file(self, tmp_path, make):
        make()
        course = _Course(_module())
        _one(tmp_path, course)
        assert course.asked == ["modules"]


class TestGuides:

    def _guides(self, root):
        return {g["id"]: g for g in _one(root)["guides"]}

    def test_missing_then_made_then_out_of_date(self, tmp_path, make):
        from handlers.exam_guides import make_guides, read_course
        from handlers.exam_sitting import find_sitting
        d = make()
        assert {(g["pdf"], g["current"], g["whose"]) for g in self._guides(tmp_path).values()} == {
            (None, False, "tool")}
        make_guides(read_course(str(tmp_path)), find_sitting(str(tmp_path)))
        got = self._guides(tmp_path)
        assert got["student"]["pdf"] == f"{SITTING}/Student guide {SITTING}.pdf"
        assert got["student"]["current"] and got["supervisor"]["current"]
        quiz = d / "tentaquiz.qmd"
        quiz.write_text(re.sub("time_limit: .*", "time_limit: 3600", quiz.read_text(encoding="utf-8")),
                        encoding="utf-8")
        got = self._guides(tmp_path)
        assert got["student"]["pdf"] and not got["student"]["current"]

    def test_what_is_a_dotted_line(self, tmp_path, make):
        make()
        got = self._guides(tmp_path)
        assert got["student"]["blanks"] == []
        assert got["cover"]["blanks"] == ["room", "students", "extended_time", "pass_points", "examiner", "contact",
                                          "contact_phone"]

    def test_writing_it_does_not_undo_a_sync(self, tmp_path, make):
        """The teacher's number is on no page in Canvas, so a sitting that is ready stays ready,
        whether it is written for this exam or for the whole course."""
        from handlers import config
        d = make(seb=True, uploaded=True, config='\n[exam]\nstart = "08:00"\n')
        for path, lines in ((d / "_module.yml", '  contact: "Bo Ek"\n  contact_phone: "070-174 06 06"\n'),
                            (tmp_path / "config.toml", 'contact = "Anna Berg"\ncontact_phone = "070-174 06 05"\n')):
            before = path.read_text(encoding="utf-8")
            assert {"contact", "contact_phone"} <= set(_one(tmp_path)["guides"][1]["blanks"])
            path.write_text(before + lines, encoding="utf-8")
            config._config_cache.clear()
            got = _one(tmp_path, _Course(_module(), files=(99,)))
            assert got["state"] == "ready"
            assert not any({"contact", "contact_phone"} & set(g["blanks"]) for g in got["guides"])
            path.write_text(before, encoding="utf-8")
            config._config_cache.clear()

    def test_a_text_that_cannot_be_used_says_why(self, tmp_path, make):
        d = make()
        (d / "_student_guide.qmd").write_text("Starts {{< meta exam.begins >}}", encoding="utf-8")
        got = self._guides(tmp_path)["student"]
        assert "there is no exam.begins" in got["problem"] and got["whose"] == "sitting"
        assert got["text"] == str(d / "_student_guide.qmd")

    def test_a_closed_sitting_has_no_use_for_them(self, tmp_path, make):
        make(when=AFTER, state="closed", listed=False)
        _write_form(tmp_path, name="_cover_sheet.docx")
        got = _one(tmp_path, _Course())
        assert (got["guides"], got["word"], got["make_guides"]) == ([], None, False)

    def test_the_cover_sheet_in_word(self, tmp_path, make):
        """In a course with a form for it. A mistake in the form, or a change by hand, is for the
        teacher to see to, so then there is nothing for the panel to make."""
        from handlers.exam_guides import make_guides, read_course
        from handlers.exam_sitting import find_sitting
        copy = make() / f"Cover sheet {SITTING}.docx"
        assert _one(tmp_path)["word"] is None
        _write_form(tmp_path, name="_cover_sheet.docx")
        assert _one(tmp_path)["word"]["file"] is None and _one(tmp_path)["make_guides"]
        make_guides(read_course(str(tmp_path)), find_sitting(str(tmp_path)))
        got = _one(tmp_path)
        assert got["word"]["file"] == f"{SITTING}/{copy.name}" and not got["make_guides"]

        _write_form(tmp_path, _p(_run("Room: {{exam.room}}")), name="_cover_sheet.docx")
        assert _one(tmp_path)["make_guides"]
        _change_in_word(copy, ", sal", ", room")
        got = _one(tmp_path)
        assert (got["word"]["edited"], got["word"]["current"], got["make_guides"]) == (True, False, False)
        copy.unlink()
        assert _one(tmp_path)["make_guides"]
        _write_form(tmp_path, _p(_run("{{exam.rom}}")), name="_cover_sheet.docx")
        got = _one(tmp_path)
        assert "there is no exam.rom" in got["word"]["problem"] and not got["make_guides"]


class TestWhatACardShows:

    def test_what_the_supervisor_needs(self, tmp_path, make):
        from handlers.exam_templates import receipt_page
        d = make(extra='  access_code: "kugghjul-moment-538"\n')
        (d / "kvitto.qmd").write_text(receipt_page("swedish", SITTING, "HAVSÖRN 47"), encoding="utf-8")
        settings = d / "_module.yml"
        settings.write_text(settings.read_text(encoding="utf-8") + "  quit_password: kolv42\n", encoding="utf-8")
        got = _one(tmp_path)
        assert (got["access_code"], got["control_word"], got["quit_password"]) == (
            "kugghjul-moment-538", "HAVSÖRN 47", "kolv42")

    def test_date_hours_and_writing_time(self, tmp_path, make):
        d = make(synced=False)
        (d / "tentaquiz.qmd").write_text(QUIZ, encoding="utf-8")
        got = _one(tmp_path)
        assert got["when"] == "2027-01-15, 08:00–12:00" and got["minutes"] == 240
        assert (got["start"], got["end"]) == ("08:00", "12:00")

    def test_without_a_time_zone_the_times_are_shown_as_written(self, tmp_path, make, monkeypatch):
        d = make(synced=False)
        (d / "tentaquiz.qmd").write_text(QUIZ, encoding="utf-8")
        (tmp_path / "config.toml").write_text("course_id = 1\n", encoding="utf-8")
        got = _one(tmp_path)
        assert got["when"] == "2027-01-15 08:00 – 2027-01-15 12:00" and got["phase"] is None

    def test_the_quiz_is_synced_first_and_the_start_page_last(self, tmp_path, make):
        make(synced=False)
        assert _one(tmp_path)["sync_files"] == [
            f"{SITTING}/{n}" for n in ("tentaquiz.qmd", "kvitto.qmd", "seb_start.qmd")]

    def test_findings_outside_a_sitting_are_kept_apart(self, tmp_path, make):
        make()
        status = _status(tmp_path, None, [_finding("start: expected a time", "config.toml")])
        assert status["elsewhere"][0]["file"] == "config.toml" and status["sittings"][0]["problems"] == []

    def test_what_a_new_sitting_starts_from(self, tmp_path, make):
        make(config='[exam]\nstart = "8:00"\nend = "12:00"\naccess_code = true\n')
        assert _status(tmp_path)["new"] == {
            "possible": True, "why_not": "", "start": "08:00", "end": "12:00", "access_code": True,
            "computers": "both", "computers_choices": [
                ["both", "Own or borrowed computers"], ["own", "Their own computers"],
                ["loan", "Borrowed computers"]], "language": "english"}

    def test_whose_computers_the_course_says(self, tmp_path, make):
        make(config='[exam]\ncomputers = "loan"\n')
        assert _status(tmp_path)["new"]["computers"] == "loan" == _one(tmp_path)["computers"]

    def test_a_course_with_nn_prefixes_cannot_make_one(self, tmp_path):
        (tmp_path / "config.toml").write_text("course_id = 1\n", encoding="utf-8")
        new = _status(tmp_path)["new"]
        assert new["possible"] is False and "Course Board" in new["why_not"]

    def test_status_writes_nothing(self, tmp_path, make):
        make(seb=True, uploaded=True)
        before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
        _status(tmp_path, _Course(_module()))
        assert {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()} == before


# ---------------------------------------------------------------------------
# --json
# ---------------------------------------------------------------------------

def _json(monkeypatch, capsys, root, *argv):
    monkeypatch.setattr(sys, "argv", ["cqs exam", str(root), *argv, "--json"])
    rc = exam.main()
    lines = [l for l in capsys.readouterr().out.splitlines() if l.startswith("EXAM_RESULT_JSON:")]
    assert len(lines) == 1
    result = json.loads(lines[0].partition(":")[2])
    assert (rc == 0) == result["success"]
    return result


class TestJson:

    def test_status_with_what_cqs_check_finds(self, tmp_path, make, monkeypatch, capsys):
        d = make(synced=False)
        (d / "kvitto.qmd").write_text('---\ntitle: "K"\ncanvas:\n  type: page\n---\n\n[x](nope.png)\n',
                                      encoding="utf-8")
        out = _json(monkeypatch, capsys, tmp_path, "status", "--offline")
        got = out["status"]["sittings"][0]
        assert any("seb:quit" in p["message"] and p["file"] == f"{SITTING}/_module.yml" for p in got["problems"])
        assert any(p["file"] == f"{SITTING}/kvitto.qmd" for p in got["problems"])
        assert got["next"] == "write"

    def test_a_total_that_is_missing_is_on_the_card_with_the_quiz_file(self, tmp_path, make, monkeypatch, capsys):
        d = make(synced=False)
        with open(d / "tentaquiz.qmd", "a", encoding="utf-8") as f:
            f.write(QUESTION)

        def problems():
            return _json(monkeypatch, capsys, tmp_path, "status", "--offline")["status"]["sittings"][0]["problems"]
        problem, = problems()
        assert (problem["level"], problem["file"]) == ("warning", f"{SITTING}/tentaquiz.qmd")
        assert "write points: 1 there" in problem["message"]
        quiz = (d / "tentaquiz.qmd").read_text(encoding="utf-8")
        (d / "tentaquiz.qmd").write_text(quiz.replace("  type: new_quiz\n", "  type: new_quiz\n  points: 1\n"),
                                         encoding="utf-8")
        assert problems() == []

    def test_status_says_why_canvas_was_not_reached(self, tmp_path, make, monkeypatch, capsys):
        make()
        monkeypatch.setattr("handlers.config.get_api_credentials", lambda root: ("https://x", ""))
        out = _json(monkeypatch, capsys, tmp_path, "status")
        assert out["status"]["problems"][0]["code"] == "no_credentials"
        assert out["status"]["sittings"][0]["state"] == "synced"

    def test_new(self, tmp_path, monkeypatch, capsys):
        (tmp_path / "config.toml").write_text("course_id = 1\n", encoding="utf-8")
        (tmp_path / "_modules.yml").write_text("", encoding="utf-8")
        out = _json(monkeypatch, capsys, tmp_path, "new", "Tentamen", "--date", "2027-01-15")
        assert out["dir"] == "Tentamen 2027-01-15" and out["quiz"].startswith(out["dir"] + "/")
        assert "Control word" in out["output"]
        again = _json(monkeypatch, capsys, tmp_path, "new", "Tentamen", "--date", "2027-01-15")
        assert not again["success"] and "already exists" in again["error"] and again["force"] is None

    def test_open_says_when_force_would_help(self, tmp_path, make, monkeypatch, capsys):
        make()
        out = _json(monkeypatch, capsys, tmp_path, "open")
        assert "does not exist" in out["error"] and out["force"] == "to open without it"
        assert "--force" not in out["error"]

    def test_close_gives_its_plan(self, tmp_path, make, monkeypatch, capsys):
        make(when=AFTER)
        out = _json(monkeypatch, capsys, tmp_path, "close", "--dry-run")
        assert out["success"] and out["plan"].startswith("In Canvas:") and "delete the page" in out["plan"]
        assert "dry-run" not in out["plan"]

    def test_close_during_the_exam(self, tmp_path, make, monkeypatch, capsys):
        make(when=DURING)
        out = _json(monkeypatch, capsys, tmp_path, "close", "--dry-run")
        assert "open until" in out["error"] and out["force"] == "to close it now"

    def test_canvas_refusing_is_an_error_not_a_traceback(self, tmp_path, make, monkeypatch, capsys):
        make(seb=True, uploaded=True)

        def refuse(root, course_id):
            raise RuntimeError("Unauthorized")
        monkeypatch.setattr(exam, "_canvas_course", refuse)
        out = _json(monkeypatch, capsys, tmp_path, "open")
        assert out["error"] == "RuntimeError: Unauthorized" and out["success"] is False

    def test_a_broken_config(self, tmp_path, monkeypatch, capsys):
        (tmp_path / "config.toml").write_text("course_id = \n", encoding="utf-8")
        out = _json(monkeypatch, capsys, tmp_path, "status", "--offline")
        assert not out["success"] and "config.toml cannot be read" in out["error"]


class TestStatusInTheTerminal:

    def test_it_names_the_next_command(self, tmp_path, make, monkeypatch, capsys):
        d = make(synced=False)
        with open(d / "tentaquiz.qmd", "a", encoding="utf-8") as f:
            f.write(QUESTION)
        monkeypatch.setattr(sys, "argv", ["cqs exam", str(tmp_path), "status", "--offline"])
        assert exam.main() == 0
        out = capsys.readouterr().out
        assert "Draft." in out and "Next: cqs sync" in out and "Canvas was not asked" in out

    def test_guides_that_are_out_of_date(self, tmp_path, make, monkeypatch, capsys):
        """The panel makes them again by itself. In a terminal someone must be told, or
        prints yesterday's times."""
        d = make()

        def out(*argv):
            monkeypatch.setattr(sys, "argv", ["cqs exam", str(tmp_path), *argv])
            assert exam.main() == 0
            return capsys.readouterr().out
        assert f'cqs exam guides "{SITTING}"' in out("status", "--offline")
        out("guides")
        assert "cqs exam guides" not in out("status", "--offline")
        text = (d / "tentaquiz.qmd").read_text(encoding="utf-8")
        (d / "tentaquiz.qmd").write_text(text.replace("time_limit: 14400", "time_limit: 7200"), encoding="utf-8")
        assert "something they say has changed" in out("status", "--offline")

    def test_no_sitting(self, tmp_path, monkeypatch, capsys):
        (tmp_path / "config.toml").write_text("course_id = 1\n", encoding="utf-8")
        (tmp_path / "_modules.yml").write_text("", encoding="utf-8")
        monkeypatch.setattr(sys, "argv", ["cqs exam", str(tmp_path), "status", "--offline"])
        assert exam.main() == 0
        assert "cqs exam new" in capsys.readouterr().out


class TestTimeLimit:

    @pytest.fixture
    def course(self, tmp_path):
        (tmp_path / "config.toml").write_text("course_id = 1\n", encoding="utf-8")
        (tmp_path / "_modules.yml").write_text("", encoding="utf-8")
        return tmp_path

    def _new(self, monkeypatch, capsys, root, *argv):
        return _json(monkeypatch, capsys, root, "new", "Tentamen", "--date", "2027-01-15",
                     "--start", "08:00", "--end", "12:00", *argv)

    def test_shorter_than_the_exam(self, course, monkeypatch, capsys):
        from handlers.exam_sitting import canvas_meta
        out = self._new(monkeypatch, capsys, course, "--time-limit", "180")
        assert canvas_meta(str(course / out["quiz"]))["time_limit"] == 180 * 60

    @pytest.mark.parametrize("minutes, fragment", [("300", "longer than the exam"), ("0", "in minutes")])
    def test_one_that_cannot_be(self, course, monkeypatch, capsys, minutes, fragment):
        out = self._new(monkeypatch, capsys, course, "--time-limit", minutes)
        assert fragment in out["error"] and not (course / "Tentamen 2027-01-15").exists()


def test_every_step_has_a_button():
    """The panel draws what STEPS names. A step it does not know would be a missing button."""
    view = Path(__file__).parents[2] / "extension" / "src" / "providers" / "examsView.ts"
    block = re.search(r"const STEPS[^=]*= \{\n(.*?)\n\};", view.read_text(encoding="utf-8"), re.S).group(1)
    assert set(re.findall(r"^  (\w+): \{", block, re.M)) == set(es.STEPS)
