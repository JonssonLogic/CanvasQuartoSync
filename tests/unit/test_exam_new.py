"""cqs exam new: a sitting folder ready for its questions (#68)."""

import re
import sys

import frontmatter
import pytest

import exam
from handlers.course_layout import load_layout
from handlers.exam_sitting import course_sitting_problems, find_sitting

CONFIG = ('course_id = 19147\ncourse_code = "T1NKHM T102V"\nlanguage = "{lang}"\n'
          'timezone = "Europe/Stockholm"\n[exam]\nstart = "08:00"\nend = "12:00"\n'
          'ip_filter = ["193.10.1.0/24"]\ncalculator_type = "scientific"\n')


@pytest.fixture
def course(tmp_path):
    from handlers import config
    config._config_cache.clear()
    (tmp_path / "config.toml").write_text(CONFIG.format(lang="swedish"), encoding="utf-8")
    (tmp_path / "_modules.yml").write_text("# Moduler\n- Start.qmd   # startsidan\n", encoding="utf-8")
    (tmp_path / "Start.qmd").write_text('---\ntitle: "Start"\ncanvas:\n  type: page\n---\n', encoding="utf-8")
    yield tmp_path
    config._config_cache.clear()


def _new(monkeypatch, root, *argv):
    monkeypatch.setattr(sys, "argv", ["cqs exam", str(root), "new", *argv])
    return exam.main()


def _quiz(root, folder, name="tentaquiz.qmd"):
    return frontmatter.load(root / folder / name)


class TestNew:

    def test_a_complete_sitting(self, course, monkeypatch):
        assert _new(monkeypatch, course, "Tentamen", "--date", "2027-01-15") == 0
        s = find_sitting(str(course), "Tentamen 2027-01-15")
        assert (s.start_page, s.quiz, s.receipt_page) == ("seb_start.qmd", "tentaquiz.qmd", "kvitto.qmd")
        assert s.exam.kind == "exam" and len(s.exam.quit_token) == 10
        assert s.exam.seb_file == "T1NKHM-T102V-Tentamen-2027-01-15.seb"
        assert course_sitting_problems(str(course), load_layout(str(course))) == {}

    def test_listed_last_with_the_comments_kept(self, course, monkeypatch):
        _new(monkeypatch, course, "Tentamen", "--date", "2027-01-15")
        assert (course / "_modules.yml").read_text(encoding="utf-8") == (
            "# Moduler\n- Start.qmd   # startsidan\n- Tentamen 2027-01-15\n")

    def test_the_quiz_settings(self, course, monkeypatch):
        _new(monkeypatch, course, "Tentamen", "--date", "2027-01-15")
        meta = _quiz(course, "Tentamen 2027-01-15").metadata["canvas"]
        assert meta["type"] == "new_quiz" and meta["published"] is False
        assert meta["allowed_attempts"] == 1 and meta["time_limit"] == 4 * 3600
        assert meta["unlock_at"] == "2027-01-15T08:00" and meta["lock_at"] == "2027-01-15T12:00"
        assert meta["ip_filter"] == ["193.10.1.0/24"] and meta["calculator_type"] == "scientific"
        assert meta["result_view"] == {"restricted": True}
        assert meta["completion_requirement"] == "must_submit"
        text = (course / "Tentamen 2027-01-15" / "tentaquiz.qmd").read_text(encoding="utf-8")
        assert 'unlock_at: "2027-01-15T08:00"' in text
        assert ":::: {.question" not in text.split("---")[-1]      # the example is a comment

    def test_options_win_over_config(self, course, monkeypatch):
        _new(monkeypatch, course, "Tentamen", "--date", "2027-01-15", "--start", "9:00", "--end", "13:30")
        meta = _quiz(course, "Tentamen 2027-01-15").metadata["canvas"]
        assert meta["unlock_at"] == "2027-01-15T09:00" and meta["time_limit"] == 270 * 60

    def test_the_way_to_the_receipt_page_names_the_button_seb_shows(self, course, monkeypatch):
        """The trial: the start page said 'the house', but SEB draws its home button as |◀,
        and after submitting the student did not know how to reach the receipt page."""
        _new(monkeypatch, course, "Tentamen", "--date", "2027-01-15")
        d = course / "Tentamen 2027-01-15"
        instructions = _quiz(course, d.name).metadata["canvas"]["instructions"]
        assert "När du har lämnat in" in instructions and "Jag har lämnat in" in instructions
        assert '<img src="seb_home_button.png" alt="|◀"' in instructions
        start = (d / "seb_start.qmd").read_text(encoding="utf-8")
        assert "![|◀](seb_home_button.png){style=" in start and "huset" not in start
        # The icon itself, as SEB draws it, next to them.
        assert (d / "seb_home_button.png").read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
        # One line in the frontmatter, not folded over several.
        text = (d / "tentaquiz.qmd").read_text(encoding="utf-8")
        assert any(line.strip().startswith("instructions:") and line.rstrip().endswith("</p>")
                   for line in text.splitlines())

    def test_the_pages_explain_the_code_button_and_the_control_word(self, course, monkeypatch):
        """The second trial: the access code's button says 'Lämna in', which students
        can read as submitting the exam; and students raise their hand and show the
        control word, which the supervisor ticks off, instead of carrying the computer."""
        _new(monkeypatch, course, "Tentamen", "--date", "2027-01-15")
        d = course / "Tentamen 2027-01-15"
        start = (d / "seb_start.qmd").read_text(encoding="utf-8")
        assert "*Lämna in*" in start and "lämnar inte in" in start
        receipt = (d / "kvitto.qmd").read_text(encoding="utf-8")
        for page in (start, receipt):
            assert "kontrollord" in page and "Räck upp handen" in page and "Bär fram" not in page
        assert "kontrollord" in _quiz(course, d.name).metadata["canvas"]["instructions"]

    def test_the_icon_in_the_instructions_gets_its_canvas_address(self, course, monkeypatch):
        """The sync sends the instructions through process_content, which uploads the icon."""
        from handlers import content_utils
        from handlers.exam_templates import QUIZ_INSTRUCTIONS
        _new(monkeypatch, course, "Tentamen", "--date", "2027-01-15")
        uploaded = []

        def fake_upload(course_obj, path, folder, content_root=None):
            uploaded.append(path)
            return "https://canvas.example/files/9/download?verifier=v", 9
        monkeypatch.setattr(content_utils, "upload_file", fake_upload)
        html = content_utils.process_content(QUIZ_INSTRUCTIONS["swedish"],
                                             str(course / "Tentamen 2027-01-15"), None)
        assert 'src="https://canvas.example/files/9/download' in html and "seb_home_button" not in html
        assert uploaded and uploaded[0].endswith("seb_home_button.png")

    def test_from_keeps_the_earlier_instructions(self, course, monkeypatch):
        _new(monkeypatch, course, "Tentamen", "--date", "2027-01-15")
        q = course / "Tentamen 2027-01-15" / "tentaquiz.qmd"
        post = frontmatter.load(q)
        post.metadata["canvas"]["instructions"] = "<p>Egna instruktioner.</p>"
        q.write_text(frontmatter.dumps(post), encoding="utf-8")
        _new(monkeypatch, course, "Omtenta", "--date", "2027-03-20", "--from", "Tentamen")
        assert _quiz(course, "Omtenta 2027-03-20").metadata["canvas"]["instructions"] == \
            "<p>Egna instruktioner.</p>"

    def test_a_receipt_page_with_a_control_word_and_the_quit_link(self, course, monkeypatch):
        _new(monkeypatch, course, "Tentamen", "--date", "2027-01-15")
        text = (course / "Tentamen 2027-01-15" / "kvitto.qmd").read_text(encoding="utf-8")
        assert "(seb:quit)" in text and 'title: "Inlämnad: Tentamen 2027-01-15"' in text

    def test_from_an_earlier_sitting(self, course, monkeypatch):
        _new(monkeypatch, course, "Tentamen", "--date", "2027-01-15", "--start", "08:15")
        q = course / "Tentamen 2027-01-15" / "tentaquiz.qmd"
        post = frontmatter.load(q)
        post.metadata["canvas"]["access_code"] = "kod"
        post.content = ':::: {.question name="F1" points_possible="1"}\nText\n\n- [x] A\n- [ ] B\n::::\n'
        q.write_text(frontmatter.dumps(post), encoding="utf-8")

        _new(monkeypatch, course, "Omtenta 1", "--date", "2027-03-20", "--from", "Tentamen")
        s = find_sitting(str(course), "Omtenta 1")
        meta = _quiz(course, s.dir).metadata["canvas"]
        assert s.exam.kind == "re-exam"
        assert meta["title"] == "Omtenta 1 2027-03-20"
        assert meta["unlock_at"] == "2027-03-20T08:15"              # the earlier time, the new day
        assert _quiz(course, s.dir).content.strip() == ""            # questions only on request
        assert s.exam.quit_token != find_sitting(str(course), "Tentamen").exam.quit_token

    def test_from_keeps_its_own_writing_time(self, course, monkeypatch):
        _new(monkeypatch, course, "Tentamen", "--date", "2027-01-15")
        q = course / "Tentamen 2027-01-15" / "tentaquiz.qmd"
        q.write_text(q.read_text(encoding="utf-8").replace("time_limit: 14400", "time_limit: 10800"),
                     encoding="utf-8")
        _new(monkeypatch, course, "Omtenta", "--date", "2027-03-20", "--from", "Tentamen")
        assert _quiz(course, "Omtenta 2027-03-20").metadata["canvas"]["time_limit"] == 10800

    def test_with_questions(self, course, monkeypatch):
        _new(monkeypatch, course, "Tentamen", "--date", "2027-01-15")
        q = course / "Tentamen 2027-01-15" / "tentaquiz.qmd"
        q.write_text(q.read_text(encoding="utf-8") + "\n:::: {.question}\nX\n::::\n", encoding="utf-8")
        _new(monkeypatch, course, "Omtenta", "--date", "2027-03-20", "--from", "Tentamen", "--with-questions")
        assert ":::: {.question}" in _quiz(course, "Omtenta 2027-03-20").content

    def test_a_dry_run_is_worth_nothing(self, course, monkeypatch):
        _new(monkeypatch, course, "Provkörning", "--date", "2027-01-08", "--kind", "dry-run")
        assert _quiz(course, "Provkörning 2027-01-08").metadata["canvas"]["points"] == 0

    @pytest.mark.parametrize("kind, points", [
        ([], {}), (["--kind", "exam"], {}), (["--kind", "dry-run"], {"points": 0})])
    def test_the_0_of_a_dry_run_is_not_copied_to_a_real_exam(self, course, monkeypatch, kind, points):
        """The real exam would be worth nothing in Canvas."""
        _new(monkeypatch, course, "Provkörning", "--date", "2027-01-08", "--kind", "dry-run", "--start", "08:15")
        _new(monkeypatch, course, "Tentamen", "--date", "2027-01-15", "--from", "Provkörning", *kind)
        meta = _quiz(course, "Tentamen 2027-01-15").metadata["canvas"]
        assert {k: v for k, v in meta.items() if k == "points"} == points
        assert meta["unlock_at"] == "2027-01-15T08:15"              # the rest is copied

    @pytest.mark.parametrize("kind, points", [("exam", 40), ("dry-run", 40), ("exam", 0)])
    def test_a_total_that_somebody_wrote_is_copied(self, course, monkeypatch, kind, points):
        _new(monkeypatch, course, "Första", "--date", "2027-01-08", "--kind", kind)
        q = course / "Första 2027-01-08" / "tentaquiz.qmd"
        text = q.read_text(encoding="utf-8").replace("  points: 0\n", "")
        q.write_text(text.replace("  type: new_quiz\n", f"  type: new_quiz\n  points: {points}\n"), encoding="utf-8")
        for name, options, total in (("Omtenta", [], points), ("Prov", ["--kind", "dry-run"], 0)):
            _new(monkeypatch, course, name, "--date", "2027-03-20", "--from", "Första", *options)
            assert _quiz(course, f"{name} 2027-03-20").metadata["canvas"]["points"] == total

    def test_english_names(self, course, monkeypatch):
        (course / "config.toml").write_text(CONFIG.format(lang="english"), encoding="utf-8")
        _new(monkeypatch, course, "Exam", "--date", "2027-01-15")
        s = find_sitting(str(course), "Exam")
        assert (s.start_page, s.quiz, s.receipt_page) == ("seb_start.qmd", "exam_quiz.qmd", "receipt.qmd")

    def test_without_a_date(self, course, monkeypatch, capsys):
        assert _new(monkeypatch, course, "Tentamen") == 0
        meta = _quiz(course, "Tentamen").metadata["canvas"]
        assert "unlock_at" not in meta and meta["time_limit"] == 4 * 3600
        assert "no unlock_at, lock_at yet" in capsys.readouterr().out


class TestAccessCode:
    """#80: a random code for each sitting, for the teachers who want one."""

    def _set(self, course, line):
        from handlers import config
        text = CONFIG.format(lang="swedish").replace("[exam]\n", f"[exam]\n{line}\n")
        (course / "config.toml").write_text(text, encoding="utf-8")
        config._config_cache.clear()

    def _code(self, course, folder):
        return _quiz(course, folder).metadata["canvas"].get("access_code")

    def test_none_unless_asked_for(self, course, monkeypatch, capsys):
        _new(monkeypatch, course, "Tentamen", "--date", "2027-01-15")
        assert self._code(course, "Tentamen 2027-01-15") is None
        out = capsys.readouterr().out
        assert "No access code: set access_code in tentaquiz.qmd, or [exam] access_code = true" in out

    def test_the_option_gives_one(self, course, monkeypatch, capsys):
        from validate_content import validate_file
        _new(monkeypatch, course, "Tentamen", "--date", "2027-01-15", "--access-code")
        code = self._code(course, "Tentamen 2027-01-15")
        assert re.fullmatch(r"[a-z]+-[a-z]+-[1-9]\d\d", code)        # such as kugghjul-moment-538
        out = capsys.readouterr().out
        assert f"Access code: {code} (for the exam supervisor)" in out and "No access code" not in out
        quiz = course / "Tentamen 2027-01-15" / "tentaquiz.qmd"
        # How to get rid of it stands next to it: deleting the line is not enough.
        line, = [x for x in quiz.read_text(encoding="utf-8").splitlines() if "access_code:" in x]
        assert "Canvas kvar koden" in line
        assert not any("access_code" in i.message for i in validate_file(str(quiz), str(course)).issues)

    def test_the_setting_gives_every_sitting_its_own(self, course, monkeypatch, capsys):
        self._set(course, "access_code = true")
        for day in ("01-15", "03-20"):
            _new(monkeypatch, course, "Tentamen", "--date", f"2027-{day}")
        assert self._code(course, "Tentamen 2027-01-15") and self._code(course, "Tentamen 2027-03-20")
        assert course_sitting_problems(str(course), load_layout(str(course))) == {}

    def test_the_option_wins_over_the_setting(self, course, monkeypatch, capsys):
        """Chosen for this sitting: no hint, and nothing for cqs check to remark on."""
        self._set(course, "access_code = true")
        _new(monkeypatch, course, "Tentamen", "--date", "2027-01-15", "--no-access-code")
        assert self._code(course, "Tentamen 2027-01-15") == ""
        assert "ccess code" not in capsys.readouterr().out
        assert "Canvas kvar koden" not in (
            course / "Tentamen 2027-01-15" / "tentaquiz.qmd").read_text(encoding="utf-8")
        assert course_sitting_problems(str(course), load_layout(str(course))) == {}

    def test_a_code_taken_away_by_hand_is_a_choice_too(self, course, monkeypatch):
        """As the user guide says to: access_code: "" in the quiz file."""
        self._set(course, "access_code = true")
        _new(monkeypatch, course, "Tentamen", "--date", "2027-01-15")
        quiz = course / "Tentamen 2027-01-15" / "tentaquiz.qmd"
        text = quiz.read_text(encoding="utf-8")
        quiz.write_text(re.sub(r"access_code: \S+", 'access_code: ""', text), encoding="utf-8")
        assert self._code(course, "Tentamen 2027-01-15") == ""
        assert course_sitting_problems(str(course), load_layout(str(course))) == {}

    def test_a_course_that_said_no_gets_no_hint(self, course, monkeypatch, capsys):
        self._set(course, "access_code = false")
        _new(monkeypatch, course, "Tentamen")
        assert self._code(course, "Tentamen") is None
        assert "No access code" not in capsys.readouterr().out

    @pytest.mark.parametrize("option, expected", [((), True), (("--no-access-code",), False)])
    def test_a_re_exam_never_gets_the_exams_code(self, course, monkeypatch, option, expected):
        """Students who sat the exam know its code. An exam with one gives a re-exam with
        a new one, whatever config.toml says, as with its other settings."""
        _new(monkeypatch, course, "Tentamen", "--access-code")
        _new(monkeypatch, course, "Omtenta", "--from", "Tentamen", *option)
        first, second = self._code(course, "Tentamen"), self._code(course, "Omtenta")
        assert bool(second) is expected and first != second

    def test_a_re_exam_of_an_exam_without_one_follows_the_setting(self, course, monkeypatch):
        _new(monkeypatch, course, "Tentamen")
        _new(monkeypatch, course, "Omtenta 1", "--from", "Tentamen")
        assert self._code(course, "Omtenta 1") is None
        self._set(course, "access_code = true")
        _new(monkeypatch, course, "Omtenta 2", "--from", "Tentamen")
        assert self._code(course, "Omtenta 2")

    @pytest.mark.parametrize("language", ["swedish", "english"])
    def test_the_words_can_be_typed_on_any_keyboard(self, language):
        """No å, ä or ö, which a foreign keyboard lacks, and nothing upper case: Canvas
        may not take KUGGHJUL for kugghjul."""
        from handlers.exam_templates import _CODE_WORDS
        words = _CODE_WORDS[language]
        assert len(words) == len(set(words)) >= 40
        assert [w for w in words if not re.fullmatch(r"[a-z]{4,9}", w)] == []

    def test_the_words_follow_the_courses_language(self):
        from handlers import exam_templates as t
        for language, words in t._CODE_WORDS.items():
            assert set(t.access_code(language).split("-")[:2]) <= set(words)

    def test_no_word_from_the_earlier_code(self, monkeypatch):
        """A student who remembers half of the exam's code has nothing."""
        from handlers import exam_templates as t
        monkeypatch.setitem(t._CODE_WORDS, "swedish", ("kugghjul", "moment", "axel", "svets"))
        for _ in range(50):
            code = t.access_code("swedish", unlike="kugghjul-moment-538")
            assert set(code.split("-")[:2]) == {"axel", "svets"}

    def test_a_sitting_without_one_is_pointed_out_when_the_course_wants_them(self, course, monkeypatch):
        """Made before the setting, or by hand: cqs check says so, and only then."""
        _new(monkeypatch, course, "Tentamen", "--date", "2027-01-15")
        assert course_sitting_problems(str(course), load_layout(str(course))) == {}
        self._set(course, "access_code = true")
        (level, message), = course_sitting_problems(
            str(course), load_layout(str(course)))["Tentamen 2027-01-15/_module.yml"]
        assert level == "warning" and "has no access_code" in message


class TestQuitPassword:
    """Every sitting has its own, short enough to type on a student's computer."""

    def _password(self, course, folder):
        return find_sitting(str(course), folder).exam.quit_password

    def test_made_with_the_sitting(self, course, monkeypatch, capsys):
        _new(monkeypatch, course, "Tentamen", "--date", "2027-01-15")
        password = self._password(course, "Tentamen")
        assert re.fullmatch(r"[a-z]{4,6}[1-9]\d", password)               # such as kolv42
        assert f"Quit password: {password} (for the exam supervisor)" in capsys.readouterr().out

    def test_a_re_exam_gets_a_new_one(self, course, monkeypatch):
        """Supervisors of the exam know its password."""
        from handlers import exam_templates as t
        words = iter(("kolv42", "axel17"))
        monkeypatch.setattr(t, "quit_password", lambda language, unlike="": next(words))
        _new(monkeypatch, course, "Tentamen")
        _new(monkeypatch, course, "Omtenta", "--from", "Tentamen")
        assert (self._password(course, "Tentamen"), self._password(course, "Omtenta")) == ("kolv42", "axel17")

    def test_no_word_from_the_access_code(self, monkeypatch):
        """That one stands on the board."""
        from handlers import exam_templates as t
        monkeypatch.setitem(t._CODE_WORDS, "swedish", ("axel", "svets", "kolv", "vevstake"))
        for _ in range(50):
            assert re.fullmatch(r"kolv[1-9]\d", t.quit_password("swedish", unlike="axel-svets-538"))

    @pytest.mark.parametrize("language", ["swedish", "english"])
    def test_there_are_words_enough(self, language):
        from handlers.exam_templates import _CODE_WORDS
        assert len([w for w in _CODE_WORDS[language] if len(w) <= 6]) >= 25      # times 90 numbers


class TestComputers:
    """Own computers, the school's or both: what the guides describe."""

    def _of(self, course, folder):
        return find_sitting(str(course), folder).exam.computers

    def test_the_option_then_the_exam_copied_from_then_the_setting(self, course, monkeypatch):
        _new(monkeypatch, course, "A")
        assert self._of(course, "A") == "both"
        _new(monkeypatch, course, "B", "--computers", "loan")
        _new(monkeypatch, course, "C", "--from", "B")
        _new(monkeypatch, course, "D", "--from", "B", "--computers", "own")
        assert [self._of(course, x) for x in "BCD"] == ["loan", "loan", "own"]
        from handlers import config
        text = (course / "config.toml").read_text(encoding="utf-8")
        (course / "config.toml").write_text(text + 'computers = "own"\n', encoding="utf-8")
        config._config_cache.clear()
        _new(monkeypatch, course, "E")
        assert self._of(course, "E") == "own"


class TestCoverSheet:

    def test_a_re_exam_needs_the_same_points_but_has_its_own_day(self, course, monkeypatch):
        """The room and the students are not those of the exam it is copied from."""
        _new(monkeypatch, course, "Tentamen")
        path = course / "Tentamen" / "_module.yml"
        text = path.read_text(encoding="utf-8")
        for key, value in (("room", "E2 401"), ("students", "14"), ("extended_time", "Ingen."), ("pass_points", "32"),
                           ("credits", "4 hp")):
            assert f'  {key}: ""' in text
            text = text.replace(f'  {key}: ""', f'  {key}: "{value}"')
        path.write_text(text, encoding="utf-8")
        _new(monkeypatch, course, "Omtenta", "--from", "Tentamen")
        block = find_sitting(str(course), "Omtenta").exam
        assert [block.cover[k] for k in ("room", "students", "extended_time", "pass_points")] == ["", "", "", "32"]
        assert block.cover["credits"] == "4 hp"

    def test_a_re_exam_has_the_same_people(self, course, monkeypatch):
        _new(monkeypatch, course, "Tentamen")
        assert find_sitting(str(course), "Tentamen").exam.examiner == ""
        path = course / "Tentamen" / "_module.yml"
        text = path.read_text(encoding="utf-8")
        assert '  examiner: ""\n  contact: "" ' in text
        path.write_text(text.replace('examiner: ""', "examiner: 'Bo \"Bosse\" Ek'").replace(
            'contact: ""', "contact: 'Bo Ek: sal #2'").replace(
            'contact_phone: ""', 'contact_phone: "070-174 06 06"'), encoding="utf-8")
        _new(monkeypatch, course, "Omtenta", "--from", "Tentamen")
        block = find_sitting(str(course), "Omtenta").exam
        assert (block.examiner, block.contact, block.contact_phone) == ('Bo "Bosse" Ek', "Bo Ek: sal #2", "070-174 06 06")

    @pytest.mark.parametrize("lang, phrase", [("swedish", "Ingen student har förlängd skrivtid."),
                                              ("english", "No student has extended writing time.")])
    def test_the_usual_answer_is_there_to_copy(self, course, monkeypatch, lang, phrase):
        from handlers import config
        (course / "config.toml").write_text(CONFIG.format(lang=lang), encoding="utf-8")
        config._config_cache.clear()
        _new(monkeypatch, course, "Tentamen")
        assert f'"{phrase}"' in (course / "Tentamen" / "_module.yml").read_text(encoding="utf-8")


class TestRefused:

    @pytest.mark.parametrize("old, new, fragment", [
        ('start = "08:00"', 'start = "8"', '[exam] start: expected a time such as "08:00"'),
        ('[exam]', '[exam]\naccess_code = "1234"', "[exam] access_code: expected true"),
    ])
    def test_a_setting_that_cannot_be_used(self, course, monkeypatch, capsys, old, new, fragment):
        (course / "config.toml").write_text(
            CONFIG.format(lang="swedish").replace(old, new), encoding="utf-8")
        assert _new(monkeypatch, course, "Tentamen") == 2
        assert fragment in capsys.readouterr().err and not (course / "Tentamen").exists()

    @pytest.mark.parametrize("argv, fragment", [
        (["Tentamen", "--date", "15/1"], "YYYY-MM-DD"),
        (["Tentamen", "--start", "12:00", "--end", "08:00"], "before it starts"),
        (["Tentamen", "--start", "8"], "a time such as"),
        (["Tentamen", "--with-questions"], "needs --from"),
        (["Ten/tamen"], "cannot be a folder name"),
        # The address of a link ends at a # or a ), and the sync would not find the .seb file.
        (["Tentamen #2"], "cannot be a folder name"),
        (["Tentamen (del 1)"], "cannot be a folder name"),
    ])
    def test_bad_input(self, course, monkeypatch, capsys, argv, fragment):
        assert _new(monkeypatch, course, *argv) == 2
        assert fragment in capsys.readouterr().err

    def test_an_existing_folder(self, course, monkeypatch, capsys):
        (course / "Tentamen").mkdir()
        assert _new(monkeypatch, course, "Tentamen") == 2
        assert "already exists" in capsys.readouterr().err

    def test_a_course_without_order_files(self, course, monkeypatch, capsys):
        (course / "_modules.yml").unlink()
        assert _new(monkeypatch, course, "Tentamen") == 2
        assert "cqs migrate" in capsys.readouterr().err


class TestModulesLines:
    """The helpers change the lines they are asked about and keep the author's file as written."""

    def test_append_keeps_crlf(self, tmp_path):
        from handlers.course_layout import append_modules_line
        (tmp_path / "_modules.yml").write_bytes(b"# x\r\n- A\r\n")
        assert append_modules_line(str(tmp_path), "Tentamen 2027-01-15")
        assert (tmp_path / "_modules.yml").read_bytes() == b"# x\r\n- A\r\n- Tentamen 2027-01-15\r\n"
        assert not append_modules_line(str(tmp_path), "tentamen 2027-01-15")

    def test_replace_a_renamed_module(self, tmp_path):
        from handlers.course_layout import replace_modules_line
        (tmp_path / "_modules.yml").write_text("# x\n- Tenta: Tentamen i mekanik  # nu\n- B\n",
                                               encoding="utf-8")
        assert replace_modules_line(str(tmp_path), "Tenta", "Tenta/quiz.qmd")
        assert (tmp_path / "_modules.yml").read_text(encoding="utf-8") == (
            "# x\n- Tenta/quiz.qmd  # nu\n- B\n")
        assert not replace_modules_line(str(tmp_path), "Saknas", "x")

    def test_mixed_line_endings(self, tmp_path):
        from handlers.course_layout import append_modules_line, replace_modules_line
        (tmp_path / "_modules.yml").write_bytes(b"# x\r\n- A\n- Tenta\r\n")
        assert replace_modules_line(str(tmp_path), "Tenta", "Tenta/quiz.qmd")
        assert append_modules_line(str(tmp_path), "B")
        assert (tmp_path / "_modules.yml").read_bytes() == b"# x\r\n- A\r\n- Tenta/quiz.qmd\r\n- B\r\n"

    def test_unlist_a_folder(self, tmp_path):
        """Its own line and those of files in it, whatever they look like. Not the ones that start alike."""
        from handlers.course_layout import unlist_folder
        path = tmp_path / "_modules.yml"
        path.write_bytes("# Kursens ordning\r\n- A   # först\r\n\r\n- Tenta: Tentamen i mekanik  # nu\r\n"
                         "# - Tenta\r\n- 'tenta/quiz.qmd'\r\n- Tenta 2\r\n- Tentafrågor/x.qmd\r\n".encode())
        assert unlist_folder(str(tmp_path), "Tenta")
        assert path.read_bytes().decode() == ("# Kursens ordning\r\n- A   # först\r\n\r\n# - Tenta\r\n- Tenta 2\r\n"
                                              "- Tentafrågor/x.qmd\r\n")
        before = path.stat().st_mtime_ns
        assert not unlist_folder(str(tmp_path), "Tenta") and path.stat().st_mtime_ns == before

    def test_unlist_an_entry_over_two_lines(self, tmp_path):
        from handlers.course_layout import MODULES_FILE, read_list, unlist_folder
        path = tmp_path / MODULES_FILE
        path.write_text("- A\n- Tenta:\n    Tentamen i mekanik\n- B: Bee\n", encoding="utf-8")
        assert unlist_folder(str(tmp_path), "Tenta")
        assert read_list(str(path)) == [("A", None), ("B", "Bee")]

    def test_unlist_the_only_one_and_without_a_file(self, tmp_path):
        from handlers.course_layout import MODULES_FILE, read_list, unlist_folder
        assert not unlist_folder(str(tmp_path), "Tenta") and not (tmp_path / MODULES_FILE).exists()
        (tmp_path / MODULES_FILE).write_text("- Tenta\n", encoding="utf-8")
        assert unlist_folder(str(tmp_path), "Tenta") and read_list(str(tmp_path / MODULES_FILE)) == []

    def test_append_to_a_file_without_a_last_newline(self, tmp_path):
        from handlers.course_layout import append_modules_line
        (tmp_path / "_modules.yml").write_bytes(b"- A")
        assert append_modules_line(str(tmp_path), "B")
        assert (tmp_path / "_modules.yml").read_bytes() == b"- A\n- B\n"
