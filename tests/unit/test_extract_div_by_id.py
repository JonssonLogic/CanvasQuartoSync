"""Quiz chunks are split out of one Quarto render by their qchunk div. A figure
div inside a chunk must not end it: on 2026-12-18 every question that began with
a figure reached Canvas as the figure alone, without its question."""
from handlers.content_utils import extract_div_by_id

FIGURE = ('<div class="quarto-figure quarto-figure-center">\n<figure class="figure">\n'
          '<p><img src="x.png" class="img-fluid figure-img"></p>\n'
          '<figcaption>Bilens kopplingsschema.</figcaption>\n</figure>\n</div>')


def test_text_after_a_figure_is_kept():
    html = (f'<div id="qchunk-q0_text">\n{FIGURE}\n<p>Vad gör buck-omvandlaren?</p>\n</div>\n'
            '<div id="qchunk-q0_a0">\n<p>Sänker spänningen.</p>\n</div>')
    inner = extract_div_by_id(html, "qchunk-q0_text")
    assert inner.startswith('<div class="quarto-figure')
    assert inner.endswith('<p>Vad gör buck-omvandlaren?</p>')
    assert extract_div_by_id(html, "qchunk-q0_a0") == '<p>Sänker spänningen.</p>'


def test_plain_chunk_and_missing_id():
    html = '<div id="qchunk-q1_text"><p>En fråga.</p></div>'
    assert extract_div_by_id(html, "qchunk-q1_text") == '<p>En fråga.</p>'
    assert extract_div_by_id(html, "qchunk-q9_text") is None


def test_prefix_id_does_not_match_longer_id():
    html = '<div id="qchunk-q1_a0_comment"><p>c</p></div><div id="qchunk-q1_a0"><p>a</p></div>'
    assert extract_div_by_id(html, "qchunk-q1_a0") == '<p>a</p>'
