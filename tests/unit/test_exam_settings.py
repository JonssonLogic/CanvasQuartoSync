"""The [exam] and [seb] settings of config.toml (#79, #80)."""

import os
import sys

import pytest

import exam
from handlers.config import config_error
from handlers.exam_settings import ExamSettings, load_exam_settings
from validate_content import validate_path


def _course(root, config):
    (root / "config.toml").write_text('course_id = 1\n' + config, encoding="utf-8")
    (root / "_modules.yml").write_text("- Start.qmd\n", encoding="utf-8")
    (root / "Start.qmd").write_text('---\ntitle: "Start"\ncanvas:\n  type: page\n---\n\nHej.\n',
                                    encoding="utf-8")
    return str(root)


def _load(tmp_path, config=""):
    return load_exam_settings(_course(tmp_path, config))


class TestLoading:

    def test_nothing_set(self, tmp_path):
        """The defaults: no access code, and the download link on the front page."""
        s = _load(tmp_path)
        assert s.access_code is None and s.link_page is True and s.hosts == ()
        assert (s.computers, s.contact, s.contact_phone, s.examiner, s.guide_templates) == ("both", None, None, None, None)
        assert s.errors == [] and s.unknown == []

    def test_every_setting(self, tmp_path):
        s = _load(tmp_path, '[exam]\nstart = "8:00"\nend = "12:00"\naccess_code = true\n'
                            'link_page = "Info/Exam.qmd"\nip_filter = ["193.10.1.0/24"]\n'
                            'calculator_type = "basic"\nfile_prefix = "GM"\n'
                            'computers = "own"\ncontact = "Bo Ek"\ncontact_phone = "070"\nexaminer = "Anna Berg"\n'
                            'guide_templates = "../Mallar"\n'
                            '[seb]\nlogin_hosts = ["adfs.ju.se ", "login.microsoftonline.com"]\n')
        assert (s.start, s.end, s.access_code, s.link_page) == ("8:00", "12:00", True, "Info/Exam.qmd")
        assert (s.ip_filter, s.calculator_type, s.file_prefix) == (["193.10.1.0/24"], "basic", "GM")
        assert (s.computers, s.contact, s.contact_phone, s.guide_templates) == ("own", "Bo Ek", "070", "../Mallar")
        assert s.examiner == "Anna Berg"
        assert s.hosts == ("adfs.ju.se", "login.microsoftonline.com")
        assert s.errors == [] and s.unknown == []

    def test_one_host_as_text(self, tmp_path):
        assert _load(tmp_path, '[seb]\nlogin_hosts = "adfs.ju.se"\n').hosts == ("adfs.ju.se",)

    @pytest.mark.parametrize("line, shown", [
        ('access_code = "4817"', 'access_code: expected true (each new sitting gets a random code'),
        ('access_code = 4817', 'got 4817'),
        ('link_page = ""', 'or false to hand out the .seb file yourself, got ""'),
        ('link_page = 0', 'got 0'),
        ('start = "8"', 'start: expected a time such as "08:00", got "8"'),
        ('end = 12:00:00', 'end: expected a time such as "12:00", got 12:00:00'),
        ('ip_filter = [1]', 'ip_filter: expected addresses'),
        ('file_prefix = true', 'got true'),
        ('computers = "school"', 'computers: expected "own", "loan" or "both", got "school"'),
        ('contact_phone = 46701234567', 'contact_phone: expected a phone number such as "070-174 06 05"'),
    ])
    def test_a_value_that_cannot_be_used_keeps_the_default(self, tmp_path, line, shown):
        s = _load(tmp_path, f"[exam]\n{line}\n")
        assert len(s.errors) == 1 and s.errors[0].startswith("[exam] ") and shown in s.errors[0]
        key = line.partition(" ")[0]
        assert getattr(s, key) == getattr(ExamSettings(), key)

    def test_a_misspelled_setting(self, tmp_path):
        s = _load(tmp_path, "[exam]\nacces_code = true\nroom = 3\n")
        assert s.unknown == [
            "[exam] acces_code is not a setting and is ignored. Did you mean access_code?",
            "[exam] room is not a setting and is ignored."]
        assert s.errors == [] and s.access_code is None

    @pytest.mark.parametrize("config, message", [
        ('[branding]\ncss = "b.css"\nlink_page = false\n',
         "link_page is under [branding], where it does nothing. Move it to a line below [exam]"),
        ("access_code = true\n",
         "access_code is above every section, where it does nothing. Move it to a line below [exam]"),
        ('[exam]\nlogin_hosts = ["adfs.ju.se"]\n',
         "login_hosts is under [exam], where it does nothing. Move it to a line below [seb]"),
    ])
    def test_a_setting_in_the_wrong_section(self, tmp_path, config, message):
        """A line added at the end of config.toml belongs to the last section there."""
        s = _load(tmp_path, config)
        assert s.errors == [message] and s.unknown == []

    @pytest.mark.parametrize("config", [
        "[courses]\nstart = 5\nend = 6\n",                   # the teacher's own course names
        '[lab]\nstart = "13:15"\nend = "17:00"\n',            # a section of the teacher's own
        'start = "2027-01-18"\n',                             # a date: not when an exam starts
    ])
    def test_ordinary_words_are_free_elsewhere(self, tmp_path, config):
        """cqs exam new refuses on an error, so a false one would lock the teacher out."""
        s = _load(tmp_path, config)
        assert s.errors == [] and s.unknown == []

    def test_not_a_section(self, tmp_path):
        assert "exam must be a section" in _load(tmp_path, "exam = true\n").errors[0]


class TestCheck:
    """cqs check reports the settings, since the commands that use them run weeks apart."""

    def _messages(self, tmp_path, config):
        reports = validate_path(_course(tmp_path, config))
        return [(i.level, i.message) for r in reports for i in r.issues
                if os.path.basename(r.path) == "config.toml"]

    def test_good_settings_report_nothing(self, tmp_path):
        assert self._messages(tmp_path, '[exam]\naccess_code = true\nlink_page = "Start.qmd"\n') == []
        assert self._messages(tmp_path, '[exam]\nlink_page = false\n') == []

    def test_what_cannot_be_used_is_an_error_and_what_is_ignored_a_warning(self, tmp_path):
        found = self._messages(tmp_path, '[exam]\naccess_code = "yes"\nlink_pag = false\n')
        assert [level for level, _ in found] == ["ERROR", "WARN"]
        assert "access_code" in found[0][1] and "Did you mean link_page?" in found[1][1]

    def test_a_link_page_that_is_not_synced(self, tmp_path):
        (level, message), = self._messages(tmp_path, '[exam]\nlink_page = "Info.qmd"\n')
        assert level == "WARN" and "[exam] link_page is Info.qmd, which is not a page" in message

    @pytest.mark.parametrize("target", ["", "Start.qmd"])
    def test_a_config_that_cannot_be_read_is_an_error_not_a_crash(self, tmp_path, target):
        root = _course(tmp_path, "[exam]\naccess_code = True\n")
        report, = validate_path(os.path.join(root, target))
        assert os.path.basename(report.path) == "config.toml"
        assert "line 3" in report.issues[0].message and "lower case" in report.issues[0].message


class TestConfigError:

    def test_a_readable_config_and_none_at_all(self, tmp_path):
        assert config_error(str(tmp_path)) is None
        assert config_error(_course(tmp_path, "")) is None

    def test_not_utf8(self, tmp_path):
        (tmp_path / "config.toml").write_bytes('course_name = "Hållfasthet"\n'.encode("latin-1"))
        assert "UTF-8" in config_error(str(tmp_path))

    def test_cqs_exam_says_it_without_a_traceback(self, tmp_path, monkeypatch, capsys):
        root = _course(tmp_path, "[exam]\nlink_page = False\n")
        monkeypatch.setattr(sys, "argv", ["cqs exam", root, "new", "Tentamen"])
        assert exam.main() == 2
        assert "cqs exam: config.toml cannot be read" in capsys.readouterr().err
        assert not (tmp_path / "Tentamen").exists()
