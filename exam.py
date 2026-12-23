"""cqs exam: exam sittings under Safe Exam Browser (#66, #68).

    cqs exam status             where each sitting stands and what comes next. Reads
                                Canvas; --offline looks at the files only.
    cqs exam new NAME --date D  write a new sitting folder. Local only.
    cqs exam settings [SITTING] change what one exam has of its own, such as its hours and
                                its room: --room "A1". Without options, show it. Local only.
    cqs exam defaults           the same for what the course has for every exam, [exam] in
                                config.toml. Local only.
    cqs exam guides [SITTING]   make the papers to hand out: the guides for the students
                                and the exam supervisor, and the cover sheet. Local only.
    cqs exam seb [SITTING]      write the sitting's .seb file, which starts SEB with
                                the exam, and put a link to it on the front page, or
                                where [exam] link_page says. --no-link: only the file.
                                Reads Canvas.
    cqs exam link [SITTING]     put the link there afterwards, or take it out again
                                (--remove). Local only.
    cqs exam open [SITTING]     publish it on exam day. Writes Canvas.
    cqs exam close [SITTING]    afterwards: delete its pages and module, keep the
                                quiz outside any module. Writes Canvas.
    cqs exam delete SITTING     delete one that is not to be kept, such as a dry run,
                                with its quiz. Writes Canvas.

A sitting is one module folder with an exam: block in its _module.yml: a start
page, the quiz and a receipt page. See the user guide, "Exam sittings".

What a course wants for every sitting, such as an access code or whose computers
the students write on, is set under [exam] in its config.toml.

The Exams panel in VS Code runs these commands with --json (#69): one line,
EXAM_RESULT_JSON:{...}, with how it went and what the command printed.
"""

import argparse
import contextlib
import io
import json
import os
import re
import sys
from urllib.parse import urlsplit

from handlers.content_utils import load_sync_map, read_lines, write_lines
from handlers.exam_sitting import (COVER_KEYS, PEOPLE_KEYS, ExamError, course_relative, canvas_meta, mapped_id,
                                   file_kind, find_sitting, pages_blocked, quit_url, sitting_problems)


def _course_setup(root):
    """``(config, course id)``. The course id also picks the sync map to read."""
    from handlers.config import get_course_id, load_config
    course_id = get_course_id(root)
    if not course_id:
        raise ExamError("config.toml has no course_id, so there is no course to look in.")
    return load_config(root), course_id


def _settings(root, strict=False):
    """The course's [exam] and [seb] settings (handlers/exam_settings.py).

    Preparing a sitting (``strict``) stops at a setting that cannot be used. On
    exam day it is only a warning, so a slip in config.toml never stops an exam.
    """
    from handlers.exam_settings import load_exam_settings
    settings = load_exam_settings(root)
    if strict and settings.errors:
        raise ExamError("correct config.toml first:\n  - " + "\n  - ".join(settings.errors))
    for message in settings.errors + settings.unknown:
        print(f"Warning: config.toml: {message}")
    return settings


def _canvas_course(root, course_id):
    from canvasapi import Canvas
    from handlers.config import ensure_api_credentials, missing_credentials_message
    api_url, token = ensure_api_credentials(root)
    if not api_url or not token:
        raise ExamError(missing_credentials_message(root))
    return Canvas(api_url, token).get_course(course_id)


def _language(cfg):
    lang = str(cfg.get('language') or '').strip().lower()
    return lang if lang in ('swedish', 'english') else 'english'


def _blocking(sitting):
    """The sitting's errors that make acting on it pointless. The .seb file's own
    checks are left out: they are what ``cqs exam seb`` fixes."""
    return [m for lv, m in sitting_problems(sitting, None) if lv == 'error']


# ---------------------------------------------------------------------------
# cqs exam seb
# ---------------------------------------------------------------------------

def _login_chain(host):
    """The addresses ``https://<host>/login`` redirects through for someone not
    logged in, as SEB sees them after clearing its cookies; None if Canvas cannot
    be reached. A step that a script takes, not a redirect, is not followed."""
    import requests
    from urllib.parse import urljoin
    url, chain = f"{host.rstrip('/')}/login", []
    try:
        with requests.Session() as session:
            for _ in range(12):
                chain.append(url)
                r = session.get(url, allow_redirects=False, timeout=15)
                location = r.headers.get('Location')
                if not (300 <= r.status_code < 400 and location):
                    break
                url = urljoin(url, location)
    except requests.RequestException:
        return None
    return chain


def _plan(sitting, root, cfg, settings, course_id, course, sync_map, chain=()):
    """The SebPlan for a sitting, with page names and the New Quizzes host from Canvas,
    and the institution's own Canvas address from Canvas's login ``chain``."""
    from handlers.seb_config import SebPlan, login_aliases
    start, quiz, receipt = sitting.start_page, sitting.quiz, sitting.receipt_page
    ids, missing = {}, []
    for role, name in (('start page', start), ('quiz', quiz), ('receipt page', receipt)):
        cid = mapped_id(sync_map, sitting.rel(name))
        if cid is None:
            missing.append(f"{role} {sitting.rel(name)}")
        ids[role] = cid
    extra_pages, extra_quizzes = [], []
    for extra in sitting.exam.also_allow:
        path = os.path.normpath(os.path.join(sitting.path, extra))
        rel = os.path.relpath(path, root).replace('\\', '/')
        kind = file_kind(path)
        cid = mapped_id(sync_map, rel)
        if kind not in ('page', 'new_quiz', 'assignment'):
            raise ExamError(f"also_allow: {extra} is not a page, assignment or New Quiz, so SEB "
                            "has no address to let through.")
        if cid is None:
            missing.append(f"also_allow {rel}")
        elif kind == 'page':
            extra_pages.append((cid, extra))
        else:
            extra_quizzes.append((cid, extra))
    if missing:
        raise ExamError("not synced yet, so Canvas has no address for them: "
                        + ", ".join(missing) + ". Sync the course first (cqs sync).")

    def slug(page_id):
        return course.get_page(page_id).url

    assignment = course.get_assignment(ids['quiz'])
    launch = (getattr(assignment, 'external_tool_tag_attributes', None) or {}).get('url') or ''
    quiz_host = urlsplit(launch).hostname or ''
    host = course._requester.original_url
    return SebPlan(
        host=host, course_id=course_id,
        start_slug=slug(ids['start page']), receipt_slug=slug(ids['receipt page']),
        quiz_id=ids['quiz'], quit_url=quit_url(host, course_id, sitting.exam.quit_token),
        extra_pages=tuple((slug(pid), name) for pid, name in extra_pages),
        extra_quizzes=tuple(extra_quizzes),
        login_hosts=settings.hosts,
        canvas_aliases=login_aliases(chain, urlsplit(host).hostname or ''),
        quiz_host=quiz_host, language=_language(cfg))


def _print_plan(plan, results):
    from handlers.seb_config import filter_rules
    print(f"\nStart page: {plan.start_url}")
    print(f"Quit link:  {plan.quit_url}")
    print("\nSEB lets through (everything else is blocked):")
    for r in filter_rules(plan):
        print(f"  {r.expression:<64} {r.why}")
    print("\nSelf-test:")
    for url, want, got, why in results:
        mark = 'ok  ' if want == got else 'FAIL'
        print(f"  {mark} {got:<5} {why:<36} {url}")


def cmd_seb(args):
    from handlers.seb_config import build_seb, filter_rules, hash_password, self_test
    given = _given_password(args)
    root = os.path.abspath(args.content_path)
    cfg, course_id = _course_setup(root)
    settings = _settings(root, strict=True)
    sitting = find_sitting(root, args.sitting)
    if sitting.exam.closed:
        raise ExamError(f'"{sitting.dir}" is closed. A closed sitting needs no .seb file.')
    blocking = _blocking(sitting)
    if blocking:
        raise ExamError(f'"{sitting.dir}" is not a complete sitting yet:\n  - '
                        + "\n  - ".join(blocking))
    if not sitting.exam.seb_file:
        raise ExamError(f"exam: seb_file is not set in {sitting.dir}/_module.yml, so there is "
                        "no file name to write.")

    course = _canvas_course(root, course_id)
    host = course._requester.original_url
    chain = _login_chain(host)
    plan = _plan(sitting, root, cfg, settings, course_id, course, load_sync_map(root), chain or ())
    results = self_test(plan)
    if not args.json:               # the panel makes tables of the data instead
        _print_plan(plan, results)
    args.data = {
        'start_url': plan.start_url, 'quit_url': plan.quit_url,
        'rules': [{'expression': r.expression, 'why': r.why} for r in filter_rules(plan)],
        'self_test': [{'url': url, 'want': want, 'got': got, 'why': why}
                      for url, want, got, why in results]}
    failed = [r for r in results if r[1] != r[2]]
    if failed:
        raise ExamError(f"{len(failed)} self-test URL(s) came out wrong, so no file was written.")
    _print_login_check(plan, chain)
    if not plan.login_hosts:
        print("\nWarning: config.toml has no [seb] login_hosts, so the institution's own login "
              "page (for example login.microsoftonline.com) is blocked. Add it:\n"
              "  [seb]\n  login_hosts = [\"login.microsoftonline.com\"]")
    if not plan.quiz_host:
        print("\nNote: Canvas gave no New Quizzes address for the quiz, so it has no rule. "
              "Embedded in Canvas, the quiz loads anyway.")

    # A sitting made before quit_password was kept has none, and gets one.
    password = sitting.exam.quit_password if given is None else given
    made_up = password is None
    if made_up:
        password = _new_quit_password(cfg, sitting)
    data = build_seb(plan, hash_password(password) if password else None)
    if not password:
        print("\nWarning: the file has no quit password, so anyone can quit SEB from its taskbar.")
    path, rel = sitting.seb_path, sitting.rel(sitting.exam.seb_file)
    unchanged = False
    if os.path.isfile(path):
        with open(path, 'rb') as f:
            unchanged = f.read() == data
        if not unchanged and not args.force:
            raise ExamError(f"{rel} exists and would change"
                            + (": its quit password is not known, so it gets a new one" if made_up
                               else "") + ". Students who have the file already keep the old one, so "
                            "change it only before they have.", force="to overwrite it")
    # The guide for the supervisor has the one in _module.yml, so the two must agree. It is
    # written after the question about --force, and before the file: it is the one that can fail.
    if password != sitting.exam.quit_password:
        _write_quit_password(sitting, password)
        if given is not None:
            print(f"\nWrote quit_password in {sitting.dir}/_module.yml, where the supervisor's guide "
                  "takes it from.")
    if unchanged:
        print(f"\n{rel} is already up to date.")
    else:
        with open(path, 'wb') as f:
            f.write(data)
        print(f"\nWrote {rel}. Students open it to start Safe Exam Browser with this exam.")
    changed = [] if args.no_link else _link_new_file(root, cfg, settings, sitting)
    linking = _pages_linking(root, sitting)
    if not args.json:               # the panel says it on the card
        if linking and (changed or not unchanged):
            _print_sync_link(linking + changed)
        elif changed:
            _print_sync_link(changed, removed=True)
        elif not linking:
            print("Send it to them" + ("." if settings.link_page is False else
                  f", or put a link to it on a page in Canvas: cqs exam link \"{sitting.dir}\""))
    _remake_guides(root, sitting)
    print("Turn on 'Detect multiple sessions' in the quiz's settings in Canvas by hand: the sync "
          "cannot.")
    return 0


def _pages_linking(root, sitting):
    from handlers.course_layout import load_layout
    from handlers.seb_link import pages_linking
    return pages_linking(root, load_layout(root), sitting.seb_path) if sitting.seb_path else []


def _given_password(args):
    """The quit password given with the command: '' for none, or None for the one in _module.yml."""
    if args.no_password:
        return ''
    if not args.password_stdin:
        return None
    password = sys.stdin.readline().strip()
    if not password:
        raise ExamError("no quit password given. Without one anyone can quit SEB from its taskbar; "
                        "pass --no-password if that is really what you want.")
    return password


def _new_quit_password(cfg, sitting):
    from handlers.exam_templates import quit_password
    code = canvas_meta(sitting.file(sitting.quiz)).get('access_code') if sitting.quiz else ''
    return quit_password(_language(cfg), unlike=code or '')


def _add_new_settings(root, sitting):
    """Give a sitting that an earlier version made what a new one has in its _module.yml: a
    quit password, unless its .seb file has one already, which nobody can read out of it, and
    the lines to fill in for the papers. Those for the examiner and the contact person only when
    config.toml lacks one of them: with all there, someone may have removed the lines."""
    from handlers.config import load_config
    from handlers.exam_settings import load_exam_settings
    from handlers.exam_templates import cover_settings, people_settings
    if sitting.exam.closed:
        return
    cfg = load_config(root)
    if sitting.exam.quit_password is None and not (sitting.seb_path and os.path.isfile(sitting.seb_path)):
        _write_quit_password(sitting, _new_quit_password(cfg, sitting))
    path, lines, nl, at, indent = _exam_block(sitting)

    def none_of(keys):
        return not any(re.match(rf"^\s+({'|'.join(keys)})\s*:", line) for line in lines)
    course = load_exam_settings(root)
    new = cover_settings(_language(cfg)) if none_of(COVER_KEYS) else []
    if none_of(PEOPLE_KEYS) and not all(getattr(course, name) for name in PEOPLE_KEYS):
        new += people_settings()
    if at is None or not new:
        return
    end = next((i for i in range(at + 1, len(lines)) if re.match(r'^(\S|\s+state\s*:)', lines[i])), len(lines))
    while not lines[end - 1].strip():
        end -= 1
    lines[end:end] = [indent + line for line in new]
    write_lines(path, lines, nl)


def _exam_block(sitting):
    """``(path, lines, line ending, index of exam:, indent of its keys)`` for the sitting's
    _module.yml. The index is None when exam: is not a line of its own."""
    from handlers.module_settings import MODULE_SETTINGS_FILE
    path = os.path.join(sitting.path, MODULE_SETTINGS_FILE)
    lines, nl = read_lines(path)
    at = next((i for i, line in enumerate(lines) if re.match(r'^exam:\s*(#.*)?$', line)), None)
    child = next((line for line in lines[(at or 0) + 1:] if line.strip() and not line.lstrip().startswith('#')), '')
    return path, lines, nl, at, ' ' * (len(child) - len(child.lstrip(' ')) or 2)


def _write_quit_password(sitting, password):
    """Write ``quit_password`` into the exam: block of the sitting's _module.yml."""
    path, lines, nl, at, indent = _exam_block(sitting)
    # In quotes unless it is like kolv42: YAML reads 0123, yes and a: b as something else.
    value = password if re.fullmatch(r'[^\W\d_]+\d+', password) else json.dumps(password, ensure_ascii=False)
    if at is None:
        raise ExamError(f"{sitting.rel(os.path.basename(path))}: write 'quit_password: {value}' under "
                        "exam: by hand, then run this again.")
    there = next((i for i in range(at + 1, len(lines)) if re.match(r'^\s+quit_password\s*:', lines[i])), None)
    line = f"{indent}quit_password: {value}   # closes SEB in an emergency; only for the exam supervisor"
    if there is not None:
        lines[there] = line
    else:
        after = next((i for i in range(at + 1, len(lines)) if re.match(r'^\s+quit_token\s*:', lines[i])), at)
        lines.insert(after + 1, line)
    write_lines(path, lines, nl)
    sitting.exam.quit_password = password


def _print_login_check(plan, chain):
    """What following Canvas's login showed: the institution's own Canvas address,
    and any step the file would block."""
    from handlers.seb_config import blocked_login_steps
    if chain is None:
        print("\nNote: Canvas's login could not be followed (no network?), so it was not "
              "checked against the filter.")
        return
    blocked = blocked_login_steps(plan, chain)
    if blocked:
        print("\nWarning: Canvas's login, followed from its /login address, passes through "
              "addresses the file blocks:")
        for step in blocked:
            print(f"  {step}")
        print("Students cannot log in until they are let through: add each host to [seb] "
              "login_hosts in config.toml and run this again.")
    else:
        print(f"\nCanvas's login: the {len(chain)} redirects from /login are let through. Steps a "
              "script takes on a\nlogin page are not seen here: try a login in SEB before the "
              "exam.")


# ---------------------------------------------------------------------------
# cqs exam link
# ---------------------------------------------------------------------------

def cmd_link(args):
    """Put a box with the download link on a page, or take it out again."""
    root = os.path.abspath(args.content_path)
    cfg, _ = _course_setup(root)
    settings = _settings(root, strict=True)
    sitting = find_sitting(root, args.sitting)
    if args.remove:
        page, changed = None, _take_out_link(root, sitting)
        linking = _pages_linking(root, sitting)
        if linking:
            print(f"{', '.join(linking)} links the file too, not with the box: remove that link by "
                  "hand.")
        elif not changed:
            print(f"No page has the box with the link to {sitting.rel(sitting.exam.seb_file) or 'its .seb file'}.")
    else:
        if sitting.exam.closed:
            raise ExamError(f'"{sitting.dir}" is closed, so no student needs its .seb file.')
        if not sitting.seb_path or not os.path.isfile(sitting.seb_path):
            raise ExamError(f"there is no .seb file to link yet. Make it first: cqs exam seb "
                            f"\"{sitting.dir}\"")
        page, changed = _put_link(root, cfg, settings, sitting)
    args.data = {'page': page, 'pages': changed}
    if changed and not args.json:
        _print_sync_link(changed, removed=args.remove)
    _remake_guides(root, sitting)
    return 0


def _put_link(root, cfg, settings, sitting):
    """Put the box with the download link on the page that [exam] link_page says, and take it out
    of every other. ``(page, [the pages that changed])``. ExamError, and nothing has changed, when
    there is no page for it."""
    from handlers import seb_link
    from handlers.course_layout import load_layout
    page, why = seb_link.link_page(root, load_layout(root), settings.link_page)
    if page is None:
        path = seb_link.link_from(os.path.join(root, 'x.qmd'), sitting.seb_path)
        raise ExamError(
            f"the download link has no page to go on: {why}. "
            + ("Remove that line, or name a page there." if settings.link_page is False else
               "Name a page as link_page under [exam] in config.toml, one outside the sitting "
               "that students reach in an ordinary browser. Or put the link on such a page "
               f"yourself; on a page directly in the course folder: "
               f"[{seb_link.LINK_TEXT[_language(cfg)]}]({path})"))
    file = os.path.join(root, page)
    result = seb_link.put_box(file, sitting.dir, seb_link.box_lines(
        _language(cfg), sitting.dir, sitting.name, seb_link.link_from(file, sitting.seb_path)))
    if result == 'unchanged':
        print(f"{page} ({why}) has the download link already.")
    else:
        print(("Put a box with the download link at the top of" if result == 'added' else
               "Updated the download box in") + f" {page} ({why}).")
    return page, ([] if result == 'unchanged' else [page]) + _take_out_link(root, sitting, but=page)


def _take_out_link(root, sitting, but=None):
    """Take the box with the download link out of every page, or every page but one. The pages
    that changed."""
    from handlers import seb_link
    from handlers.course_layout import load_layout
    changed = [page for page in seb_link.pages_with_box(root, load_layout(root), sitting.dir)
               if page != but and seb_link.remove_box(os.path.join(root, page), sitting.dir)]
    for page in changed:
        print(f"Took the download link out of {page}.")
    return changed


def _link_new_file(root, cfg, settings, sitting):
    """The link that cqs exam seb puts in the course with the file. The pages that changed. The file
    is made whether there is a page for the link or not."""
    if settings.link_page is False:             # handed out some other way
        return _take_out_link(root, sitting)
    try:
        return _put_link(root, cfg, settings, sitting)[1]
    except ExamError as e:
        print(f"Note: {e}")
        return []


def _print_sync_link(pages, removed=False):
    print(f"\nSync {' and '.join(dict.fromkeys(pages))} now" + (
        ". Until then Canvas still shows the link." if removed else
        ": the file is uploaded with the page that links it. Students download it in an\n"
        "ordinary browser, before SEB starts."))


# ---------------------------------------------------------------------------
# cqs exam guides
# ---------------------------------------------------------------------------

def _remake_guides(root, sitting):
    """Make the papers to hand out again after a command that changes what they say. If one cannot
    be made the command has still done its work, so it is only a note."""
    from handlers.exam_guides import make_guides, read_course
    if sitting.exam.closed:
        return
    try:
        made = make_guides(read_course(root), sitting)
    except ExamError as e:
        print(f"\nNot every paper to hand out was made: {e}")
        return
    for path in made:
        print(f"Made {sitting.rel(os.path.basename(path))}.")


def cmd_guides(args):
    from handlers import exam_guides as g
    from handlers.exam_word import form_path, has_form, word_state
    root = os.path.abspath(args.content_path)
    sitting = find_sitting(root, args.sitting)
    _add_new_settings(root, sitting)
    course = g.read_course(root)
    if 'word' in (args.view, args.edit) and not has_form(course):
        raise ExamError("the course has no form for a cover sheet in Word. Put your school's Word file in "
                        f"the course as {g.shown_path(course, form_path(course))}, and write {{{{exam.date}}}} "
                        "in it where the day goes. The user guide lists the rest.")
    if args.edit == 'word':
        args.data = {'path': form_path(course)}
        print(form_path(course))
        g.open_file(form_path(course))
        return 0
    if args.edit or args.template:
        path = (g.edit_text(course, sitting, args.edit) if args.edit else
                g.make_template(course, sitting, args.template, args.force))
        args.data = {'path': path}
        print(path)
        if args.template:
            print("Every sitting without a text of its own uses it from now on, and so does this one.")
        return 0
    kinds = (args.view,) if args.view else g.papers(course)
    made = g.make_guides(course, sitting, kinds, args.force and args.view == 'word')
    word = word_state(course, sitting) if 'word' in kinds else None
    for which in kinds:
        path = g.paper_path(course, sitting, which)
        name = sitting.rel(os.path.basename(path))
        if path in made:
            print(f"Made {name}.")
        elif which == 'word' and word['edited']:
            print(f"Changed by hand, so left as it is: {name}" + ('' if word['current'] else
                  "\n  The exam has changed since. To fill in the form again, without your changes: "
                  f"cqs exam guides \"{sitting.dir}\" --view word --force"))
        else:
            print(f"Up to date: {name}")
        if args.view:
            g.open_file(path)
    for which in kinds:
        if which == 'word' and word['edited']:
            continue                            # what was empty may be written by hand now
        blanks = g.filled(course, sitting, which).blanks
        if blanks:
            print(f"Dotted lines on the {g.LABELS[which][0].lower()}{g.LABELS[which][1:]}: {', '.join(blanks)}. "
                  f'Fill them in with cqs exam settings "{sitting.dir}", or by hand.')
    return 0


# ---------------------------------------------------------------------------
# cqs exam new
# ---------------------------------------------------------------------------

_DATE_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')
# Settings a new sitting never takes from an earlier one. Students know the earlier
# access code, so the new sitting gets its own.
_NOT_COPIED = ('title', 'unlock_at', 'lock_at', 'due_at', 'published', 'completion_requirement',
               'access_code')


def _time(value, what):
    from handlers.exam_settings import clock
    if value is not None and not clock(value):
        raise ExamError(f"{what}: expected a time such as 08:00, got {value!r}")
    return clock(value) or None


def _time_of(stamp):
    m = re.search(r'[T ](\d{2}:\d{2})', str(stamp or ''))
    return m.group(1) if m else None


def _safe_file_part(text):
    import unicodedata
    text = unicodedata.normalize('NFKD', text).encode('ascii', 'ignore').decode()
    return re.sub(r'[^A-Za-z0-9._-]+', '-', text).strip('-.') or 'exam'


def _quiz_text(language, meta, body):
    import yaml
    from handlers.exam_templates import ACCESS_CODE_NOTE, QUIZ_HEADER
    block = yaml.safe_dump({'canvas': meta}, sort_keys=False, allow_unicode=True,
                           default_flow_style=False, width=4096)   # instructions on one line
    # Dates quoted, as authors write them: unquoted they read as text anyway, but
    # look like something YAML might turn into a date.
    block = re.sub(r'^(\s*\w+_at: )([^\'"\n]+)$', r'\1"\2"', block, flags=re.M)
    block = re.sub(r"^(\s*access_code: [^'\n]+)$", rf'\1   # {ACCESS_CODE_NOTE[language]}', block, flags=re.M)
    return f"---\n{QUIZ_HEADER[language]}{block}---\n" + (body if body else "")


def cmd_new(args):
    from handlers import exam_templates as t
    from handlers.config import load_config
    from handlers.course_layout import MODULES_FILE, append_modules_line, write_order
    root = os.path.abspath(args.content_path)
    if not os.path.isfile(os.path.join(root, MODULES_FILE)):
        raise ExamError(f"exam sittings need the course to use order files ({MODULES_FILE}): "
                        "closing a sitting lists its quiz there. Convert with: cqs migrate")
    cfg = load_config(root)
    settings = _settings(root, strict=True)
    language = _language(cfg)

    name = args.name.strip()
    if args.date:
        if not _DATE_RE.match(args.date):
            raise ExamError(f"--date: expected YYYY-MM-DD, got {args.date!r}")
        if args.date not in name:
            name = f"{name} {args.date}"
    # Beyond what Windows forbids: the address of a link ends at a # or a ).
    if not name or re.search(r'[\\/:*?"<>|#()\[\]]', name) or name.startswith(('.', '_')):
        raise ExamError(f'"{name}" cannot be a folder name here. Leave out \\ / : * ? " < > | # ( ) [ ], '
                        "and start with a letter or a digit.")
    folder = os.path.join(root, name)
    if os.path.exists(folder):
        raise ExamError(f'"{name}" already exists.')

    earlier, earlier_meta, body = None, {}, ''
    if args.from_sitting:
        earlier = find_sitting(root, args.from_sitting)
        if not earlier.quiz or not earlier.quiz.lower().endswith('.qmd'):
            raise ExamError(f'--from: "{earlier.dir}" has no .qmd quiz to copy settings from.')
        import frontmatter
        post = frontmatter.load(earlier.file(earlier.quiz))
        earlier_meta = dict((post.metadata or {}).get('canvas') or {})
        if args.with_questions:
            body = post.content.strip() + "\n"
    elif args.with_questions:
        raise ExamError("--with-questions needs --from: the sitting to copy the questions from.")

    # The command's own option, then the sitting copied from, then config.toml.
    start = _time(args.start, '--start') or _time_of(earlier_meta.get('unlock_at')) \
        or _time(settings.start, '[exam] start')
    end = _time(args.end, '--end') or _time_of(earlier_meta.get('lock_at')) \
        or _time(settings.end, '[exam] end')

    meta = {'type': 'new_quiz', 'title': name, 'published': False}
    for key, value in earlier_meta.items():
        if key not in _NOT_COPIED and key not in meta:
            meta[key] = value
    meta.setdefault('allowed_attempts', 1)
    # The writing time is the window, unless the sitting copied from had its own
    # and no new times were given.
    if args.time_limit is not None:
        if args.time_limit <= 0:
            raise ExamError("--time-limit: expected the writing time in minutes, such as 240.")
        meta['time_limit'] = args.time_limit * 60
    if start and end and ('time_limit' not in meta or args.start or args.end or args.time_limit):
        sh, sm = map(int, start.split(':'))
        eh, em = map(int, end.split(':'))
        minutes = (eh * 60 + em) - (sh * 60 + sm)
        if minutes <= 0:
            raise ExamError(f"the exam ends ({end}) before it starts ({start}).")
        if args.time_limit is None:
            meta['time_limit'] = minutes * 60
        elif args.time_limit > minutes:
            raise ExamError(f"the writing time ({args.time_limit} min) is longer than the exam, "
                            f"{start} to {end} ({minutes} min).")
    if args.date and start:
        meta['unlock_at'] = f"{args.date}T{start}"
    if args.date and end:
        meta['lock_at'] = f"{args.date}T{end}"
    earlier_code, wants_code = earlier_meta.get('access_code'), args.access_code
    if wants_code is None:
        wants_code = earlier_code or settings.access_code
    if wants_code:
        meta['access_code'] = t.access_code(language, unlike=earlier_code)
    elif settings.access_code:
        meta['access_code'] = ''            # chosen for this sitting, so cqs check says nothing
    for key in ('ip_filter', 'calculator_type'):
        value = getattr(settings, key)
        if value and key not in meta:
            meta[key] = value
    meta.setdefault('result_view', {'restricted': True})
    meta.setdefault('instructions', t.QUIZ_INSTRUCTIONS[language])
    kind = args.kind or ('re-exam' if earlier else 'exam')
    if kind == 'dry-run':
        meta['points'] = 0
    elif earlier and earlier.exam.kind == 'dry-run' and not meta.get('points'):
        meta.pop('points', None)            # a real exam is worth something: cqs check asks for it
    meta['completion_requirement'] = 'must_submit'

    start_file, quiz_file, receipt_file = t.FILE_NAMES[language]
    prefix = str(settings.file_prefix or cfg.get('course_code') or 'exam')
    seb_file = f"{_safe_file_part(prefix)}-{_safe_file_part(name)}.seb"
    word = t.control_word(language)
    password = t.quit_password(language, unlike=meta.get('access_code') or '')
    computers = args.computers or (earlier and earlier.exam.computers) or settings.computers

    os.makedirs(folder)
    files = {
        start_file: t.start_page(language, name, quiz_file, receipt_file),
        quiz_file: _quiz_text(language, meta, body),
        receipt_file: t.receipt_page(language, name, word),
        '_module.yml': t.module_settings(language, kind, t.quit_token(), password, seb_file, computers,
                                         earlier.exam if earlier else None),
    }
    for file_name, text in files.items():
        with open(os.path.join(folder, file_name), 'w', encoding='utf-8', newline='\n') as f:
            f.write(text)
    import shutil
    shutil.copyfile(t.HOME_ICON_SOURCE, os.path.join(folder, t.HOME_ICON))
    write_order(root, name, [start_file, quiz_file, receipt_file])
    append_modules_line(root, name)
    own_texts = []
    if earlier:
        from handlers.exam_guides import copy_own_texts, read_course
        own_texts = copy_own_texts(read_course(root), earlier, folder)

    print(f'Wrote "{name}/", {"an" if kind == "exam" else "a"} {kind} sitting:')
    print(f"  {start_file:<16} the start page, which SEB opens first")
    print(f"  {quiz_file:<16} the quiz" + (", with the questions copied" if body else
                                           ": write the questions here")
          + (f". Access code: {meta['access_code']} (for the exam supervisor)"
             if meta.get('access_code') else ""))
    print(f"  {receipt_file:<16} the receipt page. Control word: {word} (for the exam supervisor)")
    print(f"  {'_module.yml':<16} sequential order and the exam: block. Quit password: {password} (for "
          "the exam supervisor)")
    print(f"  {t.HOME_ICON}  SEB's home button, shown on the start page and in the quiz")
    for text in own_texts:
        print(f'  {text}  the text of a guide, copied from "{earlier.dir}"')
    print(f"and listed it last in {MODULES_FILE}.")
    _remake_guides(root, find_sitting(root, name))
    args.data = {'dir': name, 'quiz': f'{name}/{quiz_file}'}
    missing = [k for k in ('unlock_at', 'lock_at', 'time_limit') if k not in meta]
    if missing:
        print(f"\nThe quiz has no {', '.join(missing)} yet: give --date, --start and --end, or "
              f"set them in {quiz_file}.")
    if 'ip_filter' not in meta:
        print(f"No ip_filter: set one in {quiz_file}, or [exam] ip_filter in config.toml for "
              f"every sitting.")
    if 'access_code' not in meta and args.access_code is None and settings.access_code is None:
        print(f"No access code: set access_code in {quiz_file}, or [exam] access_code = true in "
              "config.toml for\na random one in every new sitting.")
    print("\nNext:\n"
          f"  1. Write the questions, then: cqs check\n"
          f"  2. Sync. Everything is unpublished, so students see nothing yet.\n"
          f"  3. cqs exam seb \"{name}\"   writes the Safe Exam Browser file, for the students\n"
          f"  4. Hand out the .seb file, the guides and the cover sheet. cqs exam guides makes the PDFs "
          "again\n     after a change\n"
          f"  5. On exam day: cqs exam open \"{name}\"; afterwards: cqs exam close \"{name}\"")
    return 0


# ---------------------------------------------------------------------------
# cqs exam settings / defaults
# ---------------------------------------------------------------------------

def _given(args, names):
    """The settings given as options: name -> text."""
    return {name: getattr(args, name) for name in names if getattr(args, name) is not None}


def _print_settings(fields, example):
    for f in fields:
        print(f"  --{f.name.replace('_', '-'):<16} {f.label.partition(',')[0]:<40} "
              f"{f.value or (f'({f.hint})' if f.hint else '-')}")
    print(f"\nChange one with its option: {example}")


def cmd_settings(args):
    from handlers.exam_forms import SITTING, change_sitting, sitting_form
    from handlers.exam_guides import read_course
    root = os.path.abspath(args.content_path)
    sitting = find_sitting(root, args.sitting)
    if sitting.exam.closed:
        raise ExamError(f'"{sitting.dir}" is closed, so its settings are not used any more.')
    course, given = read_course(root), _given(args, SITTING)
    if not given:
        print(f"{sitting.dir}:")
        _print_settings(sitting_form(course, sitting, COVER_KEYS), f'cqs exam settings "{sitting.dir}" --room "A1"')
        return 0
    changed = change_sitting(course, sitting, given)
    args.data = {'files': changed}
    print(f"Changed {' and '.join(changed)}." if changed else "It is like that already: nothing was changed.")
    if sitting.rel(sitting.quiz) in changed:
        print(f'Sync the quiz too, so that Canvas has the new hours: cqs sync "{sitting.rel(sitting.quiz)}"')
    if changed and not args.json:               # the panel makes them afterwards
        _remake_guides(root, find_sitting(root, sitting.dir))
    return 0


def cmd_defaults(args):
    from handlers.exam_forms import DEFAULTS, change_defaults, defaults_form
    from handlers.exam_guides import read_course
    from handlers.exam_sitting import find_sittings
    root = os.path.abspath(args.content_path)
    course, given = read_course(root), _given(args, DEFAULTS)
    if not given:
        print("[exam] in config.toml:")
        _print_settings(defaults_form(course), 'cqs exam defaults --examiner "Anna Berg"')
        return 0
    changed = change_defaults(course, given)
    args.data = {'files': ['config.toml'] if changed else []}
    print("Changed config.toml." if changed else "It is like that already: nothing was changed.")
    if changed and not args.json:
        for sitting in find_sittings(root):
            _remake_guides(root, sitting)
    return 0


# ---------------------------------------------------------------------------
# cqs exam open / close
# ---------------------------------------------------------------------------

def _open_sitting(root, ref):
    sitting = find_sitting(root, ref)
    if sitting.exam.closed:
        raise ExamError(f'"{sitting.dir}" is closed already.')
    if not sitting.is_module:
        raise ExamError(f'"{sitting.dir}" is not listed in _modules.yml as a module.')
    return sitting


def _find_module(course, sitting):
    name = sitting.name.strip().lower()
    hits = [m for m in course.get_modules() if str(m.name).strip().lower() == name]
    if len(hits) > 1:
        raise ExamError(f'{len(hits)} modules in Canvas are called "{sitting.name}". Rename or '
                        "delete the extra ones first.")
    return hits[0] if hits else None


def _print_for_supervisor(sitting, unsynced):
    """The codes in the supervisor's guide. On exam day this is where the teacher looks."""
    from handlers.exam_templates import read_control_word
    code = canvas_meta(sitting.file(sitting.quiz)).get('access_code')
    with open(sitting.file(sitting.receipt_page), 'r', encoding='utf-8') as f:
        word = read_control_word(f.read())
    password = sitting.exam.quit_password
    if code or word or password:
        print("\nFor the exam supervisor, and in their guide:")
    if code:
        print(f"  Access code:   {code}\n    Write it on the board when the exam starts, and erase it "
              "when everyone is in. A student who has to\n    start SEB again may be asked for it again.")
    if word:
        print(f"  Control word:  {word}\n    The receipt page shows it once a student has submitted.")
    if password:
        print(f"  Quit password: {password}\n    Closes SEB in an emergency.")
    if unsynced:
        print(f"\nWarning: changed since the last sync: {', '.join(unsynced)}. Canvas still has the "
              "earlier\nversion, so sync now. The codes above are the ones in the files.")


def cmd_open(args):
    from handlers.exam_sitting import seb_uploaded
    from handlers.exam_status import page_addresses
    from handlers.module_structure import _local_changed, write_published_synced
    root = os.path.abspath(args.content_path)
    _, course_id = _course_setup(root)
    _settings(root)
    sitting = _open_sitting(root, args.sitting)
    sync_map = load_sync_map(root)
    problems, blocking = sitting_problems(sitting, sync_map), _blocking(sitting)
    if blocking:
        raise ExamError(f'"{sitting.dir}" is not ready:\n  - ' + "\n  - ".join(blocking))
    if mapped_id(sync_map, sitting.rel(sitting.quiz)) is None:
        raise ExamError(f'"{sitting.dir}" has not been synced yet. Sync first.')
    seb = sitting.rel(sitting.exam.seb_file)
    linking = _pages_linking(root, sitting)
    if not args.force:
        if not seb:
            raise ExamError(f"exam: seb_file is not set in {sitting.dir}/_module.yml, so students "
                            "have no file to start SEB with.", force="to open anyway")
        if not os.path.isfile(sitting.seb_path):
            raise ExamError(f"{seb} does not exist, so students have no file to start SEB with. "
                            f"Make it first: cqs exam seb \"{sitting.dir}\"", force="to open without it")
        wrong = [m for lv, m in problems if lv == 'error']      # the rest are about the file
        if wrong:
            raise ExamError(f'"{sitting.dir}" is not ready:\n  - ' + "\n  - ".join(wrong),
                            force="to open anyway")
        if linking and not seb_uploaded(sitting, sync_map):
            raise ExamError(f"{seb} is not in Canvas yet, or has changed since it was uploaded, "
                            "so students would download an old file or none. Sync first.",
                            force="to open anyway")
    for level, message in problems:
        print(f"Warning: {message}")
    items = (sitting.start_page, sitting.quiz, sitting.receipt_page)
    unsynced = [n for n in items if _local_changed(root, sitting.rel(n), sync_map.get(sitting.rel(n)))]

    course = _canvas_course(root, course_id)
    module = _find_module(course, sitting)
    if module is None:
        raise ExamError(f'Canvas has no module called "{sitting.name}". Sync first.')
    blocked = pages_blocked(sitting, sync_map, page_addresses(course))
    if blocked and not args.force:
        raise ExamError(f"SEB would block {' and '.join(blocked)}: {seb} has another address for "
                        f"{'it' if len(blocked) == 1 else 'them'}, or none. A page gets its address in Canvas "
                        "from its title, and a new one with a new title. Make the file again, and give "
                        f"students the new one: cqs exam seb \"{sitting.dir}\"", force="to open anyway")
    done = []
    if not getattr(module, 'published', False):
        module.edit(module={'published': True})
        done.append(f'module "{module.name}"')
    for item in module.get_module_items():
        if not getattr(item, 'published', False):
            item.edit(module_item={'published': True})
            done.append(f'"{item.title}"')
    # Canvas already has these published, so a file that was in sync stays in sync:
    # otherwise the next sync, perhaps during the exam, would send all three again.
    for name in items:
        why = write_published_synced(root, sitting.rel(name), True)
        if why:
            print(f"Warning: {sitting.rel(name)} still says unpublished: {why}")
    print(f'Published {", ".join(done)}.' if done else f'"{sitting.dir}" was published already.')
    print("The files say published: true now, so the next sync keeps it that way.")
    print("\nCheck in Canvas that 'Detect multiple sessions' is on in the quiz's settings: the "
          "sync cannot set it.\nThe receipt page shows as locked in Student View until the quiz "
          "is submitted.")
    if seb and not linking:
        print(f"\nNo page in Canvas links {seb}: make sure every student has the file.")
    _print_for_supervisor(sitting, unsynced)
    return 0


def _drop_requirement(path):
    """Remove ``canvas.completion_requirement`` from a quiz file. True if it had one."""
    import json
    if path.lower().endswith('.json'):
        with open(path, 'r', encoding='utf-8') as f:
            data = json.load(f)
        if 'completion_requirement' not in (data.get('canvas') or {}):
            return False
        del data['canvas']['completion_requirement']
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=4, ensure_ascii=False)
            f.write('\n')
        return True
    lines, nl = read_lines(path)
    if lines[0].strip() != '---':
        return False
    end = next((i for i in range(1, len(lines)) if lines[i].strip() in ('---', '...')), len(lines))
    for i in range(1, end):
        m = re.match(r'^(\s+)completion_requirement\s*:', lines[i])
        if not m:
            continue
        indent, j = len(m.group(1)), i + 1
        while j < end and lines[j].strip() and len(lines[j]) - len(lines[j].lstrip(' ')) > indent:
            j += 1
        del lines[i:j]
        write_lines(path, lines, nl)
        return True
    return False


def _mark_closed(path):
    """Set ``exam: state: closed`` in a sitting's _module.yml, keeping every other line.

    False if the file has neither a ``state: open`` line nor an ``exam:`` block
    to add one to.
    """
    lines, nl = read_lines(path)
    for i, line in enumerate(lines):
        m = re.match(r'^(\s+state:\s*)(["\']?)open\2(.*)$', line)
        if m:
            lines[i] = m.group(1) + m.group(2) + 'closed' + m.group(2) + m.group(3)
            break
    else:
        at = next((i for i, line in enumerate(lines) if re.match(r'^exam:\s*(#.*)?$', line)), None)
        if at is None:
            return False
        child = next((line for line in lines[at + 1:] if line.strip() and not line.lstrip().startswith('#')), '')
        indent = len(child) - len(child.lstrip(' ')) or 2
        lines.insert(at + 1, ' ' * indent + 'state: closed')
    write_lines(path, lines, nl)
    return True


def _exam_over(root, sitting, force):
    """Refuse to close a sitting whose quiz is still open, unless forced."""
    from datetime import datetime, timezone
    from handlers.dates import DateError
    from handlers.exam_sitting import quiz_time
    try:
        ends = quiz_time(sitting, 'lock_at')
    except DateError as e:
        raise ExamError(f"the quiz's {e}")
    if force:
        return
    if ends is None:
        raise ExamError("the quiz has no lock_at, so it cannot be told whether the exam is over.",
                        force="to close it anyway")
    if datetime.now(timezone.utc) < ends:
        lock = canvas_meta(sitting.file(sitting.quiz)).get('lock_at')
        raise ExamError(f"the quiz is open until {lock}. Close the sitting after that, unless it is "
                        "really over (students with extra time keep their own dates).",
                        force="to close it now")


def _ask(args, sitting, plan, word, doing):
    """Show what will be deleted, and ask. None to go ahead, else the exit code to leave with."""
    args.data = {'plan': '\n'.join(plan)}
    if not args.json:               # the panel has shown it, and asked
        print(f'{doing} "{sitting.dir}":\n')
        print('\n'.join(plan))
    if args.dry_run:
        print("\nNothing was changed (--dry-run).")
        return 0
    if args.yes:
        return None
    if not sys.stdin.isatty():
        raise ExamError("this deletes in Canvas, so it asks first. Run it in a terminal, or pass --yes.")
    if input(f'\nType "{word}" to go ahead: ').strip().lower() == word:
        return None
    print("Nothing was changed.")
    return 1


def cmd_close(args):
    from canvasapi.exceptions import ResourceDoesNotExist
    from handlers.drift_detector import forget_synced_file
    from handlers.course_layout import MODULES_FILE, replace_modules_line
    from handlers.module_settings import MODULE_SETTINGS_FILE
    root = os.path.abspath(args.content_path)
    _, course_id = _course_setup(root)
    _settings(root)
    sitting = _open_sitting(root, args.sitting)
    quiz, start, receipt = sitting.quiz, sitting.start_page, sitting.receipt_page
    if not quiz:
        raise ExamError(f'"{sitting.dir}" has no single New Quiz to keep.')
    _exam_over(root, sitting, args.force)
    sync_map = load_sync_map(root)
    pages = [(name, mapped_id(sync_map, sitting.rel(name)))
             for name in dict.fromkeys(n for n in (start, receipt) if n and n != quiz)]
    from handlers import seb_link
    from handlers.course_layout import load_layout
    boxed = seb_link.pages_with_box(root, load_layout(root), sitting.dir)

    plan = ['In Canvas:',
            f'  - delete the module "{sitting.name}". The quiz stays, outside any module, with '
            'every attempt, log and grade.']
    plan += [f"  - delete the page {sitting.rel(name)}"
             + ("" if pid is not None else " (never synced: nothing to delete)") for name, pid in pages]
    plan += ["Locally:",
             f'  - {MODULES_FILE}: "- {sitting.dir}" becomes "- {sitting.rel(quiz)}", so the quiz '
             "stays synced, outside any module",
             "  - the pages are forgotten in the sync map; their files stay in the folder as the "
             "record of the sitting",
             f"  - {quiz} loses its completion_requirement, and {MODULE_SETTINGS_FILE} says "
             "state: closed"]
    plan += [f"  - {rel}: the box with the download link to {sitting.exam.seb_file} is taken out"
             for rel in boxed]
    stop = _ask(args, sitting, plan, 'close', 'Closing')
    if stop is not None:
        return stop

    course = _canvas_course(root, course_id)
    module = _find_module(course, sitting)
    if module is not None:
        module.delete()
        print(f'Deleted the module "{module.name}".')
    else:
        print(f'Canvas has no module "{sitting.name}" (deleted already).')
    for name, pid in pages:
        if pid is None:
            continue
        try:
            course.get_page(pid).delete()
            print(f"Deleted the page {sitting.rel(name)}.")
        except ResourceDoesNotExist:
            print(f"The page {sitting.rel(name)} was gone from Canvas already.")

    if not replace_modules_line(root, sitting.dir, sitting.rel(quiz)):
        print(f"Warning: {MODULES_FILE} has no line for {sitting.dir}; add '- {sitting.rel(quiz)}' "
              "to keep the quiz synced.")
    for name, _ in pages:
        forget_synced_file(root, sitting.rel(name))
    _drop_requirement(sitting.file(quiz))
    if not _mark_closed(os.path.join(sitting.path, MODULE_SETTINGS_FILE)):
        print(f"Warning: write 'state: closed' under exam: in {sitting.rel(MODULE_SETTINGS_FILE)} "
              "by hand, so the folder is known as a closed sitting.")
    unboxed = [rel for rel in boxed if seb_link.remove_box(os.path.join(root, rel), sitting.dir)]
    for rel in unboxed:
        print(f"Took the download box out of {rel}.")
    linking = (seb_link.pages_linking(root, load_layout(root), sitting.seb_path)
               if sitting.seb_path else [])
    print(f'\n"{sitting.dir}" is closed.')
    if linking:
        print(f"\nRemove the link to {sitting.rel(sitting.exam.seb_file)} from "
              f"{', '.join(linking)} by hand, so no student starts SEB with it again; cqs check "
              "points it out.")
    if unboxed or linking:
        print(f"Then sync. Until you do, Canvas still shows the download link. The sync also "
              f"deletes\n{sitting.exam.seb_file} from Canvas's files once no page links it.")
    elif sitting.seb_path and os.path.isfile(sitting.seb_path):
        print(f"\nNo page linked {sitting.exam.seb_file}: take it away from where students got it, so "
              "no one\nstarts SEB with it again.")
    print("\nBefore releasing the results, open every attempt's log in Canvas (the quiz's "
          "Moderate page, View log).\nCanvas does not check that the quiz was taken in SEB: a "
          "session in another browser than SEB\nmeans it was opened outside it, and a second "
          "session needs a restart noted by the supervisor at\nthe same time. Save the logs you "
          "follow up (PDF or screenshot): Canvas keeps them only for a while.")
    print("\nThen release the results through the quiz's result_view and a sync.")
    return 0


# ---------------------------------------------------------------------------
# cqs exam delete
# ---------------------------------------------------------------------------

_BIN = {'win32': 'Recycle Bin', 'darwin': 'Trash'}.get(sys.platform, 'trash')


def _and(names):
    return ' and '.join(names)


def cmd_delete(args):
    from handlers import exam_delete, seb_link
    from handlers.config import get_api_credentials, get_course_id
    from handlers.connection import connect_course
    from handlers.course_layout import MODULES_FILE, is_ordered, load_layout, unlist_folder
    from handlers.drift_detector import forget_synced_dir
    root = os.path.abspath(args.content_path)
    course_id = get_course_id(root)             # also picks the sync map to read
    sitting = find_sitting(root, args.sitting)
    if args.sitting.strip().strip('/\\').lower() not in (sitting.dir.lower(), sitting.name.lower()):
        raise ExamError(f'"{args.sitting}" is only the start of "{sitting.dir}". Deleting takes the whole name.')
    claims = exam_delete.mapped(sitting, load_sync_map(root))
    elsewhere = _and(exam_delete.other_courses(root, sitting))
    if elsewhere and not claims:
        raise ExamError(f'"{sitting.dir}" is not in this course in Canvas, but in {elsewhere}. To delete it there, '
                        "set course_id in config.toml to that course.")

    module, things = None, []
    if claims:
        course, problems = connect_course(root, *get_api_credentials(root), course_id)
        if course is None:
            raise ExamError(' '.join(f"{p['message']} {p['action']}" for p in problems))
        module = None if sitting.exam.closed else _find_module(course, sitting)
        things = exam_delete.in_canvas(course, claims)
        if not (args.force and sitting.exam.kind == 'dry-run'):
            exam_delete.refuse_if_used(sitting, things)
    # The Exams panel moves the folder to the Recycle Bin. In a terminal it stays.
    if args.json and not elsewhere:
        exam_delete.refuse_if_open(sitting.path)

    plan = ["In Canvas, this is deleted:"] if module or things else ["In Canvas there is nothing of it to delete."]
    if module:
        plan.append(f'  - the module "{module.name}"')
    plan += [f'  - {t}' + (f", with the attempts or grades of {t.whose}" if t.whose else
                           ", which no student has submitted" if t.graded else "") for t in things]
    if module:
        plan += [f'"{title}" is in the module too, but is not the exam\'s: it stays in Canvas, outside any module.'
                 for title in exam_delete.others_in(module, things)]
    layout, boxed = load_layout(root), []
    if elsewhere:
        plan += ["", f"On your computer nothing changes, since the exam is in {elsewhere} too. To delete it there as "
                 "well, set course_id in config.toml to that course and do this again."]
    else:
        boxed = seb_link.pages_with_box(root, layout, sitting.dir)
        files = sum(len(names) for _, _, names in os.walk(sitting.path))
        plan += ["", "On your computer:", f'  - the folder "{sitting.dir}" ' + (
            f"goes to the {_BIN}, with the {files} files in it" if args.json else
            "stays: delete it yourself afterwards")]
        if is_ordered(root) and (layout.module(sitting.dir) or
                                 any(rel.startswith(sitting.dir + '/') for rel in layout.root_items)):
            plan.append(f"  - {MODULES_FILE} no longer lists the exam")
        plan += [f"  - {rel}: the box with the download link is taken out" +
                 (", and the page is synced as it is in your folder" if args.json else "") for rel in boxed]
        plan += [f"  - {rel} uses a file in the folder: take that out yourself"
                 for rel in exam_delete.used_by(root, layout, sitting) if rel not in boxed]
    stop = _ask(args, sitting, plan, 'delete', 'Deleting')
    if stop is not None:
        return stop

    exam_delete.delete(root, module, things)
    forget_synced_dir(root, sitting.dir)        # what others use too, and what is only in a module
    if elsewhere:
        print(f'\n"{sitting.dir}" is deleted in this course. It is still in {elsewhere}, so the folder and its line '
              f"in {MODULES_FILE} stay, and a sync of the whole course makes it here again.")
        return 0
    unlist_folder(root, sitting.dir)
    for rel in boxed:
        seb_link.remove_box(os.path.join(root, rel), sitting.dir)
    left = exam_delete.used_by(root, load_layout(root), sitting)
    # What is left for the panel to do, and to say.
    args.data.update(folder=sitting.dir, bin=_BIN, pages=boxed, used_by=left)
    print(f'\n"{sitting.dir}" is deleted.')
    if boxed:
        print(f"Sync {_and(boxed)}: until then, Canvas still shows the download link.")
    if left:
        print(f"{_and(left)}: take out what uses a file in the exam's folder.")
    print("The folder is still on your computer. " + (
        "Delete it yourself if you do not want to keep it." if is_ordered(root) else
        "Delete it yourself before you sync, or the sync makes the exam again."))
    return 0


# ---------------------------------------------------------------------------
# cqs exam status, and --json for the Exams panel
# ---------------------------------------------------------------------------

_COMMAND_FOR = {'sync': 'cqs sync', 'sync_pages': 'cqs sync', 'sync_course': 'cqs sync',
                'sync_quiz': 'cqs sync "{quiz}"', 'seb': 'cqs exam seb "{dir}"',
                'open': 'cqs exam open "{dir}"', 'close': 'cqs exam close "{dir}"'}


def cmd_status(args):
    from handlers.config import get_api_credentials, get_course_id
    from handlers.connection import connect_course
    from handlers.exam_status import exam_status
    from validate_content import ERROR, validate_exams
    root = os.path.abspath(args.content_path)
    course, problems = None, []
    if not args.offline:
        course, problems = connect_course(root, *get_api_credentials(root), get_course_id(root))
    findings = [{'level': 'error' if issue.level == ERROR else 'warning', 'message': issue.message,
                 'file': course_relative(root, report.path)}
                for report in validate_exams(root) for issue in report.issues]
    status = exam_status(root, course, problems, findings)
    args.data = {'status': status}

    for p in status['problems'] + status['elsewhere']:
        print(f"{p['level'].capitalize()}: {p.get('file', '') + ': ' if p.get('file') else ''}"
              f"{p['message']} {p.get('action', '')}".rstrip())
    if not course:
        print("Canvas was not asked: this is what the files say.\n")
    if not status['sittings']:
        print("This course has no exam sitting. Make one with: cqs exam new")
    for d in status['sittings']:
        print(f"{d['name']}  ({d['kind']}{', ' + d['when'] if d['when'] else ''})")
        print(f"  {d['state_text']}. {d['hint']}")
        if d['next'] in _COMMAND_FOR:
            print(f"  Next: {_COMMAND_FOR[d['next']].format(**d)}")
        if d['make_guides']:
            print("  The papers to hand out are not made, or something they say has changed: "
                  f"cqs exam guides \"{d['dir']}\"")
        for text in d['canvas_problems']:
            print(f"  ERROR {text}")
        for p in d['problems']:
            print(f"  {p['level'].upper():<7} {p['file']}: {p['message']}")
    return 0


def _run(args):
    from handlers.config import config_error
    why = config_error(args.content_path)
    if why:
        raise ExamError(why)
    return args.func(args)


def _run_json(args):
    """Run a command for the Exams panel. One line on stdout says how it went:

    success, error (why not), force (what --force would do about it, or None),
    field (the setting that is wrong, or None), output (what the command printed)
    and the command's own data. Anything the libraries log goes before that line,
    or to stderr.
    """
    out = io.StringIO()
    result = {'success': False, 'error': '', 'force': None, 'field': None}
    try:
        with contextlib.redirect_stdout(out):
            result['success'] = _run(args) == 0
    except ExamError as e:
        result.update(error=str(e), force=e.force, field=e.field)
    except Exception as e:
        # Canvas refusing, or the network: the panel shows the reason, its log the rest.
        import traceback
        traceback.print_exc()
        result['error'] = f"{type(e).__name__}: {e}"
    result.update(args.data, output=out.getvalue().strip())
    print('EXAM_RESULT_JSON:' + json.dumps(result, ensure_ascii=False))
    return 0 if result['success'] else 2


# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(prog=os.path.basename(sys.argv[0]) or 'exam', description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('content_path', help='The course folder')
    sub = parser.add_subparsers(dest='command', required=True)

    p = sub.add_parser('status', help='Where each sitting stands and what comes next. Reads Canvas.')
    p.add_argument('--offline', action='store_true', help='Look at the files only; do not ask Canvas')
    p.set_defaults(func=cmd_status)

    p = sub.add_parser('new', help='Write a new sitting folder. Local only.')
    p.add_argument('name', help='The sitting, e.g. "Tentamen"; --date is added to the folder name')
    p.add_argument('--date', help='The exam day, YYYY-MM-DD')
    p.add_argument('--start', help='When the quiz opens, HH:MM ([exam] start in config.toml)')
    p.add_argument('--end', help='When it closes, HH:MM ([exam] end in config.toml)')
    p.add_argument('--time-limit', type=int, metavar='MINUTES',
                   help='The writing time. Default: from start to end, or as the sitting copied from')
    p.add_argument('--kind', choices=('exam', 're-exam', 'dry-run'),
                   help='Default: exam, or re-exam with --from')
    p.add_argument('--from', dest='from_sitting', metavar='SITTING',
                   help="Copy the quiz settings of an earlier sitting")
    p.add_argument('--with-questions', action='store_true',
                   help='With --from: copy its questions too')
    p.add_argument('--access-code', action=argparse.BooleanOptionalAction,
                   help='Give the quiz a random access code, which the supervisor gives out when '
                        'the exam starts. Default: as the sitting copied from, then [exam] '
                        'access_code in config.toml, then none')
    p.add_argument('--computers', choices=('own', 'loan', 'both'),
                   help="What the students write on, which the guides describe. Default: as the sitting "
                        'copied from, then [exam] computers in config.toml, then both')
    p.set_defaults(func=cmd_new)

    a_sitting = 'Its folder or module name; may be left out when only one sitting is open'
    from handlers.exam_forms import DEFAULTS, SITTING
    from handlers.exam_settings import SETTINGS

    def add_settings(p, names):
        for name, label in names.items():
            known = SETTINGS['exam'].get(name)
            p.add_argument('--' + name.replace('_', '-'), metavar='TEXT',
                           help=f'{label}: {known.expected}' if known else label)

    p = sub.add_parser('settings', help='Change what one exam has of its own, such as its hours and its room. '
                                        'Without options, show it. "" makes a setting empty. Local only.')
    p.add_argument('sitting', nargs='?', help=a_sitting)
    add_settings(p, SITTING)
    p.set_defaults(func=cmd_settings)

    p = sub.add_parser('defaults', help='Change what the course has for every exam, [exam] in config.toml. '
                                        'Without options, show it. "" takes a setting away. Local only.')
    add_settings(p, DEFAULTS)
    p.set_defaults(func=cmd_defaults)

    p = sub.add_parser('guides', help='Make the papers to hand out, in the sitting folder: the guides for '
                                      'the students and the exam supervisor, and the cover sheet. Local only.')
    p.add_argument('sitting', nargs='?', help=a_sitting)
    g = p.add_mutually_exclusive_group()
    kinds = ('student', 'supervisor', 'cover')
    g.add_argument('--view', choices=(*kinds, 'word'), help='Make this one if it is out of date, and open it. '
                   "word: the cover sheet on the school's own Word form")
    g.add_argument('--edit', choices=(*kinds, 'word'),
                   help='Give the sitting a text of its own for this one, to change; prints its path. word: '
                        'open the form, which is for every sitting')
    g.add_argument('--template', choices=kinds,
                   help="Make this sitting's text the course's template, which every sitting without a "
                        'text of its own uses')
    p.add_argument('--force', action='store_true', help='With --template: replace the template there is. '
                   'With --view word: fill in the form again, without the changes made by hand')
    p.set_defaults(func=cmd_guides)

    p = sub.add_parser('seb', help="Write the sitting's .seb file, and put a link to it on the front page. "
                                   'Reads Canvas.')
    p.add_argument('sitting', nargs='?', help=a_sitting)
    p.add_argument('--no-link', action='store_true', help='Only write the file; leave the link as it is')
    p.add_argument('--password-stdin', action='store_true',
                   help='Read the quit password from the first line of stdin, and write it in _module.yml')
    p.add_argument('--no-password', action='store_true', help='Write the file without a quit password')
    p.add_argument('--force', action='store_true', help='Overwrite a .seb file that would change')
    p.set_defaults(func=cmd_seb)

    p = sub.add_parser('link', help='Put the link to the .seb file on the front page, or the page [exam] '
                                    'link_page names. Local only; sync afterwards.')
    p.add_argument('sitting', nargs='?', help=a_sitting)
    p.add_argument('--remove', action='store_true', help='Take the link out again')
    p.set_defaults(func=cmd_link)

    p = sub.add_parser('open', help='Publish the sitting on exam day. Writes Canvas.')
    p.add_argument('sitting', nargs='?')
    p.add_argument('--force', action='store_true',
                   help='Open it although its .seb file is missing, or not in Canvas yet')
    p.set_defaults(func=cmd_open)

    p = sub.add_parser('close', help='After the exam: delete its pages and module, keep the '
                                     'quiz. Writes Canvas.')
    p.add_argument('sitting', nargs='?')
    p.add_argument('--dry-run', action='store_true', help='Show what would happen; change nothing')
    p.add_argument('--yes', action='store_true', help='Do not ask before deleting')
    p.add_argument('--force', action='store_true', help="Close it although the quiz's lock_at "
                                                       "has not passed")
    p.set_defaults(func=cmd_close)

    p = sub.add_parser('delete', help='Delete an exam that is not to be kept, such as a dry run: its module, its '
                                      'pages and its quiz. Writes Canvas.')
    p.add_argument('sitting', help='Its folder or module name')
    p.add_argument('--dry-run', action='store_true', help='Show what would happen; change nothing')
    p.add_argument('--yes', action='store_true', help='Do not ask before deleting')
    p.add_argument('--force', action='store_true', help='Delete a dry run although students have submitted it')
    p.set_defaults(func=cmd_delete)

    for p in sub.choices.values():
        p.add_argument('--json', action='store_true',
                       help='Print the result as one line of JSON, for the Exams panel in VS Code')

    args = parser.parse_args()
    args.data = {}          # what a command gives the panel besides its text
    if args.json:
        return _run_json(args)
    try:
        return _run(args)
    except ExamError as e:
        print(f"cqs exam: {e}" + (f" (--force {e.force})" if e.force else ""), file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
