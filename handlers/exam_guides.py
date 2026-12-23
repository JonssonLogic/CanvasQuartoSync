"""The papers to hand out for an exam sitting (#69): a guide for the students, one for the
exam supervisor, and the exam's cover sheet. The cover sheet can also be a Word file on the
school's own form: see exam_word.py.

Each is a PDF in the sitting folder, to send or print. Its text is an ordinary Quarto
document, in which the sitting's own times, codes and file names are filled in where it
says ``{{< meta exam.start >}}``. What holds for some sittings only is in a div or a span
with ``when-meta="exam.loan_computer"``. The text is looked up each time a PDF is made, and
the first of these is used:

1. the sitting's own: ``_studentguide.qmd``, ``_tentavaktsguide.qmd`` or ``_forsattsblad.qmd``
   in its folder
2. the course's template: the same file name in ``_exam_templates``, or in the folder that
   ``[exam] guide_templates`` in config.toml names, which several courses can share
3. the text that comes with the tool, in handlers/assets/exam_guides

A PDF carries a fingerprint of the text it was made from, so one that is out of date is
noticed. Only the supervisor's guide holds the codes, and its fingerprint says that it is one:
the sync never uploads that file, whatever it is called.
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import frontmatter
import yaml

from handlers.exam_sitting import (COVER_KEYS, HIGHER_GRADES, PEOPLE_KEYS, ExamError, course_relative, canvas_meta,
                                   is_points, quiz_hours)

GUIDES = ('student', 'supervisor', 'cover')      # the PDFs. 'word' is the cover sheet in Word
LABELS = {'student': 'Student guide', 'supervisor': 'Supervisor guide', 'cover': 'Cover sheet',
          'word': 'Cover sheet in Word'}

PDF_NAMES = {
    'swedish': {'student': 'Studentguide {dir}.pdf', 'supervisor': 'Tentavaktsguide {dir}.pdf',
                'cover': 'Försättsblad {dir}.pdf'},
    'english': {'student': 'Student guide {dir}.pdf', 'supervisor': 'Supervisor guide {dir}.pdf',
                'cover': 'Cover sheet {dir}.pdf'},
}
TEXT_NAMES = {
    'swedish': {'student': '_studentguide.qmd', 'supervisor': '_tentavaktsguide.qmd',
                'cover': '_forsattsblad.qmd'},
    'english': {'student': '_student_guide.qmd', 'supervisor': '_supervisor_guide.qmd',
                'cover': '_cover_sheet.qmd'},
}
TEMPLATE_FOLDER = '_exam_templates'

_ASSETS = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'assets')
_LANG = {'swedish': 'sv', 'english': 'en'}

# What a text can write as {{< meta exam.name >}}, and what it stands for. The comment at
# the top of a text that a teacher edits lists them, and so does the message about a
# misspelled one.
VALUES = {
    'name': ("tentans namn", "the exam's name"),
    'course': ("kursens namn, course_name i config.toml", "the course, course_name in config.toml"),
    'date': ("dagen, till exempel onsdag 23 december 2026",
             "the day, such as Wednesday 23 December 2026"),
    'start': ("när tentan börjar, till exempel 08:00", "when the exam starts, such as 08:00"),
    'end': ("när den slutar", "when it ends"),
    'minutes': ("skrivtiden i minuter", "the writing time in minutes"),
    'seb_file': ("SEB-filens namn", "the name of the SEB file"),
    'link_page': ("var i Canvas länken till SEB-filen finns: kursens startsida, eller sidan med sin rubrik",
                  "where in Canvas the link to the SEB file is: the course's front page, or the page's title"),
    'start_page': ("rubriken på SEB:s startsida", "the title of SEB's start page"),
    'receipt_page': ("rubriken på sidan för inlämnad tenta", "the title of the page for a submitted exam"),
    'contact': ("vem tentavakten ringer, contact i _module.yml eller config.toml",
                "whom the supervisor calls, contact in _module.yml or config.toml"),
    'contact_phone': ("den personens telefonnummer, contact_phone i _module.yml eller config.toml",
                      "that person's phone number, contact_phone in _module.yml or config.toml"),
    'examiner': ("examinatorn, examiner i _module.yml eller config.toml",
                 "the examiner, examiner in _module.yml or config.toml"),
    'kind': ("Tentamen, Omtentamen eller Provkörning", "Exam, Re-exam or Dry run"),
    'full_course': ("kursen med kurskod, och tentans högskolepoäng",
                    "the course with its code, and the exam's credits"),
    'credits': ("tentans högskolepoäng, credits i _module.yml, annars kursens i config.toml",
                "the exam's credits, credits in _module.yml, or else the course's in config.toml"),
    'questions': ("antalet frågor, till exempel 40 flervalsfrågor",
                  "the number of questions, such as 40 multiple-choice questions"),
    'points': ("tentans högsta poäng: frågornas poäng tillsammans",
               "the most points the exam can give: those of its questions together"),
    'aids': ("hjälpmedlen i tentan: miniräknaren och sidorna i also_allow, annars Inga",
             "the aids in the exam: its calculator and the pages in also_allow, otherwise None"),
    'pass_points': ("poängen för godkänt, pass_points i _module.yml",
                    "the points needed to pass, pass_points in _module.yml"),
    'grade_4': ("poängen för betyget 4, grade_4 i _module.yml",
                "the points needed for grade 4, grade_4 in _module.yml"),
    'grade_5': ("poängen för betyget 5, grade_5 i _module.yml",
                "the points needed for grade 5, grade_5 in _module.yml"),
    'room': ("salen, room i _module.yml", "the room, room in _module.yml"),
    'students': ("antalet studenter, students i _module.yml",
                 "the number of students, students in _module.yml"),
    'class': ("klassen, class i _module.yml", "the students' class, class in _module.yml"),
    'extended_time': ("vem som har förlängd skrivtid, extended_time i _module.yml",
                      "who has extended writing time, extended_time in _module.yml"),
    'pages': ("antalet sidor i tentan, pages i _module.yml",
              "the number of pages in the exam, pages in _module.yml"),
}
# Only in the supervisor's guide. The others have no way to show them.
CODES = {
    'access_code': ("åtkomstkoden", "the access code"),
    'control_word': ("kontrollordet", "the control word"),
    'quit_password': ("lösenordet som stänger SEB", "the password that closes SEB"),
}
# For when-meta and unless-meta: what holds for this sitting.
CONDITIONS = {
    'own_computer': ("studenter skriver på egna datorer", "students write on computers of their own"),
    'loan_computer': ("studenter skriver på lånade datorer", "students write on borrowed computers"),
    'has_access_code': ("tentan har en åtkomstkod", "the exam has an access code"),
    'linked': ("SEB-filen är länkad på en sida i Canvas", "a page in Canvas links the SEB file"),
    'dry_run': ("det är en provkörning", "it is a dry run"),
    'pass_fail': ("tentan är U/G: den har poäng för godkänt, men inga för betygen 4 och 5",
                  "the exam is pass or fail only: it has points to pass, but none for grades 4 and 5"),
}

# What is not known yet is a dotted line, to fill in by hand.
_DOTS = {'start': 4, 'end': 4, 'minutes': 3, 'contact': 14, 'contact_phone': 8, 'examiner': 14, 'full_course': 14,
         'credits': 4, 'points': 3, 'pass_points': 3, 'grade_4': 3, 'grade_5': 3, 'room': 14, 'students': 4, 'pages': 4,
         'extended_time': 20}
# The values that only the teacher knows, to write under exam: in the sitting's _module.yml.
TO_WRITE = (*COVER_KEYS, *PEOPLE_KEYS)

_NO_PASSWORD = {'swedish': 'behövs inte', 'english': 'none needed'}
_KINDS = {'swedish': {'exam': 'Tentamen', 're-exam': 'Omtentamen', 'dry-run': 'Provkörning'},
          'english': {'exam': 'Exam', 're-exam': 'Re-exam', 'dry-run': 'Dry run'}}
_QUESTIONS = {'swedish': ('fråga', 'frågor', 'flervalsfråga', 'flervalsfrågor'),
              'english': ('question', 'questions', 'multiple-choice question', 'multiple-choice questions')}
_CALCULATOR = {'swedish': 'miniräknaren i Canvas', 'english': 'the calculator in Canvas'}
_NO_AIDS = {'swedish': 'Inga', 'english': 'None'}
_AND = {'swedish': ' och ', 'english': ' and '}
_FRONT_PAGE = {'swedish': 'kursens startsida', 'english': "the course's front page"}
_THE_PAGE = {'swedish': 'sidan', 'english': 'the page'}

_DAYS = {'swedish': 'måndag tisdag onsdag torsdag fredag lördag söndag'.split(),
         'english': 'Monday Tuesday Wednesday Thursday Friday Saturday Sunday'.split()}
_MONTHS = {
    'swedish': 'januari februari mars april maj juni juli augusti september oktober november '
               'december'.split(),
    'english': 'January February March April May June July August September October November '
               'December'.split(),
}

_USED_RE = re.compile(r'(?:\{\{<\s*meta\s+|(?:when|unless)-meta\s*=\s*)["\']?exam\.([\w-]+)')
_COMMENT_RE = re.compile(r'<!--.*?-->', re.S)
_IMAGE_RE = re.compile(r'(!\[[^\]]*\]\()\s*<?([^)>\s]+)>?(\s+"[^"]*")?\s*(\))')

_MARK = 'cqs-guide'


@dataclass
class Course:
    """What the guides need of the course, read once for all its sittings."""
    root: str
    cfg: dict
    settings: object        # ExamSettings
    layout: object
    language: str

    @property
    def template_folder(self):
        return os.path.normpath(os.path.join(self.root, self.settings.guide_templates or TEMPLATE_FOLDER))


def read_course(root):
    from handlers.config import load_config
    from handlers.course_layout import load_layout
    from handlers.exam_settings import load_exam_settings
    cfg = load_config(root)
    language = str(cfg.get('language') or '').strip().lower()
    return Course(root=root, cfg=cfg, settings=load_exam_settings(root), layout=load_layout(root),
                  language='swedish' if language == 'swedish' else 'english')


def papers(course):
    """The papers each sitting of the course gets: the PDFs, and the Word file if there is a form for it."""
    from handlers.exam_word import has_form
    return (*GUIDES, 'word') if has_form(course) else GUIDES


def pdf_path(course, s, which):
    return s.file(PDF_NAMES[course.language][which].format(dir=s.dir))


def paper_path(course, s, which):
    from handlers.exam_word import word_path
    return word_path(course, s) if which == 'word' else pdf_path(course, s, which)


def own_files(s):
    """The names of the files the tool puts in a sitting's folder that are not content to list."""
    from handlers.exam_templates import HOME_ICON
    from handlers.exam_word import WORD_NAMES
    names = {n.format(dir=s.dir) for n in (*(n for by_kind in PDF_NAMES.values() for n in by_kind.values()),
                                           *WORD_NAMES.values())}
    return names | {HOME_ICON} | ({s.exam.seb_file} if s.exam.seb_file else set())


def is_supervisor_guide(path):
    """Is this file an exam supervisor's guide, whatever it is called? It holds the codes."""
    if not path.lower().endswith('.pdf'):
        return False
    try:
        with open(path, 'rb') as f:
            return f'{_MARK}-supervisor-'.encode() in f.read()
    except OSError:
        return False


# ---------------------------------------------------------------------------
# The text
# ---------------------------------------------------------------------------

def find_text(course, s, which):
    """``(path, whose)`` of the text for a guide: the 'sitting''s own, the 'course''s
    template, or the 'tool''s."""
    name = TEXT_NAMES[course.language][which]
    for path, whose in ((s.file(name), 'sitting'),
                        (os.path.join(course.template_folder, name), 'course')):
        if os.path.isfile(path):
            return path, whose
    return os.path.join(_ASSETS, 'exam_guides', f"{which}.{_LANG[course.language]}.qmd"), 'tool'


def _title(path):
    try:
        return str(frontmatter.load(path).metadata.get('title') or '').strip()
    except Exception:
        return ''


def _quiz_questions(path):
    """The questions in a quiz file. None are found in a file that cannot be read, and cqs
    check says why."""
    from handlers.qmd_quiz_parser import parse_qmd_quiz
    try:
        with open(path, 'r', encoding='utf-8') as f:
            text = f.read()
        if path.lower().endswith('.json'):
            return list(json.loads(text).get('questions') or [])
        return parse_qmd_quiz(text)[1]
    except Exception:
        return []


def _size(course, s):
    """``(questions, points)`` of the exam in words: ``40 flervalsfrågor`` and ``40``.

    The points are those of the questions together. ``points`` in the quiz file is not used for this:
    it is the total in Canvas's gradebook, which is 0 for a dry run, and in an exam copied from
    another one that exam's."""
    from handlers.qmd_quiz_parser import question_points
    language = course.language
    questions = _quiz_questions(s.file(s.quiz)) if s.quiz else []
    one, more, one_choice, more_choices = _QUESTIONS[language]
    count = points = ''
    if questions:
        choices = all(q.get('question_type', 'multiple_choice_question')
                      in ('multiple_choice_question', 'multiple_answers_question') for q in questions)
        many = len(questions) != 1
        count = f"{len(questions)} {(more_choices if many else one_choice) if choices else (more if many else one)}"
        try:
            points = f"{sum(map(question_points, questions)):g}"
        except ValueError:
            pass                                # cqs check says what is wrong
    return count or f"{'…' * 4} {more}", points.replace('.', ',') if language == 'swedish' else points


def _aids(course, s, meta):
    """What the student can use in SEB besides the exam itself, as Markdown."""
    found = []
    if str(meta.get('calculator_type') or 'none').lower() != 'none':
        found.append(_CALCULATOR[course.language])
    for name in s.exam.also_allow:
        title = _title(s.file(name)) or os.path.splitext(os.path.basename(name))[0]
        found.append(f"{_THE_PAGE[course.language]} *{_as_markdown(title)}*")
    if not found:
        return _NO_AIDS[course.language]
    text = _AND[course.language].join([*([', '.join(found[:-1])] if found[1:] else []), found[-1]])
    return text[0].upper() + text[1:]


def course_people(course, s):
    """What config.toml has for a sitting without an examiner, a contact person or a phone number of
    its own. The number is not there for a sitting with another contact person: it is not theirs."""
    people = {name: (getattr(course.settings, name) or '').strip() for name in PEOPLE_KEYS}
    if s.exam.contact not in ('', people['contact']):
        people['contact_phone'] = ''
    return people


def course_credits(course):
    return str(course.cfg.get('credits') or '').strip()


def exam_credits(course, s):
    """The credits on an exam's papers: its own, for an exam that is a part of the course, or else the
    course's. A number alone gets the unit that the course's have, such as hp."""
    own, theirs = s.exam.cover['credits'], course_credits(course)
    if own and is_points(own):
        unit = re.fullmatch(r'\d+(?:[.,]\d+)?\s*(\D+)', theirs)
        own = f"{own} {unit[1] if unit else 'hp'}"
    return own or theirs


def guide_values(course, s, which):
    """What the text can use as ``exam.<name>``. The codes are only in the supervisor's."""
    from handlers.dates import DateError
    from handlers.exam_templates import read_control_word
    from handlers.seb_link import pages_linking
    meta = canvas_meta(s.file(s.quiz)) if s.quiz else {}
    linking = pages_linking(course.root, course.layout, s.seb_path) if s.seb_path else []
    linking = [os.path.join(course.root, p) for p in linking]
    where = ''
    if any(canvas_meta(p).get('front_page') is True for p in linking):
        where = _FRONT_PAGE[course.language]
    elif linking:
        where = f"{_THE_PAGE[course.language]} *{_as_markdown(_title(linking[0]))}*"
    try:
        start, end = quiz_hours(s)
    except DateError:
        start = end = None                      # cqs check says what is wrong

    def day(t, year=True):
        text = f"{_DAYS[course.language][t.weekday()]} {t.day} {_MONTHS[course.language][t.month - 1]}"
        return f"{text} {t.year}" if year else text

    limit = meta.get('time_limit')
    name, code_of_course = (str(course.cfg.get(key) or '').strip() for key in ('course_name', 'course_code'))
    credits = exam_credits(course, s)
    questions, points = _size(course, s)
    # Nobody has to pass a dry run, so it is not a value that is missing.
    pass_points = s.exam.cover['pass_points'] or ('0' if s.exam.kind == 'dry-run' else '')
    pass_fail = bool(pass_points) and not any(s.exam.cover[name] for name in HIGHER_GRADES)
    values = {
        'name': s.name,
        'course': name,
        'kind': _KINDS[course.language][s.exam.kind],
        'full_course': ', '.join(t for t in (' '.join(t for t in (name, code_of_course and f"({code_of_course})") if t),
                                             credits) if t),
        'points': points,
        **s.exam.cover,
        'credits': credits,
        'pass_points': pass_points,
        **(dict.fromkeys(HIGHER_GRADES, '–') if pass_fail else {}),
        **{name: getattr(s.exam, name) or text for name, text in course_people(course, s).items()},
        'date': day(start or end) if start or end else '',
        'start': f"{start:%H:%M}" if start else '',
        'end': (f"{end:%H:%M}" + (f" {day(end, year=False)}" if start and end.date() != start.date() else '')
                if end else ''),
        'minutes': f"{limit / 60:g}" if isinstance(limit, (int, float)) and limit else '',
        'seb_file': s.exam.seb_file,
        'start_page': _title(s.file(s.start_page)) if s.start_page else '',
        'receipt_page': _title(s.file(s.receipt_page)) if s.receipt_page else '',
    }
    code = str(meta.get('access_code') or '').strip()
    if which == 'supervisor':
        word = ''
        if s.receipt_page:
            with open(s.file(s.receipt_page), 'r', encoding='utf-8') as f:
                word = read_control_word(f.read()) or ''
        password = s.exam.quit_password
        values.update(access_code=code, control_word=word,
                      quit_password=_NO_PASSWORD[course.language] if password == '' else password or '')
    values = {k: _as_markdown(v) if v else '…' * _DOTS.get(k, 8) for k, v in values.items()}
    computers = s.exam.computers or course.settings.computers
    values.update(questions=questions, aids=_aids(course, s, meta),
                  link_page=where or '…' * 8, linked=bool(linking), has_access_code=bool(code),
                  own_computer=computers != 'loan', loan_computer=computers != 'own',
                  dry_run=s.exam.kind == 'dry-run', pass_fail=pass_fail)
    return values


def _as_markdown(text):
    """``text`` so that Quarto, which reads it as Markdown, shows every character of it."""
    return re.sub(r'([!-/:-@\[-`{-~])', r'\\\1', text)


def as_text(markdown):
    """One of the values as it is read, without the signs that Markdown needs."""
    return re.sub(r'\\([!-/:-@\[-`{-~])', r'\1', re.sub(r'(?<!\\)\*', '', markdown))


def check_names(names, which, where):
    """Say it now if the text asks for a value that does not exist: Quarto would only
    write a question mark in the PDF."""
    known = [*VALUES, *(CODES if which == 'supervisor' else ()), *(CONDITIONS if which != 'word' else ())]
    for name in names:
        if name in known:
            continue
        if name in CODES:
            raise ExamError(f"{where}: exam.{name} is only for the supervisor's guide. Students may "
                            "see this paper.")
        raise ExamError(f"{where}: there is no exam.{name}. There is: {', '.join(known)}.")


def shown_path(course, path):
    """The text's path as the teacher knows it: from the course folder if it is in it."""
    rel = course_relative(course.root, path)
    return path if rel.startswith('../') else rel


_GUIDE_PAGE = {'margin': {'x': '2.2cm', 'top': '1.8cm', 'bottom': '2cm'}, 'mainfont': 'Arial',
               'fontsize': '11pt'}


def _guide_look(course, title):
    """The look of the two guides, as Typst: headings in the course's colour, and a line at
    the foot of each page."""
    from handlers.qmd_preprocessor import _load_branding
    color = _load_branding(course.cfg, course.root)['colors'].get('--brand-heading', '')
    if not re.match(r'^#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$', color):
        color = '#222222'
    page = {'swedish': 'sida', 'english': 'page'}[course.language]
    return f'''#set par(justify: false, leading: 0.62em, spacing: 0.95em)
#set list(spacing: 0.62em)
#set enum(spacing: 0.62em)
#set page(footer: context [
  #set text(size: 8.5pt, fill: luma(90))
  #line(length: 100%, stroke: 0.5pt + luma(190))
  #v(-0.5em)
  {_typst_text(title)} #h(1fr) {page} #counter(page).display("1 / 1", both: true)
])
#show heading: set text(fill: rgb("{color}"))
#show heading.where(level: 1): set text(size: 19pt)
#show heading.where(level: 1): set block(below: 0.9em)
#show heading.where(level: 2): set text(size: 13pt)
#show heading.where(level: 2): set block(above: 1.4em, below: 0.7em)
#set box(baseline: 0.22em)
#show raw.where(block: false): it => box(fill: luma(238), inset: (x: 3pt), outset: (y: 3pt), radius: 2pt, baseline: 0pt, it)
#show link: set text(fill: rgb("{color}"))
#show terms.item: it => block(breakable: false, above: 0pt, below: 0pt, width: 100%, inset: (x: 5pt, y: 7pt),
  stroke: (bottom: 0.5pt + luma(190)), grid(columns: (43%, 1fr), column-gutter: 1em, align: horizon,
  text(size: 12pt, weight: "bold", it.term), it.description))
#set table(stroke: (x, y) => (bottom: 0.5pt + luma(190)), inset: (x: 5pt, y: 5pt))
#set table.cell(breakable: false)
#show table.cell.where(y: 0): set text(weight: "bold", fill: rgb("{color}"))
#show figure.where(kind: "quarto-float-tbl"): set block(breakable: true)
#show figure.where(kind: table): set block(breakable: true)'''


_COVER_PAGE = {'margin': {'x': '2.2cm', 'top': '1.6cm', 'bottom': '1.5cm'},
               'mainfont': 'Libertinus Serif', 'fontsize': '10pt'}

# A form to print, without colours. The title is three headings in the middle of the page. A
# definition list is the table, a block quote the frame, and a quote inside it small print.
# Each logo gets the same area, whatever its shape.
_COVER_LOOK = '''#set page(numbering: none)
#set par(justify: false, leading: 0.55em, spacing: 1.2em)
#set enum(spacing: 0.6em)
#set list(spacing: 0.6em)
#set table.cell(breakable: false)
#show link: underline
#let centred(size, weight, above, below, it) = block(width: 100%, above: above, below: below,
  align(center, text(size: size, weight: weight, it)))
#show heading.where(level: 1): it => centred(24pt, "bold", 18mm, 11mm, text(tracking: 1.5pt, upper(it.body)))
#show heading.where(level: 2): it => centred(15pt, "bold", 11mm, 18pt, it.body)
#show heading.where(level: 3): it => centred(12pt, "regular", 18pt, 10mm, it.body)
#show terms: it => block(above: 10mm, below: 8mm, table(columns: (34%, 1fr), stroke: 0.5pt + luma(60),
  inset: (x: 7pt, y: 5pt), fill: (x, y) => if x == 0 { luma(240) },
  ..it.children.map(row => (strong(row.term), row.description)).flatten()))
#show quote.where(block: true): it => block(width: 100%, above: 8mm, breakable: false,
  stroke: 0.5pt + luma(60), inset: 8pt, {
    set block(spacing: 1.48em)
    set par(spacing: 1.48em)
    show quote.where(block: true): small => block(above: 1.48em,
      pad(left: 1.2em, text(size: 9pt, fill: luma(70), small.body)))
    it.body
  })
#let logo(file) = context {
  let size = measure(image(file))
  image(file, height: calc.min(20, calc.sqrt(437 / (size.width / size.height))) * 1mm)
}
#let grey(it, ..more) = text(size: 8.5pt, fill: luma(90), ..more, it)'''


def _cover_look(course, values, logo):
    """The look of the cover sheet, as Typst, with the line at its top: the school's logo
    (the name of an image, or None) and the line under it, the course's code and the day."""
    branding = course.cfg.get('branding')
    under = str((branding if isinstance(branding, dict) else {}).get('logo_text') or '').strip()
    left = [*([f'logo("{logo}")'] if logo else []),
            *([f'grey({_quoted(under)}, tracking: 0.4pt)'] if under else [])]
    right = [str(course.cfg.get('course_code') or '').strip(), values['date'].strip('…')]
    return f'''{_COVER_LOOK}
#grid(columns: (1fr, auto), align: (left, right + horizon), column-gutter: 1em,
  stack(spacing: 6pt, {', '.join(left) or '[]'}), grey({_quoted(' · '.join(t for t in right if t))}))'''


def _logo(course):
    """The file with the school's logo, ``[branding] logo`` in config.toml, or None."""
    branding = course.cfg.get('branding')
    logo = branding.get('logo') if isinstance(branding, dict) else None
    if not logo:
        return None
    path = os.path.normpath(os.path.join(course.root, str(logo)))
    if os.path.isfile(path) and path.lower().endswith(('.svg', '.png', '.jpg', '.jpeg', '.gif')):
        return path
    error = ExamError("config.toml: [branding] logo: " + (
        f"{logo} is not an image that can be used. Use an .svg, .png or .jpg file." if os.path.isfile(path)
        else f"{logo} was not found."))
    error.path = os.path.join(course.root, 'config.toml')       # and not in the paper's text
    raise error


def _quoted(text):
    """``text`` as Typst writes a string."""
    return '"' + text.replace('\\', '\\\\').replace('"', '\\"') + '"'


def _typst_text(text):
    return f'#{_quoted(text)}'


@dataclass
class Merged:
    """A guide's text with the sitting's values in it, ready for Quarto."""
    qmd: str
    images: list        # (file, its name beside the qmd)
    mark: str           # what a PDF made from it carries
    uses: list          # the values in it that only the teacher knows
    blanks: list        # those of them that are not written yet, dotted lines in the PDF


def merge(course, s, which):
    """The text of a guide, filled in. Raises ExamError for a text that cannot be used."""
    path, whose = find_text(course, s, which)
    where = shown_path(course, path)
    try:
        with open(path, 'r', encoding='utf-8-sig') as f:
            post = frontmatter.loads(f.read())
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as e:
        raise ExamError(f"{where} could not be read: {e}")
    body, meta = _COMMENT_RE.sub('', post.content), dict(post.metadata or {})
    used = list(dict.fromkeys(_USED_RE.findall(f"{meta}\n{body}")))
    check_names(used, which, where)

    # Quarto runs in a folder of its own, so the images come along.
    folders = [os.path.dirname(path), course.template_folder, os.path.join(_ASSETS, 'exam_guides'), _ASSETS]
    images = {}

    def beside(file):
        return images.setdefault(file, f"image{len(images) + 1}{os.path.splitext(file)[1].lower()}")

    def image(m):
        target = m.group(2)
        if re.match(r'^[a-zA-Z][a-zA-Z0-9+.-]+:', target):
            return m.group(0)
        from urllib.parse import unquote
        found = next((p for f in folders for p in (os.path.normpath(os.path.join(f, unquote(target))),)
                      if os.path.isfile(p)), None)
        if found is None:
            raise ExamError(f"{where}: the image {target} was not found.")
        return f"{m.group(1)}{beside(found)}{m.group(3) or ''}{m.group(4)}"

    body = _IMAGE_RE.sub(image, body)
    title = os.path.splitext(os.path.basename(pdf_path(course, s, which)))[0]
    values = guide_values(course, s, which)
    # Only what the text uses, so that a PDF is out of date only when its text would change.
    shown = {name: values[name] for name in used}
    # A date that is a row of the cover sheet's table begins with a capital letter.
    body, rows = re.subn(r'(?m)^(:\s+\{\{<\s*meta\s+exam\.)date(\s*>\}\})', r'\1Date\2', body)
    if rows:
        shown['Date'] = values['date'][:1].upper() + values['date'][1:]
    if which == 'cover':
        logo = _logo(course)
        page, look = _COVER_PAGE, _cover_look(course, values, beside(logo) if logo else None)
    else:
        page, look = _GUIDE_PAGE, _guide_look(course, title)
    own = meta.get('format')
    own = own.get('typst') if isinstance(own, dict) else None
    typst = {'papersize': 'a4', **page, **(own if isinstance(own, dict) else {})}
    # The mark is kept in the PDF's properties.
    head = f'#set document(title: {_quoted(title)}, keywords: ("{_MARK}",))'
    typst['include-in-header'] = [{'text': head}, *_as_list(typst.get('include-in-header'))]
    typst['include-before-body'] = [{'text': look}, *_as_list(typst.get('include-before-body'))]
    meta.update(format={'typst': typst})
    meta.setdefault('lang', _LANG[course.language])
    meta.pop('exam', None)
    # The values are written as JSON, which YAML can read, so that each text is in quotes. Quarto takes a
    # telephone number without them for a number, and leaves out its first 0.
    qmd = (f"---\n{yaml.safe_dump(meta, allow_unicode=True, sort_keys=False)}"
           f"exam: {json.dumps(shown, ensure_ascii=False)}\n---\n\n{body.strip()}\n")

    digest = hashlib.sha256(qmd.encode('utf-8'))
    for file in images:
        with open(file, 'rb') as f:
            digest.update(f.read())
    mark = f"{_MARK}-{which}-{digest.hexdigest()[:16]}"
    uses = [name for name in TO_WRITE if name in used]
    # The first one: the text itself may use the same words.
    return Merged(qmd=qmd.replace(f'"{_MARK}"', f'"{mark}"', 1), images=list(images.items()), mark=mark,
                  uses=uses, blanks=[name for name in uses if set(values[name]) == {'…'}])


def _as_list(value):
    return [] if value is None else value if isinstance(value, list) else [value]


# ---------------------------------------------------------------------------
# The PDFs
# ---------------------------------------------------------------------------

def _made_from(path, mark):
    try:
        with open(path, 'rb') as f:
            return mark.encode() in f.read()
    except OSError:
        return False


def guide_state(course, s):
    """Where each guide stands, for the Exams panel: its PDF, if it is there and made from
    the text and the sitting as they are now, what in it only the teacher knows and which of
    that is a dotted line, and where its text is."""
    out = []
    for which in GUIDES:
        pdf = pdf_path(course, s, which)
        path, whose = find_text(course, s, which)
        problem, current, uses, blanks = '', False, [], []
        try:
            merged = merge(course, s, which)
            current, uses, blanks = _made_from(pdf, merged.mark), merged.uses, merged.blanks
        except ExamError as e:
            problem = str(e)
        out.append({'id': which, 'label': LABELS[which],
                    'pdf': s.rel(os.path.basename(pdf)) if os.path.isfile(pdf) else None,
                    'current': current, 'problem': problem, 'whose': whose,
                    'uses': uses, 'blanks': blanks, 'text': None if whose == 'tool' else path})
    return out


def filled(course, s, which):
    """A paper with the sitting's values in it; its ``blanks`` are those not written yet."""
    from handlers.exam_word import fill
    return fill(course, s) if which == 'word' else merge(course, s, which)


def guide_problems(course, s):
    """``[(path, message)]`` for the texts of the sitting's papers that cannot be used."""
    from handlers.exam_word import form_path
    out = []
    for which in papers(course):
        try:
            filled(course, s, which)
        except ExamError as e:
            path = getattr(e, 'path', None) or (
                form_path(course) if which == 'word' else find_text(course, s, which)[0])
            out.append((path, str(e).removeprefix(f"{shown_path(course, path)}: ")))
    return out


def make_guides(course, s, kinds=None, force=False):
    """Make the papers that are missing or out of date: all, or those in ``kinds``. Returns the
    paths of those made. A text that cannot be used stops only its own paper: ExamError comes
    when the others are made. ``force``: also a Word file that has been changed by hand."""
    from handlers.exam_word import make_word
    wanted, wrong, made = [], [], []
    for which in kinds or papers(course):
        if which == 'word':
            try:
                made = make_word(course, s, force)
            except ExamError as e:
                wrong.append(str(e))
            continue
        path = pdf_path(course, s, which)
        try:
            merged = merge(course, s, which)
        except ExamError as e:
            wrong.append(str(e))
            continue
        if not _made_from(path, merged.mark):
            wanted.append((merged, path))
    with ThreadPoolExecutor(len(GUIDES)) as pool:
        list(pool.map(lambda job: _render(*job), wanted))
    if wrong:
        raise ExamError('\n'.join(wrong))
    return [path for _, path in wanted] + made


def _render(merged, path):
    """Make one PDF, in a temporary folder outside the course: there Quarto leaves nothing
    behind, and does not read the course's _quarto.yml."""
    work = tempfile.mkdtemp(prefix='cqs-guide-')
    try:
        for file, name in merged.images:
            shutil.copyfile(file, os.path.join(work, name))
        with open(os.path.join(work, 'guide.qmd'), 'w', encoding='utf-8', newline='\n') as f:
            f.write(merged.qmd)
        try:
            done = subprocess.run(['quarto', 'render', 'guide.qmd', '--to', 'typst'], cwd=work,
                                  stdin=subprocess.DEVNULL, capture_output=True)
        except FileNotFoundError:
            raise ExamError("Quarto was not found, and it makes the PDFs to hand out. Install it from quarto.org.")
        made = os.path.join(work, 'guide.pdf')
        if not os.path.isfile(made):
            said = done.stderr.decode('utf-8', errors='replace').strip().splitlines()
            raise ExamError(f"{os.path.basename(path)} was not made. Quarto says:\n"
                            + '\n'.join(said[-12:]))
        with open(made, 'rb') as f:
            save_paper(path, f.read())
    finally:
        shutil.rmtree(work, ignore_errors=True)


def save_paper(path, data):
    try:
        with open(path, 'wb') as f:
            f.write(data)
    except PermissionError:
        raise ExamError(f"{os.path.basename(path)} is open in another program, so it cannot be "
                        "written. Close it there and try again.")


def open_file(path):
    """Open ``path`` with the program the computer uses for it.

    Here and not in VS Code, which hands Windows an address: in it an "ö" in a folder's
    name comes out wrong, and the file is not found.
    """
    if sys.platform == 'win32':
        os.startfile(path)
    else:
        subprocess.Popen(['open' if sys.platform == 'darwin' else 'xdg-open', path],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# ---------------------------------------------------------------------------
# A text of one's own
# ---------------------------------------------------------------------------

_HELP = {
    'swedish': """<!--
Texten till {guide}. Den här kommentaren kommer inte med i PDF:en.

Skriv om texten som du vill. Det är vanlig Quarto: # är en rubrik, 1. ett steg, - en punkt.{form}
En bild lägger du i samma mapp som den här filen.

Tentans egna uppgifter fylls i där det står {{{{< meta exam.start >}}}}. De här finns:

{values}

Det som bara gäller vissa tentor står i ett block:

    ::: {{.content-visible when-meta="exam.loan_computer"}}
    Text som kommer med när studenterna skriver på lånade datorer.
    :::

eller i en mening: [text]{{.content-visible when-meta="exam.loan_computer"}}. Skriv
unless-meta i stället för när det inte gäller. Mellanslag ska stå utanför hakparenteserna,
för innanför försvinner de. De här villkoren finns:

{conditions}

Se resultatet: spara filen och öppna {guide} från tentans kort i panelen Exams, eller
kör cqs exam guides i en terminal. Tillbaka till {before}: ta bort filen.
-->

""",
    'english': """<!--
The text of {guide}. This comment is not in the PDF.

Change the text as you like. It is ordinary Quarto: # is a heading, 1. a step, - a bullet.{form}
Put an image in the same folder as this file.

The exam's own details are filled in where it says {{{{< meta exam.start >}}}}. There are:

{values}

What holds for some exams only is in a block:

    ::: {{.content-visible when-meta="exam.loan_computer"}}
    Text that is included when the students write on borrowed computers.
    :::

or in a sentence: [text]{{.content-visible when-meta="exam.loan_computer"}}. Write
unless-meta instead for when it does not hold. Keep spaces outside the brackets, because
inside they disappear. The conditions are:

{conditions}

See the result: save the file and open {guide} from the exam's card in the Exams panel, or
run cqs exam guides in a terminal. To go back to {before}, delete the file.
-->

""",
}
_GUIDE_WORDS = {
    'swedish': {'student': 'studentguiden', 'supervisor': 'tentavaktsguiden', 'cover': 'försättsbladet',
                'sitting': 'den gemensamma texten', 'course': 'texten som följer med verktyget'},
    'english': {'student': 'the student guide', 'supervisor': "the exam supervisor's guide",
                'cover': 'the cover sheet',
                'sitting': 'the common text', 'course': 'the text that comes with the tool'},
}
_COVER_FORM = {
    'swedish': """
En rad i tabellen är rubriken på en rad och texten på nästa, efter ett kolon. > är rutan
längst ned, och > > den finstilta texten i den.""",
    'english': """
A row of the table is its heading on one line and its text on the next, after a colon. > is
the frame at the bottom, and > > the small print in it.""",
}


def _copy_text(course, s, which, target, whose):
    """Write the text a guide uses now to ``target``, with its images beside it. ``whose``
    it becomes: the 'sitting''s or the 'course''s."""
    source, was = find_text(course, s, which)
    with open(source, 'r', encoding='utf-8-sig') as f:
        text = f.read()
    if was == 'tool':
        i, words = 0 if course.language == 'swedish' else 1, _GUIDE_WORDS[course.language]
        rows = lambda names: '\n'.join(f"    {name:<16} {says[i]}" for name, says in names.items())
        text = _HELP[course.language].format(
            guide=words[which], before=words[whose], conditions=rows(CONDITIONS),
            form=_COVER_FORM[course.language] if which == 'cover' else '',
            values=rows({**VALUES, **(CODES if which == 'supervisor' else {})})) + text
    os.makedirs(os.path.dirname(target), exist_ok=True)
    with open(target, 'w', encoding='utf-8', newline='\n') as f:
        f.write(text)
    _copy_images(text, os.path.dirname(source), os.path.dirname(target))


def _copy_images(text, source, target):
    """Copy the images a text shows from the folder it was in, when they are there. The
    tool's own are found anyway."""
    if os.path.normcase(source) == os.path.normcase(target):
        return
    for m in _IMAGE_RE.finditer(_COMMENT_RE.sub('', text)):
        name = m.group(2)
        old, new = os.path.join(source, name), os.path.join(target, name)
        if '..' not in name.replace('\\', '/').split('/') and os.path.isfile(old) and not os.path.exists(new):
            os.makedirs(os.path.dirname(new), exist_ok=True)
            shutil.copyfile(old, new)


def edit_text(course, s, which):
    """The path of the sitting's own text for a guide, written first if it has none."""
    path = s.file(TEXT_NAMES[course.language][which])
    if not os.path.isfile(path):
        _copy_text(course, s, which, path, 'sitting')
    return path


def make_template(course, s, which, force=False):
    """Make the text a sitting's guide uses now the course's template: every sitting
    without a text of its own uses it. A text of the sitting's own moves there, so that
    this sitting follows the template too. Returns the template's path."""
    path = os.path.join(course.template_folder, TEXT_NAMES[course.language][which])
    source, whose = find_text(course, s, which)
    if os.path.normcase(source) == os.path.normcase(path):
        return path
    if os.path.isfile(path) and not force:
        raise ExamError(f"the course has a template already, {shown_path(course, path)}.",
                        force="to replace it with this sitting's text")
    _copy_text(course, s, which, path, 'course')
    if whose == 'sitting':
        os.remove(source)
    return path


def copy_own_texts(course, earlier, folder):
    """Copy the texts ``earlier`` has of its own to the new sitting in ``folder``."""
    copied = []
    for which in GUIDES:
        name = TEXT_NAMES[course.language][which]
        if os.path.isfile(earlier.file(name)):
            shutil.copyfile(earlier.file(name), os.path.join(folder, name))
            with open(earlier.file(name), 'r', encoding='utf-8-sig') as f:
                _copy_images(f.read(), earlier.path, folder)
            copied.append(name)
    return copied
