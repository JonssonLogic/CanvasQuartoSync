"""The .seb file for an exam sitting, and cqs exam seb (#66)."""

import io
import plistlib
import sys
from types import SimpleNamespace

import pytest

from handlers import seb_url_filter
from handlers.content_utils import save_sync_map
from handlers.exam_sitting import quit_url
from handlers.seb_config import SebPlan, build_seb, filter_rules, hash_password, self_test
from tests.unit.test_exam_sitting import SITTING, _course

import exam

HOST = "https://ju.instructure.com"


def _plan(**kw):
    base = dict(host=HOST, course_id=19147, start_slug="seb-start-tentamen",
                receipt_slug="inlamnad-tentamen", quiz_id=123456,
                quit_url=quit_url(HOST, 19147, "k7f3q9xa"),
                login_hosts=("login.microsoftonline.com",),
                quiz_host="ju.quiz-lti-dub-prod.instructure.com")
    base.update(kw)
    return SebPlan(**base)


class TestFilterRules:

    def test_the_self_test_passes(self):
        results = self_test(_plan())
        assert [r for r in results if r[1] != r[2]] == []

    def test_also_allow_pages_and_quizzes_get_through(self):
        plan = _plan(extra_pages=(("seb-formelsamling", "../F.qmd"),),
                     extra_quizzes=((777, "../Prov.qmd"),))
        results = self_test(plan)
        assert [r for r in results if r[1] != r[2]] == []
        allowed = {url for url, want, got, _ in results if got == "allow"}
        assert f"{plan.base}/pages/seb-formelsamling" in allowed
        assert f"{plan.base}/assignments/777" in allowed

    def test_only_this_sittings_pages(self):
        """Exact page names, not a prefix: an earlier sitting's pages stay blocked."""
        plan = _plan()
        allow = [seb_url_filter.rule(r.expression) for r in filter_rules(plan)]
        for slug in ("seb-start", "seb-start-tentamen-2", "inlamnad-tentamen-omtenta"):
            assert seb_url_filter.decide(f"{plan.base}/pages/{slug}", allow, [], plan.quit_url) == "block"

    def test_a_page_reached_through_a_module_item_keeps_its_query(self):
        plan = _plan()
        allow = [seb_url_filter.rule(r.expression) for r in filter_rules(plan)]
        url = f"{plan.receipt_url}?module_item_id=55"
        assert seb_url_filter.decide(url, allow, [], plan.quit_url) == "allow"

    def test_an_earlier_sittings_quit_url_is_blocked(self):
        plan = _plan()
        allow = [seb_url_filter.rule(r.expression) for r in filter_rules(plan)]
        old = quit_url(HOST, 19147, "older123")
        assert seb_url_filter.decide(old, allow, [], plan.quit_url) == "block"

    def test_no_quiz_host_no_rule(self):
        assert not any("quiz-lti" in r.expression for r in filter_rules(_plan(quiz_host="")))


class TestUrlFilterPort:

    @pytest.mark.parametrize("expression, url, expected", [
        ("example.com", "https://www.example.com/x", True),       # subdomains match
        (".example.com", "https://www.example.com/x", False),     # a leading dot: exactly this host
        ("example.com/a/b", "https://example.com/a/b/", True),    # trailing slash either way
        ("example.com/a/*", "https://example.com/a/b/c", True),
        ("example.com/a", "https://example.com/ab", False),
        ("EXAMPLE.com/A", "https://example.com/a", True),         # case does not matter
        ("http://example.com", "https://example.com/", False),    # a scheme, when given, must match
    ])
    def test_rules(self, expression, url, expected):
        assert seb_url_filter.matches(seb_url_filter.rule(expression), url) is expected


class TestFile:

    def test_a_plist_without_comments(self):
        data = build_seb(_plan(), hash_password("pw"))
        assert data.startswith(b'<?xml version="1.0" encoding="UTF-8"?>')
        assert b"<!--" not in data
        settings = plistlib.loads(data)
        assert settings["startURL"] == "https://ju.instructure.com/courses/19147/pages/seb-start-tentamen"
        assert settings["quitURL"].endswith("/pages/seb-quit-k7f3q9xa")
        assert settings["quitURLConfirm"] is True and settings["allowDownloads"] is False
        assert settings["hashedQuitPassword"] == hash_password("pw")
        rules = settings["URLFilterRules"]
        assert rules[0] == {"active": True, "regex": False, "action": 1,
                            "expression": "ju.instructure.com/courses/19147/pages/seb-start-tentamen"}

    def test_no_password_no_hash(self):
        assert "hashedQuitPassword" not in plistlib.loads(build_seb(_plan()))

    def test_the_same_input_gives_the_same_bytes(self):
        assert build_seb(_plan(), "h") == build_seb(_plan(), "h")

    def test_restart_text_follows_the_language(self):
        assert plistlib.loads(build_seb(_plan(language="english")))["restartExamText"] \
            == "Back to the exam's start page?"

    def test_password_hash(self):
        assert hash_password("abc") == ("ba7816bf8f01cfea414140de5dae2223"
                                        "b00361a396177a9cb410ff61f20015ad")


# ---------------------------------------------------------------------------
# cqs exam seb, with Canvas stood in for
# ---------------------------------------------------------------------------

class _Course:
    id = 19147
    _requester = SimpleNamespace(original_url=HOST)
    slugs = {11: "seb-start-tentamen-2027-01-15", 33: "inlamnad-tentamen-2027-01-15"}

    def get_page(self, pid):
        return SimpleNamespace(url=self.slugs[pid])

    def get_assignment(self, aid):
        assert aid == 22
        return SimpleNamespace(external_tool_tag_attributes={
            "url": "https://ju.quiz-lti-dub-prod.instructure.com/lti/launch"})


@pytest.fixture
def course(tmp_path, monkeypatch):
    d = _course(tmp_path)
    (tmp_path / "config.toml").write_text(
        'course_id = 19147\nlanguage = "swedish"\n[seb]\nlogin_hosts = ["login.microsoftonline.com"]\n',
        encoding="utf-8")
    save_sync_map(str(tmp_path), {f"{SITTING}/seb_start.qmd": {"id": 11},
                                  f"{SITTING}/tentaquiz.qmd": {"id": 22},
                                  f"{SITTING}/kvitto.qmd": {"id": 33}})
    monkeypatch.setattr(exam, "_canvas_course", lambda root, cid: _Course())
    from handlers import config
    config._config_cache.clear()
    return tmp_path, d


def _run(monkeypatch, *argv, stdin=""):
    monkeypatch.setattr(sys, "argv", ["cqs exam", *argv])
    monkeypatch.setattr(sys, "stdin", io.StringIO(stdin))
    return exam.main()


class TestCommand:

    def test_writes_the_file(self, course, monkeypatch, capsys):
        root, d = course
        assert _run(monkeypatch, str(root), "seb", "--password-stdin", stdin="fem slumpade ord\n") == 0
        settings = plistlib.loads((d / "GM-Tentamen.seb").read_bytes())
        assert settings["startURL"].endswith("/pages/seb-start-tentamen-2027-01-15")
        assert settings["hashedQuitPassword"] == hash_password("fem slumpade ord")
        exprs = [r["expression"] for r in settings["URLFilterRules"]]
        assert "ju.instructure.com/courses/19147/assignments/22" in exprs
        assert "login.microsoftonline.com" in exprs
        assert "ju.quiz-lti-dub-prod.instructure.com" in exprs
        out = capsys.readouterr().out
        assert f"[Ladda ned tentafilen]({SITTING}/GM-Tentamen.seb)" in out
        assert "FAIL" not in out

    def test_cqs_check_is_then_satisfied(self, course, monkeypatch):
        from handlers.content_utils import load_sync_map
        from handlers.course_layout import load_layout
        from handlers.exam_sitting import course_sitting_problems
        root, _ = course
        _run(monkeypatch, str(root), "seb", "--no-password")
        assert course_sitting_problems(str(root), load_layout(str(root)), load_sync_map(str(root))) == {}

    def test_an_unchanged_file_is_left_alone(self, course, monkeypatch, capsys):
        root, _ = course
        _run(monkeypatch, str(root), "seb", "--no-password")
        assert _run(monkeypatch, str(root), "seb", "--no-password") == 0
        assert "already up to date" in capsys.readouterr().out

    def test_a_changed_file_needs_force(self, course, monkeypatch, capsys):
        root, d = course
        _run(monkeypatch, str(root), "seb", "--no-password")
        before = (d / "GM-Tentamen.seb").read_bytes()
        assert _run(monkeypatch, str(root), "seb", "--password-stdin", stdin="nytt\n") == 2
        assert "--force" in capsys.readouterr().err
        assert (d / "GM-Tentamen.seb").read_bytes() == before
        assert _run(monkeypatch, str(root), "seb", "--password-stdin", "--force", stdin="nytt\n") == 0

    def test_an_empty_password_is_refused(self, course, monkeypatch, capsys):
        root, d = course
        assert _run(monkeypatch, str(root), "seb", "--password-stdin", stdin="\n") == 2
        assert "--no-password" in capsys.readouterr().err
        assert not (d / "GM-Tentamen.seb").exists()

    def test_not_synced_yet(self, course, monkeypatch, capsys):
        root, _ = course
        save_sync_map(str(root), {})
        assert _run(monkeypatch, str(root), "seb", "--no-password") == 2
        assert "Sync the course first" in capsys.readouterr().err

    def test_an_incomplete_sitting_is_refused(self, course, monkeypatch, capsys):
        root, d = course
        (d / "kvitto.qmd").write_text('---\ntitle: "K"\ncanvas:\n  type: page\n---\nNo link.\n',
                                      encoding="utf-8")
        assert _run(monkeypatch, str(root), "seb", "--no-password") == 2
        assert "seb:quit" in capsys.readouterr().err
