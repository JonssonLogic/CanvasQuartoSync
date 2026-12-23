"""Real PDFs of the papers to hand out for an exam sitting, made by Quarto and Typst (#69).

The unit tests stop at the text that goes to Quarto. This one checks that Quarto fills in
the values and follows the conditions, and that the finished PDF carries the mark that the
rest of the code looks for. Needs the Quarto CLI; skipped when it is not installed."""

import os
import re
import shutil
import subprocess
import sys

import pytest

import exam
from handlers import exam_guides as g
from handlers.exam_sitting import find_sitting

pytestmark = [
    pytest.mark.quarto,
    pytest.mark.slow,
    pytest.mark.skipif(shutil.which("quarto") is None, reason="Quarto CLI not installed"),
]

CONFIG = """course_id = 1
course_name = "Mekanik & statik #1"
language = "{lang}"
timezone = "Europe/Stockholm"

[exam]
start = "08:00"
end = "12:00"
access_code = true
computers = "{computers}"
"""


@pytest.fixture
def make(tmp_path, monkeypatch):
    from handlers import config

    def build(lang, computers):
        (tmp_path / "config.toml").write_text(CONFIG.format(lang=lang, computers=computers), encoding="utf-8")
        (tmp_path / "_modules.yml").write_text("", encoding="utf-8")
        config._config_cache.clear()
        monkeypatch.setattr(sys, "argv", ["cqs exam", str(tmp_path), "new", "Tentamen", "--date", "2027-01-15"])
        assert exam.main() == 0
        return g.read_course(str(tmp_path)), find_sitting(str(tmp_path))
    yield build
    config._config_cache.clear()


def _pages(pdf):
    return len(re.findall(rb"/Type\s*/Page\b", pdf))


def _typst(merged, folder):
    """The Typst that Quarto writes from a guide, in which the text can be read."""
    folder.mkdir()
    for file, name in merged.images:
        shutil.copyfile(file, folder / name)
    (folder / "guide.qmd").write_text(merged.qmd, encoding="utf-8")
    subprocess.run(["quarto", "render", "guide.qmd", "--to", "typst", "-M", "keep-typ:true"], cwd=folder,
                   check=True, stdin=subprocess.DEVNULL, capture_output=True)
    text = (folder / "guide.typ").read_text(encoding="utf-8")
    return re.sub(r"\s+", " ", text.replace("\\", ""))


def test_the_pdfs_that_exam_new_makes(make):
    course, s = make("swedish", "both")
    for which in g.GUIDES:
        path = g.pdf_path(course, s, which)
        with open(path, "rb") as f:
            pdf = f.read()
        assert pdf.startswith(b"%PDF-") and g.is_supervisor_guide(path) is (which == "supervisor")
        if which == "cover":
            assert _pages(pdf) == 1
    assert all(x["current"] for x in g.guide_state(course, s))
    # Quarto left nothing else in the folder.
    assert not [n for n in os.listdir(s.path) if n.endswith((".typ", "_files")) or n.startswith("guide")]


@pytest.mark.parametrize("lang, computers, shown, hidden", [
    ("swedish", "loan", "Du skriver på en lånad dator", "Installera SEB hemma"),
    ("english", "own", "Install SEB at home", "On a borrowed computer"),
])
def test_the_values_and_the_conditions(make, tmp_path, lang, computers, shown, hidden):
    course, s = make(lang, computers)
    student = _typst(g.merge(course, s, "student"), tmp_path / "student")
    assert shown in student and hidden not in student
    assert "Mekanik & statik #1" in student and s.exam.seb_file in student and "?meta" not in student
    supervisor = _typst(g.merge(course, s, "supervisor"), tmp_path / "supervisor")
    assert s.exam.quit_password in supervisor and "?meta" not in supervisor
    assert s.exam.quit_password not in student


def test_what_the_teacher_writes_is_shown_as_it_is(make, tmp_path):
    """Quarto takes what looks like a number for one: a telephone number then loses its first 0."""
    from handlers.exam_forms import change_sitting
    course, s = make("swedish", "both")
    given = {"credits": "4.50", "room": "1e3", "students": "014", "contact_phone": "0701740698",
             "extended_time": 'Åsa "Bo" Ek: 50 % [A1] \'x\' #2, {y}'}
    change_sitting(course, s, given)
    s = find_sitting(str(tmp_path))
    cover, supervisor = (_typst(g.merge(course, s, which), tmp_path / which) for which in ("cover", "supervisor"))
    assert [text for text in given.values() if text not in cover] == []
    assert given["contact_phone"] in supervisor


LOGO = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 20"><rect width="200" height="20"/></svg>'


@pytest.mark.parametrize("lang, computers, shown, hidden", [
    ("swedish", "both", "på studentens egen eller en lånad dator i Safe Exam Browser",
     "Studenterna skriver på lånade datorer"),
    ("english", "loan", "on a borrowed computer in Safe Exam Browser", "own computer"),
])
def test_a_cover_sheet_with_a_logo_is_one_page(make, tmp_path, lang, computers, shown, hidden):
    make(lang, computers)
    (tmp_path / "logo.svg").write_text(LOGO, encoding="utf-8")
    with open(tmp_path / "config.toml", "a", encoding="utf-8") as f:
        f.write('\n[branding]\nlogo = "logo.svg"\nlogo_text = "School of \\"Engineering\\" #1"\n')
    from handlers import config
    config._config_cache.clear()
    course, s = g.read_course(str(tmp_path)), find_sitting(str(tmp_path))
    cover, = g.make_guides(course, s, ("cover",))
    with open(cover, "rb") as f:
        assert _pages(f.read()) == 1
    text = _typst(g.merge(course, s, "cover"), tmp_path / "cover")
    assert shown in text and hidden not in text and "?meta" not in text
    assert s.exam.quit_password not in text and "Mekanik & statik #1" in text
