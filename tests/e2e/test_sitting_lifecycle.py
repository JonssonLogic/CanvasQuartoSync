"""End-to-end: an exam sitting from cqs exam new to cqs exam close (#66, #68).

Sittings need order files, and the E2E fixture uses NN_ prefixes, so the test
builds its own small course folder and syncs it into the test course one file
at a time (--only). A full sync of a second folder would prune the fixture's
uploaded files. Everything the test makes in Canvas is removed at the end, so
the course is left as the other tests expect.

The lifecycle runs once; each test checks one moment of it.
"""

import os
import plistlib
import sys

import pytest

from handlers.content_utils import load_sync_map
from handlers.course_layout import load_layout
from handlers.exam_sitting import course_sitting_problems, find_sittings
from tests.e2e.canvas_helpers import run_sync

pytestmark = pytest.mark.canvas

NAME = "E2E Tentamen"
DATE = "2026-01-15"                  # in the past: the quiz is over, so close needs no --force
SITTING = f"{NAME} {DATE}"
QUESTION = (':::: {.question name="Addition" points_possible="1"}\n\nWhat is 1 + 1?\n\n'
            '- [x] 2\n- [ ] 3\n\n::::\n')


def _exam(root, *argv):
    """Run cqs exam; ``(exit code, what it printed)``, so a failing step can say why."""
    import contextlib
    import io
    import exam
    saved, out = sys.argv, io.StringIO()
    sys.argv = ["cqs exam", str(root), *argv]
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            rc = exam.main()
    finally:
        sys.argv = saved
    return rc, out.getvalue()


def _module(course):
    return next((m for m in course.get_modules() if m.name == SITTING), None)


def _sync(root, creds, rel):
    result = run_sync(str(root), creds["course_id"], creds["api_url"], creds["api_token"], "--only", rel)
    assert result.returncode == 0, f"sync of {rel} failed:\n{result.stdout}\n{result.stderr}"


def _cleanup(course, page_ids):
    module = _module(course)
    if module:
        module.delete()
    for pid in page_ids:
        try:
            course.get_page(pid).delete()
        except Exception:
            pass
    for a in course.get_assignments(search_term=SITTING):
        if a.name == SITTING:
            a.delete()


@pytest.fixture(scope="module")
def lifecycle(canvas_course, e2e_credentials, tmp_path_factory):
    creds = e2e_credentials
    root = tmp_path_factory.mktemp("sitting_course")
    (root / "config.toml").write_text(
        f'course_id = {creds["course_id"]}\ncourse_code = "MECH201"\nlanguage = "swedish"\n'
        'timezone = "Europe/Stockholm"\n[seb]\nlogin_hosts = ["login.microsoftonline.com"]\n',
        encoding="utf-8")
    (root / "_modules.yml").write_text("# The E2E sitting course\n", encoding="utf-8")
    saved_env = {k: os.environ.get(k) for k in ("CANVAS_API_URL", "CANVAS_API_TOKEN")}
    os.environ["CANVAS_API_URL"] = creds["api_url"]
    os.environ["CANVAS_API_TOKEN"] = creds["api_token"]
    state, page_ids = {}, []
    try:
        rc, out = _exam(root, "new", NAME, "--date", DATE, "--start", "08:00", "--end", "12:00")
        assert rc == 0, out
        d = root / SITTING
        # Text mode, as a teacher's tool would append: on Windows the question ends in
        # CRLF while cqs exam new wrote LF. Open and close must cope with the mix.
        with open(d / "tentaquiz.qmd", "a", encoding="utf-8") as f:
            f.write("\n" + QUESTION)
        state["token"] = find_sittings(str(root))[0].exam.quit_token
        state["check_before"] = course_sitting_problems(str(root), load_layout(str(root)))

        # The quiz first, so the start page's links to it and the receipt resolve.
        for name in ("tentaquiz.qmd", "kvitto.qmd", "seb_start.qmd"):
            _sync(root, creds, f"{SITTING}/{name}")
        sync_map = load_sync_map(str(root))
        ids = {n: sync_map[f"{SITTING}/{n}"]["id"] for n in ("seb_start.qmd", "tentaquiz.qmd", "kvitto.qmd")}
        page_ids[:] = [ids["seb_start.qmd"], ids["kvitto.qmd"]]
        state["ids"] = ids
        module = _module(canvas_course)
        state["synced"] = {
            "module": module,
            "items": list(module.get_module_items()) if module else [],
            "receipt": canvas_course.get_page(ids["kvitto.qmd"]),
            "start": canvas_course.get_page(ids["seb_start.qmd"]),
        }

        state["seb_rc"], state["seb_out"] = _exam(root, "seb", "--no-password")
        seb_path = d / "MECH201-E2E-Tentamen-2026-01-15.seb"
        state["seb"] = plistlib.loads(seb_path.read_bytes()) if seb_path.exists() else None
        state["check_after_seb"] = course_sitting_problems(
            str(root), load_layout(str(root)), load_sync_map(str(root)))

        state["open_rc"], state["open_out"] = _exam(root, "open")
        module = _module(canvas_course)
        state["opened"] = {"module": module, "items": list(module.get_module_items()) if module else []}

        state["close_rc"], state["close_out"] = _exam(root, "close", "--yes")
        gone = {}
        for name in ("seb_start.qmd", "kvitto.qmd"):
            try:
                canvas_course.get_page(ids[name])
                gone[name] = False
            except Exception:
                gone[name] = True
        state["closed"] = {
            "module": _module(canvas_course),
            "pages_gone": gone,
            "quiz": canvas_course.get_assignment(ids["tentaquiz.qmd"]),
            "modules_yml": (root / "_modules.yml").read_text(encoding="utf-8"),
            "sitting": find_sittings(str(root))[0],
        }

        # The quiz stays sync-managed: a sync after the close finds it again.
        _sync(root, creds, f"{SITTING}/tentaquiz.qmd")
        state["resynced"] = {
            "quizzes": [a for a in canvas_course.get_assignments(search_term=SITTING) if a.name == SITTING],
            "in_modules": [i for m in canvas_course.get_modules() for i in m.get_module_items()
                           if getattr(i, "content_id", None) == ids["tentaquiz.qmd"]],
            "id": load_sync_map(str(root))[f"{SITTING}/tentaquiz.qmd"]["id"],
        }
        state["root"] = root
        yield state
    finally:
        _cleanup(canvas_course, page_ids)
        for k, v in saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


class TestNewAndSync:

    def test_a_new_sitting_passes_its_checks(self, lifecycle):
        assert lifecycle["check_before"] == {}

    def test_the_module_is_in_order_and_unpublished(self, lifecycle):
        s = lifecycle["synced"]
        assert s["module"] is not None, "the sitting's module was not created"
        assert s["module"].require_sequential_progress is True
        assert s["module"].published is False
        titles = [i.title for i in s["items"]]
        assert titles == [f"SEB-start: {SITTING}", SITTING, f"Inlämnad: {SITTING}"]
        assert not any(getattr(i, "published", False) for i in s["items"])

    def test_the_quiz_must_be_submitted(self, lifecycle):
        quiz = lifecycle["synced"]["items"][1]
        assert (quiz.completion_requirement or {}).get("type") == "must_submit"

    def test_the_receipt_page_has_the_sittings_quit_url(self, lifecycle):
        body = lifecycle["synced"]["receipt"].body
        assert f"/pages/seb-quit-{lifecycle['token']}" in body
        assert "seb:quit" not in body

    def test_the_start_page_links_the_quiz_and_the_receipt(self, lifecycle):
        body = lifecycle["synced"]["start"].body
        assert f"/assignments/{lifecycle['ids']['tentaquiz.qmd']}" in body
        assert f"/pages/{lifecycle['synced']['receipt'].url}" in body


class TestSebFile:

    def test_written(self, lifecycle):
        assert lifecycle["seb_rc"] == 0 and lifecycle["seb"] is not None, lifecycle["seb_out"]

    def test_starts_at_the_start_page(self, lifecycle):
        start = lifecycle["synced"]["start"]
        assert lifecycle["seb"]["startURL"].endswith(f"/pages/{start.url}")

    def test_lets_this_quiz_through(self, lifecycle):
        exprs = [r["expression"] for r in lifecycle["seb"]["URLFilterRules"]]
        assert any(e.endswith(f"/assignments/{lifecycle['ids']['tentaquiz.qmd']}") for e in exprs)

    def test_the_new_quizzes_host_comes_from_canvas(self, lifecycle):
        """#66 guessed the host is in the quiz assignment's LTI launch URL."""
        exprs = [r["expression"] for r in lifecycle["seb"]["URLFilterRules"]]
        assert any("quiz" in e and "/" not in e for e in exprs), exprs

    def test_quit_url_matches_the_receipt_page(self, lifecycle):
        assert lifecycle["seb"]["quitURL"].endswith(f"/pages/seb-quit-{lifecycle['token']}")
        assert lifecycle["seb"]["quitURL"] in lifecycle["synced"]["receipt"].body

    def test_cqs_check_is_satisfied(self, lifecycle):
        assert lifecycle["check_after_seb"] == {}


class TestOpen:

    def test_published(self, lifecycle):
        o = lifecycle["opened"]
        assert lifecycle["open_rc"] == 0, lifecycle["open_out"]
        assert o["module"].published is True
        assert all(i.published for i in o["items"])


class TestClose:

    def test_the_module_and_pages_are_gone(self, lifecycle):
        c = lifecycle["closed"]
        assert lifecycle["close_rc"] == 0, lifecycle["close_out"]
        assert c["module"] is None
        assert c["pages_gone"] == {"seb_start.qmd": True, "kvitto.qmd": True}

    def test_the_quiz_stays(self, lifecycle):
        assert lifecycle["closed"]["quiz"].name == SITTING

    def test_the_quiz_is_listed_alone(self, lifecycle):
        c = lifecycle["closed"]
        assert f"- {SITTING}/tentaquiz.qmd" in c["modules_yml"]
        assert c["sitting"].exam.closed and not c["sitting"].is_module

    def test_a_later_sync_keeps_the_same_quiz_outside_the_modules(self, lifecycle):
        r = lifecycle["resynced"]
        quiz_id = str(lifecycle["ids"]["tentaquiz.qmd"])       # the sync map holds it as text
        assert len(r["quizzes"]) == 1 and str(r["quizzes"][0].id) == quiz_id
        assert str(r["id"]) == quiz_id
        assert r["in_modules"] == []

    def test_cqs_check_has_no_errors(self, lifecycle):
        from validate_content import validate_path
        reports = validate_path(str(lifecycle["root"]))
        errors = [(r.path, i.message) for r in reports for i in r.issues if i.level == "ERROR"]
        assert errors == []
