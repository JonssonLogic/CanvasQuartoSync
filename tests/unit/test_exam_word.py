"""The cover sheet as a Word file, on the school's own form (#69).

The forms here have only the few files that Word needs, written the way Word writes them."""

import os
import re
import stat
import sys
import zipfile
from pathlib import Path
from xml.etree import ElementTree

import pytest

import exam
from handlers import exam_guides as g, exam_word as w
from handlers.course_layout import load_layout
from handlers.exam_sitting import ExamError, course_sitting_problems, find_sitting

SITTING = "Tentamen 2027-01-15"
COPY = f"Försättsblad {SITTING}.docx"
CONFIG = ('course_id = 1\ncourse_name = "Mekanik & <statik>"\nlanguage = "{lang}"\ntimezone = "Europe/Stockholm"\n'
          '[exam]\nstart = "08:00"\nend = "12:00"\naccess_code = true\n{extra}')

NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
TYPES = ('<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
         '<Default Extension="xml" ContentType="application/xml"/></Types>')
RELS = ('<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="word/document.xml"/>{}</Relationships>')
ABOUT = ('<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/'
         'core-properties" Target="docProps/core.xml"/>')
BOLD = '<w:rPr><w:b/></w:rPr>'
BR = '<w:r><w:br/></w:r>'


def _run(text, look=""):
    return f'<w:r>{look}<w:t>{text}</w:t></w:r>'


def _p(*runs):
    return f'<w:p w:rsidR="00E73EA1"><w:pPr><w:jc w:val="center"/></w:pPr>{"".join(runs)}</w:p>'


def _document(*body):
    return f'<w:document {NS}><w:body>{"".join(body)}<w:p/></w:body></w:document>'


def _write_form(root, *body, name="_forsattsblad.docx", about=True, **more):
    """Put a form in the course's template folder. ``more``: other files in it, by name in word/."""
    path = Path(root) / "_exam_templates" / name
    path.parent.mkdir(exist_ok=True)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", TYPES)
        z.writestr("_rels/.rels", RELS.format(ABOUT if about else ""))
        z.writestr("word/document.xml", _document(*(body or (_p(_run("{{exam.date}}, sal {{exam.room}}")),))))
        for part, text in more.items():
            z.writestr(f"word/{part}.xml", text)
        if about:
            z.writestr("docProps/core.xml", "<about>Iris Holm</about>")
    return path


@pytest.fixture
def course(tmp_path, monkeypatch):
    """Build a course with a form, and then one sitting, as cqs exam new makes it."""
    from handlers import config

    def build(*body, lang="swedish", extra="", form=True, argv=(), **more):
        (tmp_path / "config.toml").write_text(CONFIG.format(lang=lang, extra=extra), encoding="utf-8")
        (tmp_path / "_modules.yml").write_text("", encoding="utf-8")
        if form:
            _write_form(tmp_path, *body, **more)
        config._config_cache.clear()
        monkeypatch.setattr(sys, "argv", ["cqs exam", str(tmp_path), "new", "Tentamen", "--date", "2027-01-15", *argv])
        assert exam.main() == 0
        return tmp_path
    yield build
    config._config_cache.clear()


def _open(root):
    """The course and the sitting, read again."""
    from handlers import config
    config._config_cache.clear()
    return g.read_course(str(root)), find_sitting(str(root))


def _parts(path):
    with zipfile.ZipFile(path) as z:
        return {n: z.read(n).decode("utf-8") for n in z.namelist()}


def _said(path):
    """The text of each paragraph in the Word file, which must be XML that can be read."""
    w_ = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    body = ElementTree.fromstring(_parts(path)["word/document.xml"])
    return [t for t in ("".join(t.text or "" for t in p.iter(w_ + "t")) for p in body.iter(w_ + "p")) if t]


def _lines(path):
    """The lines of each paragraph in the Word file: ``<w:br/>`` begins a new one."""
    w_ = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    body = ElementTree.fromstring(_parts(path)["word/document.xml"])
    text = {w_ + "t": lambda x: x.text or "", w_ + "br": lambda x: "\n", w_ + "tab": lambda x: "\t"}
    whole = ["".join(text[x.tag](x) for x in p.iter() if x.tag in text) for p in body.iter(w_ + "p")]
    return [t.split("\n") for t in whole if t]


def _edit(path, old, new):
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new), encoding="utf-8")


def _change_in_word(path, old, new):
    """What Word does with a change by hand: it writes the text anew, and keeps the properties."""
    parts = _parts(path)
    assert old in parts["word/document.xml"]
    parts["word/document.xml"] = parts["word/document.xml"].replace(old, new)
    with zipfile.ZipFile(path, "w") as z:
        for name, text in parts.items():
            z.writestr(name, text)


def _state(root):
    return w.word_state(*_open(root))


class TestFillingInTheForm:

    @pytest.mark.parametrize("own, shown", [("", "11 hp"), ("4", "4 hp")])
    def test_the_credits_are_the_same_as_in_the_pdf(self, course, own, shown):
        root = course(_p(_run("{{exam.full_course}}")), _p(_run("Omfattning: {{exam.credits}}")))
        _edit(root / "config.toml", "language", 'course_code = "TMEK01"\ncredits = "11 hp"\nlanguage')
        _edit(root / SITTING / "_module.yml", '  credits: ""', f'  credits: "{own}"')
        opened = _open(root)
        w.make_word(*opened)
        assert _said(root / SITTING / COPY) == [f"Mekanik & <statik> (TMEK01), {shown}", f"Omfattning: {shown}"]
        assert g.as_text(g.guide_values(*opened, "cover")["full_course"]) == _said(root / SITTING / COPY)[0]

    def test_the_total_points_follow_the_questions(self, course):
        """On both cover sheets, and nothing else needs to be made again."""
        root = course(_p(_run("Max {{exam.points}}")))
        question = ':::: {{.question name="F{0}" points="{0}"}}\n\nVad?\n\n- [x] A\n- [ ] B\n\n::::\n\n'
        for new, total in ((1, "1"), (2, "3"), (3, "6")):
            with open(root / SITTING / "tentaquiz.qmd", "a", encoding="utf-8") as f:
                f.write("\n" + question.format(new))
            made = [Path(p).name for p in g.make_guides(*_open(root))]
            assert made == [COPY.replace(".docx", ".pdf"), COPY] and _said(root / SITTING / COPY) == [f"Max {total}"]
            assert g.guide_values(*_open(root), "cover")["points"] == total

    def test_only_the_fields_change(self, course):
        rest = '<w:tbl><w:tr><w:tc>' + _p(_run("Nej", BOLD)) + '</w:tc></w:tr></w:tbl>'
        root = course(_p(_run("Tid: {{exam.start}}–{{exam.end}}", BOLD)), rest, header1="<w:hdr>Skolan</w:hdr>",
                      styles="<styles/>")
        form, copy = (_parts(root / p) for p in ("_exam_templates/_forsattsblad.docx", f"{SITTING}/{COPY}"))
        assert copy["word/document.xml"] == form["word/document.xml"].replace(
            "<w:t>Tid: {{exam.start}}–{{exam.end}}</w:t>", '<w:t xml:space="preserve">Tid: 08:00–12:00</w:t>')
        assert {n for n in form if form[n] != copy[n]} == {"word/document.xml", "docProps/core.xml"}
        assert list(copy) == list(form)

    def test_a_field_that_word_keeps_in_pieces(self, course):
        """Word does so with a word that it thinks is misspelled, for one."""
        root = course(_p(_run("Slut {{", BOLD), "<w:proofErr/>", _run("exam."), _run("end"), _run("}} prick")))
        assert _said(root / SITTING / COPY) == ["Slut 12:00 prick"]
        xml = _parts(root / SITTING / COPY)["word/document.xml"]
        assert f'<w:r>{BOLD}<w:t xml:space="preserve">Slut 12:00</w:t></w:r>' in xml and "<w:proofErr/>" in xml

    def test_a_field_does_not_reach_into_the_next_paragraph(self, course):
        root = course(_p(_run("{{exam.start")), _p(_run("}} och {{exam.end}}")))
        assert _said(root / SITTING / COPY) == ["{{exam.start", "}} och 12:00"]

    def test_a_text_box_inside_a_paragraph(self, course):
        box = f'<w:r><w:txbxContent>{_p(_run("Slut {{exam.end}}"))}</w:txbxContent></w:r>'
        root = course(_p(_run("Start {{exam."), box, _run("start}}")))
        xml = _parts(root / SITTING / COPY)["word/document.xml"]
        assert ">Slut 12:00<" in xml and ">Start 08:00<" in xml

    def test_the_header_and_the_footer(self, course):
        root = course(header1=f'<w:hdr {NS}>{_p(_run("{{exam.name}}"))}</w:hdr>',
                      footer2=f'<w:ftr {NS}>{_p(_run("{{exam.start}}"))}</w:ftr>')
        copy = _parts(root / SITTING / COPY)
        assert SITTING in copy["word/header1.xml"] and "08:00" in copy["word/footer2.xml"]

    def test_signs_that_mean_something_in_xml_or_markdown(self, course):
        root = course(_p(_run("Lärare &amp; {{exam.course}}: {{exam.contact}}")),
                      extra='contact = "Anna *B* & Bo_1 (sal <3>)"\n')
        assert _said(root / SITTING / COPY) == ["Lärare & Mekanik & <statik>: Anna *B* & Bo_1 (sal <3>)"]

    def test_the_aids_have_no_markdown_left(self, course):
        root = course(_p(_run("{{exam.aids}}")))
        (root / SITTING / "Formler.qmd").write_text('---\ntitle: "Formler: A"\n---\n', encoding="utf-8")
        _edit(root / SITTING / "_module.yml", "also_allow: []", 'also_allow: ["Formler.qmd"]')
        g.make_guides(*_open(root))
        assert _said(root / SITTING / COPY) == ["Sidan Formler: A"]

    def test_a_day_that_begins_a_paragraph_has_a_capital_letter(self, course):
        root = course(_p(_run("{{exam.date}}")), _p(_run("Datum: {{ exam.date }}")))
        assert _said(root / SITTING / COPY) == ["Fredag 15 januari 2027", "Datum: fredag 15 januari 2027"]

    def test_dotted_lines_until_the_teacher_writes_the_values(self, course):
        root = course(_p(_run("{{exam.room}}, {{exam.examiner}}, {{exam.minutes}}")))
        assert _said(root / SITTING / COPY)[0].startswith("………") and _state(root)["blanks"] == ["room", "examiner"]
        _edit(root / SITTING / "_module.yml", 'room: ""', "room: E2 401")
        g.make_guides(*_open(root))
        assert _said(root / SITTING / COPY)[0].startswith("E2 401, …")

    def test_in_an_english_course(self, course):
        root = course(_p(_run("{{exam.date}}")), lang="english", name="_cover_sheet.docx")
        assert _said(root / SITTING / f"Cover sheet {SITTING}.docx") == ["Friday 15 January 2027"]


class TestWordsInTheBraces:
    """``{{4 krävs exam.grade_4 poäng}}``: the words go with the value."""

    GRADES = (_run("Max {{exam.points}}"), _run("Betyget 3: {{exam.pass_points}} p"), _run("    "), _run("{{"),
              _run("4 krävs ", BOLD), _run("exam.grade_4"), _run(" poäng}}"), _run("  "),
              _run("{{5 krävs exam.grade_5 poäng}}"))
    ROW = _p(GRADES[0], BR, GRADES[1], BR, *GRADES[2:8], BR, GRADES[8])

    def _with(self, course, *points, body=(ROW,), **more):
        """The lines of the copy for an exam with these points, and where it stands."""
        root = course(*body, **more)
        _edit(root / SITTING / "_module.yml", '  pass_points: ""', "".join(f"  {p}\n" for p in points) + "  students: 9")
        g.make_guides(*_open(root))
        return _lines(root / SITTING / COPY), _state(root)

    def test_an_exam_with_grades(self, course):
        lines, state = self._with(course, "pass_points: 24", "grade_4: 30", "grade_5: 35")
        assert lines == [["Max ………", "Betyget 3: 24 p", "    4 krävs 30 poäng  ", "5 krävs 35 poäng"]]
        assert state["blanks"] == []

    def test_pass_or_fail_only(self, course):
        """Points for grade 3 and none for the others: their lines are gone, not only their words."""
        lines, state = self._with(course, "pass_points: 24")
        assert lines == [["Max ………", "Betyget 3: 24 p"]]
        # The teacher can still write the points: the fields for them stay in Edit settings.
        assert state["uses"] == ["pass_points", "grade_4", "grade_5"] and state["blanks"] == []

    def test_a_dry_run_needs_no_points_to_pass(self, course):
        root = course(self.ROW, argv=("--kind", "dry-run"))
        assert _lines(root / SITTING / COPY) == [["Max ………", "Betyget 3: 0 p"]] and _state(root)["blanks"] == []

    def test_until_the_points_are_decided(self, course):
        lines, state = self._with(course)
        assert lines == [["Max ………", "Betyget 3: ……… p", "    4 krävs ……… poäng  ", "5 krävs ……… poäng"]]
        assert state["blanks"] == ["pass_points", "grade_4", "grade_5"]

    def test_one_of_the_grades_is_missing(self, course):
        lines, state = self._with(course, "pass_points: 24", "grade_4: 30")
        assert lines[0][2:] == ["    4 krävs 30 poäng  ", "5 krävs ……… poäng"] and state["blanks"] == ["grade_5"]

    def test_a_value_alone_is_a_dash(self, course):
        body = [_p(_run("Betyget 4:")), _p(_run("{{exam.grade_4}}")), _p(_run("5 krävs {{ exam.grade_5 }} poäng"))]
        assert self._with(course, "pass_points: 24", body=body)[0] == [["Betyget 4:"], ["–"], ["5 krävs – poäng"]]

    def test_words_with_another_value_stay(self, course):
        """Also when there is nothing to write there yet: the room is to be filled in by hand."""
        body = [_p(_run("{{Sal exam.room}}")), _p(_run("{{Godkänt: exam.pass_points poäng}}"))]
        lines, state = self._with(course, "pass_points: 24", body=body)
        assert lines == [["Sal " + "…" * 14], ["Godkänt: 24 poäng"]] and state["blanks"] == ["room"]

    def test_each_word_keeps_its_look(self, course):
        root = course(self.ROW)
        xml = _parts(root / SITTING / COPY)["word/document.xml"]
        assert f'<w:r>{BOLD}<w:t>4 krävs </w:t></w:r><w:r><w:t xml:space="preserve">………</w:t></w:r>' in xml

    def test_several_values(self, course):
        root = course(_p(_run("{{exam.date}}: {{ kl. exam.start–exam.end }}")), _p(_run("{{exam.date, exam.kind}}.")))
        assert _said(root / SITTING / COPY) == ["Fredag 15 januari 2027: kl. 08:00–12:00", "Fredag 15 januari 2027, Tentamen."]

    @pytest.mark.parametrize("before", ["<w:drawing><x/></w:drawing>", '<w:sym w:char="F0A8"/>'])
    def test_a_logo_or_a_symbol_before_the_date(self, course, before):
        """The day is still the first word of the paragraph."""
        root = course(_p(f"<w:r>{before}</w:r>", _run("{{exam.date}}")))
        assert _said(root / SITTING / COPY) == ["Fredag 15 januari 2027"]

    @pytest.mark.parametrize("before, after", [
        ("{x 4}", ""), ("  {x 4}\t", ""), ("A\n{x 4}", "A"), ("{x 4}\nA", "A"), ("A\n{x 4}\nB", "A\nB"),
        ("{x 4}\n{x 5}\nA", "A"), ("A\n{x 4}\n\t{x 5}", "A"), ("A\n{x 4} {x 5}\nB", "A\nB"), ("{x 4}\n{x 5}", ""),
        ("A\n{x\n4}\nB", "A\nB"), ("A{\n4 x\n5 x}", "A"), ("{A\n}{x 4}{\nB}", "A\nB"),
        # Something else is on the line, so it stays, and so do the empty lines that the form has.
        ("A\n{x 4}, B\nC", "A\n, B\nC"), ("A {x 4}\nB", "A \nB"), ("A\n\n{x 4}\n\nB", "A\n\n\nB"),
        ("A\n§ {x 4}\nB", "A\n§ \nB"), ("\nA", "\nA"), ("A\n", "A\n"),
        # A symbol in the braces goes with the words. A picture never does.
        ("A\n{§ 4 x}\nB", "A\nB"), ("A\n{¤ 4 x}\nB", "A\n¤\nB"), ("A\n¤{x 4}\nB", "A\n¤\nB"),
    ])
    def test_a_line_with_nothing_else_on_it_goes_too(self, before, after):
        """x is a value that the exam does not have. § is a symbol, which is not text to Word, and ¤ a picture."""
        kinds = {"\n": "<w:br/>", "\t": "<w:tab/>", "§": '<w:sym w:char="F0A8"/>', "¤": "<w:pict><x/></w:pict>"}
        stops = '<w:pPr><w:tabs><w:tab w:val="left" w:pos="1351"/></w:tabs></w:pPr>'     # no tab in the text
        # Every character in a piece of its own, or as few pieces as there can be.
        for pattern in (r"[\s\S]", r"[^\n\t§¤]+|[\n\t§¤]"):
            pieces = re.findall(pattern, before.replace("{", "{{").replace("}", "}}"))
            xml = f"<w:p>{stops}" + "".join(kinds.get(x) or f"<w:t>{x}</w:t>" for x in pieces) + "</w:p>"
            got = w._fill_xml(xml, lambda words, first: None if "x" in words else [])
            assert got.startswith(f"<w:p>{stops}")
            for sign, tag in kinds.items():
                got = got.replace(tag, sign)
            assert re.sub(r"<[^>]*>", "", got) == after


class TestAFormThatCannotBeUsed:

    @pytest.mark.parametrize("text, message", [
        ("{{exam.datum}}", "there is no exam.datum. There is: name, course, date"),
        ("{{exam.access_code}}", "exam.access_code is only for the supervisor's guide"),
        ("{{kl. exam.start, kod exam.access_code}}", "exam.access_code is only for the supervisor's guide"),
        ("{{exam.dry_run}}", "there is no exam.dry_run"),
        ("{{Datum}}", "{{Datum}} is not understood. Write, for example, {{exam.date}}"),
    ])
    def test_a_mistake_is_said_and_not_printed(self, course, text, message):
        root = course(form=False)
        _write_form(root, _p(_run(text)))
        with pytest.raises(ExamError) as e:
            g.make_guides(*_open(root))
        assert f"_exam_templates/_forsattsblad.docx: {message}" in str(e.value)
        assert not (root / SITTING / COPY).exists() and message in _state(root)["problem"]
        # cqs check says it too, at the form and once.
        found = course_sitting_problems(str(root), load_layout(str(root)))["_exam_templates/_forsattsblad.docx"]
        assert len(found) == 1 and found[0][0] == "error" and found[0][1].startswith(message)

    def test_the_pdfs_are_made_all_the_same(self, course):
        root = course(form=False)
        _write_form(root, _p(_run("{{exam.datum}}")))
        _edit(root / SITTING / "tentaquiz.qmd", "T08:00", "T09:00")
        with pytest.raises(ExamError):
            g.make_guides(*_open(root))
        assert all(x["current"] for x in g.guide_state(*_open(root)))

    def test_another_kind_of_file(self, course):
        root = course()
        (root / "_exam_templates" / "_forsattsblad.docx").write_bytes(b"\xd0\xcf\x11\xe0 an old .doc file")
        assert "could not be read as a Word file (.docx)" in _state(root)["problem"]


class TestTheCopyIsTheTeachers:

    def test_it_follows_the_exam_until_somebody_changes_it(self, course):
        root = course(_p(_run("Klass")), _p(_run("{{exam.start}}")))
        copy = root / SITTING / COPY
        assert _state(root) == {"file": f"{SITTING}/{COPY}", "current": True, "edited": False, "problem": "",
                                "uses": [], "blanks": [], "form": "_exam_templates/_forsattsblad.docx"}
        assert g.make_guides(*_open(root)) == []
        _edit(root / SITTING / "tentaquiz.qmd", "T08:00", "T09:00")
        assert _state(root)["current"] is False
        assert str(copy) in g.make_guides(*_open(root)) and _said(copy) == ["Klass", "09:00"]

        _change_in_word(copy, "Klass", "MT26A")
        assert (_state(root)["current"], _state(root)["edited"]) == (True, True)
        _edit(root / SITTING / "tentaquiz.qmd", "T09:00", "T10:00")
        assert str(copy) not in g.make_guides(*_open(root)) and _said(copy) == ["MT26A", "09:00"]
        assert (_state(root)["current"], _state(root)["edited"]) == (False, True)

        assert g.make_guides(*_open(root), ("word",), force=True) == [str(copy)]
        assert _said(copy) == ["Klass", "10:00"] and _state(root)["edited"] is False

    def test_a_new_version_of_the_form(self, course):
        root = course(_p(_run("Klass {{exam.start}}")))
        _write_form(root, _p(_run("Grupp {{exam.start}}")))
        g.make_guides(*_open(root))
        assert _said(root / SITTING / COPY) == ["Grupp 08:00"]

    @pytest.mark.parametrize("in_word", [True, False])
    def test_a_file_that_the_tool_did_not_make(self, course, in_word):
        root = course(form=False)
        own, form = root / SITTING / COPY, _write_form(root)
        before = form.read_bytes() if in_word else b"something else"
        own.write_bytes(before)
        assert g.make_guides(*_open(root)) == [] and own.read_bytes() == before
        assert (_state(root)["current"], _state(root)["edited"]) == (False, True)

    def test_whoever_wrote_the_form_is_not_named_as_the_author(self, course):
        about = _parts(course() / SITTING / COPY)["docProps/core.xml"]
        assert "Iris Holm" not in about and f"<dc:title>Försättsblad {SITTING}</dc:title>" in about

    def test_a_form_without_properties_gets_them(self, course):
        root = course(about=False)
        copy = _parts(root / SITTING / COPY)
        assert 'Target="docProps/core.xml"' in copy["_rels/.rels"]
        assert 'PartName="/docProps/core.xml"' in copy["[Content_Types].xml"]
        assert "cqs-form-" in copy["docProps/core.xml"]
        assert _state(root)["current"] is True and _state(root)["edited"] is False

    def test_one_that_word_has_open(self, course):
        root = course()
        copy = root / SITTING / COPY
        before = copy.read_bytes()
        _edit(root / SITTING / "_module.yml", 'room: ""', "room: E2 401")
        os.chmod(copy, stat.S_IREAD)                # refused in the same way
        try:
            with pytest.raises(ExamError, match="is open in another program"):
                g.make_guides(*_open(root))
            assert copy.read_bytes() == before
        finally:
            os.chmod(copy, stat.S_IREAD | stat.S_IWRITE)


class TestCommand:

    def _run(self, monkeypatch, capsys, root, *argv):
        from handlers import config
        config._config_cache.clear()
        opened = []
        monkeypatch.setattr(g, "open_file", lambda path: opened.append(Path(path).name))
        monkeypatch.setattr(sys, "argv", ["cqs exam", str(root), *argv])
        code = exam.main()
        out = capsys.readouterr()
        return code, out.out + out.err, opened

    def test_the_papers_and_what_is_empty(self, course, monkeypatch, capsys):
        root = course()
        (root / SITTING / COPY).unlink()
        code, said, opened = self._run(monkeypatch, capsys, root, "guides")
        assert code == 0 and f"Made {SITTING}/{COPY}." in said and opened == []
        assert f'Dotted lines on the cover sheet in Word: room. Fill them in with cqs exam settings "{SITTING}"' in said

    def test_view_and_edit(self, course, monkeypatch, capsys):
        root = course()
        assert self._run(monkeypatch, capsys, root, "guides", "--view", "word")[2] == [COPY]
        assert self._run(monkeypatch, capsys, root, "guides", "--edit", "word")[2] == ["_forsattsblad.docx"]
        assert not list((root / SITTING).glob("_f*"))

    def test_one_changed_by_hand(self, course, monkeypatch, capsys):
        root = course()
        copy = root / SITTING / COPY
        _change_in_word(copy, ", sal", ", rum")
        assert _state(root)["blanks"] == []         # the room may be written there by hand now
        said = self._run(monkeypatch, capsys, root, "guides", "--force")[1]
        assert "Changed by hand, so left as it is" in said and "has changed since" not in said
        assert "in Word: room" not in said
        _edit(root / SITTING / "_module.yml", 'room: ""', "room: E2 401")
        assert "--view word --force" in self._run(monkeypatch, capsys, root, "guides")[1]
        assert "rum" in _said(copy)[0]
        code, said, opened = self._run(monkeypatch, capsys, root, "guides", "--view", "word", "--force")
        assert code == 0 and opened == [COPY] and _said(copy) == ["Fredag 15 januari 2027, sal E2 401"]

    @pytest.mark.parametrize("option", ["--view", "--edit"])
    def test_without_a_form_it_says_where_to_put_one(self, course, monkeypatch, capsys, option):
        root = course(form=False)
        assert g.papers(_open(root)[0]) == g.GUIDES and _state(root) is None
        code, said, opened = self._run(monkeypatch, capsys, root, "guides", option, "word")
        assert code != 0 and opened == [] and not list((root / SITTING).glob("*.docx"))
        assert "_exam_templates/_forsattsblad.docx, and write {{exam.date}}" in " ".join(said.split())


def test_the_course_board_does_not_offer_it_as_content(course):
    from handlers.exam_guides import own_files
    root = course()
    assert COPY in own_files(_open(root)[1])
    # Word keeps a hidden file beside one that is open.
    (root / SITTING / f"~${COPY[2:]}").write_bytes(b"")
    module, = load_layout(str(root)).modules
    assert COPY in module.unlisted and not [f for f in module.unlisted if f.startswith("~")]
