"""The Exams panel's two forms for what a teacher decides about exams (#69).

*Edit settings* has what one exam has of its own: its hours, which are in the quiz file, and what is
under ``exam:`` in its _module.yml, such as the room. *Defaults for new exams* has ``[exam]`` in
config.toml. In a terminal, ``cqs exam settings`` and ``cqs exam defaults`` do the same.

What the fields are, what they say now and what can be written in them is decided here. The panel
draws them, and gives back as text those that the teacher has changed. Nothing else in the files is
touched, comments included (settings_file.py).
"""

import os
import re
from dataclasses import dataclass, field
from datetime import date, datetime, time

import frontmatter

from handlers.content_utils import read_lines, write_lines
from handlers.exam_guides import TEMPLATE_FOLDER, course_credits, course_people
from handlers.exam_settings import SETTINGS, clock
from handlers.exam_sitting import (COVER_KEYS, EXAM_KEYS, HIGHER_GRADES, POINT_KEYS, ExamError, canvas_meta,
                                   course_relative, find_sittings, is_points, quiz_hours)
from handlers.exam_templates import NO_EXTENDED_TIME
from handlers.module_settings import MODULE_SETTINGS_FILE
from handlers.settings_file import CannotChange, with_settings

# The settings of each form with what it calls them, in its order. The terminal commands have an
# option for each.
SITTING = {
    'start': 'Starts',
    'end': 'Ends',
    'time_limit': 'Writing time (minutes)',
    'computers': 'Students write on',
    'credits': 'Credits (hp)',
    'room': 'Room',
    'students': 'Number of students',
    'class': 'Class',
    'extended_time': 'Extended writing time',
    'pages': 'Number of pages',
    'pass_points': 'Points to pass',
    'grade_4': 'Points for grade 4',
    'grade_5': 'Points for grade 5',
    'examiner': 'Examiner',
    'contact': 'Contact person',
    'contact_phone': "Contact person's phone",
}
DEFAULTS = {
    'start': 'Starts',
    'end': 'Ends',
    'computers': 'Students write on',
    'calculator_type': 'Calculator in the quiz',
    'ip_filter': 'Only from these IP addresses',
    'file_prefix': 'SEB file names begin with',
    'access_code': 'Give the quiz a random access code, which the supervisor writes on the board when the exam starts',
    'examiner': 'Examiner',
    'contact': 'Contact person',
    'contact_phone': "Contact person's phone",
    'link_page': 'Page with the link to the SEB file',
    'guide_templates': 'Folder with your own texts',
}
COMPUTERS = {'both': 'Own or borrowed computers', 'own': 'Their own computers', 'loan': 'Borrowed computers'}
CALCULATORS = {'none': 'None', 'basic': 'Basic', 'scientific': 'Scientific'}

# Not every cover sheet asks for these, so they are in the form when one of the exam's papers does.
_IF_USED = ('class', 'pages', *HIGHER_GRADES)
_HOURS = ('start', 'end', 'time_limit')

# The settings of a file in the order they are written in, each with the comment that a new line
# gets. For the exam: block that is EXAM_KEYS.
_IN_QUIZ = dict.fromkeys(('type', 'title', 'published', 'allowed_attempts', 'time_limit', 'unlock_at', 'lock_at'), '')
_IN_CONFIG = {
    'access_code': 'give each new exam a random access code',
    'computers': 'what the students write on: "own", "loan" or "both"',
    'contact': 'whom the exam supervisor calls',
    'contact_phone': 'their phone number',
    'examiner': 'on the cover sheet',
    'guide_templates': 'the folder with your own texts for the guides and the cover sheet',
    'link_page': 'the page with the link to the .seb file. false: never on a page',
    'start': 'when the quiz opens',
    'end': 'when it closes',
    'ip_filter': "the exam room's networks",
    'calculator_type': 'none, basic or scientific',
    'file_prefix': 'what .seb file names begin with',
}


@dataclass
class Field:
    """One field of a form. What it says is text, also for a number; for a check, true or false."""
    name: str
    label: str
    value: str = ''
    kind: str = 'text'          # text, time, number, choice or check
    note: str = ''              # stands under the field
    hint: str = ''              # what holds while the field is empty, shown in it
    choices: list = field(default_factory=list)     # [value, label] of each
    group: str = ''             # the heading it is under
    needed: bool = False        # cannot be made empty
    fill: list = None           # [words, text]: a link that writes the text in the field


def _choice(name, label, value, choices, **more):
    """A field to choose in. What the file says is always one of the choices, also when it is
    something that cannot be used."""
    choices = [[v, words] for v, words in choices]
    if value not in [v for v, _ in choices]:
        choices.insert(0, [value, value])
    return Field(name, label, value, 'choice', choices=choices, **more)


def _checked(f, text):
    """``text`` for the field ``f``, tidied. Raises ExamError when it cannot be used there."""
    text = text.strip()
    if not text and not f.needed:
        return text
    usable = {'time': lambda: clock(text),
              'number': lambda: text if is_points(text) and text else '',
              'choice': lambda: text if text in [v for v, _ in f.choices] else '',
              'check': lambda: text if text in ('true', 'false') else ''}.get(f.kind, lambda: text)()
    if not usable:
        known = SETTINGS['exam'].get(f.name)
        raise ExamError(f"{f.label}: write {known.expected if known else 'a number such as 32'}.", field=f.name)
    return usable


def _changes(edits):
    """``[(path, its new text)]`` for the files that change, of ``(path, section, values, known)``
    for each (settings_file.with_settings). Raises ExamError, before anything is written."""
    try:
        new = [(path, with_settings(path, section, values, known)) for path, section, values, known in edits]
    except CannotChange as e:
        raise ExamError(str(e))
    return [(path, text) for path, text in new if text != read_lines(path)]


# ---------------------------------------------------------------------------
# Edit settings
# ---------------------------------------------------------------------------

def _hours(s):
    """When the exam starts and ends on the course's clock, without a time zone: a course need not
    say which it is in. None for a time that the quiz does not have, or that cannot be read."""
    from handlers.dates import DateError, naive_local
    meta = canvas_meta(s.file(s.quiz))
    out = [naive_local(meta.get(key)) for key in ('unlock_at', 'lock_at')]
    try:
        return [t or (known and known.replace(tzinfo=None)) for t, known in zip(out, quiz_hours(s))]
    except DateError:
        return out


def _day(s, hours):
    """The day of an exam: that of its hours, or else the one in its name."""
    known = next(filter(None, hours), None)
    if known:
        return known.date()
    named = re.search(r'\d{4}-\d{2}-\d{2}', s.dir)
    try:
        return date.fromisoformat(named.group()) if named else None
    except ValueError:
        return None


def _limit(s):
    """The writing time in the quiz file, in seconds, or None."""
    limit = canvas_meta(s.file(s.quiz)).get('time_limit')
    return limit if isinstance(limit, (int, float)) and not isinstance(limit, bool) and limit > 0 else None


def _seconds(start, end):
    return int((end - start).total_seconds()) if start and end else None


def _hour_fields(s):
    """The fields for the hours, or none when they cannot be written: in a .json quiz, or without a day."""
    if not s.quiz or not s.quiz.lower().endswith('.qmd'):
        return []
    hours = _hours(s)
    day = _day(s, hours)
    if day is None:
        return []
    several = all(hours) and hours[0].date() != hours[1].date()
    whole, limit = _seconds(*hours), _limit(s)
    return [*(Field(name, SITTING[name], f'{t:%H:%M}' if t else '', 'time', needed=True,
                    note=f'On {t:%Y-%m-%d}.' if several else '')
              for name, t in zip(_HOURS, hours)),
            Field('time_limit', SITTING['time_limit'], f'{limit / 60:g}' if limit not in (None, whole) else '', 'number',
                  hint=f'{whole / 60:g}' if whole else '', note='Empty: from start to end.')]


def sitting_form(course, s, uses=()):
    """The fields with an exam's own settings. ``uses``: what the exam's papers have a place for."""
    fields = _hour_fields(s)
    fields.append(_choice('computers', SITTING['computers'], s.exam.computers or course.settings.computers,
                          COMPUTERS.items(), note='The guides describe it.'))
    for name in COVER_KEYS:
        value = s.exam.cover[name]
        if name in _IF_USED and name not in uses and not value:
            continue
        fields.append(Field(name, SITTING[name], value, 'number' if name in POINT_KEYS else 'text'))
        if name == 'credits':
            fields[-1].hint, fields[-1].note = course_credits(course), 'Empty: those of the whole course.'
        if name == 'extended_time':
            fields[-1].fill = ['Nobody has it', NO_EXTENDED_TIME[course.language]]
        if name == 'pass_points' and s.exam.kind == 'dry-run':
            fields[-1].hint = '0'
        if name in HIGHER_GRADES:
            fields[-1].note = 'Empty for 4 and 5: pass or fail only.'
    for name, theirs in course_people(course, s).items():
        fields.append(Field(name, SITTING[name], getattr(s.exam, name), hint=theirs))
    return fields


def change_sitting(course, s, given):
    """Write what ``given`` says, setting -> the text of its field, in the exam's files. Returns the
    files that changed. Raises ExamError, and nothing has changed, for what cannot be used."""
    fields = {f.name: f for f in sitting_form(course, s, COVER_KEYS)}
    if any(name in _HOURS and name not in fields for name in given):
        raise ExamError(f"the hours of \"{s.dir}\" cannot be changed from here. Write unlock_at, lock_at and "
                        f"time_limit in {s.quiz or 'the quiz file'} yourself.")
    values = {name: _checked(fields[name], text) for name, text in given.items()}
    hours = {name: values.pop(name) for name in _HOURS if name in values}
    edits = [(os.path.join(s.path, MODULE_SETTINGS_FILE), 'exam', values, EXAM_KEYS)]
    if hours:
        edits.append((s.file(s.quiz), 'canvas', _new_hours(s, hours), _IN_QUIZ))
    changed = _changes(edits)
    for path, text in changed:
        write_lines(path, *text)
    return [course_relative(course.root, path) for path, _ in changed]


def _new_hours(s, given):
    """What changes in the quiz file for the hours in ``given``. The day stays: it is in the names of
    the exam and its files."""
    old, limit = _hours(s), _limit(s)
    day, new = _day(s, old), list(old)
    for i, name in enumerate(('start', 'end')):
        if name in given:
            new[i] = datetime.combine(old[i].date() if old[i] else day, time.fromisoformat(given[name]))
    start, end = new
    if start and end and end <= start:
        raise ExamError(f"the exam ends ({end:%H:%M}) before it starts ({start:%H:%M}).",
                        field='end' if 'end' in given else 'start')
    whole, wanted = _seconds(start, end), given.get('time_limit')
    if wanted:
        if not re.fullmatch(r'0*[1-9]\d*', wanted):
            raise ExamError(f"{SITTING['time_limit']}: write a whole number such as 240.", field='time_limit')
        seconds = int(wanted) * 60
    elif wanted == '' or limit in (None, _seconds(*old)):       # all of the exam, so it follows its hours
        seconds = whole or limit
    else:
        seconds = limit
    if whole and seconds > whole:
        raise ExamError(f"the writing time ({seconds / 60:g} min) is longer than the exam, {start:%H:%M} to {end:%H:%M} "
                        f"({whole / 60:g} min).", field='time_limit')
    out = {key: f'{t:%Y-%m-%dT%H:%M}' for key, was, t in zip(('unlock_at', 'lock_at'), old, new) if t != was}
    if seconds != limit:
        out['time_limit'] = seconds
    return out


# ---------------------------------------------------------------------------
# Defaults for new exams
# ---------------------------------------------------------------------------

def _link_pages(course):
    """``[(path, words)]`` of the pages where the link to an exam's .seb file can go: those in Canvas
    that are not in an exam."""
    from handlers.seb_link import synced_pages
    exams = {s.dir for s in find_sittings(course.root, course.layout)}
    out = []
    for rel in synced_pages(course.root, course.layout):
        if rel.split('/')[0] in exams:
            continue
        try:
            meta = frontmatter.load(os.path.join(course.root, rel)).metadata
            kind = meta['canvas'].get('type')
        except Exception:
            continue                            # cqs check says what is wrong
        if kind in ('page', 'study_guide'):
            title = str(meta.get('title') or '').strip()
            out.append((rel, f'{title} ({rel})' if title else rel))
    return out


def defaults_form(course):
    """The fields with the course's own settings for exams."""
    written = course.cfg.get('exam')
    written = written if isinstance(written, dict) else {}

    def said(name):
        value = written.get(name)
        return ', '.join(map(str, value)) if isinstance(value, list) else value.strip() if isinstance(value, str) else ''

    def text(name, kind='text', **more):
        return Field(name, DEFAULTS[name], kind == 'time' and clock(said(name)) or said(name), kind, **more)

    page = course.settings.link_page
    new = [
        text('start', 'time', note='Empty: you choose it for each exam.'),
        text('end', 'time', note='Empty: you choose it for each exam.'),
        _choice('computers', DEFAULTS['computers'], course.settings.computers, COMPUTERS.items()),
        _choice('calculator_type', DEFAULTS['calculator_type'], said('calculator_type') or 'none', CALCULATORS.items()),
        text('ip_filter', note='Such as 193.10.1.0/24, with commas between. Empty: from anywhere.'),
        text('file_prefix', hint=str(course.cfg.get('course_code') or ''), note='Empty: the course code.'),
        Field('access_code', DEFAULTS['access_code'], 'true' if course.settings.access_code else 'false', 'check')]
    every = [
        text('examiner', note='Unless the exam has one of its own.'),
        text('contact', note='Unless the exam has one of its own.'),
        text('contact_phone', note='Only used with this contact person.'),
        _choice('link_page', DEFAULTS['link_page'], page if isinstance(page, str) else 'true' if page else 'false',
                [('true', "The course's front page"), ('false', 'No page: I hand out the file myself'),
                 *_link_pages(course)]),
        text('guide_templates', hint=TEMPLATE_FOLDER, note='For the guides and the cover sheet.')]
    for group, fields in (('New exams start with', new), ('Every exam in the course uses', every)):
        for f in fields:
            f.group = group
    return new + every


def change_defaults(course, given):
    """Write what ``given`` says, setting -> the text of its field, under ``[exam]`` in config.toml.
    True if it changed. Raises ExamError, and nothing has changed, for what cannot be used.

    None of it is on a page, so what was in sync with Canvas stays in sync.
    """
    from handlers import config
    from handlers.fingerprint import _without_paper_settings
    from handlers.module_structure import keep_synced
    path = os.path.join(course.root, 'config.toml')
    if not os.path.isfile(path):
        raise ExamError("the course folder has no config.toml to write in.")
    fields = {f.name: f for f in defaults_form(course)}
    values = {name: _for_config(course, name, _checked(fields[name], text)) for name, text in given.items()}
    start, end = (values[name] if name in values else clock(getattr(course.settings, name)) for name in ('start', 'end'))
    if start and end and end <= start:
        raise ExamError(f"the exam ends ({end}) before it starts ({start}).", field='end' if 'end' in given else 'start')

    changed = _changes([(path, 'exam', values, _IN_CONFIG)])
    if not changed:
        return False
    _, (lines, nl) = changed[0]
    before, after = (_without_paper_settings('\n'.join(t).encode('utf-8')) for t in (read_lines(path)[0], lines))
    if before == after:
        write_lines(path, lines, nl)
    else:
        keep_synced(course.root, lambda: write_lines(path, lines, nl))
    config._config_cache.pop(course.root, None)
    return True


def _for_config(course, name, text):
    """The text of a field as config.toml has it. None takes the setting away: then its default holds."""
    if name == 'access_code':
        return True if text == 'true' else None if course.settings.access_code is None else False
    if name == 'link_page' and text in ('true', 'false'):
        return None if text == 'true' else False
    if name == 'ip_filter' and text:
        from handlers.ip_filter import parse_ip_filter
        try:
            parse_ip_filter(text)
        except ValueError as e:
            raise ExamError(f"{DEFAULTS[name]}: {str(e).removeprefix('ip_filter: ')}", field=name)
        return [entry.strip() for entry in text.split(',') if entry.strip()]
    if name == 'guide_templates' and text and not os.path.isdir(os.path.join(course.root, text)):
        raise ExamError(f"{DEFAULTS[name]}: there is no folder {os.path.normpath(os.path.join(course.root, text))}.",
                        field=name)
    return text or None
