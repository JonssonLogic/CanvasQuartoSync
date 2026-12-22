"""cqs exam: exam sittings under Safe Exam Browser (#66, #68).

    cqs exam new NAME --date D  write a new sitting folder. Local only.
    cqs exam seb [SITTING]      write the sitting's .seb file and put its download
                                link on the front page, or where [exam] link_page
                                says. Reads Canvas.
    cqs exam open [SITTING]     publish it on exam day. Writes Canvas.
    cqs exam close [SITTING]    afterwards: delete its pages and module, keep the
                                quiz outside any module. Writes Canvas.

A sitting is one module folder with an exam: block in its _module.yml: a start
page, the quiz and a receipt page. See the user guide, "Exam sittings".

What a course wants for every sitting, such as an access code or where the
download link goes, is set under [exam] in its config.toml.
"""

import argparse
import getpass
import os
import re
import sys
from urllib.parse import urlsplit

from handlers.content_utils import load_sync_map, read_lines, write_lines
from handlers.exam_sitting import (ExamError, mapped_id, file_kind, find_sitting,
                                   quit_url, sitting_problems)

LINK_TEXT = {'swedish': 'Ladda ned tentafilen', 'english': 'Download the exam file'}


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

def _ask_password(args):
    """The quit password's hash, or None for a file without one."""
    from handlers.seb_config import hash_password
    if args.no_password:
        return None
    if args.password_stdin:
        password = sys.stdin.readline().rstrip('\r\n')
    else:
        if not sys.stdin.isatty():
            raise ExamError("the quit password is asked for in a terminal. Run this in one, or "
                            "pass --password-stdin, or --no-password for a file without one.")
        print("The quit password lets the exam supervisor close SEB in an emergency. Only its\n"
              "hash goes into the file, but students can read the file, so make it long, for\n"
              "example five random words. It is not stored anywhere.")
        password = getpass.getpass("Quit password: ")
        if password and getpass.getpass("Again: ") != password:
            raise ExamError("the two passwords differ. Nothing was written.")
    if not password:
        raise ExamError("no quit password given. Without one anyone can quit SEB from its "
                        "taskbar; pass --no-password if that is really what you want.")
    return hash_password(password)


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
    from handlers.seb_config import build_seb, self_test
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
    _print_plan(plan, results)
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

    print()
    data = build_seb(plan, _ask_password(args))
    if args.no_password:
        print("Warning: the file has no quit password. Anyone can quit SEB from its taskbar.")
    path = sitting.seb_path
    unchanged = False
    if os.path.isfile(path):
        with open(path, 'rb') as f:
            old = f.read()
        unchanged = old == data
        if not unchanged and not args.force:
            raise ExamError(f"{sitting.rel(sitting.exam.seb_file)} exists and would change. "
                            "Students who already downloaded it keep the old one, so change it "
                            "only before they have. To overwrite it: --force")
    if unchanged:
        print(f"\n{sitting.rel(sitting.exam.seb_file)} is already up to date.")
    else:
        with open(path, 'wb') as f:
            f.write(data)
        print(f"\nWrote {sitting.rel(sitting.exam.seb_file)}.")
    changed, linked = _place_link(root, _language(cfg), settings, sitting)
    if linked and (changed or not unchanged):
        print("\nSync now: it uploads the file with the page that links it. Students download it "
              "in an\nordinary browser before SEB starts. Once they have their copies, leave the "
              "file as it is.")
    elif changed:
        print("\nSync now: until then Canvas still shows the download link.")
    print("Set 'Detect multiple sessions' in the quiz's settings in Canvas by hand: the sync "
          "cannot.")
    return 0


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


def _place_link(root, language, settings, sitting):
    """Put the box with the download link where [exam] link_page says: on the front
    page, on the page it names, or nowhere if it is false.

    ``(changed, linked)``: a page changed, so a sync is needed; a page links the
    file, so the sync uploads it.
    """
    from handlers import seb_link
    from handlers.course_layout import load_layout
    layout = load_layout(root)
    seb = sitting.rel(sitting.exam.seb_file)
    rel, why = seb_link.link_page(root, layout, settings.link_page)
    by_hand = settings.link_page is False
    changed = False
    if rel or by_hand:
        for other in seb_link.pages_with_box(root, layout, sitting.dir):
            if other != rel and seb_link.remove_box(os.path.join(root, other), sitting.dir):
                print(f"\nTook the download box out of {other}.")
                changed = True
    if rel is None:
        linking = _pages_linking_seb(root, sitting)
        if linking and not isinstance(settings.link_page, str):
            print(f"\n{', '.join(linking)} links the file: the sync uploads it with the page.")
        elif by_hand:
            print(f"\nNo page gets the download link: {why}.\nHand out {seb} yourself.\n"
                  "Students need it before SEB starts. Once they have their copies, leave the "
                  "file as it is.")
        else:
            print(f"\nThe download link has no page to go on: {why}.\nDo one of these, or cqs "
                  "exam open refuses:\n"
                  "  - Name a page as link_page under [exam] in config.toml, one outside the "
                  "sitting that\n    students reach in an ordinary browser, and run this again.\n"
                  "  - Put the link on such a page yourself, and sync. For a page at the course "
                  f"root:\n      [{LINK_TEXT[language]}]({seb})\n"
                  "  - Hand out the file some other way, and set link_page = false under [exam].")
        return changed, bool(linking)
    path = os.path.join(root, rel)
    box = seb_link.box_lines(language, sitting.dir, sitting.name,
                             seb_link.link_from(path, sitting.seb_path))
    result = seb_link.put_box(path, sitting.dir, box)
    if result == 'unchanged':
        print(f"\n{rel} ({why}) has the download box already.")
    else:
        verb = ("Put a box with the download link at the top of" if result == 'added'
                else "Updated the download box in")
        print(f"\n{verb} {rel} ({why}). cqs exam close takes it out.")
        if result == 'added' and settings.link_page is True:
            print("For another page, or to hand out the file some other way: link_page under "
                  "[exam] in config.toml.")
        changed = True
    return changed, True


# ---------------------------------------------------------------------------
# cqs exam new
# ---------------------------------------------------------------------------

_DATE_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')
# Settings a new sitting never takes from an earlier one. Students know the earlier
# access code, so the new sitting gets its own.
_NOT_COPIED = ('title', 'unlock_at', 'lock_at', 'due_at', 'published', 'completion_requirement',
               'access_code')


def _time(value, what):
    from handlers.exam_settings import TIME_RE
    if value is None:
        return None
    m = TIME_RE.match(str(value).strip())
    if not m:
        raise ExamError(f"{what}: expected a time such as 08:00, got {value!r}")
    return f"{int(m.group(1)):02d}:{m.group(2)}"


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
    if not name or re.search(r'[\\/:*?"<>|]', name) or name.startswith(('.', '_')):
        raise ExamError(f'"{name}" cannot be a folder name.')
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
    if start and end and ('time_limit' not in meta or args.start or args.end):
        sh, sm = map(int, start.split(':'))
        eh, em = map(int, end.split(':'))
        minutes = (eh * 60 + em) - (sh * 60 + sm)
        if minutes <= 0:
            raise ExamError(f"the exam ends ({end}) before it starts ({start}).")
        meta['time_limit'] = minutes * 60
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
    meta['completion_requirement'] = 'must_submit'

    start_file, quiz_file, receipt_file = t.FILE_NAMES[language]
    prefix = str(settings.file_prefix or cfg.get('course_code') or 'exam')
    seb_file = f"{_safe_file_part(prefix)}-{_safe_file_part(name)}.seb"
    word = t.control_word(language)
    also_allow = list(earlier.exam.also_allow) if earlier else []

    os.makedirs(folder)
    files = {
        start_file: t.start_page(language, name, quiz_file, receipt_file),
        quiz_file: _quiz_text(language, meta, body),
        receipt_file: t.receipt_page(language, name, word),
        '_module.yml': t.module_settings(kind, t.quit_token(), seb_file, also_allow),
    }
    for file_name, text in files.items():
        with open(os.path.join(folder, file_name), 'w', encoding='utf-8', newline='\n') as f:
            f.write(text)
    import shutil
    shutil.copyfile(t.HOME_ICON_SOURCE, os.path.join(folder, t.HOME_ICON))
    write_order(root, name, [start_file, quiz_file, receipt_file])
    append_modules_line(root, name)

    print(f'Wrote "{name}/", {"an" if kind == "exam" else "a"} {kind} sitting:')
    print(f"  {start_file:<16} the start page, which SEB opens first")
    print(f"  {quiz_file:<16} the quiz" + (", with the questions copied" if body else
                                           ": write the questions here")
          + (f". Access code: {meta['access_code']} (for the exam supervisor)"
             if meta.get('access_code') else ""))
    print(f"  {receipt_file:<16} the receipt page. Control word: {word} (for the exam supervisor)")
    print(f"  {'_module.yml':<16} sequential order and the exam: block")
    print(f"  {t.HOME_ICON}  SEB's home button, shown on the start page and in the quiz")
    print(f"and listed it last in {MODULES_FILE}.")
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
          f"  3. cqs exam seb \"{name}\"   writes the Safe Exam Browser file\n"
          f"  4. On exam day: cqs exam open \"{name}\"; afterwards: cqs exam close \"{name}\"")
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


def _pages_linking_seb(root, sitting):
    """The synced pages that link this sitting's .seb, course-relative."""
    from handlers.course_layout import load_layout
    from handlers.exam_sitting import _FENCED_RE, _LINK_RE
    from handlers.seb_link import synced_pages
    target = os.path.normcase(os.path.normpath(sitting.seb_path))
    out = []
    for rel in synced_pages(root, load_layout(root)):
        path = os.path.join(root, rel)
        try:
            with open(path, 'r', encoding='utf-8') as f:
                text = _FENCED_RE.sub('', f.read())
        except (OSError, UnicodeDecodeError):
            continue
        for link in _LINK_RE.findall(text):
            link = link.partition('#')[0].strip()
            if link and os.path.normcase(os.path.normpath(os.path.join(os.path.dirname(path), link))) == target:
                out.append(rel)
                break
    return out


def _seb_uploaded(root, sitting, sync_map):
    """Has the sync uploaded the .seb file as it is now?"""
    from handlers.fingerprint import file_fingerprint
    entry = (sync_map or {}).get(sitting.rel(sitting.exam.seb_file))
    return (isinstance(entry, dict) and bool(entry.get('id'))
            and entry.get('source_hash') == file_fingerprint(sitting.seb_path))


def _print_for_supervisor(sitting, unsynced):
    """The two codes on the supervisor's sheet. On exam day this is where the teacher looks."""
    from handlers.exam_sitting import canvas_meta
    from handlers.exam_templates import read_control_word
    code = canvas_meta(sitting.file(sitting.quiz)).get('access_code')
    with open(sitting.file(sitting.receipt_page), 'r', encoding='utf-8') as f:
        word = read_control_word(f.read())
    if code or word:
        print("\nFor the exam supervisor:")
    if code:
        print(f"  Access code:  {code}\n    Write it on the board when the exam starts, and leave it "
              "there: a student who has to start\n    SEB again may be asked for it again.")
    if word:
        print(f"  Control word: {word}\n    The receipt page shows it once a student has submitted.")
    if unsynced:
        print(f"\nWarning: changed since the last sync: {', '.join(unsynced)}. Canvas still has the "
              "earlier\nversion, so sync now. The codes above are the ones in the files.")


def cmd_open(args):
    from handlers.module_structure import _local_changed, write_published_synced
    root = os.path.abspath(args.content_path)
    _, course_id = _course_setup(root)
    settings = _settings(root)
    sitting = _open_sitting(root, args.sitting)
    sync_map = load_sync_map(root)
    problems = sitting_problems(sitting, sync_map)
    errors = [m for lv, m in problems if lv == 'error']
    if errors:
        raise ExamError(f'"{sitting.dir}" is not ready:\n  - ' + "\n  - ".join(errors))
    if mapped_id(sync_map, sitting.rel(sitting.quiz)) is None:
        raise ExamError(f'"{sitting.dir}" has not been synced yet. Sync first.')
    seb = sitting.rel(sitting.exam.seb_file)
    linking = _pages_linking_seb(root, sitting) if seb else []
    handed_out = settings.link_page is False and not linking
    if not args.force:
        if not seb:
            raise ExamError(f"exam: seb_file is not set in {sitting.dir}/_module.yml, so students "
                            "have no file to start SEB with. (--force to open anyway)")
        if not os.path.isfile(sitting.seb_path):
            raise ExamError(f"{seb} does not exist, so students have no file to start SEB with. "
                            f"Make it first: cqs exam seb \"{sitting.dir}\" (or --force to open "
                            "without it)")
        if not linking and not handed_out:
            raise ExamError(f"no page the sync includes links {seb}, so students cannot download "
                            f"it. cqs exam seb \"{sitting.dir}\" puts the link on the course's "
                            "front page (or [exam] link_page), then sync. If you hand out the file "
                            "some other way, set link_page = false under [exam] in config.toml. "
                            "(--force to open anyway)")
        if linking and not _seb_uploaded(root, sitting, sync_map):
            raise ExamError(f"{seb} is not in Canvas yet, or has changed since it was uploaded, "
                            "so students would download an old file or none. Sync first. "
                            "(--force to open anyway)")
    for level, message in problems:
        print(f"Warning: {message}")
    items = (sitting.start_page, sitting.quiz, sitting.receipt_page)
    unsynced = [n for n in items if _local_changed(root, sitting.rel(n), sync_map.get(sitting.rel(n)))]

    course = _canvas_course(root, course_id)
    module = _find_module(course, sitting)
    if module is None:
        raise ExamError(f'Canvas has no module called "{sitting.name}". Sync first.')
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
    if handed_out and seb:
        print(f"\nNo page links {seb}, since link_page is false in config.toml: make sure\nevery "
              "student has the file.")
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
    from handlers.dates import parse_canvas_utc, resolve_timezone, to_canvas_iso
    from handlers.exam_sitting import canvas_meta
    lock = canvas_meta(sitting.file(sitting.quiz)).get('lock_at')
    if not lock:
        if not force:
            raise ExamError(f"the quiz has no lock_at, so it cannot be told whether the exam is "
                            "over. If it is: --force")
        return
    from handlers.dates import DateError
    try:
        ends = parse_canvas_utc(to_canvas_iso(lock, resolve_timezone(content_root=root), field='lock_at'))
    except DateError as e:
        raise ExamError(f"the quiz's {e}")
    if ends and datetime.now(timezone.utc) < ends and not force:
        raise ExamError(f"the quiz is open until {lock}. Close the sitting after that, or --force "
                        "if it is really over (students with extra time keep their own dates).")


def cmd_close(args):
    from canvasapi.exceptions import ResourceDoesNotExist
    from handlers.drift_detector import forget_synced_file
    from handlers.course_layout import MODULES_FILE, replace_modules_line
    from handlers.module_settings import MODULE_SETTINGS_FILE
    root = os.path.abspath(args.content_path)
    _, course_id = _course_setup(root)
    settings = _settings(root)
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

    print(f'Closing "{sitting.dir}":\n\nIn Canvas:')
    print(f'  - delete the module "{sitting.name}". The quiz stays, outside any module, with '
          'every attempt, log and grade.')
    for name, pid in pages:
        print(f"  - delete the page {sitting.rel(name)}" + ("" if pid is not None else
                                                           " (never synced: nothing to delete)"))
    print("Locally:")
    print(f'  - {MODULES_FILE}: "- {sitting.dir}" becomes "- {sitting.rel(quiz)}", so the quiz '
          "stays synced, outside any module")
    print("  - the pages are forgotten in the sync map; their files stay in the folder as the "
          "record of the sitting")
    print(f"  - {quiz} loses its completion_requirement, and {MODULE_SETTINGS_FILE} says "
          "state: closed")
    for rel in boxed:
        print(f"  - {rel}: the box with the download link to {sitting.exam.seb_file} is taken out")
    if args.dry_run:
        print("\nNothing was changed (--dry-run).")
        return 0
    if not args.yes:
        if not sys.stdin.isatty():
            raise ExamError("closing deletes in Canvas, so it asks first. Run it in a terminal, "
                            "or pass --yes.")
        if input('\nType "close" to go ahead: ').strip().lower() != 'close':
            print("Nothing was changed.")
            return 1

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
    linking = _pages_linking_seb(root, sitting) if sitting.seb_path else []
    print(f'\n"{sitting.dir}" is closed.')
    if linking:
        print(f"\nRemove the link to {sitting.rel(sitting.exam.seb_file)} from "
              f"{', '.join(linking)} by hand, so no student starts SEB with it again; cqs check "
              "points it out.")
    if unboxed or linking:
        print(f"Then sync. Until you do, Canvas still shows the download link. The sync also "
              f"deletes\n{sitting.exam.seb_file} from Canvas's files once no page links it.")
    elif settings.link_page is False and sitting.seb_path:
        print(f"\nYou handed out {sitting.exam.seb_file} yourself: take it away from where students "
              "get it, so no one\nstarts SEB with it again.")
    print("\nBefore releasing the results, open every attempt's log in Canvas (the quiz's "
          "Moderate page, View log).\nCanvas does not check that the quiz was taken in SEB: a "
          "session in another browser than SEB\nmeans it was opened outside it, and a second "
          "session needs a restart noted by the supervisor at\nthe same time. Save the logs you "
          "follow up (PDF or screenshot): Canvas keeps them only for a while.")
    print("\nThen release the results through the quiz's result_view and a sync.")
    return 0


# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(prog=os.path.basename(sys.argv[0]) or 'exam', description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('content_path', help='The course folder')
    sub = parser.add_subparsers(dest='command', required=True)

    p = sub.add_parser('new', help='Write a new sitting folder. Local only.')
    p.add_argument('name', help='The sitting, e.g. "Tentamen"; --date is added to the folder name')
    p.add_argument('--date', help='The exam day, YYYY-MM-DD')
    p.add_argument('--start', help='When the quiz opens, HH:MM ([exam] start in config.toml)')
    p.add_argument('--end', help='When it closes, HH:MM ([exam] end in config.toml)')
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
    p.set_defaults(func=cmd_new)

    p = sub.add_parser('seb',help="Write the sitting's .seb file. Reads Canvas.")
    p.add_argument('sitting', nargs='?', help='Its folder or module name; may be left out '
                                              'when only one sitting is open')
    p.add_argument('--no-password', action='store_true',
                   help='Write the file without a quit password')
    p.add_argument('--password-stdin', action='store_true',
                   help='Read the quit password from the first line of stdin')
    p.add_argument('--force', action='store_true', help='Overwrite a .seb file that would change')
    p.set_defaults(func=cmd_seb)

    p = sub.add_parser('open', help='Publish the sitting on exam day. Writes Canvas.')
    p.add_argument('sitting', nargs='?')
    p.add_argument('--force', action='store_true',
                   help='Open it although students cannot download its .seb file yet')
    p.set_defaults(func=cmd_open)

    p = sub.add_parser('close', help='After the exam: delete its pages and module, keep the '
                                     'quiz. Writes Canvas.')
    p.add_argument('sitting', nargs='?')
    p.add_argument('--dry-run', action='store_true', help='Show what would happen; change nothing')
    p.add_argument('--yes', action='store_true', help='Do not ask before deleting')
    p.add_argument('--force', action='store_true', help="Close it although the quiz's lock_at "
                                                       "has not passed")
    p.set_defaults(func=cmd_close)

    args = parser.parse_args()
    from handlers.config import config_error
    try:
        why = config_error(args.content_path)
        if why:
            raise ExamError(why)
        return args.func(args)
    except ExamError as e:
        print(f"cqs exam: {e}", file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
