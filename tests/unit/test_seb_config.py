"""The .seb file for an exam sitting, and cqs exam seb (#66)."""

import io
import plistlib
import re
import sys
from types import SimpleNamespace

import pytest
import yaml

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

    def test_canvas_saml_sign_in_gets_through(self):
        """The trial: Instructure's login sends students to <host>/SAML2/Login on the way to
        the institution's sign-in, and /login* did not cover it."""
        plan = _plan()
        allow = [seb_url_filter.rule(r.expression) for r in filter_rules(plan)]
        url = f"https://ju.instructure.com/SAML2/Login?SAMLRequest=abc"
        assert seb_url_filter.decide(url, allow, [], plan.quit_url) == "allow"

    def test_the_institutions_own_canvas_address_only_for_login(self):
        """The trial: ju.instructure.com/login redirects to canvas.ju.se/login."""
        plan = _plan(canvas_aliases=("canvas.ju.se",))
        results = self_test(plan)
        assert [r for r in results if r[1] != r[2]] == []
        allow = [seb_url_filter.rule(r.expression) for r in filter_rules(plan)]
        for url, want in (("https://canvas.ju.se/login", "allow"),
                          ("https://canvas.ju.se/login/saml", "allow"),
                          ("https://canvas.ju.se/", "block"),
                          ("https://canvas.ju.se/courses/19147/pages", "block"),
                          ("https://canvas.ju.se/conversations", "block")):
            assert seb_url_filter.decide(url, allow, [], plan.quit_url) == want, url

    def test_a_login_host_that_is_automatic_now_is_listed_once(self):
        plan = _plan(canvas_aliases=("canvas.ju.se",),
                     login_hosts=("canvas.ju.se/login*", "ju.instructure.com/SAML2/*", "adfs.ju.se"))
        exprs = [r.expression for r in filter_rules(plan)]
        assert len(exprs) == len(set(e.lower() for e in exprs))
        assert "adfs.ju.se" in exprs


class TestLoginChain:

    def test_the_institutions_own_canvas_address_is_found(self):
        from handlers.seb_config import login_aliases
        assert login_aliases(JU_LOGIN_CHAIN, "ju.instructure.com") == ("canvas.ju.se",)

    def test_instructures_login_service_is_no_alias(self):
        from handlers.seb_config import login_aliases
        chain = ["https://x.instructure.com/login", "https://sso.canvaslms.com/login/oauth2",
                 "https://a.dub.login.instructure.com/login"]
        assert login_aliases(chain, "x.instructure.com") == ()

    def test_a_blocked_step_is_reported(self):
        from handlers.seb_config import blocked_login_steps, login_aliases
        chain = JU_LOGIN_CHAIN + ["https://adfs.ju.se/adfs/ls/?SAMLRequest=abc"]
        plan = _plan(canvas_aliases=login_aliases(chain, "ju.instructure.com"))
        assert blocked_login_steps(plan, chain) == ["adfs.ju.se/adfs/ls/"]
        plan = _plan(canvas_aliases=("canvas.ju.se",), login_hosts=("adfs.ju.se",))
        assert blocked_login_steps(plan, chain) == []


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

    def test_a_blocked_page_shows_its_address(self):
        """The trial: SEB said 'Access to "" is not allowed', which hid the address."""
        settings = plistlib.loads(build_seb(_plan()))
        assert settings["browserWindowShowURL"] == 1 and settings["newBrowserWindowShowURL"] == 1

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


# Canvas's login for someone not logged in, as JU's was on 2026-12-08: Canvas sends
# /login to the institution's own address for it, which sends it back.
JU_LOGIN_CHAIN = [
    "https://ju.instructure.com/login",
    "https://canvas.ju.se/login",
    "https://ju.instructure.com/login/saml",
    "https://ju.instructure.com/login/instructure?authentication_provider=34",
    "https://2e24f83c.dub.login.instructure.com/am/oauth2/alpha/authorize?client_id=canvas",
    "https://2e24f83c.dub.login.instructure.com/?goto=x&realm=/alpha",
]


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
    monkeypatch.setattr(exam, "_login_chain", lambda host: list(JU_LOGIN_CHAIN))
    from handlers import config
    config._config_cache.clear()
    return tmp_path, d


def _run(monkeypatch, *argv, stdin=""):
    monkeypatch.setattr(sys, "argv", ["cqs exam", *argv])
    monkeypatch.setattr(sys, "stdin", io.StringIO(stdin))
    return exam.main()


def _settings_file(d):
    return d / "_module.yml"


class TestCommand:

    def test_writes_the_file(self, course, monkeypatch, capsys):
        root, d = course
        assert _run(monkeypatch, str(root), "seb") == 0
        settings = plistlib.loads((d / "GM-Tentamen.seb").read_bytes())
        assert settings["startURL"].endswith("/pages/seb-start-tentamen-2027-01-15")
        exprs = [r["expression"] for r in settings["URLFilterRules"]]
        assert "ju.instructure.com/courses/19147/assignments/22" in exprs
        assert "login.microsoftonline.com" in exprs
        assert "ju.quiz-lti-dub-prod.instructure.com" in exprs
        out = capsys.readouterr().out
        assert f"Wrote {SITTING}/GM-Tentamen.seb" in out and "FAIL" not in out

    def test_a_linked_file_is_synced_with_its_page(self, course, monkeypatch, capsys):
        root, _ = course
        _front_page(root, f"[Tentafilen]({SITTING}/GM-Tentamen.seb)")
        assert _run(monkeypatch, str(root), "seb") == 0
        assert "Sync Start.qmd now" in capsys.readouterr().out

    def test_the_login_chain_is_let_through(self, course, monkeypatch, capsys):
        root, d = course
        assert _run(monkeypatch, str(root), "seb") == 0
        exprs = [r["expression"] for r in plistlib.loads((d / "GM-Tentamen.seb").read_bytes())["URLFilterRules"]]
        assert "canvas.ju.se/login*" in exprs and "ju.instructure.com/SAML2/*" in exprs
        out = capsys.readouterr().out
        assert "redirects from /login are let through" in out and "Warning: Canvas's login" not in out

    def test_a_blocked_login_step_is_a_warning(self, course, monkeypatch, capsys):
        root, _ = course
        monkeypatch.setattr(exam, "_login_chain", lambda host: JU_LOGIN_CHAIN + [
            "https://adfs.ju.se/adfs/ls/?SAMLRequest=abc"])
        assert _run(monkeypatch, str(root), "seb") == 0
        out = capsys.readouterr().out
        assert "Warning: Canvas's login" in out and "adfs.ju.se/adfs/ls/" in out

    def test_no_network_is_said(self, course, monkeypatch, capsys):
        root, _ = course
        monkeypatch.setattr(exam, "_login_chain", lambda host: None)
        assert _run(monkeypatch, str(root), "seb") == 0
        assert "could not be followed" in capsys.readouterr().out

    def test_a_setting_that_cannot_be_used_stops_it(self, course, monkeypatch, capsys):
        root, d = course
        _exam_config(root, 'access_code = "no"')
        assert _run(monkeypatch, str(root), "seb") == 2
        assert "[exam] access_code: expected true" in capsys.readouterr().err
        assert not (d / "GM-Tentamen.seb").exists()

    def test_cqs_check_is_then_satisfied(self, course, monkeypatch):
        from handlers.content_utils import load_sync_map
        from handlers.course_layout import load_layout
        from handlers.exam_sitting import course_sitting_problems
        root, _ = course
        _run(monkeypatch, str(root), "seb")
        assert course_sitting_problems(str(root), load_layout(str(root)), load_sync_map(str(root))) == {}

    def test_an_unchanged_file_is_left_alone(self, course, monkeypatch, capsys):
        root, _ = course
        _run(monkeypatch, str(root), "seb")
        assert _run(monkeypatch, str(root), "seb") == 0
        assert "already up to date" in capsys.readouterr().out

    def test_a_changed_file_needs_force(self, course, monkeypatch, capsys):
        root, d = course
        _run(monkeypatch, str(root), "seb")
        before = (d / "GM-Tentamen.seb").read_bytes()
        settings = _settings_file(d)
        settings.write_text(re.sub(r"quit_password: \S+", "quit_password: nytt12",
                                   settings.read_text(encoding="utf-8")), encoding="utf-8")
        assert _run(monkeypatch, str(root), "seb") == 2
        assert "--force" in capsys.readouterr().err
        assert (d / "GM-Tentamen.seb").read_bytes() == before
        assert _run(monkeypatch, str(root), "seb", "--force") == 0
        assert plistlib.loads((d / "GM-Tentamen.seb").read_bytes())["hashedQuitPassword"] == hash_password("nytt12")

    def test_not_synced_yet(self, course, monkeypatch, capsys):
        root, _ = course
        save_sync_map(str(root), {})
        assert _run(monkeypatch, str(root), "seb") == 2
        assert "Sync the course first" in capsys.readouterr().err

    def test_an_incomplete_sitting_is_refused(self, course, monkeypatch, capsys):
        root, d = course
        (d / "kvitto.qmd").write_text('---\ntitle: "K"\ncanvas:\n  type: page\n---\nNo link.\n',
                                      encoding="utf-8")
        assert _run(monkeypatch, str(root), "seb") == 2
        assert "seb:quit" in capsys.readouterr().err


class _Password:

    def _password(self, d):
        return yaml.safe_load(_settings_file(d).read_text(encoding="utf-8"))["exam"].get("quit_password")

    def _hash(self, d):
        return plistlib.loads((d / "GM-Tentamen.seb").read_bytes()).get("hashedQuitPassword")


class TestQuitPassword(_Password):
    """Made by the tool, kept in _module.yml, and the same in the file as in the guide."""

    def test_an_older_sitting_gets_one_with_its_file(self, course, monkeypatch):
        root, d = course
        before = _settings_file(d).read_text(encoding="utf-8")
        assert self._password(d) is None
        assert _run(monkeypatch, str(root), "seb") == 0
        password = self._password(d)
        assert re.fullmatch(r"[a-z]{3,6}\d\d", password) and self._hash(d) == hash_password(password)
        # One line more, and every other line as it was.
        after = _settings_file(d).read_text(encoding="utf-8").splitlines()
        assert [l for l in after if "quit_password" not in l] == before.splitlines()

    def test_the_one_in_the_settings_is_used(self, course, monkeypatch, capsys):
        root, d = course
        _settings_file(d).write_text(_settings_file(d).read_text(encoding="utf-8").replace(
            "exam:\n", "exam:\n  quit_password: 4711\n"), encoding="utf-8")
        assert _run(monkeypatch, str(root), "seb") == 0
        assert self._hash(d) == hash_password("4711")

    def test_an_empty_one_means_none(self, course, monkeypatch, capsys):
        root, d = course
        _settings_file(d).write_text(_settings_file(d).read_text(encoding="utf-8").replace(
            "exam:\n", 'exam:\n  quit_password: ""\n'), encoding="utf-8")
        assert _run(monkeypatch, str(root), "seb") == 0
        assert self._hash(d) is None and "anyone can quit SEB" in capsys.readouterr().out

    def test_an_unknown_one_is_replaced_only_with_the_file(self, course, monkeypatch, capsys):
        """A file from before the password was kept: no one can read it out of the file, so
        a new file needs a new one. Until then _module.yml must not claim to know it."""
        root, d = course
        _run(monkeypatch, str(root), "seb")
        settings = _settings_file(d)
        settings.write_text("".join(l for l in settings.read_text(encoding="utf-8").splitlines(True)
                                    if "quit_password" not in l), encoding="utf-8")
        old = self._hash(d)
        assert _run(monkeypatch, str(root), "seb") == 2
        assert "its quit password is not known" in capsys.readouterr().err and self._password(d) is None
        assert _run(monkeypatch, str(root), "guides") == 0 and self._password(d) is None
        assert _run(monkeypatch, str(root), "seb", "--force") == 0
        assert self._hash(d) == hash_password(self._password(d)) != old

    def test_check_says_when_the_two_differ(self, course, monkeypatch):
        from handlers.content_utils import load_sync_map
        from handlers.exam_sitting import find_sitting, sitting_problems
        root, d = course
        _run(monkeypatch, str(root), "seb")
        text = _settings_file(d).read_text(encoding="utf-8")

        def problems(password_line):
            _settings_file(d).write_text(re.sub(r"  quit_password:.*\n", password_line, text), encoding="utf-8")
            return sitting_problems(find_sitting(str(root)), load_sync_map(str(root)))
        assert problems(re.search(r"  quit_password:.*\n", text).group(0)) == []
        for line in ("  quit_password: annat12\n", '  quit_password: ""\n'):
            (level, message), = problems(line)
            assert level == "error" and "another quit password" in message
        (level, message), = problems("")
        assert level == "warning" and "is not known here" in message


class TestGivenPassword(_Password):
    """--password-stdin and --no-password. What they say is the sitting's quit password from then
    on, or the supervisor's guide would have another one than the file."""

    # YAML reads the ones after the first as something else, unless they are in quotes.
    @pytest.mark.parametrize("password", ["kolv42", "fem slumpade ord", "0123", "yes", "1e5", "a: b", "x #1", 'a"b\\c', "åäö ☃"])
    def test_it_is_in_the_file_the_settings_and_the_guide(self, course, monkeypatch, capsys, password):
        from handlers.exam_guides import as_text, guide_values, read_course
        from handlers.exam_sitting import find_sitting
        root, d = course
        assert _run(monkeypatch, str(root), "seb", "--password-stdin", stdin=f" {password}\r\n") == 0
        assert self._hash(d) == hash_password(password) and self._password(d) == password
        values = guide_values(read_course(str(root)), find_sitting(str(root)), "supervisor")
        assert as_text(values["quit_password"]) == password
        out = capsys.readouterr().out
        assert "Wrote quit_password in" in out and password not in out       # it was not typed on the screen
        # The next file has it too, without the option.
        assert _run(monkeypatch, str(root), "seb") == 0
        assert "already up to date" in capsys.readouterr().out

    def test_none(self, course, monkeypatch, capsys):
        root, d = course
        assert _run(monkeypatch, str(root), "seb", "--no-password") == 0
        assert self._hash(d) is None and self._password(d) == ""
        assert "anyone can quit SEB" in capsys.readouterr().out

    @pytest.mark.parametrize("option, stdin, new", [("--password-stdin", "nytt12\n", "nytt12"), ("--no-password", "", "")])
    def test_it_replaces_the_earlier_one_in_both_or_in_neither(self, course, monkeypatch, capsys, option, stdin, new):
        root, d = course
        _run(monkeypatch, str(root), "seb")
        settings, seb = _settings_file(d).read_text(encoding="utf-8"), (d / "GM-Tentamen.seb").read_bytes()
        assert _run(monkeypatch, str(root), "seb", option, stdin=stdin) == 2
        assert "would change. Students who have the file" in capsys.readouterr().err
        assert (_settings_file(d).read_text(encoding="utf-8"), (d / "GM-Tentamen.seb").read_bytes()) == (settings, seb)
        assert _run(monkeypatch, str(root), "seb", option, "--force", stdin=stdin) == 0
        assert self._password(d) == new and self._hash(d) == (hash_password(new) if new else None)
        # One line is another; the rest are as they were.
        was, now = settings.splitlines(), _settings_file(d).read_text(encoding="utf-8").splitlines()
        assert [i for i, (a, b) in enumerate(zip(was, now)) if a != b] == [i for i, a in enumerate(was) if "quit_password" in a]
        assert len(was) == len(now)

    def test_the_one_a_file_has_already_is_known_from_then_on(self, course, monkeypatch, capsys):
        """A file made before _module.yml kept the password: whoever knows it can say it."""
        root, d = course
        _run(monkeypatch, str(root), "seb", "--password-stdin", stdin="fem slumpade ord\n")
        text = _settings_file(d).read_text(encoding="utf-8")
        _settings_file(d).write_text(re.sub(r"  quit_password:.*\n", "", text), encoding="utf-8")
        assert self._password(d) is None
        capsys.readouterr()
        assert _run(monkeypatch, str(root), "seb", "--password-stdin", stdin="fem slumpade ord\n") == 0
        assert "already up to date" in capsys.readouterr().out and self._password(d) == "fem slumpade ord"

    def test_an_empty_one_is_refused(self, course, monkeypatch, capsys):
        root, d = course
        monkeypatch.setattr(exam, "_canvas_course", lambda *a: pytest.fail("Canvas was asked"))
        assert _run(monkeypatch, str(root), "seb", "--password-stdin", stdin="\n") == 2
        assert "--no-password" in capsys.readouterr().err
        assert self._password(d) is None and not (d / "GM-Tentamen.seb").exists()

    def test_settings_that_cannot_be_written_stop_the_file(self, course, monkeypatch, capsys):
        root, d = course
        _settings_file(d).write_text("require_sequential_progress: true\n"
                                     "exam: {quit_token: k7f3q9xa, seb_file: GM-Tentamen.seb}\n", encoding="utf-8")
        assert _run(monkeypatch, str(root), "seb", "--password-stdin", stdin="0123\n") == 2
        assert "write 'quit_password: \"0123\"' under exam: by hand" in capsys.readouterr().err
        assert not (d / "GM-Tentamen.seb").exists()


class TestTheLinkWithTheFile:
    """cqs exam seb puts the link in the course too, where [exam] link_page says (#79). The Exams
    panel makes the file with --no-link: there the link is a step of its own."""

    def test_on_the_front_page(self, course, monkeypatch, capsys):
        from handlers.seb_link import begin_line
        root, _ = course
        start = _front_page(root)
        assert _run(monkeypatch, str(root), "seb") == 0
        text = start.read_text(encoding="utf-8")
        assert begin_line(SITTING) in text and f"[Ladda ned SEB-filen]({SITTING}/GM-Tentamen.seb)" in text
        out = capsys.readouterr().out
        assert "at the top of Start.qmd (the course's front page)" in out and "Sync Start.qmd now: the file" in out
        # Again: it is there already, and nothing changes.
        assert _run(monkeypatch, str(root), "seb") == 0
        assert start.read_text(encoding="utf-8") == text
        out = capsys.readouterr().out
        assert "has the download link already" in out and "Sync Start.qmd" not in out

    def test_no_link(self, course, monkeypatch, capsys):
        root, d = course
        start = _front_page(root)
        before = start.read_text(encoding="utf-8")
        assert _run(monkeypatch, str(root), "seb", "--no-link") == 0
        assert (d / "GM-Tentamen.seb").exists() and start.read_text(encoding="utf-8") == before
        assert f'cqs exam link "{SITTING}"' in capsys.readouterr().out
        # A link that is there stays there.
        _run(monkeypatch, str(root), "link")
        linked = start.read_text(encoding="utf-8")
        assert _run(monkeypatch, str(root), "seb", "--no-link") == 0
        assert start.read_text(encoding="utf-8") == linked != before

    def test_it_moves_to_the_page_config_names(self, course, monkeypatch, capsys):
        from handlers.seb_link import begin_line
        root, _ = course
        start = _front_page(root)
        before = start.read_text(encoding="utf-8")
        _run(monkeypatch, str(root), "seb")
        (root / "Info.qmd").write_text('---\ntitle: "Info"\ncanvas:\n  type: page\n---\n', encoding="utf-8")
        with open(root / "_modules.yml", "a", encoding="utf-8") as f:
            f.write('- "Info.qmd"\n')
        _exam_config(root, 'link_page = "Info.qmd"')
        capsys.readouterr()
        assert _run(monkeypatch, str(root), "seb") == 0
        assert begin_line(SITTING) in (root / "Info.qmd").read_text(encoding="utf-8")
        assert start.read_text(encoding="utf-8") == before
        assert "Sync Info.qmd and Start.qmd now" in capsys.readouterr().out

    @pytest.mark.parametrize("setting", ["", 'link_page = "Inof.qmd"'])
    def test_no_page_for_it(self, course, monkeypatch, capsys, setting):
        """The file is made all the same, and the link it has already is not taken away."""
        root, d = course
        info = root / "Info.qmd"
        info.write_text(f'---\ntitle: "Info"\ncanvas:\n  type: page\n---\n[Fil]({SITTING}/GM-Tentamen.seb)\n', encoding="utf-8")
        with open(root / "_modules.yml", "a", encoding="utf-8") as f:
            f.write('- "Info.qmd"\n')
        before = info.read_text(encoding="utf-8")
        _exam_config(root, setting)
        assert _run(monkeypatch, str(root), "seb") == 0
        out = capsys.readouterr().out
        assert "Note: the download link has no page to go on" in out and "link_page under [exam]" in out
        assert f"[Ladda ned SEB-filen]({SITTING}/GM-Tentamen.seb)" in out and "Sync Info.qmd now" in out
        assert (d / "GM-Tentamen.seb").exists() and info.read_text(encoding="utf-8") == before

    def test_a_course_that_hands_it_out_another_way(self, course, monkeypatch, capsys):
        root, d = course
        start = _front_page(root)
        before = start.read_text(encoding="utf-8")
        _exam_config(root, "link_page = false")
        assert _run(monkeypatch, str(root), "seb") == 0
        assert (d / "GM-Tentamen.seb").exists() and start.read_text(encoding="utf-8") == before
        out = capsys.readouterr().out
        assert "Send it to them.\n" in out and "Sync" not in out and "cqs exam link" not in out

    def test_and_a_box_from_before_goes(self, course, monkeypatch, capsys):
        root, _ = course
        start = _front_page(root)
        before = start.read_text(encoding="utf-8")
        _run(monkeypatch, str(root), "seb")
        _exam_config(root, "link_page = false")
        capsys.readouterr()
        assert _run(monkeypatch, str(root), "seb") == 0
        assert start.read_text(encoding="utf-8") == before
        assert "Sync Start.qmd now. Until then Canvas still shows the link." in capsys.readouterr().out

    def test_but_a_link_of_the_teachers_own_stays(self, course, monkeypatch, capsys):
        root, _ = course
        start = _front_page(root, f"[Tentafilen]({SITTING}/GM-Tentamen.seb)")
        before = start.read_text(encoding="utf-8")
        _exam_config(root, "link_page = false")
        assert _run(monkeypatch, str(root), "seb") == 0
        assert start.read_text(encoding="utf-8") == before
        assert "Sync Start.qmd now: the file is uploaded" in capsys.readouterr().out


def _front_page(root, body="Välkommen."):
    start = root / "Start.qmd"
    start.write_text('---\ntitle: "Start"\ncanvas:\n  type: page\n  front_page: true\n---\n\n'
                     f'{body}\n', encoding="utf-8")
    return start


def _exam_config(root, line):
    from handlers import config
    text = (root / "config.toml").read_text(encoding="utf-8").partition("[exam]")[0]
    (root / "config.toml").write_text(f"{text}[exam]\n{line}\n", encoding="utf-8")
    config._config_cache.clear()


class TestLink:
    """cqs exam link: a page that students reach before SEB starts gets the download link."""

    @pytest.fixture
    def built(self, course, monkeypatch, capsys):
        root, d = course
        assert _run(monkeypatch, str(root), "seb") == 0
        capsys.readouterr()
        return course

    def test_on_the_front_page(self, built, monkeypatch, capsys):
        from handlers.seb_link import begin_line
        root, _ = built
        start = _front_page(root)
        assert _run(monkeypatch, str(root), "link") == 0
        text = start.read_text(encoding="utf-8")
        assert begin_line(SITTING) in text
        assert f"[Ladda ned SEB-filen]({SITTING}/GM-Tentamen.seb)" in text
        assert text.index("Ladda ned") < text.index("Välkommen")
        out = capsys.readouterr().out
        assert "at the top of Start.qmd (the course's front page)" in out and "Sync Start.qmd now" in out
        # Again: it is there already, nothing changes.
        assert _run(monkeypatch, str(root), "link") == 0
        assert start.read_text(encoding="utf-8") == text
        assert "has the download link already" in capsys.readouterr().out

    def test_the_box_does_not_tell_students_to_open_the_file(self, built, monkeypatch):
        """At home the file starts SEB, which locks the computer."""
        root, _ = built
        start = _front_page(root)
        _run(monkeypatch, str(root), "link")
        assert "Öppna den först när du är på plats" in start.read_text(encoding="utf-8")

    def test_taken_out_again(self, built, monkeypatch, capsys):
        root, _ = built
        start = _front_page(root)
        before = start.read_text(encoding="utf-8")
        _run(monkeypatch, str(root), "link")
        capsys.readouterr()
        assert _run(monkeypatch, str(root), "link", "--remove") == 0
        assert start.read_text(encoding="utf-8") == before
        out = capsys.readouterr().out
        assert "Took the download link out of Start.qmd" in out and "Canvas still shows the link" in out
        assert _run(monkeypatch, str(root), "link", "--remove") == 0
        assert "No page has the box" in capsys.readouterr().out

    def test_it_moves_to_the_page_config_names(self, built, monkeypatch, capsys):
        from handlers.seb_link import begin_line
        root, _ = built
        start = _front_page(root)
        page = start.read_text(encoding="utf-8")
        _run(monkeypatch, str(root), "link")
        (root / "Info.qmd").write_text('---\ntitle: "Info"\ncanvas:\n  type: page\n---\n', encoding="utf-8")
        with open(root / "_modules.yml", "a", encoding="utf-8") as f:
            f.write('- "Info.qmd"\n')
        _exam_config(root, 'link_page = "Info.qmd"')
        assert _run(monkeypatch, str(root), "link") == 0
        assert begin_line(SITTING) in (root / "Info.qmd").read_text(encoding="utf-8")
        assert start.read_text(encoding="utf-8") == page
        out = capsys.readouterr().out
        assert "Took the download link out of Start.qmd" in out and "Sync Info.qmd and Start.qmd now" in out

    def test_no_front_page_gives_the_line_to_paste(self, built, monkeypatch, capsys):
        root, _ = built
        assert _run(monkeypatch, str(root), "link") == 2
        err = capsys.readouterr().err
        assert "has no page to go on" in err and "link_page under [exam]" in err
        assert f"[Ladda ned SEB-filen]({SITTING}/GM-Tentamen.seb)" in err

    def test_a_link_page_that_does_not_exist_moves_nothing(self, built, monkeypatch, capsys):
        """A slip in the path must not take the only link away."""
        from handlers.seb_link import begin_line
        root, _ = built
        start = _front_page(root)
        _run(monkeypatch, str(root), "link")
        _exam_config(root, 'link_page = "Inof.qmd"')
        assert _run(monkeypatch, str(root), "link") == 2
        assert "[exam] link_page is Inof.qmd, which is not a page" in capsys.readouterr().err
        assert begin_line(SITTING) in start.read_text(encoding="utf-8")

    def test_link_page_false(self, built, monkeypatch, capsys):
        """#79: a course where no page may get it."""
        root, _ = built
        start = _front_page(root)
        before = start.read_text(encoding="utf-8")
        _run(monkeypatch, str(root), "link")
        _exam_config(root, "link_page = false")
        assert _run(monkeypatch, str(root), "link") == 2
        assert "link_page is false in config.toml. Remove that line" in capsys.readouterr().err
        assert _run(monkeypatch, str(root), "link", "--remove") == 0        # one from before
        assert start.read_text(encoding="utf-8") == before

    def test_a_link_of_the_teachers_own_is_theirs_to_remove(self, built, monkeypatch, capsys):
        root, _ = built
        start = _front_page(root, f"[Tentafilen]({SITTING}/GM-Tentamen.seb)")
        before = start.read_text(encoding="utf-8")
        assert _run(monkeypatch, str(root), "link", "--remove") == 0
        assert start.read_text(encoding="utf-8") == before
        assert "Start.qmd links the file too" in capsys.readouterr().out

    def test_the_file_comes_first(self, course, monkeypatch, capsys):
        root, _ = course
        start = _front_page(root)
        before = start.read_text(encoding="utf-8")
        assert _run(monkeypatch, str(root), "link") == 2
        assert "cqs exam seb" in capsys.readouterr().err and start.read_text(encoding="utf-8") == before
