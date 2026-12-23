"""cqs exam open and close, with Canvas stood in for (#68)."""

import io
import plistlib
import sys
from types import SimpleNamespace

import frontmatter
import pytest
from canvasapi.exceptions import ResourceDoesNotExist

import exam
from handlers.content_utils import load_sync_map, save_sync_map
from handlers.course_layout import load_layout
from handlers.exam_sitting import course_sitting_problems, find_sittings
from handlers.fingerprint import file_fingerprint
from handlers.seb_link import begin_line, box_lines
from tests.unit.test_exam_sitting import QUIZ, SITTING, _course

PAST_QUIZ = QUIZ.replace('lock_at: "2027-01-15T12:00"', 'lock_at: "2026-01-15T12:00"')


class _Item(SimpleNamespace):
    def edit(self, module_item):
        self.published = module_item["published"]


class _Module(SimpleNamespace):
    def edit(self, module):
        self.published = module["published"]

    def get_module_items(self):
        return self.items

    def delete(self):
        self.deleted = True


class _Page(SimpleNamespace):
    def delete(self):
        self.deleted = True


class _Course:
    def __init__(self, module=None, pages={11: "seb-start", 33: "inlamnad"}):
        self.module = module
        self.pages = {pid: _Page(page_id=pid, url=url) for pid, url in pages.items()}

    def get_pages(self, **options):
        return list(self.pages.values())

    def get_modules(self):
        return [self.module] if self.module else []

    def get_page(self, pid):
        if pid not in self.pages:
            raise ResourceDoesNotExist("gone")
        return self.pages[pid]


def _module(published=False):
    return _Module(name=SITTING, published=published, items=[
        _Item(title="SEB-start", published=False), _Item(title="Tentamen", published=False),
        _Item(title="Inlämnad", published=True)])


@pytest.fixture
def setup(tmp_path, monkeypatch):
    """A synced sitting with its .seb, a start page that links it, and a Canvas."""
    from handlers import config
    config._config_cache.clear()
    d = _course(tmp_path, quiz=PAST_QUIZ, start_body=f"[Tentafilen]({SITTING}/GM-Tentamen.seb)")
    (tmp_path / "config.toml").write_text('course_id = 1\ntimezone = "Europe/Stockholm"\n',
                                          encoding="utf-8")
    from handlers import dates
    dates.reset_cache()
    (tmp_path / "_modules.yml").write_text(f'- "Start.qmd"\n- "{SITTING}"   # tentan\n', encoding="utf-8")
    seb = {"quitURL": "https://x/courses/1/pages/seb-quit-k7f3q9xa",
           "URLFilterRules": [{"action": 1, "expression": f"x/courses/1/{path}"} for path in
                              ("pages/seb-start", "pages/inlamnad", "assignments/22")]}
    (d / "GM-Tentamen.seb").write_bytes(plistlib.dumps(seb))
    # The sync has uploaded the .seb with the start page that links it.
    save_sync_map(str(tmp_path), {"Start.qmd": {"id": 5},
                                  f"{SITTING}/seb_start.qmd": {"id": 11},
                                  f"{SITTING}/tentaquiz.qmd": {"id": 22},
                                  f"{SITTING}/kvitto.qmd": {"id": 33},
                                  f"{SITTING}/GM-Tentamen.seb": {
                                      "id": 99, "source_hash": file_fingerprint(str(d / "GM-Tentamen.seb"))}})
    course = _Course(_module())
    monkeypatch.setattr(exam, "_canvas_course", lambda root, cid: course)
    yield tmp_path, d, course
    config._config_cache.clear()


def _run(monkeypatch, root, *argv, stdin="", tty=False):
    monkeypatch.setattr(sys, "argv", ["cqs exam", str(root), *argv])
    stream = io.StringIO(stdin)
    stream.isatty = lambda: tty
    monkeypatch.setattr(sys, "stdin", stream)
    return exam.main()


def _published(path):
    return frontmatter.load(path).metadata["canvas"].get("published")


class TestOpen:

    def test_publishes_the_module_its_items_and_the_files(self, setup, monkeypatch, capsys):
        root, d, course = setup
        assert _run(monkeypatch, root, "open") == 0
        assert course.module.published and all(i.published for i in course.module.items)
        for name in ("seb_start.qmd", "tentaquiz.qmd", "kvitto.qmd"):
            assert _published(d / name) is True
        out = capsys.readouterr().out
        assert "Detect multiple sessions" in out and "cannot download" not in out

    def test_files_in_sync_stay_in_sync(self, setup, monkeypatch):
        """Canvas has the items published already, so writing published: true must not
        make the files "Local newer": the next sync, perhaps during the exam, would send
        the start page, the quiz and the receipt page again."""
        from handlers.module_structure import _current_fingerprint, _local_changed
        root, d, _ = setup
        names = ("seb_start.qmd", "tentaquiz.qmd", "kvitto.qmd")
        sync_map = load_sync_map(str(root))
        for name in names:
            sync_map[f"{SITTING}/{name}"]["source_hash"] = _current_fingerprint(str(d / name), str(root))
        save_sync_map(str(root), sync_map)
        assert _run(monkeypatch, root, "open") == 0
        sync_map = load_sync_map(str(root))
        for name in names:
            assert _published(d / name) is True
            assert _local_changed(str(root), f"{SITTING}/{name}", sync_map[f"{SITTING}/{name}"]) is False

    def test_open_twice(self, setup, monkeypatch, capsys):
        root, _, _ = setup
        _run(monkeypatch, root, "open")
        assert _run(monkeypatch, root, "open") == 0
        assert "published already" in capsys.readouterr().out

    def test_needs_the_seb_file(self, setup, monkeypatch, capsys):
        root, d, course = setup
        (d / "GM-Tentamen.seb").unlink()
        assert _run(monkeypatch, root, "open") == 2
        assert "cqs exam seb" in capsys.readouterr().err and not course.module.published
        assert _run(monkeypatch, root, "open", "--force") == 0

    def test_a_stale_seb_file_is_refused(self, setup, monkeypatch, capsys):
        root, d, course = setup
        sync_map = load_sync_map(str(root))
        sync_map[f"{SITTING}/tentaquiz.qmd"] = {"id": 23}            # the quiz was made again
        save_sync_map(str(root), sync_map)
        assert _run(monkeypatch, root, "open") == 2
        assert "another quiz" in capsys.readouterr().err and not course.module.published

    def test_a_page_seb_would_block_is_said_first(self, setup, monkeypatch, capsys):
        """The receipt page has got a new title, and with it a new address, since the file
        was made. Students would be locked in SEB."""
        root, _, course = setup
        course.pages[33].url = "jag-har-lamnat-in"
        assert _run(monkeypatch, root, "open") == 2
        err = capsys.readouterr().err
        assert f"SEB would block {SITTING}/kvitto.qmd" in err and "--force to open anyway" in err
        assert not course.module.published

    def test_a_file_that_does_not_fit_never_stops_an_exam(self, setup, monkeypatch, capsys):
        """The students may have the file already, and the exam starts now."""
        root, _, course = setup
        course.pages[33].url = "jag-har-lamnat-in"
        sync_map = load_sync_map(str(root))
        sync_map[f"{SITTING}/tentaquiz.qmd"] = {"id": 23}
        save_sync_map(str(root), sync_map)
        assert _run(monkeypatch, root, "open", "--force") == 0
        assert course.module.published and "Warning: GM-Tentamen.seb lets another quiz" in capsys.readouterr().out

    def test_a_sitting_without_its_lock_is_refused_all_the_same(self, setup, monkeypatch, capsys):
        root, d, course = setup
        module = (d / "_module.yml").read_text(encoding="utf-8")
        (d / "_module.yml").write_text(module.replace("require_sequential_progress: true\n", ""), encoding="utf-8")
        assert _run(monkeypatch, root, "open", "--force") == 2
        assert "require_sequential_progress" in capsys.readouterr().err and not course.module.published

    def test_not_in_canvas(self, setup, monkeypatch, capsys):
        root, _, course = setup
        course.module = None
        assert _run(monkeypatch, root, "open") == 2
        assert "Sync first" in capsys.readouterr().err

    def test_refused_until_the_file_is_uploaded(self, setup, monkeypatch, capsys):
        root, _, course = setup
        sync_map = load_sync_map(str(root))
        del sync_map[f"{SITTING}/GM-Tentamen.seb"]
        save_sync_map(str(root), sync_map)
        assert _run(monkeypatch, root, "open") == 2
        assert "Sync first" in capsys.readouterr().err and not course.module.published

    def test_refused_when_the_file_changed_since_it_was_uploaded(self, setup, monkeypatch, capsys):
        """cqs exam seb --force after the sync: students would download the old file."""
        root, d, course = setup
        seb = plistlib.loads((d / "GM-Tentamen.seb").read_bytes())
        (d / "GM-Tentamen.seb").write_bytes(plistlib.dumps({**seb, "allowQuit": True}))
        assert _run(monkeypatch, root, "open") == 2
        assert "changed since it was uploaded" in capsys.readouterr().err
        assert not course.module.published


class TestHandedOutByTheTeacher:
    """No page links the .seb file: the teacher gives it to the students some other way.
    That is a choice like any other, so nothing refuses; but the trial's students had no
    file, so open says it."""

    @pytest.fixture
    def handed_out(self, setup):
        root, d, course = setup
        (root / "Start.qmd").write_text('---\ntitle: "Start"\ncanvas:\n  type: page\n---\n', encoding="utf-8")
        sync_map = load_sync_map(str(root))
        del sync_map[f"{SITTING}/GM-Tentamen.seb"]                   # nothing links it: not uploaded
        save_sync_map(str(root), sync_map)
        return setup

    def test_open_does_not_ask_for_a_link(self, handed_out, monkeypatch, capsys):
        root, _, course = handed_out
        assert _run(monkeypatch, root, "open") == 0
        assert course.module.published
        out = capsys.readouterr().out
        assert f"No page in Canvas links {SITTING}/GM-Tentamen.seb: make sure every student has the file" in out

    def test_open_still_needs_the_file(self, handed_out, monkeypatch, capsys):
        root, d, course = handed_out
        (d / "GM-Tentamen.seb").unlink()
        assert _run(monkeypatch, root, "open") == 2
        assert "does not exist" in capsys.readouterr().err and not course.module.published

    def test_a_link_of_the_teachers_own_must_be_uploaded(self, handed_out, monkeypatch, capsys):
        root, _, course = handed_out
        with open(root / "Start.qmd", "a", encoding="utf-8") as f:
            f.write(f"\n[Tentafilen]({SITTING}/GM-Tentamen.seb)\n")
        assert _run(monkeypatch, root, "open") == 2
        assert "not in Canvas yet" in capsys.readouterr().err and not course.module.published

    def test_close_reminds_the_teacher_to_take_the_file_back(self, handed_out, monkeypatch, capsys):
        root, _, course = handed_out
        assert _run(monkeypatch, root, "close", "--yes") == 0
        out = capsys.readouterr().out
        assert "No page linked GM-Tentamen.seb: take it away" in out and "Remove the link" not in out


class TestForTheSupervisor:
    """#80: exam day is when the teacher needs the codes, and open is what they run then."""

    def _write(self, root, d, name, text, synced=True):
        from handlers.module_structure import _current_fingerprint
        (d / name).write_text(text, encoding="utf-8")
        sync_map = load_sync_map(str(root))
        if synced:
            sync_map[f"{SITTING}/{name}"]["source_hash"] = _current_fingerprint(str(d / name), str(root))
        save_sync_map(str(root), sync_map)

    def test_open_ends_with_the_codes(self, setup, monkeypatch, capsys):
        from handlers.exam_templates import receipt_page
        root, d, _ = setup
        self._write(root, d, "tentaquiz.qmd", PAST_QUIZ.replace(
            "  allowed_attempts: 1\n", '  allowed_attempts: 1\n  access_code: "4817"   # koden\n'))
        self._write(root, d, "kvitto.qmd", receipt_page("swedish", SITTING, "HAVSÖRN 47"))
        from handlers.seb_config import hash_password
        settings = d / "_module.yml"
        settings.write_text(settings.read_text(encoding="utf-8").replace(
            "exam:\n", "exam:\n  quit_password: kolv42\n"), encoding="utf-8")
        seb = plistlib.loads((d / "GM-Tentamen.seb").read_bytes())
        (d / "GM-Tentamen.seb").write_bytes(plistlib.dumps({**seb, "hashedQuitPassword": hash_password("kolv42")}))
        assert _run(monkeypatch, root, "open", "--force") == 0      # the file is newer than Canvas's
        end = capsys.readouterr().out.partition("For the exam supervisor, and in their guide:")[2]
        assert "Access code:   4817" in end and "Control word:  HAVSÖRN 47" in end
        assert "Quit password: kolv42" in end and "Warning" not in end

    def test_a_quiz_without_a_code_and_a_receipt_of_the_teachers_own(self, setup, monkeypatch, capsys):
        root, _, _ = setup
        assert _run(monkeypatch, root, "open") == 0
        assert "supervisor:" not in capsys.readouterr().out

    def test_a_code_changed_after_the_sync_is_a_warning(self, setup, monkeypatch, capsys):
        """The code on the board would be the file's, and Canvas would want the earlier one."""
        root, d, course = setup
        self._write(root, d, "tentaquiz.qmd", PAST_QUIZ)
        self._write(root, d, "tentaquiz.qmd", PAST_QUIZ.replace(
            "  allowed_attempts: 1\n", '  allowed_attempts: 1\n  access_code: "4817"\n'), synced=False)
        assert _run(monkeypatch, root, "open") == 0 and course.module.published
        out = capsys.readouterr().out
        assert "changed since the last sync: tentaquiz.qmd" in out and "sync now" in out

    def test_a_slip_in_config_toml_does_not_stop_the_exam(self, setup, monkeypatch, capsys):
        from handlers import config
        root, _, course = setup
        with open(root / "config.toml", "a", encoding="utf-8") as f:
            f.write('[exam]\naccess_code = "yes"\n')
        config._config_cache.clear()
        assert _run(monkeypatch, root, "open") == 0 and course.module.published
        assert "Warning: config.toml: [exam] access_code: expected true" in capsys.readouterr().out

    def test_a_sitting_without_a_seb_file_name_is_refused_not_a_crash(self, setup, monkeypatch, capsys):
        root, d, course = setup
        settings = d / "_module.yml"
        settings.write_text(settings.read_text(encoding="utf-8").replace("  seb_file: GM-Tentamen.seb\n", ""),
                            encoding="utf-8")
        assert _run(monkeypatch, root, "open") == 2
        assert "seb_file is not set" in capsys.readouterr().err and not course.module.published


class TestClose:

    def test_dry_run_changes_nothing(self, setup, monkeypatch, capsys):
        root, d, course = setup
        before = (root / "_modules.yml").read_text(encoding="utf-8")
        assert _run(monkeypatch, root, "close", "--dry-run") == 0
        assert (root / "_modules.yml").read_text(encoding="utf-8") == before
        assert not getattr(course.module, "deleted", False)
        assert "Nothing was changed" in capsys.readouterr().out

    def test_close(self, setup, monkeypatch, capsys):
        root, d, course = setup
        assert _run(monkeypatch, root, "close", "--yes") == 0
        # Canvas: the module and the two pages are gone; the quiz is not touched.
        assert course.module.deleted and course.pages[11].deleted and course.pages[33].deleted
        # The quiz is listed alone, the line's comment kept.
        assert (root / "_modules.yml").read_text(encoding="utf-8") == (
            f'- "Start.qmd"\n- {SITTING}/tentaquiz.qmd   # tentan\n')
        sync_map = load_sync_map(str(root))
        assert f"{SITTING}/tentaquiz.qmd" in sync_map
        assert f"{SITTING}/seb_start.qmd" not in sync_map and f"{SITTING}/kvitto.qmd" not in sync_map
        meta = frontmatter.load(d / "tentaquiz.qmd").metadata["canvas"]
        assert "completion_requirement" not in meta and meta["allowed_attempts"] == 1
        s, = find_sittings(str(root))
        assert s.exam.closed and not s.is_module
        assert load_layout(str(root)).root_items == ["Start.qmd", f"{SITTING}/tentaquiz.qmd"]
        assert "Remove the link" in capsys.readouterr().out

    def test_close_takes_the_download_box_out(self, setup, monkeypatch, capsys):
        """The trial: close left the link on the start page, so a student could start SEB
        with the closed sitting's file."""
        root, _, _ = setup
        start = root / "Start.qmd"
        before = '---\ntitle: "Start"\ncanvas:\n  type: page\n---\n\nWelcome.\n'
        box = box_lines("swedish", SITTING, SITTING, f"{SITTING}/GM-Tentamen.seb")
        start.write_text(before.replace("\nWelcome.", "\n" + "\n".join(box) + "\n\nWelcome."),
                         encoding="utf-8")
        assert _run(monkeypatch, root, "close", "--dry-run") == 0
        assert "Start.qmd: the box with the download link" in capsys.readouterr().out
        assert begin_line(SITTING) in start.read_text(encoding="utf-8")
        assert _run(monkeypatch, root, "close", "--yes") == 0
        assert start.read_text(encoding="utf-8") == before
        out = capsys.readouterr().out
        assert "Took the download box out of Start.qmd" in out
        assert "Then sync" in out and "Remove the link" not in out

    def test_a_link_written_by_hand_is_pointed_out(self, setup, monkeypatch, capsys):
        root, _, _ = setup
        assert _run(monkeypatch, root, "close", "--yes") == 0
        out = capsys.readouterr().out
        assert f"Remove the link to {SITTING}/GM-Tentamen.seb from Start.qmd by hand" in out
        assert "Then sync" in out

    def test_after_close_cqs_check_only_asks_to_remove_the_link(self, setup, monkeypatch):
        from validate_content import validate_path
        root, _, _ = setup
        _run(monkeypatch, root, "close", "--yes")
        problems = course_sitting_problems(str(root), load_layout(str(root)), load_sync_map(str(root)))
        assert list(problems) == ["Start.qmd"]
        reports = validate_path(str(root))
        errors = [(r.path, i.message) for r in reports for i in r.issues if i.level == "ERROR"
                  and i.message != "quiz has no questions."]          # the test quiz has none
        assert errors == []

    def test_a_check_after_close_sees_the_course_as_it_is_now(self, setup, monkeypatch):
        """The module list is read again for every check, not once per process: the end-to-end
        test runs cqs exam status, the close and cqs check in one."""
        from validate_content import validate_exams, validate_path
        root, _, _ = setup
        validate_exams(str(root))
        _run(monkeypatch, root, "close", "--yes")
        for check in (validate_exams, validate_path):
            assert not [i.message for r in check(str(root)) for i in r.issues if "seb:quit" in i.message]

    def test_refused_while_the_quiz_is_open(self, setup, monkeypatch, capsys):
        root, d, course = setup
        (d / "tentaquiz.qmd").write_text(QUIZ, encoding="utf-8")       # lock_at 2027-01-15
        assert _run(monkeypatch, root, "close", "--yes") == 2
        assert "open until 2027-01-15T12:00" in capsys.readouterr().err
        assert not getattr(course.module, "deleted", False)
        assert _run(monkeypatch, root, "close", "--yes", "--force") == 0

    def test_asks_first(self, setup, monkeypatch, capsys):
        root, _, course = setup
        assert _run(monkeypatch, root, "close", stdin="no\n", tty=True) == 1
        assert not getattr(course.module, "deleted", False)
        assert _run(monkeypatch, root, "close", stdin="close\n", tty=True) == 0
        assert course.module.deleted

    def test_without_a_terminal_it_needs_yes(self, setup, monkeypatch, capsys):
        root, _, course = setup
        assert _run(monkeypatch, root, "close") == 2
        assert "--yes" in capsys.readouterr().err

    def test_pages_gone_already(self, setup, monkeypatch, capsys):
        root, _, course = setup
        course.pages = {}
        course.module = None
        assert _run(monkeypatch, root, "close", "--yes") == 0
        out = capsys.readouterr().out
        assert "deleted already" in out and "gone from Canvas already" in out

    def test_no_timezone_is_said_plainly(self, setup, monkeypatch, capsys):
        from handlers import config, dates
        root, _, course = setup
        (root / "config.toml").write_text("course_id = 1\n", encoding="utf-8")
        config._config_cache.clear()
        dates.reset_cache()
        assert _run(monkeypatch, root, "close", "--yes") == 2
        assert "timezone" in capsys.readouterr().err
        assert not getattr(course.module, "deleted", False)

    def test_open_then_close_with_questions_added_on_windows(self, setup, monkeypatch):
        """The E2E found this: questions appended in text mode on Windows end in CRLF while
        the frontmatter cqs exam new wrote ends in LF. Open and close must still edit the
        frontmatter, not put a second one in front of it."""
        root, d, course = setup
        quiz = d / "tentaquiz.qmd"
        quiz.write_bytes(PAST_QUIZ.encode("utf-8") + b"\r\n:::: {.question}\r\nQ?\r\n::::\r\n")
        assert _run(monkeypatch, root, "open") == 0
        assert _run(monkeypatch, root, "close", "--yes") == 0
        assert course.module.deleted
        text = quiz.read_text(encoding="utf-8")
        assert text.count("---") == 2 and "\r" not in text
        meta = frontmatter.load(quiz).metadata["canvas"]
        assert meta["type"] == "new_quiz" and meta["published"] is True
        assert "completion_requirement" not in meta

    def test_mark_closed_on_a_crlf_file_without_a_state(self, tmp_path):
        p = tmp_path / "_module.yml"
        p.write_bytes(b"require_sequential_progress: true\r\nexam:\r\n    kind: exam\r\n")
        assert exam._mark_closed(str(p))
        assert p.read_bytes() == (b"require_sequential_progress: true\r\nexam:\r\n    state: closed\r\n"
                                  b"    kind: exam\r\n")
        q = tmp_path / "quoted.yml"
        q.write_bytes(b'exam:\n  state: "open"  # set by cqs\n')
        assert exam._mark_closed(str(q))
        assert q.read_bytes() == b'exam:\n  state: "closed"  # set by cqs\n'
        r = tmp_path / "none.yml"
        r.write_bytes(b"require_sequential_progress: true\n")
        assert not exam._mark_closed(str(r))

    def test_closed_twice(self, setup, monkeypatch, capsys):
        root, _, _ = setup
        _run(monkeypatch, root, "close", "--yes")
        assert _run(monkeypatch, root, "close", "--yes") == 2
        assert "no sitting is open" in capsys.readouterr().err
        assert _run(monkeypatch, root, "close", SITTING, "--yes") == 2
        assert "closed already" in capsys.readouterr().err
