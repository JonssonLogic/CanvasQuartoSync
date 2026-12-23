"""The two forms for exam settings: Edit settings and Defaults for new exams (#69)."""

import json
import re
import sys
from pathlib import Path

import pytest

import exam
from handlers import exam_forms as f
from handlers.content_utils import load_sync_map, read_sync_map_file, save_sync_map, write_sync_map_file
from handlers.exam_guides import guide_state
from handlers.exam_settings import COMPUTERS, SETTINGS, load_exam_settings
from handlers.exam_sitting import COVER_KEYS, EXAM_KEYS, PEOPLE_KEYS, ExamError, canvas_meta, find_sitting
from handlers.exam_status import exam_status
from handlers.exam_templates import NO_EXTENDED_TIME
from handlers.module_structure import _current_fingerprint, _local_changed
from tests.unit.test_exam_guides import SITTING, _edit, _open, course  # noqa: F401 (course is a fixture)
from tests.unit.test_exam_word import _p, _run, _write_form
from tests.unit.test_settings_file import _differences
from validate_content import CANVAS_SCHEMA

IF_USED = ["class", "pages", "grade_4", "grade_5"]
ALWAYS = [name for name in f.SITTING if name not in IF_USED]


def _files(root):
    return {p: p.read_text(encoding="utf-8") for p in (
        root / "config.toml", root / SITTING / "_module.yml", root / SITTING / "tentaquiz.qmd")}


def _sitting_form(root, uses=()):
    return {x.name: x for x in f.sitting_form(*_open(root), uses)}


def _change(root, **given):
    """Change an exam's settings. The lines that went and came, in all its files."""
    before = _files(root)
    changed = f.change_sitting(*_open(root), given)
    out = {}
    for path, text in _files(root).items():
        assert (text != before[path]) == (path.relative_to(root).as_posix() in changed)
        out.update(_differences(before[path], text))
    return {old.split("   #")[0].strip(): new.split("   #")[0].strip() for old, new in out.items()}


def _refused(root, change, **given):
    """The message about a value that cannot be used, and its field. Nothing has changed."""
    before = _files(root)
    with pytest.raises(ExamError) as e:
        change(root, given)
    assert _files(root) == before
    return str(e.value), e.value.field


def _change_sitting(root, given):
    return f.change_sitting(*_open(root), given)


def _change_defaults(root, given):
    return f.change_defaults(_open(root)[0], given)


def _exam_section(root):
    return (root / "config.toml").read_text(encoding="utf-8").partition("[exam]\n")[2]


class TestNames:

    def test_every_setting_has_a_place(self):
        assert set(f.DEFAULTS) == set(SETTINGS["exam"]) == set(f._IN_CONFIG)
        assert set(f.SITTING) == {"start", "end", "time_limit", "computers", *COVER_KEYS, *PEOPLE_KEYS}
        assert [name for name in f.SITTING if name in EXAM_KEYS] == [name for name in EXAM_KEYS if name in f.SITTING]

    def test_the_choices_are_those_the_settings_have(self):
        assert set(f.COMPUTERS) == set(COMPUTERS)
        assert set(f.CALCULATORS) == set(CANVAS_SCHEMA["new_quiz"]["calculator_type"].choices)

    def test_new_lines_come_in_the_order_of_the_starter_file(self):
        starter = Path(exam.__file__).parent / "content_kit" / "starter" / "config.toml"
        section = starter.read_text(encoding="utf-8").partition("# [exam]\n")[2].partition("# [seb]")[0]
        assert re.findall(r"^# (\w+) =", section, re.M) == list(f._IN_CONFIG)


class TestWhatEditSettingsShows:

    def test_a_new_exam(self, course):
        form = _sitting_form(course())
        assert list(form) == ALWAYS
        assert (form["start"].value, form["end"].value, form["time_limit"].value) == ("08:00", "12:00", "")
        assert form["time_limit"].hint == "240" and form["computers"].value == "both"
        assert form["extended_time"].fill == ["Nobody has it", NO_EXTENDED_TIME["swedish"]]
        assert all(form[name].value == "" for name in ("room", "students", "extended_time", "pass_points"))

    def test_what_the_exam_says(self, course):
        root = course(extra='examiner = "Bo Ek"\ncontact = "Bo Ek"\ncontact_phone = "070-174 06 06"\n')
        _edit(root / SITTING / "_module.yml", 'room: ""', 'room: "E2 401"')
        form = _sitting_form(root)
        assert form["room"].value == "E2 401"
        assert [form[name].hint for name in PEOPLE_KEYS] == ["Bo Ek", "Bo Ek", "070-174 06 06"]
        _edit(root / SITTING / "_module.yml", 'contact: ""', 'contact: "Anna Berg"')
        form = _sitting_form(root)
        assert [form[name].value for name in PEOPLE_KEYS] == ["", "Anna Berg", ""]
        # The hint is what holds while the field is empty, and that is not somebody else's number.
        assert [form[name].hint for name in PEOPLE_KEYS] == ["Bo Ek", "Bo Ek", ""]

    def test_the_credits(self, course):
        """While the exam has none of its own, the field shows those that hold: the whole course's."""
        root = course()
        assert (_sitting_form(root)["credits"].value, _sitting_form(root)["credits"].hint) == ("", "")
        _edit(root / "config.toml", "language", 'credits = "11 hp"\nlanguage')
        assert (_sitting_form(root)["credits"].value, _sitting_form(root)["credits"].hint) == ("", "11 hp")
        assert _change(root, credits="4") == {'credits: ""': 'credits: "4"'}
        assert (_sitting_form(root)["credits"].value, _sitting_form(root)["credits"].hint) == ("4", "11 hp")

    def test_a_dry_run_asks_for_no_points(self, course):
        assert _sitting_form(course(argv=("--kind", "dry-run")))["pass_points"].hint == "0"

    def test_what_only_some_cover_sheets_ask_for(self, course):
        """The class and so on are in the form when one of the exam's papers has a place for them,
        or when the exam has them already."""
        root = course()
        shown = lambda: [x["name"] for x in exam_status(str(root))["sittings"][0]["form"]]  # noqa: E731
        _open(root)
        assert shown() == ALWAYS
        _write_form(root, _p(_run("Klass {{exam.class}}, {{exam.grade_4}}")))
        assert [name for name in shown() if name not in ALWAYS] == ["class", "grade_4"]
        _edit(root / SITTING / "_module.yml", "  state: open", "  pages: 4\n  state: open")
        assert [name for name in shown() if name not in ALWAYS] == ["class", "pages", "grade_4"]
        assert shown() == [name for name in f.SITTING if name != "grade_5"]

    def test_a_writing_time_shorter_than_the_exam(self, course):
        root = course(argv=("--time-limit", "200"))
        form = _sitting_form(root)
        assert (form["time_limit"].value, form["time_limit"].hint) == ("200", "240")

    @pytest.mark.parametrize("start, end, shown", [
        ("2027-01-15T07:00:00Z", "2027-01-15T12:00:00+01:00", ("08:00", "12:00")),
        ("2027-01-15 08:00:00", "2027-01-15T12:00:00", ("08:00", "12:00")),
        ("next friday", "2027-01-15T12:00", ("", "12:00")),
    ])
    def test_hours_written_in_other_ways(self, course, start, end, shown):
        root = course()
        _edit(root / SITTING / "tentaquiz.qmd", "2027-01-15T08:00", start)
        _edit(root / SITTING / "tentaquiz.qmd", "2027-01-15T12:00", end)
        form = _sitting_form(root)
        assert (form["start"].value, form["end"].value) == shown

    def test_an_exam_past_midnight_says_the_days(self, course):
        root = course()
        assert _sitting_form(root)["end"].note == ""
        _edit(root / SITTING / "tentaquiz.qmd", "2027-01-15T12:00", "2027-01-16T01:00")
        form = _sitting_form(root)
        assert (form["start"].note, form["end"].note) == ("On 2027-01-15.", "On 2027-01-16.")

    def test_no_hours_for_a_quiz_that_has_none_to_change(self, course):
        """Without a day there is nothing to write them with, and a .json quiz is not changed line by line."""
        root = course()
        quiz = root / SITTING / "tentaquiz.qmd"
        for key in ("unlock_at", "lock_at"):
            _edit(quiz, f"  {key}:", f"  # {key}:")
        assert "start" in _sitting_form(root)               # the day is in the folder's name
        s = _open(root)[1]
        s.dir = "Tentamen"
        assert f._hour_fields(s) == []


class TestEditSettings:

    def test_only_the_lines_that_change(self, course):
        root = course()
        assert _change(root, room='Sal "5"', students="53", computers="loan", pass_points="24,5",
                       contact="Anna Berg", contact_phone="070-174 06 05") == {
            'room: ""': r'room: "Sal \"5\""', 'students: ""': 'students: "53"', 'computers: both': 'computers: loan',
            'pass_points: ""': 'pass_points: "24,5"', 'contact: ""': 'contact: "Anna Berg"',
            'contact_phone: ""': 'contact_phone: "070-174 06 05"'}
        cover = _open(root)[1].exam.cover
        assert (cover["room"], cover["students"], cover["pass_points"]) == ('Sal "5"', "53", "24,5")

    def test_settings_the_exam_has_no_line_for(self, course):
        root = course()
        before = (root / SITTING / "_module.yml").read_text(encoding="utf-8")
        f.change_sitting(*_open(root), {"class": "MT26A", "pages": "4", "grade_4": "30", "grade_5": "35"})
        after = (root / SITTING / "_module.yml").read_text(encoding="utf-8")
        new = [line.strip().partition("   #")[0] for line in after.splitlines() if line not in before.splitlines()]
        assert new == ['class: "MT26A"', 'pages: "4"', 'grade_4: "30"', 'grade_5: "35"']
        s = _open(root)[1]
        assert (s.exam.cover["class"], s.exam.cover["grade_5"], s.exam.state) == ("MT26A", "35", "open")

    def test_credits_for_an_exam_from_before_they_were_a_setting(self, course):
        root = course()
        path = root / SITTING / "_module.yml"
        path.write_text(re.sub(r"  credits:.*\n", "", path.read_text(encoding="utf-8")), encoding="utf-8")
        f.change_sitting(*_open(root), {"credits": "4,5"})
        lines = [line.partition("   #")[0].strip() for line in path.read_text(encoding="utf-8").splitlines()]
        assert lines[lines.index('credits: "4,5"') - 1] == "computers: both"
        assert _open(root)[1].exam.cover["credits"] == "4,5"

    def test_nothing_new(self, course):
        root = course()
        assert _change(root, start="08:00", time_limit="", room="", computers="both", examiner=" ") == {}
        assert _change(root, time_limit="240") == {}

    def test_making_a_field_empty(self, course):
        root = course()
        _change(root, room="A1", contact="Bo Ek")
        assert _change(root, room="", contact=" ") == {'room: "A1"': 'room: ""', 'contact: "Bo Ek"': 'contact: ""'}

    @pytest.mark.parametrize("given, changed", [
        # A writing time that is all of the exam follows its hours.
        ({"start": "9:00"}, {'unlock_at: "2027-01-15T08:00"': 'unlock_at: "2027-01-15T09:00"',
                             "time_limit: 14400": "time_limit: 10800"}),
        ({"start": "09:00", "end": "13:00"}, {'unlock_at: "2027-01-15T08:00"': 'unlock_at: "2027-01-15T09:00"',
                                              'lock_at: "2027-01-15T12:00"': 'lock_at: "2027-01-15T13:00"'}),
        ({"time_limit": "200"}, {"time_limit: 14400": "time_limit: 12000"}),
        ({"end": "13:00", "time_limit": "240"}, {'lock_at: "2027-01-15T12:00"': 'lock_at: "2027-01-15T13:00"'}),
    ])
    def test_the_hours(self, course, given, changed):
        root = course()
        assert _change(root, **given) == changed
        assert _files(root)[root / SITTING / "tentaquiz.qmd"].startswith("---\n# Tentaquizet.")

    def test_a_writing_time_of_its_own_stays(self, course):
        root = course(argv=("--time-limit", "120"))
        assert _change(root, end="13:00") == {'lock_at: "2027-01-15T12:00"': 'lock_at: "2027-01-15T13:00"'}
        assert _refused(root, _change_sitting, end="09:30") == (
            "the writing time (120 min) is longer than the exam, 08:00 to 09:30 (90 min).", "time_limit")
        assert _change(root, time_limit="") == {"time_limit: 7200": "time_limit: 18000"}

    def test_each_end_keeps_its_day(self, course):
        root = course()
        _edit(root / SITTING / "tentaquiz.qmd", "2027-01-15T12:00", "2027-01-16T01:00")
        _change(root, start="20:00", end="02:00")
        meta = canvas_meta(str(root / SITTING / "tentaquiz.qmd"))
        assert (meta["unlock_at"], meta["lock_at"], meta["time_limit"]) == ("2027-01-15T20:00", "2027-01-16T02:00", 14400)

    def test_hours_for_an_exam_made_without_them(self, course):
        root = course()
        quiz = root / SITTING / "tentaquiz.qmd"
        text = re.sub(r"  (unlock_at|lock_at|time_limit): .*\n", "", quiz.read_text(encoding="utf-8"))
        quiz.write_text(text, encoding="utf-8")
        f.change_sitting(*_open(root), {"start": "08:00", "end": "11:00"})
        meta = canvas_meta(str(quiz))
        assert (meta["unlock_at"], meta["lock_at"], meta["time_limit"]) == ("2027-01-15T08:00", "2027-01-15T11:00", 10800)

    def test_without_a_time_zone(self, course):
        """The course need not say which it is in to have its hours changed."""
        root = course()
        _edit(root / "config.toml", 'timezone = "Europe/Stockholm"\n', "")
        assert _change(root, start="09:00")['unlock_at: "2027-01-15T08:00"'] == 'unlock_at: "2027-01-15T09:00"'

    @pytest.mark.parametrize("given, said, field", [
        ({"start": "8"}, 'Starts: write a time such as "08:00".', "start"),
        ({"end": ""}, 'Ends: write a time such as "12:00".', "end"),
        ({"start": "13:00"}, "the exam ends (12:00) before it starts (13:00).", "start"),
        ({"end": "08:00", "room": "A1"}, "the exam ends (08:00) before it starts (08:00).", "end"),
        ({"time_limit": "241"}, "the writing time (241 min) is longer than the exam, 08:00 to 12:00 (240 min).",
         "time_limit"),
        ({"time_limit": "0"}, "Writing time (minutes): write a whole number such as 240.", "time_limit"),
        ({"time_limit": "1,5"}, "Writing time (minutes): write a whole number such as 240.", "time_limit"),
        ({"pass_points": "half"}, "Points to pass: write a number such as 32.", "pass_points"),
        ({"grade_5": "-1", "room": "A1"}, "Points for grade 5: write a number such as 32.", "grade_5"),
        ({"computers": "school"}, 'Students write on: write "own", "loan" or "both".', "computers"),
    ])
    def test_a_value_that_cannot_be_used(self, course, given, said, field):
        assert _refused(course(), _change_sitting, **given) == (said, field)

    @pytest.mark.parametrize("name, text, do", [
        ("_module.yml", "exam: {kind: exam, quit_token: abc123xyz}\n", 'write room: "A1" under exam:'),
        ("tentaquiz.qmd", '---\ncanvas: {type: new_quiz, title: T, unlock_at: "2027-01-15T08:00", '
                          'lock_at: "2027-01-15T12:00", time_limit: 14400}\n---\n',
         'write time_limit: 10800 under canvas:')])
    def test_both_files_or_neither(self, course, name, text, do):
        """One of them can be changed here, but the other is written in a way that cannot."""
        root = course()
        (root / SITTING / name).write_text(text, encoding="utf-8")
        said, _ = _refused(root, _change_sitting, start="09:00", room="A1")
        assert said == f"{name} is written in a way that cannot be changed from here. Open it, and {do}"

    def test_a_quiz_whose_hours_cannot_be_changed(self, course):
        root = course()
        quiz = root / SITTING / "tentaquiz.qmd"
        (root / SITTING / "tentaquiz.json").write_text(json.dumps({"canvas": canvas_meta(str(quiz)), "questions": []}),
                                                       encoding="utf-8")
        quiz.unlink()
        _edit(root / SITTING / "_order.yml", "tentaquiz.qmd", "tentaquiz.json")
        assert "start" not in _sitting_form(root)
        with pytest.raises(ExamError, match="Write unlock_at, lock_at and time_limit in tentaquiz.json yourself."):
            f.change_sitting(*_open(root), {"start": "09:00"})
        assert f.change_sitting(*_open(root), {"room": "A1"}) == [f"{SITTING}/_module.yml"]


class TestWhatTheDefaultsAre:

    def test_a_course_that_has_chosen_nothing(self, course):
        root = course()
        (root / "config.toml").write_text('course_id = 1\ncourse_code = "TME 010"\n', encoding="utf-8")
        form = {x.name: x for x in f.defaults_form(_open(root)[0])}
        assert list(form) == list(f.DEFAULTS)
        assert {name: x.value for name, x in form.items() if x.value} == {
            "computers": "both", "calculator_type": "none", "access_code": "false", "link_page": "true"}
        assert {name: x.hint for name, x in form.items() if x.hint} == {
            "file_prefix": "TME 010", "guide_templates": "_exam_templates"}
        assert len({x.group for x in form.values()}) == 2

    def test_what_the_course_says(self, course):
        root = course(extra='access_code = true\nip_filter = ["10.0.0.0/8", "193.10.1.0/24"]\nlink_page = false\n'
                            'computers = "own"\nexaminer = "Bo Ek"\n')
        form = {x.name: x.value for x in f.defaults_form(_open(root)[0])}
        assert (form["start"], form["access_code"], form["ip_filter"]) == ("08:00", "true", "10.0.0.0/8, 193.10.1.0/24")
        assert (form["link_page"], form["computers"], form["examiner"]) == ("false", "own", "Bo Ek")

    def test_the_pages_a_link_can_go_on(self, course):
        """Those in Canvas, and not the exam's own: they are locked until the exam."""
        root = course()
        (root / "Info").mkdir()
        (root / "_modules.yml").write_text(f"- Start.qmd\n- Info\n- {SITTING}\n- Quiz.qmd\n", encoding="utf-8")
        page = '---\ntitle: "{}"\ncanvas:\n  type: {}\n---\n'
        for path, title, kind in (("Info/Exam.qmd", "About the exam", "page"), ("Info/Guide.qmd", "", "study_guide"),
                                  ("Info/Quiz.qmd", "Quiz", "new_quiz"), ("Elsewhere.qmd", "Not listed", "page")):
            (root / path).write_text(page.format(title, kind), encoding="utf-8")
        (root / "Info" / "Broken.qmd").write_text("---\ntitle: [\n---\n", encoding="utf-8")
        field = {x.name: x for x in f.defaults_form(_open(root)[0])}["link_page"]
        assert sorted(field.choices[2:]) == [["Info/Exam.qmd", "About the exam (Info/Exam.qmd)"],
                                             ["Info/Guide.qmd", "Info/Guide.qmd"], ["Start.qmd", "Hem (Start.qmd)"]]

    def test_a_value_that_is_not_a_choice_is_still_shown(self, course):
        root = course(extra='link_page = "Gone.qmd"\ncalculator_type = "fancy"\n')
        form = {x.name: x for x in f.defaults_form(_open(root)[0])}
        assert form["link_page"].value == "Gone.qmd" and ["Gone.qmd", "Gone.qmd"] in form["link_page"].choices
        assert form["calculator_type"].choices[0] == ["fancy", "fancy"]


class TestDefaults:

    def test_every_setting(self, course):
        root = course()
        (root / "Mallar").mkdir()
        given = {"start": "8:30", "end": "12:30", "computers": "loan", "calculator_type": "basic",
                 "ip_filter": "193.10.1.0/24 , 10.0.0.1-10.0.0.9", "file_prefix": "GM", "access_code": "true",
                 "examiner": "Anna Berg", "contact": "Bo Ek", "contact_phone": "070-174 06 05",
                 "link_page": "Start.qmd", "guide_templates": "Mallar"}
        assert set(given) == set(f.DEFAULTS) and _change_defaults(root, given) is True
        s = load_exam_settings(str(root))
        assert (s.start, s.end, s.computers, s.calculator_type) == ("08:30", "12:30", "loan", "basic")
        assert (s.ip_filter, s.file_prefix, s.access_code) == (["193.10.1.0/24", "10.0.0.1-10.0.0.9"], "GM", True)
        assert (s.examiner, s.contact, s.contact_phone) == ("Anna Berg", "Bo Ek", "070-174 06 05")
        assert s.link_page == "Start.qmd"
        assert s.guide_templates == "Mallar" and s.errors == []
        assert _change_defaults(root, given) is False

    def test_taking_them_away(self, course):
        root = course(extra='link_page = false\nexaminer = "Bo Ek"   # new since May\naccess_code = true\n')
        assert _change_defaults(root, {"start": "", "end": "", "link_page": "true", "examiner": "", "access_code": "false"})
        assert _exam_section(root) == '# examiner = ""      # new since May\naccess_code = false\n'

    def test_no_access_code_where_there_was_none(self, course):
        assert _change_defaults(course(), {"access_code": "false"}) is False

    def test_the_link_on_no_page(self, course):
        root = course()
        _change_defaults(root, {"link_page": "false"})
        assert load_exam_settings(str(root)).link_page is False

    @pytest.mark.parametrize("given, said, field", [
        ({"start": "8"}, 'Starts: write a time such as "08:00".', "start"),
        ({"end": "07:00"}, "the exam ends (07:00) before it starts (08:00).", "end"),
        ({"start": "13:00", "examiner": "Bo Ek"}, "the exam ends (12:00) before it starts (13:00).", "start"),
        ({"ip_filter": "193.10.1.5/24"}, "Only from these IP addresses: '193.10.1.5/24' has host bits set - did you mean "
                                         "'193.10.1.0/24'?", "ip_filter"),
        ({"calculator_type": "fancy"}, 'Calculator in the quiz: write "none", "basic" or "scientific".',
         "calculator_type"),
        ({"link_page": "Gone.qmd"}, 'Page with the link to the SEB file: write a page such as "Info/Exam.qmd", or false to '
                                    'hand out the .seb file yourself.', "link_page"),
        ({"access_code": "4711"}, "Give the quiz a random access code, which the supervisor writes on the board when the "
                                  "exam starts: write true (each new sitting gets a random code of its own) or false.",
         "access_code"),
    ])
    def test_a_value_that_cannot_be_used(self, course, given, said, field):
        assert _refused(course(), _change_defaults, **given) == (said, field)

    def test_a_folder_that_is_not_there(self, course):
        root = course()
        said, field = _refused(root, _change_defaults, guide_templates="../Malar")
        assert said == f"Folder with your own texts: there is no folder {root.parent / 'Malar'}."
        assert field == "guide_templates"

    def test_no_file_to_write_in(self, course):
        root = course()
        (root / "config.toml").unlink()
        with pytest.raises(ExamError, match="has no config.toml"):
            _change_defaults(root, {"start": "08:00"})


class TestWhatIsInSyncStaysSo:
    """config.toml counts in every file's fingerprint, and what the form changes is on no page."""

    @pytest.fixture
    def synced(self, course):
        """The course in two sync maps: the front page is as Canvas has it, and the quiz has been changed since."""
        root = course()
        print_of = lambda rel: _current_fingerprint(str(root / rel), str(root))  # noqa: E731
        entries = {"Start.qmd": {"id": 5, "source_hash": print_of("Start.qmd")},
                   f"{SITTING}/tentaquiz.qmd": {"id": 6, "source_hash": "an earlier version"},
                   "Gone.qmd": {"id": 7, "source_hash": "x"}, "_course_id": 1}
        save_sync_map(str(root), entries)
        write_sync_map_file(str(root / ".canvas_sync_map.678.json"), {"Start.qmd": dict(entries["Start.qmd"], id=8)})
        return root

    def _changed(self, root):
        return {(name, rel): _local_changed(str(root), rel, entry)
                for name in (".canvas_sync_map.json", ".canvas_sync_map.678.json")
                for rel, entry in read_sync_map_file(str(root / name)).items() if rel != "_course_id"}

    def test_by_hand_the_whole_course_would_be_sent_again(self, synced):
        _edit(synced / "config.toml", 'start = "08:00"', 'start = "09:00"')
        assert self._changed(synced)[".canvas_sync_map.json", "Start.qmd"] is True

    @pytest.mark.parametrize("given", [{"start": "09:00"}, {"access_code": "true", "link_page": "false"},
                                       {"ip_filter": "10.0.0.0/8", "calculator_type": "basic", "file_prefix": "GM"},
                                       {"examiner": "Anna Berg", "end": "13:00"}])
    def test_the_form(self, synced, given):
        before = self._changed(synced)
        _change_defaults(synced, given)
        assert self._changed(synced) == before == {
            (".canvas_sync_map.json", "Start.qmd"): False, (".canvas_sync_map.678.json", "Start.qmd"): False,
            (".canvas_sync_map.json", f"{SITTING}/tentaquiz.qmd"): True, (".canvas_sync_map.json", "Gone.qmd"): None}
        entries = load_sync_map(str(synced))
        assert (entries["Start.qmd"]["id"], entries["_course_id"]) == (5, 1)
        assert entries[f"{SITTING}/tentaquiz.qmd"]["source_hash"] == "an earlier version"

    def test_a_line_that_was_turned_off(self, synced):
        """What is only on the papers does not count, but a line that begins with # does."""
        _edit(synced / "config.toml", "[exam]\n", '[exam]\n# contact = "Anna Berg"   # whom they call\n')
        entries = load_sync_map(str(synced))
        entries["Start.qmd"]["source_hash"] = _current_fingerprint(str(synced / "Start.qmd"), str(synced))
        save_sync_map(str(synced), entries)
        _change_defaults(synced, {"contact": "Bo Ek"})
        assert 'contact = "Bo Ek"' in _exam_section(synced)
        assert self._changed(synced)[".canvas_sync_map.json", "Start.qmd"] is False

    def test_what_is_only_on_the_papers_leaves_the_sync_maps_alone(self, synced, monkeypatch):
        monkeypatch.setattr("handlers.module_structure.keep_synced", None)
        assert _change_defaults(synced, {"examiner": "Anna Berg", "computers": "own"})
        assert self._changed(synced)[".canvas_sync_map.json", "Start.qmd"] is False


class TestCommands:

    def _run(self, monkeypatch, capsys, root, *argv):
        from handlers import config
        config._config_cache.clear()
        monkeypatch.setattr(sys, "argv", ["cqs exam", str(root), *argv])
        capsys.readouterr()
        rc = exam.main()
        said = capsys.readouterr()
        return rc, said.out + said.err

    def _json(self, *args):
        rc, said = self._run(*args, "--json")
        result = json.loads(said.partition("EXAM_RESULT_JSON:")[2])
        assert (rc == 0) == result["success"]
        return result

    @pytest.mark.parametrize("command, names", [("settings", f.SITTING), ("defaults", f.DEFAULTS)])
    def test_without_options_they_show_what_there_is(self, course, monkeypatch, capsys, command, names):
        root = course()
        before = _files(root)
        rc, said = self._run(monkeypatch, capsys, root, command)
        assert rc == 0 and _files(root) == before
        assert re.findall(r"^  --(\S+) ", said, re.M) == [name.replace("_", "-") for name in names]
        assert re.search(r"--start +Starts +08:00\n", said)
        with pytest.raises(SystemExit):
            self._run(monkeypatch, capsys, root, command, "--help")
        assert 'Students write on: "own", "loan" or "both"' in " ".join(capsys.readouterr().out.split())

    def test_the_papers_are_made_again(self, course, monkeypatch, capsys):
        root = course()
        current = lambda: {g["id"]: g["current"] for g in guide_state(*_open(root))}  # noqa: E731
        rc, said = self._run(monkeypatch, capsys, root, "settings", SITTING, "--room", "A1", "--extended-time", "Bo")
        assert rc == 0 and f"Changed {SITTING}/_module.yml." in said and "Sync" not in said
        assert "Made" in said and all(current().values())
        rc, said = self._run(monkeypatch, capsys, root, "settings", "--start", "09:00")
        assert f'cqs sync "{SITTING}/tentaquiz.qmd"' in said and all(current().values())
        rc, said = self._run(monkeypatch, capsys, root, "defaults", "--contact", "Bo Ek")
        assert rc == 0 and "Changed config.toml." in said and all(current().values())
        rc, said = self._run(monkeypatch, capsys, root, "defaults", "--contact", "Bo Ek")
        assert rc == 0 and "nothing was changed" in said and "Made" not in said

    def test_for_the_panel(self, course, monkeypatch, capsys):
        """It makes the papers itself afterwards, and points to the field that is wrong."""
        root, args = course(), (monkeypatch, capsys)
        got = self._json(*args, root, "settings", SITTING, "--room=A1", "--class=MT26A")
        assert got["files"] == [f"{SITTING}/_module.yml"] and "Made" not in got["output"]
        assert not all(g["current"] for g in guide_state(*_open(root)))
        got = self._json(*args, root, "settings", SITTING, "--start=25:00")
        assert (got["success"], got["field"], got["force"]) == (False, "start", None)
        assert self._json(*args, root, "defaults", "--start=")["files"] == ["config.toml"]
        assert self._json(*args, root, "defaults", "--start=")["files"] == []
        assert self._json(*args, root, "defaults", "--end=x")["field"] == "end"

    def test_a_closed_exam(self, course, monkeypatch, capsys):
        root = course()
        _edit(root / SITTING / "_module.yml", "state: open", "state: closed")
        rc, said = self._run(monkeypatch, capsys, root, "settings", SITTING, "--room", "A1")
        assert rc == 2 and "is closed" in said
        assert exam_status(str(root))["sittings"][0]["form"] == []

    def test_a_course_without_order_files_makes_no_exams(self, tmp_path):
        (tmp_path / "config.toml").write_text("course_id = 1\n", encoding="utf-8")
        assert exam_status(str(tmp_path))["defaults"] == []


def test_a_new_exam_copies_the_limits_for_the_grades(course, monkeypatch):
    """Not the class or the pages: they are of one exam only."""
    root = course()
    f.change_sitting(*_open(root), {"pass_points": "24", "grade_4": "30", "class": "MT26A", "pages": "4"})
    monkeypatch.setattr(sys, "argv", ["cqs exam", str(root), "new", "Omtentamen", "--date", "2027-03-01", "--from", SITTING])
    assert exam.main() == 0
    cover = find_sitting(str(root), "Omtentamen").exam.cover
    assert {name: value for name, value in cover.items() if value} == {"pass_points": "24", "grade_4": "30"}
    text = (root / "Omtentamen 2027-03-01" / "_module.yml").read_text(encoding="utf-8")
    assert "grade_5" not in text and "class" not in text
