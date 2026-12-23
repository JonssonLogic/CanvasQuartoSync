"""The papers to hand out for an exam: two guides and a cover sheet (#69).

Quarto does not run here: conftest.py puts a small file with the guide's mark in place of
the PDF. tests/integration/test_exam_guides_pdf.py makes real ones."""

import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

import exam
from handlers import exam_guides as g
from handlers.exam_sitting import ExamError, course_sitting_problems, find_sitting
from handlers.course_layout import load_layout

CONFIG = ('course_id = 1\ncourse_name = "Mekanik"\nlanguage = "{lang}"\ntimezone = "Europe/Stockholm"\n'
          '[exam]\nstart = "08:00"\nend = "12:00"\n{extra}')
SITTING = "Tentamen 2027-01-15"
FRONT = '---\ntitle: "Hem"\ncanvas:\n  type: page\n  front_page: true\n---\n\n{body}\n'


@pytest.fixture
def course(tmp_path, monkeypatch):
    """Build a course with one sitting, as cqs exam new makes it."""
    from handlers import config

    def build(lang="swedish", extra="", argv=()):
        root = tmp_path / "kurs"
        root.mkdir()
        (root / "config.toml").write_text(CONFIG.format(lang=lang, extra=extra), encoding="utf-8")
        (root / "_modules.yml").write_text("- Start.qmd\n", encoding="utf-8")
        (root / "Start.qmd").write_text(FRONT.format(body=""), encoding="utf-8")
        config._config_cache.clear()
        monkeypatch.setattr(sys, "argv", ["cqs exam", str(root), "new", "Tentamen", "--date", "2027-01-15", *argv])
        assert exam.main() == 0
        return root
    yield build
    config._config_cache.clear()


def _open(root, ref=None):
    """The course and the sitting, read again."""
    from handlers import config
    config._config_cache.clear()
    return g.read_course(str(root)), find_sitting(str(root), ref)


def _merge(root, which="student", ref=None):
    return g.merge(*_open(root, ref), which)


def _values(root, which="student"):
    return g.guide_values(*_open(root), which)


def _front(merged):
    """The YAML that Quarto gets."""
    return yaml.safe_load(merged.qmd.split("---\n")[1])


def _names(paths):
    return [Path(p).name for p in paths]


def _edit(path, old, new):
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new), encoding="utf-8")


class TestValues:

    def test_the_day_in_the_courses_language(self, course):
        values = _values(course())
        assert (values["date"], values["start"], values["end"], values["minutes"]) == (
            "fredag 15 januari 2027", r"08\:00", r"12\:00", "240")
        assert (values["name"], values["course"]) == (r"Tentamen 2027\-01\-15", "Mekanik")

    def test_in_english(self, course):
        assert _values(course("english"))["date"] == "Friday 15 January 2027"

    def test_an_exam_past_midnight_says_which_day_it_ends(self, course):
        root = course()
        _edit(root / SITTING / "tentaquiz.qmd", "2027-01-15T12:00", "2027-01-16T01:00")
        assert _values(root)["end"] == r"01\:00 lördag 16 januari"

    def test_what_is_not_known_is_a_dotted_line(self, course):
        """To fill in by hand. Quarto would write a question mark."""
        values = _values(course(), "supervisor")
        assert set(values["contact"]) == {"…"}
        assert values["quit_password"] != "" and "…" not in values["quit_password"]

    def test_the_codes_are_only_in_the_supervisors(self, course):
        root = course(argv=("--access-code",))
        s = find_sitting(str(root))
        assert not set(g.CODES) & set(_values(root))
        values = _values(root, "supervisor")
        assert values["quit_password"] == s.exam.quit_password and values["has_access_code"] is True
        assert re.fullmatch(r"[a-z]+\\-[a-z]+\\-\d{3}", values["access_code"])
        for which in ("student", "cover"):
            text = _merge(root, which).qmd.replace("\\", "")
            for code in (s.exam.quit_password, values["access_code"].replace("\\", ""), values["control_word"]):
                assert code and code not in text

    def test_no_quit_password_by_choice(self, course):
        root = course()
        s = find_sitting(str(root))
        _edit(root / SITTING / "_module.yml", s.exam.quit_password, '""')
        assert _values(root, "supervisor")["quit_password"] == "behövs inte"

    @pytest.mark.parametrize("extra, argv, own, loan", [
        ("", (), True, True),
        ('computers = "loan"\n', (), False, True),
        ('computers = "loan"\n', ("--computers", "own"), True, False),
    ])
    def test_whose_computers(self, course, extra, argv, own, loan):
        """The course says it, and a sitting can say otherwise."""
        values = _values(course(extra=extra, argv=argv))
        assert (values["own_computer"], values["loan_computer"]) == (own, loan)

    def test_a_setting_changed_later_counts_where_the_sitting_says_nothing(self, course):
        root = course()
        _edit(root / SITTING / "_module.yml", "  computers: both", "  # computers: both")
        _edit(root / "config.toml", "[exam]\n", '[exam]\ncomputers = "own"\n')
        assert _values(root)["loan_computer"] is False

    def test_where_the_link_to_the_file_is(self, course):
        root = course()
        assert _values(root)["linked"] is False
        s = find_sitting(str(root))
        (root / "Start.qmd").write_text(FRONT.format(body=f"[Filen]({s.dir}/{s.exam.seb_file})"), encoding="utf-8")
        values = _values(root)
        assert values["linked"] is True and values["link_page"] == "kursens startsida"
        _edit(root / "Start.qmd", "  front_page: true\n", "")
        assert _values(root)["link_page"] == "sidan *Hem*"

    def test_signs_that_mean_something_in_markdown(self, course):
        """The name of a teacher or a course can hold any of them."""
        root = course(extra='contact = "Anna_B *070* <a@b.se> [x] $1$"\n')
        assert _values(root, "supervisor")["contact"] == \
            r"Anna\_B \*070\* \<a\@b\.se\> \[x\] \$1\$"

    def test_times_that_cannot_be_read_do_not_stop_the_guide(self, course):
        """cqs check says what is wrong with them."""
        root = course()
        _edit(root / SITTING / "tentaquiz.qmd", "2027-01-15T08:00", "15 januari")
        assert set(_values(root)["start"]) == {"…"}


class TestTheTextsThatComeWithTheTool:

    @pytest.mark.parametrize("lang", ["swedish", "english"])
    @pytest.mark.parametrize("which", g.GUIDES)
    def test_they_can_be_used_as_they_are(self, course, lang, which):
        merged = _merge(course(lang), which)
        assert [name for _, name in merged.images] == (                     # SEB's home button
            [] if which == "cover" else ["image1.png"])
        assert merged.mark.startswith(f"cqs-guide-{which}-") and merged.qmd.count(merged.mark) == 1

    @pytest.mark.parametrize("lang", ["swedish", "english"])
    @pytest.mark.parametrize("which", ["student", "supervisor"])
    def test_they_quote_the_pages_as_the_student_sees_them(self, course, lang, which):
        """The guides say "click X": X must be on the start page or the receipt page."""
        root = course(lang)
        s = find_sitting(str(root))
        pages = "".join(open(s.file(n), encoding="utf-8").read() for n in (s.start_page, s.receipt_page))
        text = open(g.find_text(g.read_course(str(root)), s, which)[0], encoding="utf-8").read()
        exam_page, *links = {"swedish": ("1. Öppna tentan", "tentan", "Jag har lämnat in", "Avsluta SEB"),
                             "english": ("1. Open the exam", "the exam", "I have submitted", "Quit SEB")}[lang]
        for quoted in links:
            assert f"*{quoted}*" in text and f"[{quoted}](" in pages, quoted
        if which == "student":
            assert f"*{exam_page}*" in text and f"## {exam_page}\n" in pages

    @pytest.mark.parametrize("lang", ["swedish", "english"])
    def test_the_only_times_the_supervisor_gets_are_the_exams_own(self, course, lang):
        """The school decides when students are let in and what is read out to them. The guide
        keeps to SEB, the codes and the order of things."""
        text = open(g.find_text(*_open(course(lang)), "supervisor")[0], encoding="utf-8").read()
        assert not re.search(r"\d+[ -]?min|minut|\d\d[.:]\d\d", text)
        assert re.findall(r"exam\.(start|end|minutes)\b", text) == ["start", "end"] * 2

    def test_no_space_is_lost_beside_a_conditional_phrase(self):
        """Quarto drops a space that is just inside the brackets of [ text]{.content-visible}:
        the first cover sheet said "SEBoch gjort provkörningen"."""
        for path in Path(g._ASSETS, "exam_guides").glob("*.qmd"):
            assert not re.findall(r"\[\s.{0,30}|.{0,30}\s\]\{", path.read_text(encoding="utf-8")), path.name

    @pytest.mark.parametrize("lang, code, name, other", [
        ("swedish", "sv", "SEB-filen", "tentafil"), ("english", "en", "the SEB file", "exam file")])
    def test_they_call_the_seb_file_what_the_download_box_calls_it(self, lang, code, name, other):
        """One name for it everywhere, so that nobody takes it for the exam itself."""
        from handlers.seb_link import LINK_TEXT, TEXT
        assert name in LINK_TEXT[lang] and f"[{LINK_TEXT[lang]}]" in TEXT[lang][1]
        for which in g.GUIDES:
            with open(f"{g._ASSETS}/exam_guides/{which}.{code}.qmd", encoding="utf-8") as f:
                text = f.read()
            assert name in text and other not in text.lower(), which
            if which == "student":
                assert f"*{LINK_TEXT[lang]}*" in text


def _add_questions(root, *attributes):
    """Write a question for each text of attributes at the end of the sitting's quiz."""
    with open(root / SITTING / find_sitting(str(root)).quiz, "a", encoding="utf-8") as f:
        for i, more in enumerate(attributes):
            f.write(f'\n:::: {{.question name="F{i}" {more}}}\n\nVad?\n\n- [x] A\n- [ ] B\n\n::::\n')


class TestTheCoverSheet:
    """The day, the hours and the exam itself are filled in. The rest the teacher writes, in
    _module.yml and config.toml or by hand on the dotted lines."""

    @pytest.mark.parametrize("lang, attributes, expected", [
        ("swedish", ['points="2"'], ("1 flervalsfråga", "2")),
        ("swedish", ['points="0.5"', "", 'type="multiple_answers_question" points="2"'],
         ("3 flervalsfrågor", r"3\,5")),
        ("english", ['points="0.5"', ""], ("2 multiple-choice questions", r"1\.5")),
        ("swedish", ["", 'type="formula_question"'], ("2 frågor", "2")),
        ("swedish", ['type="formula_question"'], ("1 fråga", "1")),
        ("english", [], (f"{'…' * 4} questions", "…" * 3)),
        ("swedish", ['points="två"'], ("1 flervalsfråga", "…" * 3)),         # cqs check says so
    ])
    def test_the_size_of_the_exam(self, course, lang, attributes, expected):
        root = course(lang)
        _add_questions(root, *attributes)
        values = _values(root, "cover")
        assert (values["questions"], values["points"]) == expected

    @pytest.mark.parametrize("points", [40, 0])
    def test_the_points_are_those_of_the_questions(self, course, points):
        """And not ``points`` in the quiz file. That is the total in Canvas's gradebook: 0 for a dry
        run, and in an exam copied from another one that exam's."""
        root = course()
        _edit(root / SITTING / "tentaquiz.qmd", "  type: new_quiz\n", f"  type: new_quiz\n  points: {points}\n")
        assert _values(root, "cover")["points"] == "…" * 3
        _add_questions(root, "", 'points="2"')
        assert _values(root, "cover")["points"] == "3"

    def test_a_quiz_in_json(self, course):
        root = course()
        (root / SITTING / "tentaquiz.qmd").unlink()
        (root / SITTING / "tentaquiz.json").write_text(json.dumps({
            "canvas": {"type": "new_quiz", "title": "Tentamen", "calculator_type": "basic"},
            "questions": [{"question_name": "F1", "points_possible": 3}, {"question_name": "F2"}]}), encoding="utf-8")
        _edit(root / SITTING / "_order.yml", "tentaquiz.qmd", "tentaquiz.json")
        values = _values(root, "cover")
        assert (values["questions"], values["points"], values["aids"]) == (
            "2 flervalsfrågor", "4", "Miniräknaren i Canvas")

    @pytest.mark.parametrize("calculator, pages, expected", [
        ("none", [], "Inga"),
        ("scientific", [], "Miniräknaren i Canvas"),
        ("none", ["Formler & tabeller"], r"Sidan *Formler \& tabeller*"),
        ("basic", ["Formler", "Enheter"], "Miniräknaren i Canvas, sidan *Formler* och sidan *Enheter*"),
    ])
    def test_the_aids_are_what_seb_lets_the_student_reach(self, course, calculator, pages, expected):
        root = course()
        for i, title in enumerate(pages):
            (root / f"sida{i}.qmd").write_text(f'---\ntitle: "{title}"\ncanvas:\n  type: page\n---\n', encoding="utf-8")
        listed = ", ".join(f'"../sida{i}.qmd"' for i in range(len(pages)))
        _edit(root / SITTING / "_module.yml", "also_allow: []", f"also_allow: [{listed}]")
        _edit(root / SITTING / "tentaquiz.qmd", "  type: new_quiz\n",
              f"  type: new_quiz\n  calculator_type: {calculator}\n")
        assert _values(root, "cover")["aids"] == expected

    def test_the_heading(self, course):
        root = course(argv=("--kind", "re-exam"))
        values = _values(root, "cover")
        assert (values["kind"], values["full_course"]) == ("Omtentamen", "Mekanik")
        _edit(root / "config.toml", "language", 'course_code = "TMEK01"\ncredits = "7,5 hp"\nlanguage')
        assert _values(root, "cover")["full_course"] == r"Mekanik \(TMEK01\)\, 7\,5 hp"
        look = _front(_merge(root, "cover"))["format"]["typst"]["include-before-body"][0]["text"]
        assert "TMEK01 · fredag 15 januari 2027" in look

    @pytest.mark.parametrize("theirs, own, shown", [
        ('"11 hp"', "", "11 hp"),
        ('"11 hp"', "4 hp", "4 hp"),
        ('"11 hp"', "4 hp av kursens 11", "4 hp av kursens 11"),
        # A number alone gets the unit of the course's.
        ('"11 hp"', "4", "4 hp"),
        ('"11 hp"', "4,5", "4,5 hp"),
        ('"7.5 ECTS"', "4.5", "4.5 ECTS"),
        ('"25yhp"', "5", "5 yhp"),
        ("11", "4", "4 hp"),
        (None, "4", "4 hp"),
        (None, "4 hp", "4 hp"),
        (None, "", ""),
    ])
    def test_the_exams_own_credits_come_before_the_courses(self, course, theirs, own, shown):
        """An exam can be on a part of the course. The study guide still has the whole course's."""
        root = course()
        if theirs:
            _edit(root / "config.toml", "language", f"credits = {theirs}\nlanguage")
        _edit(root / SITTING / "_module.yml", '  credits: ""', f'  credits: "{own}"')
        values = {key: g.as_text(value) for key, value in _values(root, "cover").items() if key in ("full_course", "credits")}
        assert values == {"full_course": f"Mekanik, {shown}" if shown else "Mekanik", "credits": shown or "…" * 4}

    def test_a_day_that_begins_a_row_has_a_capital_letter(self, course):
        merged = _merge(course(), "cover")
        assert ":   {{< meta exam.Date >}}" in merged.qmd
        assert _front(merged)["exam"]["Date"] == "Fredag 15 januari 2027"

    def test_dotted_lines_until_the_teacher_writes_the_values(self, course):
        root = course()
        assert _merge(root, "cover").blanks == [
            "room", "students", "extended_time", "pass_points", "examiner", "contact", "contact_phone"]
        for key, value in (("room", '"E2 401"'), ("students", "14"), ("extended_time", '"Ingen."'),
                           ("pass_points", "32"), ("examiner", "Anna Berg"), ("contact", "Bo Ek"),
                           ("contact_phone", '"070-174 06 06"')):
            _edit(root / SITTING / "_module.yml", f'  {key}: ""', f"  {key}: {value}")
        merged = _merge(root, "cover")
        assert merged.blanks == []
        shown = _front(merged)["exam"]
        assert [shown[key] for key in ("room", "students", "pass_points", "examiner")] == ["E2 401", "14", "32", "Anna Berg"]

    @pytest.mark.parametrize("own, shown", [
        ({}, ["Anna Berg", "Anna Berg", "070-174 06 05"]),
        ({"examiner": "Bo Ek"}, ["Bo Ek", "Anna Berg", "070-174 06 05"]),
        ({"contact": "Bo Ek", "contact_phone": "070-174 06 06"}, ["Anna Berg", "Bo Ek", "070-174 06 06"]),
        # The number goes with the person: Anna's beside Bo's name would reach the wrong teacher.
        ({"contact": "Bo Ek"}, ["Anna Berg", "Bo Ek", "…" * 8]),
        ({"contact": "Anna Berg"}, ["Anna Berg", "Anna Berg", "070-174 06 05"]),
        ({"contact_phone": "070-174 06 07"}, ["Anna Berg", "Anna Berg", "070-174 06 07"]),
    ])
    def test_the_exams_own_people_come_before_the_courses(self, course, own, shown):
        root = course(extra='examiner = "Anna Berg"\ncontact = "Anna Berg"\ncontact_phone = "070-174 06 05"\n')
        for key, value in own.items():
            _edit(root / SITTING / "_module.yml", f'  {key}: ""', f'  {key}: "{value}"')
        for which in ("supervisor", "cover"):
            values = _values(root, which)
            assert [g.as_text(values[key]) for key in ("examiner", "contact", "contact_phone")] == shown

    @pytest.mark.parametrize("number", ["0701740698", "0701740605", "070-174 06 98"])
    def test_every_value_is_in_quotes(self, course, number):
        """Quarto does not read YAML as Python does. Without quotes 0701740698 is a number there, and is
        shown without its first 0. Python only puts quotes around the second one by itself."""
        root = course(extra=f'contact_phone = "{number}"\n')
        for which in g.GUIDES:
            merged = _merge(root, which)
            texts = [value for value in _front(merged)["exam"].values() if isinstance(value, str)]
            assert texts and [t for t in texts if json.dumps(t, ensure_ascii=False) not in merged.qmd] == []

    def test_the_number_is_beside_the_name(self, course):
        root = course(extra='contact = "Anna Berg"\ncontact_phone = "070-174 06 05"\n')
        for which in ("supervisor", "cover"):
            assert "{{< meta exam.contact >}}, {{< meta exam.contact_phone >}}" in _merge(root, which).qmd

    @pytest.mark.parametrize("points, pass_fail, shown", [
        ("", False, ["………", "………", "………"]),
        ('pass_points: "32"', True, ["32", "–", "–"]),
        ('pass_points: "32"\n  grade_4: 40', False, ["32", "40", "………"]),
        ("grade_5: 48", False, ["………", "………", "48"]),
    ])
    def test_points_to_pass_and_none_for_the_other_grades(self, course, points, pass_fail, shown):
        """Such an exam is pass or fail only, and has no points for grades 4 and 5 to fill in."""
        root = course()
        if points:
            _edit(root / SITTING / "_module.yml", '  pass_points: ""            # points needed to pass', f"  {points}")
        values = _values(root, "cover")
        assert values["pass_fail"] is pass_fail
        assert [values[key] for key in ("pass_points", "grade_4", "grade_5")] == shown

    def test_nobody_has_to_pass_a_dry_run(self, course):
        merged = _merge(course(argv=("--kind", "dry-run")), "cover")
        assert "pass_points" not in merged.blanks and "room" in merged.blanks


class TestTheLogo:
    """The school's, at the top of the cover sheet: a file in the course, because the tool is
    used at more than one school."""

    def _branding(self, root, text):
        with open(root / "config.toml", "a", encoding="utf-8") as f:
            f.write(f"\n[branding]\n{text}\n")

    def _look(self, root):
        return _front(_merge(root, "cover"))["format"]["typst"]["include-before-body"][0]["text"]

    def test_with_the_line_under_it(self, course):
        root = course()
        (root / "files").mkdir()
        (root / "files" / "logo.SVG").write_text("<svg/>", encoding="utf-8")
        self._branding(root, 'logo = "files/logo.SVG"\nlogo_text = "School of \\"Engineering\\""')
        assert _merge(root, "cover").images == [(str(root / "files" / "logo.SVG"), "image1.svg")]
        assert 'logo("image1.svg"), grey("School of \\"Engineering\\"", tracking' in self._look(root)

    def test_none_is_needed(self, course):
        assert "stack(spacing: 6pt, [])" in self._look(course())

    def test_a_new_logo_makes_only_the_cover_sheet_again(self, course):
        root = course()
        (root / "logo.png").write_bytes(b"1")
        self._branding(root, 'logo = "logo.png"')
        assert _names(g.make_guides(*_open(root))) == [f"Försättsblad {SITTING}.pdf"]
        (root / "logo.png").write_bytes(b"2")
        assert _names(g.make_guides(*_open(root))) == [f"Försättsblad {SITTING}.pdf"]

    @pytest.mark.parametrize("file, message", [
        ("logo.svg", "[branding] logo: logo.svg was not found."),
        ("Start.qmd", "[branding] logo: Start.qmd is not an image that can be used."),
    ])
    def test_a_mistake_is_reported_where_it_is(self, course, file, message):
        root = course()
        self._branding(root, f'logo = "{file}"')
        with pytest.raises(ExamError) as e:
            _merge(root, "cover")
        assert str(e.value).startswith(f"config.toml: {message}")
        (path, said), = g.guide_problems(*_open(root))
        assert path == str(root / "config.toml") and said.startswith(message)
        assert _merge(root, "student").images                       # the guides do not need it


class TestWhichText:

    def _own(self, folder, text, name="_studentguide.qmd"):
        folder.mkdir(exist_ok=True)
        (folder / name).write_text(text, encoding="utf-8")

    def test_the_sittings_own_then_the_courses_then_the_tools(self, course):
        root = course()
        assert g.find_text(*_open(root), "student")[1] == "tool"
        self._own(root / "_exam_templates", "Kursens text")
        assert "Kursens text" in _merge(root).qmd and g.find_text(*_open(root), "student")[1] == "course"
        self._own(root / SITTING, "Tentans text")
        assert "Tentans text" in _merge(root).qmd and g.find_text(*_open(root), "student")[1] == "sitting"
        assert g.find_text(*_open(root), "supervisor")[1] == "tool"

    def test_a_folder_that_several_courses_share(self, course, tmp_path):
        root = course(extra='guide_templates = "../Gemensamt"\n')
        self._own(tmp_path / "Gemensamt", "Skolans text")
        assert "Skolans text" in _merge(root).qmd

    def test_a_setting_of_its_own_wins(self, course):
        """A text can change the look, as in any Quarto document."""
        root = course()
        self._own(root / SITTING, "---\nformat:\n  typst:\n    fontsize: 14pt\n---\n\nText")
        typst = _front(_merge(root))["format"]["typst"]
        assert typst["fontsize"] == "14pt" and typst["papersize"] == "a4"

    @pytest.mark.parametrize("text, fragment", [
        ("{{< meta exam.begins >}}", "_studentguide.qmd: there is no exam.begins. There is: name, course,"),
        ('::: {.content-visible when-meta="exam.loan"}\nx\n:::', "there is no exam.loan"),
        ("{{< meta exam.quit_password >}}", "exam.quit_password is only for the supervisor's guide"),
        ("![Karta](karta.png)", "the image karta.png was not found"),
    ])
    def test_a_mistake_is_said_and_not_printed(self, course, text, fragment):
        root = course()
        self._own(root / SITTING, text)
        with pytest.raises(ExamError) as e:
            _merge(root)
        assert fragment in str(e.value)

    def test_the_cover_sheet_has_no_codes_to_show(self, course):
        """It lies on the students' desks or on the door."""
        root = course()
        self._own(root / SITTING, "{{< meta exam.access_code >}}", "_forsattsblad.qmd")
        with pytest.raises(ExamError, match="exam.access_code is only for the supervisor's guide"):
            _merge(root, "cover")

    def test_the_supervisors_text_may_use_the_codes(self, course):
        root = course()
        self._own(root / SITTING, "{{< meta exam.quit_password >}}", "_tentavaktsguide.qmd")
        assert _front(_merge(root, "supervisor"))["exam"] == {
            "quit_password": find_sitting(str(root)).exam.quit_password}

    def test_a_title_in_the_yaml_may_use_them_too(self, course):
        root = course()
        self._own(root / SITTING, '---\ntitle: "{{< meta exam.name >}}"\n---\n\nText')
        assert "name" in _front(_merge(root))["exam"]

    def test_a_comment_can_say_anything(self, course):
        root = course()
        self._own(root / SITTING, "<!-- {{< meta exam.nonsense >}} ![x](no.png) -->\nText")
        assert "nonsense" not in _merge(root).qmd

    def test_images_beside_the_text_come_along(self, course):
        root = course()
        self._own(root / SITTING, "![Karta](bilder/karta%201.PNG){width=5cm} ![x](https://x.se/a.png)")
        (root / SITTING / "bilder").mkdir()
        (root / SITTING / "bilder" / "karta 1.PNG").write_bytes(b"1")
        merged = _merge(root)
        assert "![Karta](image1.png){width=5cm} ![x](https://x.se/a.png)" in merged.qmd
        assert merged.images[0][0].endswith("karta 1.PNG")


class TestUpToDate:

    def _current(self, root):
        return {x["id"]: x["current"] for x in g.guide_state(*_open(root))}

    def test_a_new_sitting_has_all_three(self, course):
        root = course()
        assert self._current(root) == {"student": True, "supervisor": True, "cover": True}
        assert sorted(p.name for p in (root / SITTING).glob("*.pdf")) == [
            f"Försättsblad {SITTING}.pdf", f"Studentguide {SITTING}.pdf", f"Tentavaktsguide {SITTING}.pdf"]

    def test_only_those_that_changed_are_made_again(self, course):
        root = course()
        _edit(root / "config.toml", "[exam]\n", '[exam]\ncontact = "Anna, 070"\n')
        assert self._current(root) == {"student": True, "supervisor": False, "cover": False}
        assert _names(g.make_guides(*_open(root))) == [f"Tentavaktsguide {SITTING}.pdf", f"Försättsblad {SITTING}.pdf"]
        assert g.make_guides(*_open(root)) == []
        _edit(root / SITTING / "_module.yml", 'room: ""', 'room: "E2 401"')
        assert _names(g.make_guides(*_open(root))) == [f"Försättsblad {SITTING}.pdf"]

    def test_a_text_that_cannot_be_used_does_not_stop_the_others(self, course):
        root = course()
        for pdf in (root / SITTING).glob("*.pdf"):
            pdf.unlink()
        (root / SITTING / "_studentguide.qmd").write_text("{{< meta exam.x >}}", encoding="utf-8")
        with pytest.raises(ExamError, match="there is no exam.x"):
            g.make_guides(*_open(root))
        assert self._current(root) == {"student": False, "supervisor": True, "cover": True}

    def test_a_replaced_image_counts(self, course):
        root = course()
        (root / SITTING / "_studentguide.qmd").write_text("![x](karta.png)", encoding="utf-8")
        (root / SITTING / "karta.png").write_bytes(b"1")
        g.make_guides(*_open(root))
        assert self._current(root)["student"]
        (root / SITTING / "karta.png").write_bytes(b"2")
        assert not self._current(root)["student"]

    def test_the_marks_cannot_be_mistaken_for_each_other(self, course, tmp_path):
        root = course()
        student, supervisor = (root / SITTING / f"{n} {SITTING}.pdf" for n in ("Studentguide", "Tentavaktsguide"))
        assert g.is_supervisor_guide(str(supervisor)) and not g.is_supervisor_guide(str(student))
        renamed = tmp_path / "Info.pdf"
        renamed.write_bytes(supervisor.read_bytes())
        assert g.is_supervisor_guide(str(renamed))


class TestATextOfOnesOwn:

    def test_editing_starts_from_the_text_it_had(self, course):
        """Nothing is changed yet, so the PDF is still current."""
        root = course()
        path = g.edit_text(*_open(root), "student")
        text = open(path, encoding="utf-8").read()
        assert path == str(root / SITTING / "_studentguide.qmd") and "## Installera SEB hemma" in text
        assert all(x["current"] for x in g.guide_state(*_open(root)))
        assert g.edit_text(*_open(root), "student") == path and open(path, encoding="utf-8").read() == text

    @pytest.mark.parametrize("lang", ["swedish", "english"])
    @pytest.mark.parametrize("which", g.GUIDES)
    def test_the_comment_at_the_top_lists_what_there_is(self, course, lang, which):
        text = open(g.edit_text(*_open(course(lang)), which), encoding="utf-8").read()
        comment = text[:text.index("-->")]
        listed = set(re.findall(r"^    ([a-z0-9_]+) +\S", comment, re.M))
        assert listed == {*g.VALUES, *g.CONDITIONS, *(g.CODES if which == "supervisor" else ())}
        assert ("exam.quit_password" in text) is (which == "supervisor")
        assert (" > " in comment) is (which == "cover")             # how its table and frame are written
        assert "{{< meta exam.start >}}" in comment and '{.content-visible when-meta="exam.loan_computer"}' in comment

    def test_the_sync_leaves_it_alone(self, course):
        root = course()
        g.edit_text(*_open(root), "supervisor")
        mod, = load_layout(str(root)).modules
        assert not [f for f in [*mod.item_paths(), *mod.unlisted] if "_tentavaktsguide" in f]

    def test_a_template_is_for_every_sitting_without_a_text_of_its_own(self, course, monkeypatch):
        root = course()
        _edit_guide(root, "Vår skola.")
        path = g.make_template(*_open(root), "student")
        assert path == str(root / "_exam_templates" / "_studentguide.qmd")
        # The text has moved: this sitting follows the template too, and its PDF is still current.
        assert not (root / SITTING / "_studentguide.qmd").exists() and "Vår skola." in _merge(root).qmd
        monkeypatch.setattr(sys, "argv", ["cqs exam", str(root), "new", "Omtenta", "--date", "2027-03-20"])
        assert exam.main() == 0
        assert "Vår skola." in _merge(root, ref="Omtenta").qmd

    def test_a_template_is_not_replaced_without_asking(self, course):
        root = course()
        _edit_guide(root, "Första.")
        g.make_template(*_open(root), "student")
        _edit(Path(g.edit_text(*_open(root), "student")), "Första.", "Andra.")
        with pytest.raises(ExamError) as e:
            g.make_template(*_open(root), "student")
        assert "has a template already, _exam_templates/_studentguide.qmd" in str(e.value) and e.value.force
        assert (root / SITTING / "_studentguide.qmd").exists()
        g.make_template(*_open(root), "student", force=True)
        assert "Andra." in (root / "_exam_templates" / "_studentguide.qmd").read_text(encoding="utf-8")

    def test_the_template_itself_is_never_lost(self, course):
        """The template again, and a folder for templates that is the sitting's own."""
        root = course()
        _edit_guide(root, "Text.")
        for _ in range(2):
            assert "Text." in Path(g.make_template(*_open(root), "student")).read_text(encoding="utf-8")
        _edit(root / "config.toml", "[exam]\n", f'[exam]\nguide_templates = "{SITTING}"\n')
        _edit_guide(root, "Egen.")
        path = g.make_template(*_open(root), "student", force=True)
        assert "Egen." in Path(path).read_text(encoding="utf-8")

    def test_a_template_takes_its_images_along(self, course):
        root = course()
        _edit_guide(root, "![x](bilder/karta.png)")
        (root / SITTING / "bilder").mkdir()
        (root / SITTING / "bilder" / "karta.png").write_bytes(b"1")
        g.make_template(*_open(root), "student")
        assert (root / "_exam_templates" / "bilder" / "karta.png").read_bytes() == b"1"

    def test_a_re_exam_takes_over_the_exams_own_text(self, course, monkeypatch, capsys):
        root = course()
        _edit_guide(root, "Sal E1. ![x](karta.png)")
        (root / SITTING / "karta.png").write_bytes(b"1")
        monkeypatch.setattr(sys, "argv", ["cqs exam", str(root), "new", "Omtenta", "--from", "Tentamen"])
        assert exam.main() == 0
        assert "the text of a guide, copied from" in capsys.readouterr().out
        assert "Sal E1." in _merge(root, ref="Omtenta").qmd
        assert (root / "Omtenta" / "karta.png").exists() and not (root / "Omtenta" / "_tentavaktsguide.qmd").exists()


def _edit_guide(root, line):
    """The sitting's own text for the student guide, with ``line`` at its end."""
    with open(g.edit_text(*_open(root), "student"), "a", encoding="utf-8") as f:
        f.write(f"\n{line}\n")


class TestCommand:

    def _run(self, monkeypatch, capsys, root, *argv):
        monkeypatch.setattr(sys, "argv", ["cqs exam", str(root), "guides", *argv, "--json"])
        exam.main()
        line, = [x for x in capsys.readouterr().out.splitlines() if x.startswith("EXAM_RESULT_JSON:")]
        return json.loads(line.partition(":")[2])

    def test_it_says_what_it_made(self, course, monkeypatch, capsys):
        root = course()
        capsys.readouterr()
        assert self._run(monkeypatch, capsys, root)["output"].splitlines() == [
            f"Up to date: {SITTING}/Studentguide {SITTING}.pdf",
            f"Up to date: {SITTING}/Tentavaktsguide {SITTING}.pdf",
            f"Up to date: {SITTING}/Försättsblad {SITTING}.pdf",
            "Dotted lines on the supervisor guide: contact, contact_phone. "
            f'Fill them in with cqs exam settings "{SITTING}", or by hand.',
            "Dotted lines on the cover sheet: room, students, extended_time, pass_points, examiner, contact, contact_phone. "
            f'Fill them in with cqs exam settings "{SITTING}", or by hand.']
        (root / SITTING / f"Studentguide {SITTING}.pdf").unlink()
        assert f"Made {SITTING}/Studentguide {SITTING}.pdf." in self._run(monkeypatch, capsys, root)["output"]

    def test_view_opens_only_the_one_asked_for(self, course, monkeypatch, capsys):
        root, opened = course(), []
        monkeypatch.setattr(g, "open_file", opened.append)
        assert self._run(monkeypatch, capsys, root, "--view", "supervisor")["success"]
        assert opened == [str(root / SITTING / f"Tentavaktsguide {SITTING}.pdf")]

    def test_edit_and_template_give_the_path(self, course, monkeypatch, capsys):
        root = course()
        out = self._run(monkeypatch, capsys, root, "--edit", "student")
        assert out["path"] == str(root / SITTING / "_studentguide.qmd")
        out = self._run(monkeypatch, capsys, root, "--template", "student")
        assert out["path"] == str(root / "_exam_templates" / "_studentguide.qmd")
        _edit_guide(root, "Mer.")
        out = self._run(monkeypatch, capsys, root, "--template", "student")
        assert not out["success"] and out["force"] == "to replace it with this sitting's text"
        assert self._run(monkeypatch, capsys, root, "--template", "student", "--force")["success"]

    def test_a_sitting_made_before_it_had_a_password_gets_one(self, course, monkeypatch, capsys):
        root = course()
        settings = root / SITTING / "_module.yml"
        settings.write_text(re.sub(r"  quit_password:.*\n", "", settings.read_text(encoding="utf-8")),
                            encoding="utf-8")
        assert self._run(monkeypatch, capsys, root)["success"]
        assert re.fullmatch(r"[a-z]+\d\d", find_sitting(str(root)).exam.quit_password)

    @pytest.mark.parametrize("more", ["  state: open\n", "", "completion_requirements: {}\n"])
    def test_a_sitting_made_before_the_cover_sheet_gets_its_lines(self, course, monkeypatch, capsys, more):
        """The card says to write the room in _module.yml, so there must be a line for it."""
        root = course()
        settings = root / SITTING / "_module.yml"
        new = settings.read_text(encoding="utf-8")
        lines = new[new.index("  credits:"):new.index("  state: open")]
        old = new.replace(lines, "").replace("  state: open\n", more)
        settings.write_bytes(old.replace("\n", "\r\n").encode())
        assert self._run(monkeypatch, capsys, root)["success"]
        added = new.replace("  state: open\n", more).replace("\n", "\r\n").encode()
        assert settings.read_bytes() == added
        assert self._run(monkeypatch, capsys, root)["success"] and settings.read_bytes() == added

    @pytest.mark.parametrize("config, added", [
        ("", True), ('examiner = "Anna Berg"\ncontact = "Anna Berg"\n', True),
        # All are in config.toml: someone may have removed the lines, and no paper needs them.
        ('examiner = "Anna Berg"\ncontact = "Anna Berg"\ncontact_phone = "070-174 06 05"\n', False)])
    def test_the_lines_for_its_own_people(self, course, monkeypatch, capsys, config, added):
        root = course(extra=config)
        settings = root / SITTING / "_module.yml"
        new = settings.read_text(encoding="utf-8")
        old = new.replace(new[new.index("  # When these are empty"):new.index("  state: open")], "")
        assert len(old.splitlines()) == len(new.splitlines()) - 4 and '  room: ""' in old
        settings.write_text(old, encoding="utf-8")
        assert self._run(monkeypatch, capsys, root)["success"]
        assert settings.read_text(encoding="utf-8") == (new if added else old)

    def test_a_line_that_someone_removed_stays_away(self, course, monkeypatch, capsys):
        root = course()
        _edit(root / SITTING / "_module.yml", '  students: ""               # how many students\n', "")
        before = (root / SITTING / "_module.yml").read_bytes()
        assert self._run(monkeypatch, capsys, root)["success"]
        assert (root / SITTING / "_module.yml").read_bytes() == before

    def test_one_with_a_seb_file_does_not(self, course, monkeypatch, capsys):
        """The file has a password already, which nobody can read out of it. Another one in
        the guide would not close SEB."""
        root = course()
        settings, s = root / SITTING / "_module.yml", find_sitting(str(root))
        settings.write_text(re.sub(r"  quit_password:.*\n", "", settings.read_text(encoding="utf-8")),
                            encoding="utf-8")
        (root / SITTING / s.exam.seb_file).write_bytes(b"x")
        assert self._run(monkeypatch, capsys, root)["success"]
        assert find_sitting(str(root)).exam.quit_password is None
        assert set(_values(root, "supervisor")["quit_password"]) == {"…"}

    def test_a_guide_that_cannot_be_made_does_not_stop_other_commands(self, course, monkeypatch, capsys):
        root = course()
        (root / "_exam_templates").mkdir()
        (root / "_exam_templates" / "_studentguide.qmd").write_text("{{< meta exam.x >}}", encoding="utf-8")
        capsys.readouterr()
        monkeypatch.setattr(sys, "argv", ["cqs exam", str(root), "new", "Omtenta"])
        assert exam.main() == 0
        assert "Not every paper to hand out was made: _exam_templates/_studentguide.qmd" in capsys.readouterr().out
        assert _names(sorted((root / "Omtenta").glob("*.pdf"))) == ["Försättsblad Omtenta.pdf", "Tentavaktsguide Omtenta.pdf"]


class TestTheCodesStayAwayFromStudents:

    def _guide(self, root):
        return f"{SITTING}/Tentavaktsguide {SITTING}.pdf"

    def test_the_sync_refuses_to_upload_the_supervisors_guide(self, course, tmp_path, caplog):
        """Whatever it is called, and wherever it is."""
        from handlers.content_utils import upload_file
        root = course()
        renamed = root / "Information.pdf"
        renamed.write_bytes((root / self._guide(root)).read_bytes())

        class Canvas:
            def __getattr__(self, name):
                raise AssertionError(f"Canvas was asked: {name}")
        assert upload_file(Canvas(), str(renamed), content_root=str(root)) == (str(renamed), None)
        assert "Not uploaded" in caplog.text and "Information.pdf" in caplog.text

    def test_the_student_guide_may_be_shared(self, course, monkeypatch):
        from handlers import content_utils
        root = course()
        folder = SimpleNamespace(upload=lambda path, **options: (True, {"id": 5, "url": "https://x/files/5"}))
        monkeypatch.setattr(content_utils, "get_or_create_folder", lambda *a: folder)
        path = str(root / SITTING / f"Studentguide {SITTING}.pdf")
        assert content_utils.upload_file(None, path, content_root=str(root)) == ("https://x/files/5", 5)

    def test_check_finds_it_in_the_order_file(self, course):
        root = course()
        with open(root / SITTING / "_order.yml", "a", encoding="utf-8") as f:
            f.write(f'- "Tentavaktsguide {SITTING}.pdf"\n')
        (level, message), = course_sitting_problems(str(root), load_layout(str(root)))[self._guide(root)]
        assert level == "error" and "with the exam's codes, and is listed as course content" in message

    def test_check_finds_a_link_to_it(self, course):
        root = course()
        (root / "Start.qmd").write_text(FRONT.format(body=f"[Guide]({self._guide(root)})"), encoding="utf-8")
        found = course_sitting_problems(str(root), load_layout(str(root)))
        assert "the exam supervisor's guide with the exam's codes" in found["Start.qmd"][0][1]

    def test_check_finds_a_text_that_cannot_be_used_once(self, course, monkeypatch):
        root = course()
        monkeypatch.setattr(sys, "argv", ["cqs exam", str(root), "new", "Omtenta", "--date", "2027-03-20"])
        assert exam.main() == 0
        (root / "_exam_templates").mkdir()
        (root / "_exam_templates" / "_studentguide.qmd").write_text("{{< meta exam.x >}}", encoding="utf-8")
        found = course_sitting_problems(str(root), load_layout(str(root)))
        assert list(found) == ["_exam_templates/_studentguide.qmd"]
        assert len(found["_exam_templates/_studentguide.qmd"]) == 1

    def test_the_course_board_does_not_offer_the_files_a_sitting_makes(self, course):
        from handlers.module_structure import fetch_module_structure
        root = course()
        s = find_sitting(str(root))
        (root / SITTING / s.exam.seb_file).write_bytes(b"x")
        (root / SITTING / "Formler.pdf").write_bytes(b"x")
        module, = fetch_module_structure(None, str(root))["modules"]
        assert module["unlisted"] == ["Formler.pdf"]
