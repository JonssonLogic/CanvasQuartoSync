"""Exam sittings under Safe Exam Browser (#68).

A sitting is one module folder whose ``_module.yml`` has an ``exam:`` block::

    require_sequential_progress: true
    exam:
      kind: exam              # exam | re-exam | dry-run
      quit_token: k7f3q9xa    # random, made by cqs exam new
      quit_password: kolv42   # random; closes SEB in an emergency
      seb_file: GM-Tentamen-2027-01-15.seb
      also_allow: []          # more pages SEB may open, e.g. a formula sheet
      computers: both         # own | loan | both, what the guides describe
      credits: 4 hp           # when the exam is for a part of the course's credits
      room: Room 12           # for the cover sheet, as all of COVER_KEYS
      contact: Anna Berg      # for this exam, instead of the one in config.toml, as all of PEOPLE_KEYS
      state: open             # open | closed, set by cqs exam close

Its items, in module order, are the start page, the quiz and the receipt page.
The roles come from that shape, not from file names: the first item is the
start page (sequential order never locks the first item), the New Quiz is the
quiz, and the page that links ``seb:quit`` is the receipt page.

``seb:quit`` is written by the sync as this sitting's quit URL,
``https://<host>/courses/<id>/pages/seb-quit-<quit_token>``, the same URL
``cqs exam seb`` puts in the ``.seb`` file. No page needs to exist there: SEB
quits before Canvas answers. Each sitting has its own token, so a receipt page
left over from an earlier sitting cannot close a later sitting's SEB.
"""

import json
import os
import re
from dataclasses import dataclass, field

import frontmatter

from handlers.exam_settings import COMPUTERS, SETTINGS

EXAM_KINDS = ('exam', 're-exam', 'dry-run')
EXAM_STATES = ('open', 'closed')

# Every key of the exam: block -> note. The kit reference and the user guide
# are checked against this (tests/unit/test_doc_consistency.py).
EXAM_KEYS = {
    'kind': 'exam, re-exam or dry-run',
    'quit_token': "random letters and digits that make this sitting's quit URL",
    'quit_password': 'closes SEB in an emergency; "" for none',
    'seb_file': 'the .seb file cqs exam seb writes into the sitting folder',
    'also_allow': 'more pages SEB may open, e.g. a formula sheet (paths from the sitting folder)',
    'computers': 'own, loan or both: what the students write on, for the guides',
    'credits': "this exam's credits, for the cover sheet; when empty, the course's in config.toml",
    'room': 'where the exam is, for the cover sheet',
    'students': 'how many students, for the cover sheet',
    'class': "the students' class, for a cover sheet that asks for it",
    'extended_time': 'who has extended writing time, for the cover sheet',
    'pages': 'how many pages the exam has, for a cover sheet that asks for it',
    'pass_points': 'the points needed to pass, for the cover sheet',
    'grade_4': 'the points needed for grade 4, for a cover sheet that asks for them',
    'grade_5': 'the points needed for grade 5, for a cover sheet that asks for them',
    'examiner': "this exam's examiner; when empty, the one in config.toml",
    'contact': 'whom the exam supervisor calls; when empty, the one in config.toml',
    'contact_phone': "the contact person's phone number",
    'state': 'open or closed; cqs exam close sets closed',
}
# Written on the cover sheet as they are, and left empty when they are not known. Only the credits
# are not a dotted line then: they are the course's (exam_credits in exam_guides.py).
COVER_KEYS = ('credits', 'room', 'students', 'class', 'extended_time', 'pages', 'pass_points', 'grade_4', 'grade_5')
POINT_KEYS = ('pass_points', 'grade_4', 'grade_5')
# An exam with points to pass, but none for these, is pass or fail only.
HIGHER_GRADES = ('grade_4', 'grade_5')
# [exam] in config.toml has these for the whole course. An exam with its own uses those.
PEOPLE_KEYS = ('examiner', 'contact', 'contact_phone')

QUIT_LINK = 'seb:quit'
QUIT_SLUG_PREFIX = 'seb-quit-'
_TOKEN_RE = re.compile(r'^[a-z0-9]{6,40}$')
_QUIT_LINK_RE = re.compile(r'\]\(\s*seb:quit\s*\)', re.IGNORECASE)
_FENCED_RE = re.compile(r'```[\s\S]*?```')


class ExamError(Exception):
    """A user-facing problem with a sitting: say it, no traceback.

    ``force`` is what ``--force`` would do about it, such as "to open anyway", or
    None when it would not help. The terminal shows the option; the Exams panel
    asks instead. ``field`` is the setting it is about, which the panel's forms point to.
    """

    def __init__(self, message, force=None, field=None):
        super().__init__(message)
        self.force = force
        self.field = field


@dataclass
class ExamBlock:
    kind: str = 'exam'
    quit_token: str = ''
    quit_password: str = None       # None: not chosen yet; '': none wanted
    seb_file: str = ''
    also_allow: list = field(default_factory=list)
    computers: str = None           # None: as [exam] computers in config.toml
    cover: dict = field(default_factory=lambda: dict.fromkeys(COVER_KEYS, ''))
    examiner: str = ''              # '': as in config.toml, all three (course_people in exam_guides.py)
    contact: str = ''
    contact_phone: str = ''
    state: str = 'open'

    @property
    def closed(self):
        return self.state == 'closed'


def parse_exam_block(value):
    """``(ExamBlock or None, [(level, message)])`` for the ``exam:`` value of _module.yml."""
    problems = []
    if value is None:
        value = {}
    if not isinstance(value, dict):
        return None, [('error', "exam: expected settings such as 'kind: exam' and "
                                "'quit_token: ...', one per line.")]
    block = ExamBlock()
    for key, raw in value.items():
        if key not in EXAM_KEYS:
            problems.append(('warning', f"exam: '{key}' is not an exam setting and is ignored."))
            continue
        if key in ('kind', 'state', 'computers'):
            choices = {'kind': EXAM_KINDS, 'state': EXAM_STATES, 'computers': COMPUTERS}[key]
            text = str(raw).strip().lower() if raw is not None else ''
            if text not in choices:
                problems.append(('error', f"exam: {key}: expected {' or '.join(choices)}, got {raw!r}"))
                continue
            setattr(block, key, text)
        elif key == 'quit_token':
            text = str(raw).strip() if raw is not None else ''
            if not _TOKEN_RE.match(text):
                problems.append(('error', "exam: quit_token: expected 6-40 lowercase letters and "
                                          f"digits (it becomes part of a URL), got {raw!r}"))
                continue
            block.quit_token = text
        elif key == 'quit_password':
            if isinstance(raw, (dict, list, bool)):
                problems.append(('error', "exam: quit_password: expected a word such as kolv42, or "
                                          f'"" for none, got {raw!r}'))
                continue
            block.quit_password = None if raw is None else str(raw).strip()
        elif key == 'seb_file':
            text = str(raw).strip() if raw is not None else ''
            if not text.lower().endswith('.seb') or '/' in text or '\\' in text:
                problems.append(('error', "exam: seb_file: expected a file name ending in .seb, "
                                          f"in the sitting folder, got {raw!r}"))
                continue
            block.seb_file = text
        elif key in COVER_KEYS:
            text = '' if raw is None else str(raw).strip()
            if isinstance(raw, (dict, list, bool)) or key in POINT_KEYS and not is_points(text):
                expected = 'a number such as 32' if key in POINT_KEYS else 'text or a number'
                problems.append(('error', f"exam: {key}: expected {expected}, got {raw!r}"))
                continue
            block.cover[key] = text
        elif key in PEOPLE_KEYS:
            # Only text: YAML reads a telephone number without quotes as another number.
            if raw is not None and not isinstance(raw, str):
                problems.append(('error', f"exam: {key}: expected {SETTINGS['exam'][key].expected}, "
                                          f"in quotes, got {raw!r}"))
                continue
            setattr(block, key, (raw or '').strip())
        elif key == 'also_allow':
            if raw is None:
                continue
            items = [raw] if isinstance(raw, str) else raw
            if not isinstance(items, list) or not all(isinstance(i, str) for i in items):
                problems.append(('error', "exam: also_allow: expected a list of file paths, "
                                          "relative to the sitting folder"))
                continue
            block.also_allow = [i.strip() for i in items if i.strip()]
    if not block.quit_token:
        problems.append(('error', "exam: quit_token is missing, so the receipt page's seb:quit "
                                  "link has no URL. cqs exam new writes one; any 6-40 lowercase "
                                  "letters and digits will do."))
    return block, problems


def is_points(text):
    """Can ``text`` be a number of points on the cover sheet? '' is: they are not decided yet."""
    return not text or bool(re.fullmatch(r'\d+([.,]\d+)?', text))


def total_problem(exam, meta, total):
    """What is wrong with ``points`` in the quiz file of a real exam, or None. ``meta`` is the quiz's
    ``canvas:`` block, and ``total`` its questions' points added up.

    ``points`` is the total in Canvas, which adds nothing up itself: with ``points: 10`` and questions
    for 6 it shows 10. The number is the teacher's, so the sync sends it as it is, and this only says
    when it looks wrong. A dry run is worth 0 on purpose, and a closed exam is only a record.
    """
    if exam is None or exam.closed or exam.kind == 'dry-run':
        return None
    points, total = meta.get('points'), f"{total:.10g}"
    if points is None:
        return ("this exam has no points line under canvas:, so the sync gives Canvas no total for it. "
                + ("All its questions are worth 0: give them their points, write the total there, then sync."
                   if total == '0' else
                   f"The questions add up to {total}: write points: {total} there, then sync."))
    if isinstance(points, bool) or not isinstance(points, (int, float)) or f"{points:.10g}" == total:
        return None                             # what is no number is an error of its own
    return (f"Canvas gets points: {points:.10g} as this exam's total, but the questions add up to {total}. "
            "Correct the one that is wrong, then sync.")


def quit_url(host, course_id, token):
    """The quit URL of a sitting: on the receipt page as seb:quit, and in the .seb."""
    host = host.rstrip('/')
    if not host.startswith(('http://', 'https://')):
        host = 'https://' + host
    return f"{host}/courses/{course_id}/pages/{QUIT_SLUG_PREFIX}{token}"


def links_quit(path):
    """Does the content file at ``path`` link ``seb:quit`` (outside code blocks)?"""
    try:
        with open(path, 'r', encoding='utf-8') as f:
            text = f.read()
    except (OSError, UnicodeDecodeError):
        return False
    return bool(_QUIT_LINK_RE.search(_FENCED_RE.sub('', text)))


def file_kind(path):
    """The ``canvas.type`` of a content file, lowercased, or '' if it has none."""
    ext = os.path.splitext(path)[1].lower()
    try:
        if ext in ('.qmd', '.md'):
            meta = (frontmatter.load(path).metadata or {}).get('canvas') or {}
        elif ext == '.json':
            with open(path, 'r', encoding='utf-8') as f:
                data = json.load(f)
            meta = (data.get('canvas') or {}) if isinstance(data, dict) else {}
        else:
            return ''
    except Exception:
        return ''
    return str(meta.get('type') or '').strip().lower() if isinstance(meta, dict) else ''


def canvas_meta(path):
    """The ``canvas:`` block of a .qmd, or the ``canvas`` object of a .json quiz, or {}."""
    try:
        if path.lower().endswith('.json'):
            with open(path, 'r', encoding='utf-8') as f:
                data = json.load(f)
            meta = (data.get('canvas') or {}) if isinstance(data, dict) else {}
        else:
            meta = (frontmatter.load(path).metadata or {}).get('canvas') or {}
    except Exception:
        return {}
    return meta if isinstance(meta, dict) else {}


@dataclass
class Sitting:
    root: str
    dir: str                      # folder, course-relative
    name: str                     # its module's name in Canvas
    exam: ExamBlock
    settings: object              # ModuleSettings
    items: list = field(default_factory=list)   # file names, in module order
    is_module: bool = True        # listed in _modules.yml as a module

    @property
    def path(self):
        return os.path.join(self.root, self.dir)

    def file(self, name):
        return os.path.join(self.path, name) if name else None

    def rel(self, name):
        return f"{self.dir}/{name}" if name else None

    @property
    def start_page(self):
        """The first item, if it is a page."""
        if self.items and file_kind(self.file(self.items[0])) == 'page':
            return self.items[0]
        return None

    @property
    def quizzes(self):
        return [f for f in self.items if file_kind(self.file(f)) == 'new_quiz']

    @property
    def quiz(self):
        found = self.quizzes
        return found[0] if len(found) == 1 else None

    @property
    def receipt_pages(self):
        return [f for f in self.items if links_quit(self.file(f))]

    @property
    def receipt_page(self):
        found = self.receipt_pages
        return found[0] if len(found) == 1 else None

    @property
    def seb_path(self):
        return self.file(self.exam.seb_file) if self.exam.seb_file else None


def _sitting_from(root, dir_name, name, items, is_module):
    from handlers.module_settings import load_module_settings
    settings = load_module_settings(os.path.join(root, dir_name))
    if settings.exam is None:
        return None
    return Sitting(root=root, dir=dir_name, name=name, exam=settings.exam,
                   settings=settings, items=list(items), is_module=is_module)


def find_sittings(root, layout=None):
    """Every sitting of the course: its module folders with an ``exam:`` block,
    then folders that are no longer modules (closed sittings), by name."""
    from handlers.course_layout import ORDER_FILE, load_layout, read_list
    layout = layout or load_layout(root)
    out, seen = [], set()
    for mod in layout.modules:
        s = _sitting_from(root, mod.dir, mod.name, mod.items, True)
        if s:
            out.append(s)
            seen.add(mod.dir.lower())
    try:
        names = sorted(os.listdir(root))
    except OSError:
        names = []
    for d in names:
        if d.lower() in seen or d.startswith(('.', '_')) or not os.path.isdir(os.path.join(root, d)):
            continue
        order = [n for n, _ in read_list(os.path.join(root, d, ORDER_FILE))]
        items = [n for n in order if os.path.isfile(os.path.join(root, d, n))]
        s = _sitting_from(root, d, d, items, False)
        if s:
            out.append(s)
    return out


def find_sitting(root, ref=None, layout=None):
    """The sitting ``ref`` names: its folder, its Canvas name, or the start of either.

    Without ``ref``, the one open sitting. Raises ExamError when there is no
    match, or more than one.
    """
    sittings = find_sittings(root, layout)
    if not sittings:
        raise ExamError("this course has no exam sitting: no module folder has an exam: block "
                        "in its _module.yml. Make one with: cqs exam new")
    if ref is None:
        open_ones = [s for s in sittings if not s.exam.closed]
        if len(open_ones) == 1:
            return open_ones[0]
        if not open_ones:
            raise ExamError("no sitting is open. Name the one you mean: "
                            + ', '.join(f'"{s.dir}"' for s in sittings))
        raise ExamError("name the sitting: " + ', '.join(f'"{s.dir}"' for s in open_ones))
    want = str(ref).strip().strip('/\\').lower()
    for test in (lambda s: want in (s.dir.lower(), s.name.lower()),
                 lambda s: s.dir.lower().startswith(want) or s.name.lower().startswith(want)):
        hits = [s for s in sittings if test(s)]
        if len(hits) == 1:
            return hits[0]
        if len(hits) > 1:
            raise ExamError(f'"{ref}" could be ' + ', '.join(f'"{s.dir}"' for s in hits)
                            + ". Name the folder in full.")
    raise ExamError(f'no sitting called "{ref}". The sittings are: '
                    + ', '.join(f'"{s.dir}"' for s in sittings))


# ---------------------------------------------------------------------------
# Checks (cqs check, and the exam commands before they act)
# ---------------------------------------------------------------------------

def _requirement(path):
    from handlers.module_settings import declared_requirement, parse_requirement
    declared, value = declared_requirement(path)
    if not declared:
        return None
    req, _ = parse_requirement(value)
    return req


def read_seb(path):
    """The settings of a ``.seb`` file as a dict, or None if it cannot be read."""
    import plistlib
    try:
        with open(path, 'rb') as f:
            data = plistlib.load(f)
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def seb_rules(data):
    """What a .seb's URL filter lets through, in lower case."""
    return {str((rule or {}).get('expression', '')).lower() for rule in (data or {}).get('URLFilterRules') or []
            if (rule or {}).get('action') == 1}


def seb_quiz_ids(data):
    """The assignment ids a .seb's URL filter lets through."""
    return {m.group(1) for m in (re.search(r'/assignments/(\d+)$', rule) for rule in seb_rules(data)) if m}


def pages_blocked(s, sync_map, addresses):
    """The pages students need that the sitting's .seb file would block (course-relative).

    Canvas makes a page's address from its title, so a page that got a new title after the
    file was made has another address than the file lets through. ``addresses`` is what each
    page's address in Canvas is now, by its id as text.
    """
    data = read_seb(s.seb_path) if s.seb_path and os.path.isfile(s.seb_path) else None
    if data is None:
        return []
    out, allowed = [], tuple(seb_rules(data))
    for name in (s.start_page, s.receipt_page, *s.exam.also_allow):
        if not name or file_kind(s.file(name)) != 'page':
            continue
        rel = course_relative(s.root, s.file(name))
        address = addresses.get(str(mapped_id(sync_map, rel)))
        if address and not any(rule.endswith(f"/pages/{address}".lower()) for rule in allowed):
            out.append(rel)
    return out


def resend_pages_linking(content_root, file_path):
    """A sync has given the page ``file_path`` a new address in Canvas, because its title
    changed. The pages of its sitting that link it still have the old address, which SEB
    blocks: the next sync sends them again."""
    from handlers.content_utils import load_sync_map, save_sync_map
    from handlers.module_settings import load_module_settings
    folder = os.path.dirname(os.path.abspath(file_path))
    if load_module_settings(folder).exam is None:
        return
    sync_map, changed = load_sync_map(content_root), False
    for name in os.listdir(folder):
        path = os.path.join(folder, name)
        entry = sync_map.get(course_relative(content_root, path))
        if isinstance(entry, dict) and file_kind(path) == 'page' and same_path(file_path) in dict(linked_files(path)):
            entry['source_hash'] = 'links a page with a new address'        # matches no file
            changed = True
    if changed:
        save_sync_map(content_root, sync_map)


def seb_missing_message(s):
    return (f"{s.exam.seb_file} does not exist yet. The quiz is synced, so it can be made: "
            f"cqs exam seb \"{s.dir}\"")


def seb_uploaded(s, sync_map):
    """Has the sync uploaded the sitting's .seb file as it is now?"""
    from handlers.fingerprint import file_fingerprint
    entry = (sync_map or {}).get(s.rel(s.exam.seb_file))
    return (isinstance(entry, dict) and bool(entry.get('id'))
            and entry.get('source_hash') == file_fingerprint(s.seb_path))


def quiz_time(s, key):
    """The quiz's ``unlock_at`` or ``lock_at`` as an aware datetime, or None if it has
    none. Raises DateError for a time that cannot be used."""
    from handlers.dates import parse_canvas_utc, resolve_timezone, to_canvas_iso
    value = canvas_meta(s.file(s.quiz)).get(key) if s.quiz else None
    if not value:
        return None
    return parse_canvas_utc(to_canvas_iso(value, resolve_timezone(content_root=s.root), field=key))


def quiz_hours(s):
    """When the quiz opens and closes, on the course's clock: ``[start, end]``, None for one it
    does not have. Raises DateError as ``quiz_time`` does."""
    from handlers.dates import resolve_timezone
    zone = resolve_timezone(content_root=s.root)
    return [t and t.astimezone(zone) for t in (quiz_time(s, 'unlock_at'), quiz_time(s, 'lock_at'))]


def sitting_problems(s, sync_map=None):
    """``[(level, message)]`` for one sitting: its shape, its quiz, its .seb."""
    from handlers.exam_settings import load_exam_settings
    from handlers.module_settings import MODULE_SETTINGS_FILE
    p = []
    if s.exam.closed:
        if s.is_module:
            p.append(('warning', "exam: state is closed, but _modules.yml still lists this folder "
                                 "as a module. cqs exam close lists the quiz alone."))
        return p
    if not s.is_module:
        p.append(('warning', f"this sitting is not listed in _modules.yml, so it is not synced. "
                             f"Add '- {s.dir}' to make it a module."))
        return p
    if s.settings.require_sequential_progress is not True:
        p.append(('error', "an exam sitting needs 'require_sequential_progress: true' in "
                           f"{MODULE_SETTINGS_FILE}. Without it the receipt page, and its quit "
                           "link, can be opened before the quiz is submitted."))
    if not s.items:
        p.append(('error', "the module has no items. A sitting has a start page, the quiz and a "
                           "receipt page, in that order."))
        return p

    first = s.items[0]
    if file_kind(s.file(first)) != 'page':
        p.append(('error', f"the first item, {first}, must be the start page (a page). SEB opens "
                           "it first, and sequential order never locks the first item."))
    else:
        req = _requirement(s.file(first))
        if req is not None and req.type:
            p.append(('warning', f"the start page {first} declares completion_requirement "
                                 f"{req.describe()}, so the quiz stays locked until it is met. "
                                 "A start page needs none."))

    quizzes = s.quizzes
    if not quizzes:
        p.append(('error', "the module has no New Quiz (canvas.type: new_quiz)."))
    elif len(quizzes) > 1:
        p.append(('error', f"the module has {len(quizzes)} New Quizzes ({', '.join(quizzes)}). A "
                           "sitting has one: its .seb lets exactly one quiz through."))
    receipts = s.receipt_pages
    if not receipts:
        p.append(('error', "no page links seb:quit. The receipt page needs it, e.g. "
                           "'[Avsluta SEB](seb:quit)': it is how students leave SEB."))
    elif len(receipts) > 1:
        p.append(('error', f"{' and '.join(receipts)} all link seb:quit. Only the receipt page "
                           "may: anywhere else it is a way out of SEB."))

    quiz, receipt = s.quiz, s.receipt_page
    if quiz:
        req = _requirement(s.file(quiz))
        if req is None or req.type != 'must_submit':
            p.append(('error', f"the quiz {quiz} must declare 'completion_requirement: must_submit'. "
                               "That is what keeps the receipt page locked until it is submitted."))
        if receipt and s.items.index(receipt) < s.items.index(quiz):
            p.append(('error', f"the receipt page {receipt} comes before the quiz {quiz}, so it is "
                               "never locked. Put it after the quiz in _order.yml."))
        meta = canvas_meta(s.file(quiz))
        if meta.get('allowed_attempts') != 1:
            p.append(('warning', f"the quiz {quiz} should have 'allowed_attempts: 1'."))
        missing = [k for k in ('time_limit', 'unlock_at', 'lock_at') if not meta.get(k)]
        if missing:
            p.append(('warning', f"the quiz {quiz} has no {', '.join(missing)}."))
        if 'access_code' not in meta and load_exam_settings(s.root).access_code:
            p.append(('warning', f"the quiz {quiz} has no access_code, but [exam] access_code in "
                                 "config.toml asks for one in every sitting. Write one under "
                                 "canvas:, such as two words and a number, or access_code: \"\" for "
                                 "none in this sitting. Then sync."))

    for extra in s.exam.also_allow:
        if not os.path.isfile(os.path.normpath(os.path.join(s.path, extra))):
            p.append(('warning', f"exam: also_allow: {extra} is not a file (paths are relative to "
                                 "the sitting folder)."))

    quiz_id = mapped_id(sync_map, s.rel(quiz)) if quiz else None
    if quiz_id is not None:
        if not s.exam.seb_file:
            p.append(('warning', "exam: seb_file is not set, so cqs exam seb has nowhere to write "
                                 "the .seb file."))
        elif not os.path.isfile(s.seb_path):
            p.append(('warning', seb_missing_message(s)))
        else:
            data = read_seb(s.seb_path)
            if data is None:
                p.append(('error', f"{s.exam.seb_file} could not be read as a .seb file."))
            else:
                if not str(data.get('quitURL', '')).endswith(f"/pages/{QUIT_SLUG_PREFIX}{s.exam.quit_token}"):
                    p.append(('error', f"{s.exam.seb_file} has another quit URL than this sitting's "
                                       f"seb:quit, so the receipt page cannot close SEB. Make it "
                                       f"again: cqs exam seb \"{s.dir}\""))
                if not _same_password(data, s.exam.quit_password):
                    p.append(('error', f"{s.exam.seb_file} has another quit password than quit_password "
                                       f"in {MODULE_SETTINGS_FILE}, which is the one in the exam "
                                       f"supervisor's guide. Make the file again: cqs exam seb \"{s.dir}\""))
                elif s.exam.quit_password is None and data.get('hashedQuitPassword'):
                    p.append(('warning', f"the quit password in {s.exam.seb_file} is not known here, so the "
                                         "exam supervisor's guide has a blank line for it. If you know it, write "
                                         f"it as quit_password under exam: in {MODULE_SETTINGS_FILE}. If not, "
                                         f"make the file again: cqs exam seb \"{s.dir}\" --force"))
                ids = seb_quiz_ids(data)
                if str(quiz_id) not in ids:
                    p.append(('error', f"{s.exam.seb_file} lets another quiz through, not this "
                                       f"sitting's (assignment {quiz_id}): the quiz was made again "
                                       f"since. Make the file again: cqs exam seb \"{s.dir}\""))
                added = [f"{extra}, which also_allow names" for extra in s.exam.also_allow
                         if file_kind(s.file(extra)) in ('new_quiz', 'assignment')
                         and str(mapped_id(sync_map, course_relative(s.root, s.file(extra)))) not in ids | {'None'}]
                rules = seb_rules(data)
                added += [f"{host}, which is in [seb] login_hosts in config.toml"
                          for host in load_exam_settings(s.root).hosts if host.lower() not in rules]
                p += [('error', f"{s.exam.seb_file} does not let through {what}. Make the file again: "
                                f"cqs exam seb \"{s.dir}\"") for what in added]
    return p


def _same_password(data, password):
    """Does the .seb quit on ``password``? True as well when it is not known (None)."""
    from handlers.seb_config import hash_password
    if password is None:
        return True
    has = str(data.get('hashedQuitPassword') or '').lower()
    return has == (hash_password(password) if password else '')


def mapped_id(sync_map, rel):
    entry = (sync_map or {}).get(rel) if rel else None
    if isinstance(entry, dict):
        return entry.get('id')
    return entry if isinstance(entry, (int, str)) and entry != '' else None


_LINK_RE = re.compile(r'(?<!\!)\[(?:.*?)\]\((.*?)\)')


def same_path(path):
    """``path`` in the form in which two ways to write the same path are equal."""
    return os.path.normcase(os.path.normpath(path))


def linked_files(path):
    """The local files the page at ``path`` links, outside code blocks:
    ``[(path as same_path gives it, the link as written)]``."""
    try:
        with open(path, 'r', encoding='utf-8') as f:
            text = _FENCED_RE.sub('', f.read())
    except (OSError, UnicodeDecodeError):
        return []
    links = (link.partition('#')[0].strip() for link in _LINK_RE.findall(text))
    return [(same_path(os.path.join(os.path.dirname(path), link)), link) for link in links
            if link and not re.match(r'^[a-zA-Z][a-zA-Z0-9+.-]*:', link)]


def course_sitting_problems(root, layout, sync_map=None):
    """``{course-relative path: [(level, message)]}`` for every sitting, and for files
    elsewhere that link seb:quit or a closed sitting's .seb, or that would give students
    the exam supervisor's guide."""
    from handlers.exam_guides import guide_problems, is_supervisor_guide, read_course
    from handlers.module_settings import MODULE_SETTINGS_FILE
    out = {}
    sittings = find_sittings(root, layout)
    receipts = set()
    course = read_course(root) if any(not s.exam.closed for s in sittings) else None
    for s in sittings:
        problems = sitting_problems(s, sync_map)
        if problems:
            out.setdefault(s.rel(MODULE_SETTINGS_FILE), []).extend(problems)
        if s.is_module and not s.exam.closed:
            receipts.update(s.rel(r).lower() for r in s.receipt_pages)
            for path, message in guide_problems(course, s):
                # A template is in many sittings' way, but it is one thing to correct.
                seen = out.setdefault(course_relative(root, path), [])
                if ('error', message) not in seen:
                    seen.append(('error', message))

    included = [p for m in layout.modules for p in m.item_paths()] + list(layout.root_items)
    # Only the PDFs in the sitting folders are read here; the sync looks at every file it uploads.
    folders = tuple(same_path(s.path) + os.sep for s in sittings)

    def for_supervisor(path):
        return path.startswith(folders) and is_supervisor_guide(path)

    closed_seb = {same_path(s.seb_path): s for s in sittings if s.exam.closed and s.seb_path}
    for rel in included:
        path = os.path.join(root, rel)
        if for_supervisor(same_path(path)):
            out.setdefault(rel, []).append(
                ('error', "is the exam supervisor's guide, with the exam's codes, and is listed as "
                          "course content. Take it out of the order file. The sync refuses to upload it."))
        if os.path.splitext(rel)[1].lower() not in ('.qmd', '.md'):
            continue
        if rel.lower() not in receipts and links_quit(path):
            out.setdefault(rel, []).append(
                ('error', "links seb:quit, which belongs only on the receipt page of an open exam "
                          "sitting. Anywhere else it is a way out of SEB."))
        for abs_t, target in linked_files(path) if folders else ():
            if for_supervisor(abs_t):
                out.setdefault(rel, []).append(
                    ('error', f"links {target}, the exam supervisor's guide with the exam's codes. Remove "
                              "the link. The sync refuses to upload the file."))
            if abs_t in closed_seb:
                s = closed_seb[abs_t]
                out.setdefault(rel, []).append(
                    ('warning', f"links {target}, the .seb file of the closed sitting \"{s.dir}\". "
                                "Remove the link, so no student starts SEB with the wrong file."))
    return out


def course_relative(root, path):
    """``path`` from the course folder, or as it is when it is on another drive."""
    try:
        return os.path.relpath(path, root).replace('\\', '/')
    except ValueError:
        return path


def sitting_quit_url(course, base_path):
    """The quit URL for a ``seb:quit`` link in a file in ``base_path``, or None.

    ``base_path`` must be a sitting folder: the receipt page lives there.
    """
    from handlers.module_settings import load_module_settings
    settings = load_module_settings(base_path)
    if settings.exam is None or not settings.exam.quit_token:
        return None
    host = course._requester.original_url
    return quit_url(host, course.id, settings.exam.quit_token)
