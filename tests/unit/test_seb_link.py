"""The download box for a sitting's .seb file (#68): put on a page, taken out again."""

import pytest

from handlers.seb_link import begin_line, box_lines, has_box, link_from, put_box, remove_box

KEY = "Tentamen 2027-01-15"


def _box(link=f"{KEY}/GM-Tentamen.seb", lang="swedish"):
    return box_lines(lang, KEY, KEY, link)


@pytest.mark.parametrize("page", [
    '---\ntitle: "Start"\ncanvas:\n  type: page\n---\n\nVälkommen.\n',      # a blank line after
    '---\ntitle: "Start"\ncanvas:\n  type: page\n---\n',                    # nothing after
    'Välkommen.\n',                                                         # no frontmatter
])
def test_taking_the_box_out_restores_the_page(tmp_path, page):
    p = tmp_path / "Start.qmd"
    p.write_text(page, encoding="utf-8")
    assert put_box(str(p), KEY, _box()) == "added"
    text = p.read_text(encoding="utf-8")
    assert "[Ladda ned tentafilen](Tentamen 2027-01-15/GM-Tentamen.seb)" in text
    assert text.startswith("---") or text.startswith("<!--")
    assert remove_box(str(p), KEY) is True
    assert p.read_text(encoding="utf-8") == page
    assert remove_box(str(p), KEY) is False


def test_the_box_comes_right_after_the_frontmatter(tmp_path):
    p = tmp_path / "Start.qmd"
    p.write_text('---\ntitle: "S"\n---\n\n![](bild.jpg)\n\nText.\n', encoding="utf-8")
    put_box(str(p), KEY, _box())
    text = p.read_text(encoding="utf-8")
    assert text.index("cqs exam seb") < text.index("bild.jpg")
    assert "\n::: {.callout-important}\n## Tentamen 2027-01-15 i Safe Exam Browser\n" in text


def test_the_box_is_only_for_the_page_in_canvas():
    """A study guide is also made into a PDF, where the link would lead nowhere (#79)."""
    lines = _box()
    assert lines[2] == ':::: {.content-visible when-format="html"}'
    assert lines[-4:-2] == [":::", "::::"]


def test_a_box_in_an_earlier_form_is_updated_where_it_stands(tmp_path):
    """Where the teacher moved it: below the first heading, as #79 had to do."""
    p = tmp_path / "KursPM.qmd"
    old = [x for x in _box() if not x.startswith("::::")]
    p.write_text("# Introduktion\n\n" + "\n".join(old) + "\n\nText.\n", encoding="utf-8")
    assert put_box(str(p), KEY, _box()) == "updated"
    text = p.read_text(encoding="utf-8")
    assert text == "# Introduktion\n\n" + "\n".join(_box()) + "\n\nText.\n"


def test_put_again_updates_in_place(tmp_path):
    p = tmp_path / "Start.qmd"
    p.write_text('---\ntitle: "S"\n---\n\nText.\n', encoding="utf-8")
    put_box(str(p), KEY, _box())
    assert put_box(str(p), KEY, _box()) == "unchanged"
    assert put_box(str(p), KEY, _box(link="other.seb")) == "updated"
    text = p.read_text(encoding="utf-8")
    assert text.count(begin_line(KEY)) == 1 and "(other.seb)" in text


def test_crlf_is_kept(tmp_path):
    p = tmp_path / "Start.qmd"
    p.write_bytes(b'---\r\ntitle: "S"\r\n---\r\n\r\nText.\r\n')
    put_box(str(p), KEY, _box())
    assert b"\n" not in p.read_bytes().replace(b"\r\n", b"")
    remove_box(str(p), KEY)
    assert p.read_bytes() == b'---\r\ntitle: "S"\r\n---\r\n\r\nText.\r\n'


def test_another_sittings_box_is_left_alone(tmp_path):
    p = tmp_path / "Start.qmd"
    p.write_text('---\ntitle: "S"\n---\n\nText.\n', encoding="utf-8")
    put_box(str(p), "Omtenta 2027-03-01", box_lines("swedish", "Omtenta 2027-03-01", "Omtenta", "o.seb"))
    assert not has_box(str(p), KEY) and remove_box(str(p), KEY) is False
    assert has_box(str(p), "Omtenta 2027-03-01")


def test_english(tmp_path):
    assert "[Download the exam file](x.seb)" in "\n".join(box_lines("english", KEY, KEY, "x.seb"))


def test_link_from_a_page_in_a_folder(tmp_path):
    assert link_from(str(tmp_path / "Info" / "Tenta.qmd"),
                     str(tmp_path / KEY / "GM.seb")) == f"../{KEY}/GM.seb"
