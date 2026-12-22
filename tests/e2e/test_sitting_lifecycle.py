"""End-to-end: an exam sitting from cqs exam new to cqs exam close (#66, #68, #80).

Sittings need order files, and the E2E fixture uses NN_ prefixes, so the test
builds its own small course folder and syncs it into the test course one file
at a time (--only). A full sync of a second folder would prune the fixture's
uploaded files. Everything the test makes in Canvas is removed at the end, so
the course is left as the other tests expect.

The lifecycle runs once; each test checks one moment of it.
"""

import os
import plistlib
import re
import sys

import pytest

from handlers.content_utils import load_sync_map
from handlers.course_layout import load_layout
from handlers.exam_sitting import canvas_meta, course_sitting_problems, find_sittings
from handlers.exam_templates import read_control_word
from handlers.new_quiz_api import NewQuizAPIClient
from tests.e2e.canvas_helpers import run_sync

pytestmark = pytest.mark.canvas

NAME = "E2E Tentamen"
DATE = "2026-01-15"                  # in the past: the quiz is over, so close needs no --force
SITTING = f"{NAME} {DATE}"
QUESTION = (':::: {.question name="Addition" points_possible="1"}\n\nWhat is 1 + 1?\n\n'
            '- [x] 2\n- [ ] 3\n\n::::\n')
SEB_FILE = "MECH201-E2E-Tentamen-2026-01-15.seb"
INFO_TITLE = f"{SITTING} information"     # the page outside the sitting with the download box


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


def _cleanup(course, page_ids, file_ids=()):
    module = _module(course)
    if module:
        module.delete()
    for pid in page_ids:
        try:
            course.get_page(pid).delete()
        except Exception:
            pass
    for fid in file_ids:
        try:
            course.get_file(fid).delete()
        except Exception:
            pass
    for a in course.get_assignments(search_term=SITTING):
        if a.name == SITTING:
            a.delete()


def _quiz(creds, assignment_id):
    return NewQuizAPIClient(creds["api_url"], creds["api_token"]).get_quiz(creds["course_id"], assignment_id)


def _next_after(course, assignment_id):
    """The item Canvas's Next button under an assignment leads to, from the module
    item sequence the button is drawn from."""
    resp = course._requester.request(
        "GET", f"courses/{course.id}/module_item_sequence",
        asset_type="Assignment", asset_id=assignment_id)
    items = resp.json().get("items") or []
    return (items[0] or {}).get("next") if items else None


@pytest.fixture(scope="module")
def lifecycle(canvas_course, e2e_credentials, tmp_path_factory):
    creds = e2e_credentials
    root = tmp_path_factory.mktemp("sitting_course")
    # The download box goes on Info.qmd, not the front page: syncing a front page would
    # replace the fixture course's own.
    (root / "config.toml").write_text(
        f'course_id = {creds["course_id"]}\ncourse_code = "MECH201"\nlanguage = "swedish"\n'
        'timezone = "Europe/Stockholm"\n[exam]\naccess_code = true\nlink_page = "Info.qmd"\n'
        '[seb]\nlogin_hosts = ["login.microsoftonline.com"]\n',
        encoding="utf-8")
    (root / "_modules.yml").write_text("# The E2E sitting course\n- Info.qmd\n", encoding="utf-8")
    (root / "Info.qmd").write_text(f'---\ntitle: "{INFO_TITLE}"\ncanvas:\n  type: page\n---\n\n'
                                   'Om tentan.\n', encoding="utf-8")
    saved_env = {k: os.environ.get(k) for k in ("CANVAS_API_URL", "CANVAS_API_TOKEN")}
    os.environ["CANVAS_API_URL"] = creds["api_url"]
    os.environ["CANVAS_API_TOKEN"] = creds["api_token"]
    state, page_ids, file_ids = {}, [], []
    try:
        rc, out = _exam(root, "new", NAME, "--date", DATE, "--start", "08:00", "--end", "12:00")
        assert rc == 0, out
        d = root / SITTING
        # Text mode, as a teacher's tool would append: on Windows the question ends in
        # CRLF while cqs exam new wrote LF. Open and close must cope with the mix.
        with open(d / "tentaquiz.qmd", "a", encoding="utf-8") as f:
            f.write("\n" + QUESTION)
        state["token"] = find_sittings(str(root))[0].exam.quit_token
        state["code"] = canvas_meta(str(d / "tentaquiz.qmd"))["access_code"]
        state["word"] = read_control_word((d / "kvitto.qmd").read_text(encoding="utf-8"))
        state["check_before"] = course_sitting_problems(str(root), load_layout(str(root)))

        # The quiz first, so the start page's links to it and the receipt resolve.
        for name in ("tentaquiz.qmd", "kvitto.qmd", "seb_start.qmd"):
            _sync(root, creds, f"{SITTING}/{name}")
        sync_map = load_sync_map(str(root))
        ids = {n: sync_map[f"{SITTING}/{n}"]["id"] for n in ("seb_start.qmd", "tentaquiz.qmd", "kvitto.qmd")}
        page_ids[:] = [ids["seb_start.qmd"], ids["kvitto.qmd"]]
        icon = sync_map.get(f"{SITTING}/seb_home_button.png") or {}
        if icon.get("id"):
            file_ids.append(icon["id"])
        state["ids"] = ids
        module, quiz = _module(canvas_course), _quiz(creds, ids["tentaquiz.qmd"])
        state["synced"] = {
            "module": module,
            "items": list(module.get_module_items()) if module else [],
            "receipt": canvas_course.get_page(ids["kvitto.qmd"]),
            "start": canvas_course.get_page(ids["seb_start.qmd"]),
            "next_after_quiz": _next_after(canvas_course, ids["tentaquiz.qmd"]),
            "instructions": quiz.get("instructions") or "",
            "settings": quiz.get("quiz_settings") or {},
        }

        # Before cqs exam seb, open refuses: there is no file to download yet.
        state["open_too_early_rc"], state["open_too_early_out"] = _exam(root, "open")

        state["seb_rc"], state["seb_out"] = _exam(root, "seb", "--no-password")
        seb_path = d / SEB_FILE
        state["seb"] = plistlib.loads(seb_path.read_bytes()) if seb_path.exists() else None
        state["info_after_seb"] = (root / "Info.qmd").read_text(encoding="utf-8")
        state["check_after_seb"] = course_sitting_problems(
            str(root), load_layout(str(root)), load_sync_map(str(root)))

        # The sync uploads the .seb with the page that links it.
        _sync(root, creds, "Info.qmd")
        sync_map = load_sync_map(str(root))
        page_ids.append(sync_map["Info.qmd"]["id"])
        seb_entry = sync_map.get(f"{SITTING}/{SEB_FILE}") or {}
        if seb_entry.get("id"):
            file_ids.append(seb_entry["id"])
        state["seb_file_id"] = seb_entry.get("id")
        state["info_page"] = canvas_course.get_page(sync_map["Info.qmd"]["id"])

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
            "info": (root / "Info.qmd").read_text(encoding="utf-8"),
        }
        # The page without the box, synced: Canvas no longer links the file.
        _sync(root, creds, "Info.qmd")
        state["info_page_after_close"] = canvas_course.get_page(page_ids[-1])

        # The quiz stays sync-managed: a sync after the close finds it again. This one
        # also takes the access code away, as the user guide says to.
        quiz_file = d / "tentaquiz.qmd"
        quiz_file.write_bytes(re.sub(rb"access_code: \S+", b'access_code: ""', quiz_file.read_bytes()))
        _sync(root, creds, f"{SITTING}/tentaquiz.qmd")
        state["resynced"] = {
            "settings": _quiz(creds, ids["tentaquiz.qmd"]).get("quiz_settings") or {},
            "quizzes": [a for a in canvas_course.get_assignments(search_term=SITTING) if a.name == SITTING],
            "in_modules": [i for m in canvas_course.get_modules() for i in m.get_module_items()
                           if getattr(i, "content_id", None) == ids["tentaquiz.qmd"]],
            "id": load_sync_map(str(root))[f"{SITTING}/tentaquiz.qmd"]["id"],
        }
        state["root"] = root
        yield state
    finally:
        _cleanup(canvas_course, page_ids, file_ids)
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

    def test_canvas_wants_the_access_code_in_the_file(self, lifecycle):
        """[exam] access_code = true (#80). The whole code: Canvas documents no longest
        length, and a code cut short would keep every student out."""
        settings = lifecycle["synced"]["settings"]
        assert re.fullmatch(r"[a-z]+-[a-z]+-\d{3}", lifecycle["code"])
        assert settings.get("require_student_access_code") is True, settings
        assert settings.get("student_access_code") == lifecycle["code"], settings

    def test_the_receipt_page_has_the_sittings_quit_url(self, lifecycle):
        body = lifecycle["synced"]["receipt"].body
        assert f"/pages/seb-quit-{lifecycle['token']}" in body
        assert "seb:quit" not in body

    def test_the_start_page_links_the_quiz_and_the_receipt(self, lifecycle):
        body = lifecycle["synced"]["start"].body
        assert f"/assignments/{lifecycle['ids']['tentaquiz.qmd']}" in body
        assert f"/pages/{lifecycle['synced']['receipt'].url}" in body

    def test_next_after_the_quiz_is_the_receipt_page(self, lifecycle):
        """Canvas's Next button under the quiz: the student's way to the receipt page once
        the quiz is submitted. Whether SEB follows it is for the next trial."""
        nxt = lifecycle["synced"]["next_after_quiz"]
        assert nxt is not None, "Canvas shows no Next button under the quiz"
        assert nxt.get("type") == "Page" and nxt.get("title") == f"Inlämnad: {SITTING}", nxt

    def test_the_quiz_says_how_to_reach_the_receipt_page_with_the_icon(self, lifecycle):
        """The instructions name SEB's home button and show it, uploaded to Canvas."""
        html = lifecycle["synced"]["instructions"]
        assert "När du har lämnat in" in html, html
        assert 'alt="|◀"' in html and "/files/" in html and "seb_home_button.png\"" not in html, html

    def test_the_start_page_shows_the_icon(self, lifecycle):
        import re
        body = lifecycle["synced"]["start"].body
        img = re.search(r'<img[^>]*alt="\|◀"[^>]*>', body)
        assert img and "/files/" in img.group(0), body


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

    def test_blocked_pages_show_their_address(self, lifecycle):
        assert lifecycle["seb"]["browserWindowShowURL"] == 1

    def test_canvas_login_is_let_through(self, lifecycle):
        """The redirects from <host>/login, followed for real: none is blocked."""
        out = lifecycle["seb_out"]
        assert "redirects from /login are let through" in out, out
        exprs = [r["expression"] for r in lifecycle["seb"]["URLFilterRules"]]
        assert any(e.endswith("/SAML2/*") for e in exprs)

    def test_the_download_box_is_on_the_link_page(self, lifecycle):
        from handlers.seb_link import begin_line
        text = lifecycle["info_after_seb"]
        assert begin_line(SITTING) in text and f"]({SITTING}/{SEB_FILE})" in text

    def test_the_sync_uploads_the_file_with_the_page(self, lifecycle):
        fid = lifecycle["seb_file_id"]
        assert fid, "the sync map has no Canvas file for the .seb"
        assert f"/files/{fid}" in lifecycle["info_page"].body


class TestOpen:

    def test_refused_before_there_is_a_file_to_download(self, lifecycle):
        assert lifecycle["open_too_early_rc"] == 2, lifecycle["open_too_early_out"]
        assert "cqs exam seb" in lifecycle["open_too_early_out"]

    def test_published(self, lifecycle):
        o = lifecycle["opened"]
        assert lifecycle["open_rc"] == 0, lifecycle["open_out"]
        assert o["module"].published is True
        assert all(i.published for i in o["items"])

    def test_ends_with_the_codes_for_the_supervisor(self, lifecycle):
        out = lifecycle["open_out"]
        end = out.partition("For the exam supervisor:")[2]
        assert lifecycle["code"] in end and lifecycle["word"] in end, out
        assert "changed since the last sync" not in out


class TestClose:

    def test_the_module_and_pages_are_gone(self, lifecycle):
        c = lifecycle["closed"]
        assert lifecycle["close_rc"] == 0, lifecycle["close_out"]
        assert c["module"] is None
        assert c["pages_gone"] == {"seb_start.qmd": True, "kvitto.qmd": True}

    def test_the_quiz_stays(self, lifecycle):
        assert lifecycle["closed"]["quiz"].name == SITTING

    def test_the_download_box_is_taken_out(self, lifecycle):
        """The trial: close left the link, so a student could start SEB with a closed
        sitting's file."""
        from handlers.seb_link import begin_line
        assert begin_line(SITTING) not in lifecycle["closed"]["info"]
        assert SEB_FILE not in lifecycle["closed"]["info"]
        assert "Took the download box out of Info.qmd" in lifecycle["close_out"]
        assert f"/files/{lifecycle['seb_file_id']}" not in lifecycle["info_page_after_close"].body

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

    def test_an_empty_access_code_takes_it_away(self, lifecycle):
        settings = lifecycle["resynced"]["settings"]
        assert settings.get("require_student_access_code") is False, settings
        assert not settings.get("student_access_code"), settings

    def test_cqs_check_has_no_errors(self, lifecycle):
        from validate_content import validate_path
        reports = validate_path(str(lifecycle["root"]))
        errors = [(r.path, i.message) for r in reports for i in r.issues if i.level == "ERROR"]
        assert errors == []
