"""A real Quarto render of a study guide with an exam's download box (#79).

cqs exam seb puts the box at the top of the course's front page. When that is a
preprocessed study guide the box must reach the page in Canvas, and stay out of
the PDF made from the same file, where its link would lead nowhere. Needs the
Quarto CLI; skipped when it is not installed. The PDF side is rendered to LaTeX,
which needs no LaTeX installation.
"""

import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor

import pytest

from handlers.qmd_preprocessor import preprocess_study_guide
from handlers.seb_link import box_lines, put_box
from handlers.study_guide_handler import StudyGuideHandler

pytestmark = [
    pytest.mark.quarto,
    pytest.mark.slow,
    pytest.mark.skipif(shutil.which("quarto") is None, reason="Quarto CLI not installed"),
]

GUIDE = """---
title: "KursPM"
canvas:
  type: study_guide
  preprocess: true
  front_page: true
---

Kursen startar vecka 3.

# Introduktion

Välkommen.
"""


@pytest.fixture(scope="module")
def rendered(tmp_path_factory):
    """``(HTML for Canvas, LaTeX for the PDF)`` of the guide, rendered side by side."""
    root, tex = tmp_path_factory.mktemp("guide"), tmp_path_factory.mktemp("tex")
    page = root / "KursPM.qmd"
    page.write_text(GUIDE, encoding="utf-8")
    put_box(str(page), "Tenta", box_lines("swedish", "Tenta", "Tenta", "Tenta/GM.seb"))
    text = preprocess_study_guide(page.read_text(encoding="utf-8"), {"language": "swedish"})
    (tex / "KursPM.qmd").write_text(text, encoding="utf-8")

    def html():
        return StudyGuideHandler().render_quarto_document(text, str(root), page.name, content_root=str(root))

    def latex():
        subprocess.run(["quarto", "render", "KursPM.qmd", "--to", "latex"], cwd=tex, check=True,
                       capture_output=True)
        return (tex / "KursPM.tex").read_text(encoding="utf-8")

    with ThreadPoolExecutor() as pool:
        a, b = pool.submit(html), pool.submit(latex)
        return a.result(), b.result()


def test_the_box_is_on_the_page_above_the_first_heading(rendered):
    html, _ = rendered
    assert 'href="Tenta/GM.seb"' in html and "Tenta i Safe Exam Browser" in html
    assert html.index("Tenta/GM.seb") < html.index("Kursen startar") < html.index("Introduktion")


def test_the_box_is_not_in_the_pdf_but_the_authors_own_text_is(rendered):
    _, tex = rendered
    assert "GM.seb" not in tex and "Safe Exam Browser" not in tex
    assert tex.index("Kursen startar vecka 3.") < tex.index("Introduktion")
