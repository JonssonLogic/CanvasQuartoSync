"""End-to-end: an exam sitting from cqs exam new to cqs exam close and delete (#66, #68, #80, #69).

Sittings need order files, and the E2E fixture uses NN_ prefixes, so the test
builds its own small course folder and syncs it into the test course one file
at a time (--only). A full sync of a second folder would prune the fixture's
uploaded files. Everything the test makes in Canvas is removed at the end, so
the course is left as the other tests expect.

The lifecycle runs once; each test checks one moment of it.
"""

import json
import os
import plistlib
import re
import shutil
import sys
from types import SimpleNamespace

import pytest

from handlers.content_utils import load_sync_map
from handlers.course_layout import load_layout
from handlers.exam_sitting import canvas_meta, course_sitting_problems, find_sittings
from handlers.exam_guides import pdf_path, read_course
from handlers.exam_templates import read_control_word
from handlers.module_structure import content_object, root_kind
from handlers.new_quiz_api import NewQuizAPIClient
from tests.e2e.canvas_helpers import run_sync

pytestmark = pytest.mark.canvas

NAME = "E2E Tentamen"
DATE = "2026-01-15"                  # in the past: the quiz is over, so close needs no --force
SITTING = f"{NAME} {DATE}"
DRY_RUN = f"E2E Provkörning {DATE}"  # a second one, to delete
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


def _status(root):
    """The sitting as the Exams panel gets it, with what Canvas says now."""
    _, out = _exam(root, "status", "--json")
    line, = [x for x in out.splitlines() if x.startswith("EXAM_RESULT_JSON:")]
    result = json.loads(line.partition(":")[2])
    assert result["success"] and result["status"]["connected"], out
    return result["status"]["sittings"][0]


def _module(course, name=SITTING):
    return next((m for m in course.get_modules() if m.name == name), None)


def _made(root, folder):
    """``{path: (kind, id)}`` of what the sync has made in Canvas from the files in a folder."""
    return {rel: (root_kind(os.path.join(root, rel), entry), entry["id"])
            for rel, entry in load_sync_map(str(root)).items() if rel.startswith(folder + "/")}


def _still_there(course, made):
    """Which of these files' pages, quizzes and files Canvas still has."""
    from canvasapi.exceptions import ResourceDoesNotExist
    out = []
    for rel, (kind, canvas_id) in made.items():
        try:
            content_object(course, kind, canvas_id)
            out.append(rel)
        except ResourceDoesNotExist:
            pass
    return out


def _sync(root, creds, rel):
    result = run_sync(str(root), creds["course_id"], creds["api_url"], creds["api_token"], "--only", rel)
    assert result.returncode == 0, f"sync of {rel} failed:\n{result.stdout}\n{result.stderr}"


def _cleanup(course, page_ids, file_ids=()):
    for name in (SITTING, DRY_RUN):
        module = _module(course, name)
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
    for name in (SITTING, DRY_RUN):
        for a in course.get_assignments(search_term=name):
            if a.name == name:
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
        state["password"] = find_sittings(str(root))[0].exam.quit_password
        state["code"] = canvas_meta(str(d / "tentaquiz.qmd"))["access_code"]
        state["word"] = read_control_word((d / "kvitto.qmd").read_text(encoding="utf-8"))
        state["check_before"] = course_sitting_problems(str(root), load_layout(str(root)))
        panel = state["panel"] = {"new": _status(root)}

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
        # The exam's total: a new exam has none in its file. The teacher writes it, and syncs.
        quiz_file = d / "tentaquiz.qmd"
        quiz_file.write_bytes(quiz_file.read_bytes().replace(b"  type: new_quiz", b"  type: new_quiz\n  points: 1", 1))
        _sync(root, creds, f"{SITTING}/tentaquiz.qmd")
        state["totals"] = [q.get("points_possible") for q in (quiz, _quiz(creds, ids["tentaquiz.qmd"]))]
        panel["synced"] = _status(root)

        # Before cqs exam seb, open refuses: there is no file to download yet.
        state["open_too_early_rc"], state["open_too_early_out"] = _exam(root, "open")

        # Info.qmd before the link is on it, and after each command. The Exams panel makes the
        # file with --no-link.
        info = root / "Info.qmd"
        texts = state["info_texts"] = {"before": info.read_text(encoding="utf-8")}
        state["seb_rc"], state["seb_out"] = _exam(root, "seb", "--no-link")
        texts["seb --no-link"] = info.read_text(encoding="utf-8")
        seb_path = d / SEB_FILE
        state["seb"] = plistlib.loads(seb_path.read_bytes()) if seb_path.exists() else None

        # The receipt page gets a new title, and with it a new address in Canvas.
        receipt = d / "kvitto.qmd"
        receipt.write_bytes(receipt.read_bytes().replace("Inlämnad: ".encode(), "Klar: ".encode(), 1))
        _sync(root, creds, f"{SITTING}/kvitto.qmd")
        renamed = state["renamed"] = {"receipt": canvas_course.get_page(ids["kvitto.qmd"])}
        renamed["status"] = _status(root)
        renamed["open_rc"], renamed["open_out"] = _exam(root, "open")
        _sync(root, creds, f"{SITTING}/seb_start.qmd")
        renamed["start"] = canvas_course.get_page(ids["seb_start.qmd"])
        renamed["seb_rc"], renamed["seb_out"] = _exam(root, "seb")
        texts["seb, refused"] = info.read_text(encoding="utf-8")
        for command in ("seb --force", "link --remove", "link"):
            rc, out = _exam(root, *command.split())
            assert rc == 0, out
            texts[command] = linked = info.read_text(encoding="utf-8")
        renamed["seb"] = plistlib.loads(seb_path.read_bytes())

        state["check_after_seb"] = course_sitting_problems(
            str(root), load_layout(str(root)), load_sync_map(str(root)))

        # The sync uploads the .seb with the page that links it. Here the page links both
        # guides too, and the exam supervisor's, which holds the codes, must stay out.
        sitting = find_sittings(str(root))[0]
        guides = [f"{SITTING}/{os.path.basename(pdf_path(read_course(str(root)), sitting, which))}"
                  for which in ("student", "supervisor")]
        info.write_text(linked + "".join(f"\n[En guide]({g})\n" for g in guides), encoding="utf-8")
        _sync(root, creds, "Info.qmd")
        panel["ready"] = _status(root)
        info.write_text(linked, encoding="utf-8")
        sync_map = load_sync_map(str(root))
        guide_ids = [(sync_map.get(g) or {}).get("id") for g in guides]
        file_ids += [i for i in guide_ids if i]
        state["guide_ids"] = guide_ids
        state["supervisor_guides_in_canvas"] = [
            f.display_name for f in canvas_course.get_files(search_term="Tentavaktsguide")]
        page_ids.append(sync_map["Info.qmd"]["id"])
        seb_entry = sync_map.get(f"{SITTING}/{SEB_FILE}") or {}
        if seb_entry.get("id"):
            file_ids.append(seb_entry["id"])
        state["seb_file_id"] = seb_entry.get("id")
        state["info_page"] = canvas_course.get_page(sync_map["Info.qmd"]["id"])

        state["open_rc"], state["open_out"] = _exam(root, "open")
        module = _module(canvas_course)
        state["opened"] = {"module": module, "items": list(module.get_module_items()) if module else []}
        panel["open"] = _status(root)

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
        panel["closed"] = _status(root)
        # The page without the box, synced: Canvas no longer links the file.
        _sync(root, creds, "Info.qmd")
        state["info_page_after_close"] = canvas_course.get_page(page_ids[-1])

        # The quiz stays sync-managed: a sync after the close finds it again. This one
        # also takes the access code away, as the user guide says to.
        quiz_file.write_bytes(re.sub(rb"access_code: \S+", b'access_code: ""', quiz_file.read_bytes()))
        _sync(root, creds, f"{SITTING}/tentaquiz.qmd")
        state["resynced"] = {
            "settings": _quiz(creds, ids["tentaquiz.qmd"]).get("quiz_settings") or {},
            "quizzes": [a for a in canvas_course.get_assignments(search_term=SITTING) if a.name == SITTING],
            "in_modules": [i for m in canvas_course.get_modules() for i in m.get_module_items()
                           if getattr(i, "content_id", None) == ids["tentaquiz.qmd"]],
            "id": load_sync_map(str(root))[f"{SITTING}/tentaquiz.qmd"]["id"],
        }
        from validate_content import validate_path
        state["errors_when_closed"] = [(r.path, i.message) for r in validate_path(str(root)) for i in r.issues
                                       if i.level == "ERROR"]

        # A dry run that is only synced, with its .seb file on the page. Delete it, and then the
        # closed exam. The folders go as they do in the Exams panel, which moves them.
        rc, out = _exam(root, "new", "E2E Provkörning", "--date", DATE, "--start", "08:00", "--end", "12:00",
                        "--kind", "dry-run")
        assert rc == 0, out
        for name in ("tentaquiz.qmd", "kvitto.qmd", "seb_start.qmd"):
            _sync(root, creds, f"{DRY_RUN}/{name}")
        rc, out = _exam(root, "seb", DRY_RUN)
        assert rc == 0, out
        _sync(root, creds, "Info.qmd")
        made = {folder: _made(root, folder) for folder in (DRY_RUN, SITTING)}
        for kind, canvas_id in made[DRY_RUN].values():
            {"page": page_ids, "file": file_ids}.get(kind, []).append(canvas_id)
        deleted = state["deleted"] = {
            "made": made, "before": [rel for files in made.values() for rel in _still_there(canvas_course, files)]}
        for folder in (DRY_RUN, SITTING):
            rc, out = _exam(root, "delete", folder, "--yes", "--json")
            answer = json.loads(out.partition("EXAM_RESULT_JSON:")[2])
            deleted[folder] = {
                "answer": answer, "module": _module(canvas_course, folder), "known": _made(root, folder),
                "there": [rel for files in made.values() for rel in _still_there(canvas_course, files)],
                "pictures": [f.id for f in canvas_course.get_files(search_term="seb_home_button")],
                "modules_yml": (root / "_modules.yml").read_text(encoding="utf-8")}
            if answer["success"]:
                shutil.rmtree(root / folder)
            for page in answer.get("pages") or []:
                _sync(root, creds, page)
        deleted["info_page"] = canvas_course.get_page(load_sync_map(str(root))["Info.qmd"]["id"])
        deleted["sittings"] = find_sittings(str(root))
        # Canvas's list of submissions has the test student too. This is one attempt by each of
        # them, if the course has any, and one by somebody else.
        from handlers.exam_delete import _whose_work
        testers = [u.id for u in canvas_course.get_users(enrollment_type=["student_view"])]
        deleted["whose"] = _whose_work(canvas_course, SimpleNamespace(
            has_submitted_submissions=True, get_submissions=lambda **options: [
                SimpleNamespace(user_id=user, workflow_state="submitted") for user in [*testers, -1]]))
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

    def test_it_quits_on_the_password_in_the_supervisors_guide(self, lifecycle):
        from handlers.seb_config import hash_password
        assert lifecycle["seb"]["hashedQuitPassword"] == hash_password(lifecycle["password"])

    def test_the_download_box_comes_with_the_file_or_as_a_step_of_its_own(self, lifecycle):
        """cqs exam seb puts it on the page when it has made the file, and cqs exam link
        afterwards. With --no-link the page is left alone."""
        from handlers.seb_link import begin_line
        texts = lifecycle["info_texts"]
        boxed = texts["seb --force"]
        assert begin_line(SITTING) in boxed and f"]({SITTING}/{SEB_FILE})" in boxed
        assert {step: text == boxed for step, text in texts.items()} == {
            "before": False, "seb --no-link": False, "seb, refused": False,
            "seb --force": True, "link --remove": False, "link": True}
        assert len(set(texts.values())) == 2, texts

    def test_the_sync_uploads_the_file_with_the_page(self, lifecycle):
        fid = lifecycle["seb_file_id"]
        assert fid, "the sync map has no Canvas file for the .seb"
        assert f"/files/{fid}" in lifecycle["info_page"].body

    def test_the_supervisors_guide_is_never_uploaded(self, lifecycle):
        """Even when a page links it. The student guide on the same page is."""
        student, supervisor = lifecycle["guide_ids"]
        assert student and f"/files/{student}" in lifecycle["info_page"].body
        assert supervisor is None and lifecycle["supervisor_guides_in_canvas"] == []


class TestANewTitle:
    """Canvas makes a page's address from its title. The .seb file lets through the address
    the page had when it was made, and the start page links it."""

    def test_canvas_gives_the_page_a_new_address(self, lifecycle):
        assert lifecycle["renamed"]["receipt"].url != lifecycle["synced"]["receipt"].url

    def test_status_and_open_say_that_seb_would_block_it(self, lifecycle):
        """The start page counts as changed too: it still links the old address."""
        r = lifecycle["renamed"]
        assert r["status"]["changed"] == ["seb_start.qmd"], r["status"]
        assert any("SEB would block this page" in p["message"] for p in r["status"]["problems"]), r["status"]
        assert r["open_rc"] == 2 and "SEB would block" in r["open_out"], r["open_out"]

    def test_a_sync_gives_the_start_page_the_new_link(self, lifecycle):
        r = lifecycle["renamed"]
        assert f"/pages/{r['receipt'].url}\"" in r["start"].body, r["start"].body

    def test_a_new_file_lets_it_through(self, lifecycle):
        r = lifecycle["renamed"]
        assert r["seb_rc"] == 2 and "would change" in r["seb_out"], r["seb_out"]
        exprs = [rule["expression"] for rule in r["seb"]["URLFilterRules"]]
        assert any(e.endswith(f"/pages/{r['receipt'].url}") for e in exprs), exprs


class TestTheExamsPanel:
    """What the panel shows comes from the files and from Canvas (#69)."""

    def test_the_state_follows_the_sitting(self, lifecycle):
        assert {step: d["state"] for step, d in lifecycle["panel"].items()} == {
            "new": "draft", "synced": "synced", "ready": "ready", "open": "open", "closed": "closed"}

    @pytest.mark.parametrize("step", ["synced", "ready", "open"])
    def test_canvas_is_as_the_files_say(self, lifecycle, step):
        d = lifecycle["panel"][step]
        assert (d["canvas_problems"], d["problems"], d["changed"], d["hidden"]) == ([], [], [], []), d

    def test_it_asks_for_the_total_which_canvas_gets_from_the_file(self, lifecycle):
        """If the first total is not empty, Canvas adds up the questions itself, and
        ``total_problem()`` need not ask for one."""
        problem, = lifecycle["panel"]["new"]["problems"]
        assert problem["file"] == f"{SITTING}/tentaquiz.qmd" and "write points: 1 there" in problem["message"]
        before, after = lifecycle["totals"]
        assert not before and after == 1, lifecycle["totals"]

    def test_after_closing_it_asks_for_a_sync_that_takes_the_seb_file_away(self, lifecycle):
        d = lifecycle["panel"]["closed"]
        assert (d["seb"]["in_canvas"], d["next"]) == (True, "sync_course"), d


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
        end = out.partition("For the exam supervisor, and in their guide:")[2]
        assert all(lifecycle[k] in end for k in ("code", "word", "password")), out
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
        assert lifecycle["errors_when_closed"] == []


class TestDelete:
    """An exam that is not to be kept: a dry run that was only synced, then the closed exam."""

    def test_there_was_something_to_delete(self, lifecycle):
        d = lifecycle["deleted"]
        assert sorted(kind for kind, _ in d["made"][DRY_RUN].values()) == ["file", "file", "new_quiz", "page", "page"]
        assert set(d["made"][DRY_RUN]) <= set(d["before"]) and f"{SITTING}/tentaquiz.qmd" in d["before"]

    def test_the_dry_run_is_gone_but_not_the_picture_both_show(self, lifecycle):
        d = lifecycle["deleted"][DRY_RUN]
        assert d["answer"]["success"], d["answer"]
        assert (d["module"], d["known"], len(d["pictures"])) == (None, {}, 1)
        assert d["there"] == [rel for rel in lifecycle["deleted"]["before"]
                              if rel.startswith(SITTING) or rel.endswith("/seb_home_button.png")]
        assert DRY_RUN not in d["modules_yml"] and f"- {SITTING}/tentaquiz.qmd" in d["modules_yml"]

    def test_its_download_link_is_gone(self, lifecycle):
        d = lifecycle["deleted"]
        assert d[DRY_RUN]["answer"]["pages"] == ["Info.qmd"]
        seb, = [i for rel, (_, i) in d["made"][DRY_RUN].items() if rel.endswith(".seb")]
        assert f"/files/{seb}" not in d["info_page"].body and ".seb" not in d["info_page"].body

    def test_then_the_closed_exam_with_its_quiz_and_the_picture(self, lifecycle):
        d = lifecycle["deleted"][SITTING]
        assert d["answer"]["success"], d["answer"]
        assert (d["there"], d["known"], d["pictures"]) == ([], {}, [])
        assert d["modules_yml"] == "# The E2E sitting course\n- Info.qmd\n"
        assert lifecycle["deleted"]["sittings"] == []

    def test_the_test_student_is_not_one_of_the_students(self, lifecycle):
        assert lifecycle["deleted"]["whose"] == "1 student"
