"""Where each exam sitting stands, for the Exams panel and ``cqs exam status`` (#69).

A sitting goes through five states. They are worked out each time from the files,
the sync map and, with a connection, Canvas. Nothing records them, so they cannot
be out of date::

    draft     the folder exists, but is not in Canvas yet
    synced    the module, its pages and the quiz are in Canvas, unpublished
    ready     nothing is left to do before exam day
    open      published: students can start
    closed    only the quiz is left, outside any module

A teacher does this two or three times a term. So each sitting also says what to
do next, and for every state what it takes to get there. What makes a sitting ready
is one list, ``_to_ready``: it decides the state, and it is what the panel shows, so
the panel can always say what is missing. Without a connection the state comes from
the files alone, and says less: a module someone deleted in Canvas is not noticed.

Nothing here writes, in Canvas or locally.
"""

import os
from dataclasses import asdict
from datetime import datetime, timezone

from handlers.exam_settings import clock
from handlers.exam_sitting import (canvas_meta, find_sittings, mapped_id, pages_blocked, quiz_hours,
                                   seb_missing_message, seb_uploaded, sitting_problems)

STATES = {
    'draft': ('Draft', "The folder is on your computer, and nothing is in Canvas."),
    'synced': ('Synced', "The module, its two pages and the quiz are in Canvas, unpublished: students "
                         "see nothing."),
    'ready': ('Ready', "Everything is in place for the exam. Students still see nothing."),
    'open': ('Open', "Published: students can reach the module, and start the quiz when the exam starts."),
    'closed': ('Closed', "Only the quiz is left in Canvas, with every attempt, log and grade. The "
                         "module and its pages are deleted."),
}

# What the panel can offer as the next step. extension/src/providers/examsView.ts has a
# button for each; tests/unit/test_exam_status.py checks that they agree.
STEPS = ('write', 'sync', 'seb', 'sync_pages', 'open', 'relock', 'close', 'sync_course',
         'results', 'sync_quiz')


# What cqs check says of a new sitting's quiz. Until the exam it is a step, not an error.
NO_QUESTIONS = 'quiz has no questions.'


def _join(names):
    names = list(names)
    return ''.join(names) if len(names) < 2 else ', '.join(names[:-1]) + ' and ' + names[-1]


def _when(s):
    """The exam's date and hours in words (``when``) and as ``08:00`` (``start``, ``end``),
    whether it is before, during or after them (``phase``; None when the quiz's times do
    not say), and if exam day has come (``today``)."""
    from handlers.dates import DateError
    out = {'when': '', 'phase': None, 'start': '', 'end': '', 'today': False}
    if not s.quiz:
        return out
    try:
        start, end = quiz_hours(s)
    except DateError:
        # No usable time zone: show the times as they are written.
        meta = canvas_meta(s.file(s.quiz))
        written = [str(meta.get(k) or '').replace('T', ' ') for k in ('unlock_at', 'lock_at')]
        out['when'] = ' – '.join(t for t in written if t)
        return out
    out['start'], out['end'] = (f"{t:%H:%M}" if t else '' for t in (start, end))
    if start and end and start.date() == end.date():
        out['when'] = f"{start:%Y-%m-%d}, {out['start']}–{out['end']}"
    else:
        out['when'] = ', '.join(f"{word} {t:%Y-%m-%d %H:%M}"
                                for word, t in zip(('from', 'to'), (start, end)) if t)
    now = datetime.now(timezone.utc)
    if end and now >= end:
        out['phase'] = 'after'
    elif start and now < start:
        out['phase'] = 'before'
    elif start and end:
        out['phase'] = 'during'
    out['today'] = bool(start) and now.astimezone(start.tzinfo).date() >= start.date()
    return out


def _published_in_files(s):
    return all(canvas_meta(s.file(n)).get('published') is True
               for n in (s.start_page, s.quiz, s.receipt_page) if n)


def _in_canvas(s, course, modules, quiz_id):
    """What Canvas has of an open sitting: its module, what is published, and what
    keeps the receipt page locked. ``problems`` are the differences that matter."""
    hits = modules.get(s.name.strip().lower(), [])
    if not hits:
        return {'module_id': None, 'problems': []}
    problems = []
    if len(hits) > 1:
        problems.append(f'Canvas has {len(hits)} modules called "{s.name}". Rename or delete the '
                        'extra ones.')
    module = hits[0]
    items = list(module.get_module_items())
    if s.settings.require_sequential_progress is True \
            and not getattr(module, 'require_sequential_progress', False):
        problems.append('In Canvas the module has no sequential order, so students can open the '
                        'receipt page, and quit SEB, before they have submitted.')
    quiz_item = next((i for i in items if str(getattr(i, 'content_id', None)) == str(quiz_id)), None)
    if quiz_item is None:
        if quiz_id is not None:
            problems.append('In Canvas the quiz is not in the module.')
    elif (getattr(quiz_item, 'completion_requirement', None) or {}).get('type') != 'must_submit':
        problems.append('In Canvas the quiz has no requirement to submit it, so nothing keeps the '
                        'receipt page, and its way out of SEB, locked.')
    hidden = [f'"{i.title}"' for i in items if not getattr(i, 'published', False)]
    published = bool(getattr(module, 'published', False))
    return {'module_id': module.id, 'published': published, 'hidden': hidden,
            'open': published and not hidden, 'partly': published and bool(hidden),
            'problems': problems}


def page_addresses(course):
    """The address in Canvas of each of the course's pages, by its id as text. Empty when
    Canvas does not say."""
    try:
        return {str(p.page_id): p.url for p in course.get_pages(per_page=100)}
    except Exception:
        return {}


def _seb_in_canvas(s, course, sync_map):
    """Is a closed sitting's .seb file still among Canvas's files? None if unknown."""
    from canvasapi.exceptions import ResourceDoesNotExist
    file_id = mapped_id(sync_map, s.rel(s.exam.seb_file)) if s.exam.seb_file else None
    if file_id is None:
        return False
    if course is None:
        return None
    try:
        course.get_file(file_id)
        return True
    except ResourceDoesNotExist:
        return False
    except Exception:
        return None


def _to_ready(d, synced, errors):
    """What it takes before a sitting is ready, in the order to do it:
    ``[(step, text, done)]``. The sitting is ready when all of it is done."""
    seb, changed = d['seb'], d['changed']
    sync = "Sync the sitting"
    if synced and changed:
        sync += f": {_join(changed)} changed since the last sync"
    elif synced and d['canvas_problems']:
        sync += ": Canvas does not have it as your files say"
    out = [
        ('write', f"Write the questions in {os.path.basename(d['quiz'] or 'the quiz')}", not d['empty']),
        ('fix', f"Correct the {'error' if errors == 1 else f'{errors} errors'} below" if errors else
                "No errors in the files", not errors),
        # The questions, or a correction, are not in Canvas before a sync after them.
        ('sync', sync, synced and not changed and not d['canvas_problems'] and not d['empty'] and not errors),
        ('seb', "Build the SEB file again: it does not fit this sitting any more" if seb['exists'] and not seb['fits']
                else "Build the SEB file. The Exams panel does it for you after the sync", seb['fits']),
    ]
    if seb['linked_by']:
        out.append(('sync_pages', f"Sync {_join(seb['linked_by'])}, which links the SEB file: the file goes to "
                                  "Canvas with the page", seb['uploaded'] and not seb['pages_changed']))
    return out


def _track(d, to_ready):
    """The five states with what each one means, and what it takes to get there:
    ``done`` is True, False, or None for what only the teacher can know."""
    def item(text, done=False):
        return {'text': text, 'done': done}

    day = f" ({d['when']})" if d['when'] else ''
    todo = {
        'draft': [],
        'synced': [item("Sync the sitting", d['state'] != 'draft')] if d['in_course'] else
                  [item("List the folder in _modules.yml"), item("Sync the sitting")],
        'ready': [item(text, done) for _, text, done in to_ready],
        'open': [
            item("Everything under Ready", all(done for *_, done in to_ready)),
            item("Give the students the SEB file and their guide", None),
            item("Give the exam supervisor their guide and the cover sheet", None),
            item("Turn on Detect multiple sessions in the quiz's settings in Canvas: the sync cannot", None),
            item(f"On exam day{day}, press Open sitting")],
        'closed': [
            item("Open the sitting on exam day", d['state'] == 'open'),
            item(f"Wait until the exam is over{day}", None if d['phase'] is None else d['phase'] == 'after'),
            item("Press Close sitting")],
    }
    return [{'id': state, 'label': label, 'about': about, 'todo': todo[state]}
            for state, (label, about) in STATES.items()]


def _next_step(d, to_ready):
    """``(next, steps, hint)`` for a sitting: the step to take now or None, every step
    that makes sense in its state, and one or two sentences on why."""
    seb, changed = d['seb'], d['changed']
    changed_text = f"{_join(changed)} changed since the last sync. " if changed else ''
    state = d['state']

    if state == 'closed':
        if seb['in_canvas']:
            return 'sync_course', ['sync_course', 'results'], (
                "Sync the course: Canvas still has the SEB file, and until the sync the page with "
                "the download link too.")
        if changed:
            return 'sync_quiz', ['sync_quiz', 'results'], (
                "The quiz file has changed since the last sync. Sync it to send the change to Canvas.")
        if d['released']:
            return None, ['results'], "The quiz file no longer hides the results."
        return 'results', ['results'], (
            "First open every attempt's log in Canvas (the quiz's Moderate page, View log): it shows "
            "a quiz opened outside SEB. Then release the results: change result_view in the quiz "
            "file, and sync it.")

    if not d['in_course']:
        return None, [], "The folder is not listed in _modules.yml, so it is not synced."

    # Published to students in part, and over: it is closed like one that was open.
    if state != 'open' and d['phase'] == 'after' and not d['hidden']:
        steps = ['write', 'sync'] if state == 'draft' else ['sync', 'close']
        return None, steps, (
            "The exam's time has passed, and the sitting was never opened. For a later date, change "
            "unlock_at and lock_at in the quiz file" + (
                ", then sync." if state == 'draft' else
                ", then sync. If it will not be held, close the sitting."))

    if state == 'open' or (d['hidden'] and d['phase'] == 'after'):
        steps = ['relock'] + (['close'] if d['phase'] in ('after', None) else [])
        if d['phase'] == 'after':
            return 'close', steps, ("The exam is over. Closing deletes the module and its two pages "
                                    "in Canvas; the quiz stays, with every attempt, log and grade.")
        if d['canvas_problems'] or changed:
            why = ("Canvas does not have the sitting as your files say, see below. "
                   if d['canvas_problems'] else '')
            return 'sync', ['sync'] + steps, why + changed_text + "Sync it, or students get the earlier version."
        if d['phase'] == 'before':
            return None, steps, "Published. Canvas lets students into the quiz when the exam starts."
        if d['phase'] == 'during':
            return None, steps, "The exam is running. Close the sitting when it is over."
        return None, steps, ("Published. The quiz has no lock_at, so it is not known when the exam "
                             "is over. Close the sitting then.")

    if state == 'ready':
        if d['hidden']:
            return 'open', ['open', 'sync'], ("The sitting is partly published. Open it to publish the rest: "
                                              f"{_join(d['hidden'])}.")
        if d['today']:
            return 'open', ['open', 'sync'], "Everything is in place. Open the sitting before the exam starts."
        return None, ['open', 'sync'], (
            "Everything is in place. Before exam day: hand out the SEB file and the guides, and turn on "
            "Detect multiple sessions in the quiz's settings in Canvas, which the sync cannot do. On exam "
            "day, open the sitting.")

    # Draft or synced: what is left, first things first.
    left = [step for step, _, done in to_ready if not done]
    first = left[0]
    steps = (['write'] if first == 'write' else []) + ['sync']
    if state == 'synced':
        steps += [step for step in ('seb', 'sync_pages') if step in left]
        if d['today']:
            steps.append('open')            # exam day: what is missing is said, but does not stop anyone
    hint = {
        'write': f"Write the questions in {os.path.basename(d['quiz'] or 'the quiz')}, or paste them in."
                 + (" The start page and the receipt page are written already." if state == 'draft' else ''),
        'fix': "Correct the errors below.",
        'sync': ((f'Canvas has no module called "{d["name"]}" any more. Sync the sitting to make it again.'
                  if d['synced_before'] else
                  "Sync the sitting. Everything is unpublished, so students see nothing yet.")
                 if state == 'draft' else
                 ("Canvas does not have the sitting as your files say, see below. " if d['canvas_problems']
                  else '') + changed_text + "Sync the sitting."),
        'seb': ("The SEB file does not fit this sitting any more. Build it again." if seb['exists'] else
                "Build the SEB file. Students open it to start Safe Exam Browser with this exam."),
        'sync_pages': f"Sync {_join(seb['linked_by'])}: the SEB file goes to Canvas with the page that links it.",
    }[first]
    if first == 'seb' and not seb['file']:
        return None, ['sync'], "seb_file is not set in _module.yml, so there is no name for the SEB file."
    then = {'sync': "sync the sitting", 'seb': "build the SEB file",
            'sync_pages': f"sync {_join(seb['linked_by'])}"}
    rest = [then[step] for step in left[1:] if step in then]
    if rest:
        hint += f" After that: {_join(rest)}."
    return (None if first == 'fix' else first), steps, hint


def _sitting(s, own, course, modules, addresses, sync_map, findings):
    """What the panel needs of one sitting. ``own`` is the course on this computer
    (exam_guides.Course), ``course`` the one in Canvas or None."""
    from handlers.exam_forms import sitting_form
    from handlers.exam_guides import guide_state
    from handlers.exam_word import word_state
    from handlers.exam_templates import read_control_word
    from handlers.module_settings import MODULE_SETTINGS_FILE
    from handlers.module_structure import _local_changed
    from handlers.seb_link import LINK_TEXT, link_from, link_page, pages_linking, pages_with_box
    root, layout = own.root, own.layout

    def changed(rel):
        return _local_changed(root, rel, sync_map.get(rel)) is True

    closed = s.exam.closed
    quiz_id = mapped_id(sync_map, s.rel(s.quiz)) if s.quiz else None
    meta = canvas_meta(s.file(s.quiz)) if s.quiz else {}
    items = [n for n in s.items if not closed or n == s.quiz]
    host = getattr(getattr(course, '_requester', None), 'original_url', '').rstrip('/')
    in_canvas = _in_canvas(s, course, modules, quiz_id) if course is not None and not closed else None

    # The errors a new .seb file would correct, apart from those it would not.
    shape = set(sitting_problems(s, None))
    seb_errors = {m for lv, m in sitting_problems(s, sync_map) if lv == 'error' and (lv, m) not in shape}
    exists = bool(s.seb_path) and os.path.isfile(s.seb_path)
    blocked = [] if closed else pages_blocked(s, sync_map, addresses)
    linked_by = pages_linking(root, layout, s.seb_path) if s.seb_path and not closed else []
    page, why = (None, '') if closed else link_page(root, layout, own.settings.link_page)
    seb = {
        'file': s.rel(s.exam.seb_file) or None,
        'exists': exists,
        'fits': exists and quiz_id is not None and not seb_errors and not blocked,
        'linked_by': linked_by,
        'pages_changed': any(changed(p) for p in linked_by),
        'uploaded': exists and not closed and seb_uploaded(s, sync_map),
        # The pages that have the box with the link, and the page it goes on, or why there is none.
        'boxed': pages_with_box(root, layout, s.dir) if linked_by else [],
        'page': page, 'no_page': '' if page else why,
        'offer_link': own.settings.link_page is not False,
        # As written on a page at the course root.
        'link': (f"[{LINK_TEXT[own.language]}]({link_from(os.path.join(root, 'x.qmd'), s.seb_path)})"
                 if exists and not closed else ''),
        'in_canvas': _seb_in_canvas(s, course, sync_map) if closed else None,
    }

    guides, form_filled = ([], None) if closed else (guide_state(own, s), word_state(own, s))
    uses = {name for paper in (*guides, *filter(None, (form_filled,))) for name in paper['uses']}
    synced = bool(s.quiz) and all(mapped_id(sync_map, s.rel(n)) is not None
                                  for n in (s.start_page, s.quiz, s.receipt_page) if n)
    gone = in_canvas is not None and in_canvas['module_id'] is None
    empty = any(p['message'] == NO_QUESTIONS for p in findings)
    word = None
    if s.receipt_page:
        with open(s.file(s.receipt_page), 'r', encoding='utf-8') as f:
            word = read_control_word(f.read())
    limit = meta.get('time_limit')
    d = {
        'dir': s.dir, 'name': s.name, 'kind': s.exam.kind,
        **_when(s),
        'minutes': round(limit / 60) if isinstance(limit, (int, float)) and limit else None,
        'computers': s.exam.computers or own.settings.computers,
        'in_course': closed or s.is_module,
        'empty': empty,
        'synced_before': synced,
        'changed': [n for n in items if changed(s.rel(n))],
        'hidden': in_canvas['hidden'] if in_canvas and in_canvas.get('partly') else [],
        'canvas_problems': in_canvas['problems'] if in_canvas else [],
        'seb': seb,
        'guides': guides,
        'word': form_filled,
        'form': [] if closed else [asdict(f) for f in sitting_form(own, s, uses)],
        'released': not (meta.get('result_view') or {}).get('restricted') if meta else False,
        'files': [{'role': role, 'path': s.rel(name)} for role, name in (
            ('Start page', s.start_page), ('Quiz', s.quiz), ('Receipt page', s.receipt_page),
            ('Settings', MODULE_SETTINGS_FILE)) if name],
        'quiz': s.rel(s.quiz),
        # The quiz first, so the start page's links to it and to the receipt resolve.
        'sync_files': [s.rel(n) for n in sorted(items, key=lambda n: (n != s.quiz, n == s.start_page))],
        'module_id': in_canvas['module_id'] if in_canvas else None,
        'quiz_url': (f"{host}/courses/{course.id}/assignments/{quiz_id}"
                     if host and quiz_id is not None and not gone else ''),
        'access_code': meta.get('access_code') or '',
        'control_word': word or '',
        'quit_password': s.exam.quit_password or '',
    }
    in_place = s.is_module and synced and not gone
    errors = [p['message'] for p in findings
              if p['level'] == 'error' and p['message'] not in seb_errors | {NO_QUESTIONS}]
    to_ready = _to_ready(d, in_place, len(errors))
    if closed:
        state = 'closed'
    elif not in_place:
        state = 'draft'
    elif (in_canvas['open'] if in_canvas is not None else _published_in_files(s)):
        state = 'open'
    else:
        state = 'ready' if all(done for *_, done in to_ready) else 'synced'
    d.update(state=state, state_text=STATES[state][0], track=[])
    d['track'] = _track(d, to_ready)
    # What the next step says already is no problem: the questions of a coming exam are
    # still to be written, or the .seb file to be made. In an open sitting a quiz file
    # without questions is what cqs check calls it, an error.
    said = {seb_missing_message(s)} | ({NO_QUESTIONS} if state in ('draft', 'synced') else set())
    d['problems'] = [p for p in findings if p['message'] not in said] + [
        {'level': 'error', 'file': rel, 'message':
         f"SEB would block this page: {s.exam.seb_file} has another address for it, or none. A page gets "
         "its address in Canvas from its title, and a new one with a new title. Build the SEB file again."}
        for rel in blocked]
    d['next'], d['steps'], d['hint'] = _next_step(d, to_ready)
    # A paper that is missing or out of date, and can be made. A Word file changed by hand is left alone.
    d['make_guides'] = any(not p['current'] and not p['problem'] and not p.get('edited')
                           for p in (*d['guides'], *filter(None, (d['word'],))))
    # The file can be made as soon as the quiz has an address, whatever is left to write.
    d['make_seb'] = (state == 'synced' and bool(seb['file']) and not exists and d['phase'] != 'after'
                     and not any(level == 'error' for level, _ in shape))
    return d


def exam_status(root, course=None, problems=(), findings=()):
    """Every sitting of the course, open ones first, with what the panel needs.

    ``course`` is a canvasapi Course, or None when Canvas cannot be reached and
    ``problems`` says why (handlers/connection.py). ``findings`` is what ``cqs check``
    found: ``[{'level', 'message', 'file'}]``, files relative to the course.
    """
    from handlers.connection import problem
    from handlers.content_utils import load_sync_map
    from handlers.course_layout import MODULES_FILE, is_ordered
    from handlers.exam_forms import COMPUTERS, defaults_form
    from handlers.exam_guides import read_course
    problems = list(problems)
    own, sync_map = read_course(root), load_sync_map(root)
    settings = own.settings
    found = find_sittings(root, own.layout)
    modules, addresses = {}, {}
    if course is not None and any(not s.exam.closed for s in found):
        try:
            for m in course.get_modules():
                modules.setdefault(str(m.name).strip().lower(), []).append(m)
        except Exception as e:
            problems.append(problem('error', 'connect_failed', f'Canvas did not list the modules: {e}',
                                    'Press Refresh to try again.'))
            course = None
    if course is not None and any(s.seb_path and os.path.isfile(s.seb_path) for s in found if not s.exam.closed):
        addresses = page_addresses(course)

    mine = {s.dir.lower(): [] for s in found}
    elsewhere = []
    for f in findings:
        mine.get(f['file'].split('/')[0].lower(), elsewhere).append(f)
    sittings = [_sitting(s, own, course, modules, addresses, sync_map, mine[s.dir.lower()]) for s in found]
    # Open sittings, then the coming ones by date, then those that were never held, and
    # last the closed ones, the latest first.
    active = sorted((d for d in sittings if d['state'] != 'closed'),
                    key=lambda d: (d['state'] != 'open', d['phase'] == 'after', d['when'] or '~', d['dir']))
    closed = sorted((d for d in sittings if d['state'] == 'closed'),
                    key=lambda d: (d['when'], d['dir']), reverse=True)
    ordered = is_ordered(root)
    return {
        'connected': course is not None,
        'course_name': getattr(course, 'name', None) or own.cfg.get('course_name') or '',
        'problems': problems,
        'elsewhere': elsewhere,
        'sittings': active + closed,
        'new': {
            'possible': ordered,
            'why_not': '' if ordered else
                f"Exam sittings need the course to use order files ({MODULES_FILE}). Convert it on "
                "the Course Board.",
            'start': clock(settings.start), 'end': clock(settings.end),
            'access_code': bool(settings.access_code),
            'computers': settings.computers,
            'computers_choices': [list(choice) for choice in COMPUTERS.items()],
            'language': own.language,
        },
        'defaults': [asdict(f) for f in defaults_form(own)] if ordered else [],
    }
