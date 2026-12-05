"""cqs exam: exam sittings under Safe Exam Browser (#66, #68).

    cqs exam seb [SITTING]      write the sitting's .seb file. Reads Canvas.

A sitting is one module folder with an exam: block in its _module.yml: a start
page, the quiz and a receipt page. See the user guide, "Exam sittings".
"""

import argparse
import getpass
import os
import sys
from urllib.parse import urlsplit

from handlers.content_utils import load_sync_map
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


def _canvas_course(root, course_id):
    from canvasapi import Canvas
    from handlers.config import get_api_credentials
    api_url, token = get_api_credentials(root)
    if not api_url or not token:
        raise ExamError("no Canvas URL or token: set canvas_api_url and canvas_token_path in "
                        "config.toml, or CANVAS_API_URL and CANVAS_API_TOKEN.")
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


def _plan(sitting, root, cfg, course_id, course, sync_map):
    """The SebPlan for a sitting, with page names and the New Quizzes host from Canvas."""
    from handlers.seb_config import SebPlan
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
    seb_cfg = cfg.get('seb') or {}
    login_hosts = seb_cfg.get('login_hosts') or []
    if isinstance(login_hosts, str):
        login_hosts = [login_hosts]
    return SebPlan(
        host=host, course_id=course_id,
        start_slug=slug(ids['start page']), receipt_slug=slug(ids['receipt page']),
        quiz_id=ids['quiz'], quit_url=quit_url(host, course_id, sitting.exam.quit_token),
        extra_pages=tuple((slug(pid), name) for pid, name in extra_pages),
        extra_quizzes=tuple(extra_quizzes),
        login_hosts=tuple(str(h).strip() for h in login_hosts if str(h).strip()),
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
    plan = _plan(sitting, root, cfg, course_id, course, load_sync_map(root))
    results = self_test(plan)
    _print_plan(plan, results)
    failed = [r for r in results if r[1] != r[2]]
    if failed:
        raise ExamError(f"{len(failed)} self-test URL(s) came out wrong, so no file was written.")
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
    if os.path.isfile(path):
        with open(path, 'rb') as f:
            old = f.read()
        if old == data:
            print(f"\n{sitting.rel(sitting.exam.seb_file)} is already up to date.")
            return 0
        if not args.force:
            raise ExamError(f"{sitting.rel(sitting.exam.seb_file)} exists and would change. "
                            "Students who already downloaded it keep the old one, so change it "
                            "only before they have. To overwrite it: --force")
    with open(path, 'wb') as f:
        f.write(data)
    print(f"\nWrote {sitting.rel(sitting.exam.seb_file)}.")
    link = f"[{LINK_TEXT[_language(cfg)]}]({sitting.rel(sitting.exam.seb_file)})"
    print("\nStudents download it in an ordinary browser before SEB starts, so the link must be\n"
          "on a page outside the sitting's module, such as the course start page. For a page\n"
          "at the course root, paste:\n\n"
          f"  {link}\n\n"
          "The next sync uploads the file. Once students have their copies, leave it as it is.\n"
          "Set 'Detect multiple sessions' in the quiz's settings in Canvas by hand: the sync\n"
          "cannot.")
    return 0


# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(prog=os.path.basename(sys.argv[0]) or 'exam', description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('content_path', help='The course folder')
    sub = parser.add_subparsers(dest='command', required=True)

    p = sub.add_parser('seb', help="Write the sitting's .seb file. Reads Canvas.")
    p.add_argument('sitting', nargs='?', help='Its folder or module name; may be left out '
                                              'when only one sitting is open')
    p.add_argument('--no-password', action='store_true',
                   help='Write the file without a quit password')
    p.add_argument('--password-stdin', action='store_true',
                   help='Read the quit password from the first line of stdin')
    p.add_argument('--force', action='store_true', help='Overwrite a .seb file that would change')
    p.set_defaults(func=cmd_seb)

    args = parser.parse_args()
    try:
        return args.func(args)
    except ExamError as e:
        print(f"cqs exam: {e}", file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
