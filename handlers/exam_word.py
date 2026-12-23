"""The cover sheet as a Word file, on the school's own form (#69).

Many schools have a form for the cover sheet of an exam, as a Word file. The teacher puts it in
the course's template folder as ``_forsattsblad.docx`` (``_cover_sheet.docx`` in an English
course) and writes ``{{exam.date}}`` in it where the day goes, with the names that the texts of
the PDFs use (VALUES in exam_guides.py). Every sitting then gets a copy with its own values in
it. Everything else in the form is left as it is.

Words that belong to a value can stand in the braces with it, ``{{4 krävs exam.grade_4 poäng}}``.
They are left out of the copy for an exam that has no such value, one that is pass or fail only.

A Word file is there to be changed by hand. So the copy says in its properties what it was made
from, and what it said then: one that nobody has changed follows the exam, as the PDFs do, and
one that somebody has is not written over unless the teacher asks for it.
"""

import hashlib
import html
import io
import json
import os
import re
import zipfile
from dataclasses import dataclass
from itertools import accumulate
from xml.sax.saxutils import escape

from handlers.exam_guides import (
    TO_WRITE, as_text, check_names, guide_values, save_paper, shown_path)
from handlers.exam_sitting import HIGHER_GRADES, ExamError

FORM_NAMES = {'swedish': '_forsattsblad.docx', 'english': '_cover_sheet.docx'}
WORD_NAMES = {'swedish': 'Försättsblad {dir}.docx', 'english': 'Cover sheet {dir}.docx'}

# The files inside a Word file that hold its text, and what is looked at in them: paragraphs, their
# text, the line breaks, tabs and symbols in it, and pictures, which stay where they are.
_PART_RE = re.compile(r'word/(document|header|footer)\d*\.xml')
_TOKEN_RE = re.compile(r'<w:p(?:\s[^>]*)?>|</w:p>|<w:t(?:\s[^>]*)?>(?P<text>[^<]*)</w:t>'
                       r'|<w:(?P<sign>(?:br|tab)(?=\s*/)|sym)\b[^>]*/>|<w:(?P<picture>drawing|pict|object)\b')
_AS_TEXT = {'br': '\n', 'tab': '\t', 'sym': '\ue000', None: '\ufffc'}
# A field without the spaces next to its braces, and the values in it.
_FIELD_RE = re.compile(r'\{\{[^\S\n\t]*([^{}]*?)[^\S\n\t]*\}\}')
_NAME_RE = re.compile(r'\bexam\.([\w-]+)')

_MARK_RE = re.compile(rb'cqs-form-([0-9a-f]{16})-([0-9a-f]{16})')
_PROPERTIES = 'metadata/core-properties'
_PROPERTIES_XML = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
    f'<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/{_PROPERTIES}" '
    'xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>{title}</dc:title><cp:keywords>{mark}</cp:keywords>'
    '</cp:coreProperties>')


def form_path(course):
    return os.path.join(course.template_folder, FORM_NAMES[course.language])


def has_form(course):
    return os.path.isfile(form_path(course))


def word_path(course, s):
    return s.file(WORD_NAMES[course.language].format(dir=s.dir))


@dataclass
class Filled:
    """The form with a sitting's values in it."""
    parts: dict     # the files inside the Word file: name -> bytes
    made_from: str  # a fingerprint of the form and the values
    uses: list      # the values in it that only the teacher knows
    blanks: list    # those of them that are not written yet, dotted lines in the copy


def fill(course, s):
    """Fill in the form for a sitting. Raises ExamError for a form that cannot be used."""
    path = form_path(course)
    where = shown_path(course, path)
    try:
        with open(path, 'rb') as f:
            form = f.read()
        parts = _parts(io.BytesIO(form))
    except (OSError, zipfile.BadZipFile) as e:
        raise ExamError(f"{where} could not be read as a Word file (.docx): {e}")
    # Students may see this paper too, so it gets the values of the cover sheet, without the codes.
    values, used = guide_values(course, s, 'cover'), {}

    def fill_in(words, first):
        names = list(_NAME_RE.finditer(words))
        if not names:
            raise ExamError(f"{where}: {{{{{words}}}}} is not understood. Write, for example, {{{{exam.date}}}}.")
        check_names([m[1] for m in names], 'word', where)
        used.update({m[1]: as_text(values[m[1]]) for m in names})
        if values['pass_fail'] and any(m[1] in HIGHER_GRADES for m in names) and _NAME_RE.sub('', words).strip():
            return None
        out = []
        for m in names:
            text = used[m[1]]
            if first and not words[:m.start()].strip() and m[1] in ('date', 'link_page'):
                text = text[:1].upper() + text[1:]
            out.append((*m.span(), text))
        return out

    for name in filter(_PART_RE.fullmatch, parts):
        parts[name] = _fill_xml(parts[name].decode('utf-8'), fill_in).encode('utf-8')
    digest = hashlib.sha256(form + json.dumps(sorted(used.items())).encode('utf-8'))
    uses = [name for name in TO_WRITE if name in used]
    return Filled(parts=parts, made_from=digest.hexdigest()[:16], uses=uses,
                  blanks=[name for name in uses if set(used[name]) == {'…'}])


def _parts(file):
    with zipfile.ZipFile(file) as z:
        return {i.filename: z.read(i) for i in z.infolist() if not i.is_dir()}


def _fill_xml(xml, fill_in):
    """``xml`` with its fields filled in. ``fill_in(what is in the braces, is it first in its paragraph)``
    is ``[(start, end, text)]`` for the values in it, or None to leave all of it out. Word may keep a
    field in several pieces, so the text of a paragraph is read as one."""
    paragraphs, edits = [], []
    for m in _TOKEN_RE.finditer(xml):
        if m.lastgroup:
            if paragraphs:
                paragraphs[-1].append(m)
        elif m.group(0) == '</w:p>':
            edits += _fill_paragraph(paragraphs.pop(), fill_in)
        elif not m.group(0).endswith('/>'):
            paragraphs.append([])               # one inside another is in a text box
    for start, end, text in sorted(edits, reverse=True):
        xml = xml[:start] + text + xml[end:]
    return xml


def _fill_paragraph(pieces, fill_in):
    """``[(start, end, new XML)]`` for the pieces of a paragraph that change. A value goes where its
    name begins, and looks as the text does there. A line goes when all that was on it is left out."""
    texts = [_AS_TEXT[m['sign']] if m['text'] is None else html.unescape(m['text']) for m in pieces]
    whole, starts = ''.join(texts), [0, *accumulate(map(len, texts))]
    new, rest = list(whole), list(whole)        # what each character becomes; \0 in rest is left out

    def put(start, end, text=''):
        new[start:end] = [text, *[''] * (end - start)][:end - start]

    for m in _FIELD_RE.finditer(whole):
        values = fill_in(m[1], not re.sub('[\ue000\ufffc]', '', whole[:m.start()]).strip())
        if values is None:
            put(*m.span())
            rest[m.start():m.end()] = re.sub('[^\ufffc]', '\0', m[0])
            continue
        for start, end in ((m.start(), m.start(1)), (m.end(1), m.end())):       # the braces
            put(start, end)
            rest[start:end] = ' ' * (end - start)
        for start, end, text in values:
            put(m.start(1) + start if start else m.start(), m.start(1) + end, text)

    at, kept = 0, False                         # where a line begins, and does one before it stay?
    for line in ''.join(rest).split('\n'):
        end = at + len(line)
        gone = '\0' in line and not line.replace('\0', '').strip()
        if gone:
            put(at, end)
        if at and (gone or not kept):
            put(at - 1, at)                     # the break before it
        at, kept = end + 1, kept or not gone

    out = []
    for i, m in enumerate(pieces):
        text = ''.join(new[starts[i]:starts[i + 1]])
        if text != texts[i] and not m['picture']:
            out.append((*m.span(), '' if m['sign'] else f'<w:t xml:space="preserve">{escape(text)}</w:t>'))
    return out


def _said(parts):
    """A fingerprint of the text in a Word file. Word writes all of it anew when it saves."""
    digest = hashlib.sha256()
    for name in sorted(filter(_PART_RE.fullmatch, parts)):
        digest.update(parts[name])
    return digest.hexdigest()[:16]


def _properties_part(parts):
    """The name of the file with the properties, added to ``parts``' lists if there is none."""
    rels = parts['_rels/.rels'].decode('utf-8')
    for link in re.findall(r'<Relationship\s[^>]*>', rels):
        if f'{_PROPERTIES}"' in link:
            return re.search(r'Target="/?([^"]+)"', link).group(1)
    name = 'docProps/core.xml'
    parts['_rels/.rels'] = rels.replace('</Relationships>', (
        f'<Relationship Id="cqsProperties" Type="http://schemas.openxmlformats.org/package/2006/relationships/'
        f'{_PROPERTIES}" Target="{name}"/></Relationships>')).encode('utf-8')
    types = parts['[Content_Types].xml'].decode('utf-8')
    parts['[Content_Types].xml'] = types.replace('</Types>', (
        f'<Override PartName="/{name}" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
        '</Types>')).encode('utf-8')
    return name


def _history(path):
    """``(made_from, edited)`` of a sitting's Word file: what it was made from, and whether it has
    been changed since. ``(None, True)`` for one that the tool did not make."""
    try:
        parts = _parts(path)
    except (OSError, zipfile.BadZipFile):
        return None, True
    mark = next(filter(None, map(_MARK_RE.search, parts.values())), None)
    if mark is None:
        return None, True
    made_from, said = (x.decode() for x in mark.groups())
    return made_from, said != _said(parts)


def word_state(course, s):
    """Where a sitting's Word file stands, for the Exams panel, or None when the course has no form."""
    if not has_form(course):
        return None
    path, problem, filled = word_path(course, s), '', None
    try:
        filled = fill(course, s)
    except ExamError as e:
        problem = str(e)
    exists = os.path.isfile(path)
    made_from, edited = _history(path) if exists else (None, False)
    # What was empty may have been written by hand since.
    return {'file': s.rel(os.path.basename(path)) if exists else None,
            'current': bool(filled) and made_from == filled.made_from, 'edited': edited, 'problem': problem,
            'uses': filled.uses if filled else [], 'blanks': filled.blanks if filled and not edited else [],
            'form': shown_path(course, form_path(course))}


def make_word(course, s, force=False):
    """Fill in the form for a sitting whose Word file is missing or out of date. One that has been
    changed by hand is left as it is unless ``force``. Returns the paths made: one, or none."""
    if not has_form(course):
        return []
    path, filled = word_path(course, s), fill(course, s)
    if os.path.isfile(path) and not force:
        made_from, edited = _history(path)
        if edited or made_from == filled.made_from:
            return []
    parts = dict(filled.parts)
    parts[_properties_part(parts)] = _PROPERTIES_XML.format(
        title=escape(os.path.splitext(os.path.basename(path))[0]),
        mark=f"cqs-form-{filled.made_from}-{_said(parts)}").encode('utf-8')
    data = io.BytesIO()
    with zipfile.ZipFile(data, 'w', zipfile.ZIP_DEFLATED) as z:
        for name, content in parts.items():
            z.writestr(name, content)
    save_paper(path, data.getvalue())
    return [path]
