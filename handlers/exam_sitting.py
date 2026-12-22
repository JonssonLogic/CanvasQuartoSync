"""Exam sittings under Safe Exam Browser (#68).

A sitting is one module folder whose ``_module.yml`` has an ``exam:`` block::

    require_sequential_progress: true
    exam:
      kind: exam              # exam | re-exam | dry-run
      quit_token: k7f3q9xa    # random, made by cqs exam new
      seb_file: GM-Tentamen-2027-01-15.seb
      also_allow: []          # more pages SEB may open, e.g. a formula sheet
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

EXAM_KINDS = ('exam', 're-exam', 'dry-run')
EXAM_STATES = ('open', 'closed')

# Every key of the exam: block -> note. The kit reference and the user guide
# are checked against this (tests/unit/test_doc_consistency.py).
EXAM_KEYS = {
    'kind': 'exam, re-exam or dry-run',
    'quit_token': "random letters and digits that make this sitting's quit URL",
    'seb_file': 'the .seb file cqs exam seb writes into the sitting folder',
    'also_allow': 'more pages SEB may open, e.g. a formula sheet (paths from the sitting folder)',
    'state': 'open or closed; cqs exam close sets closed',
}

QUIT_LINK = 'seb:quit'
QUIT_SLUG_PREFIX = 'seb-quit-'
_TOKEN_RE = re.compile(r'^[a-z0-9]{6,40}$')
_QUIT_LINK_RE = re.compile(r'\]\(\s*seb:quit\s*\)', re.IGNORECASE)
_FENCED_RE = re.compile(r'```[\s\S]*?```')


class ExamError(Exception):
    """A user-facing problem with a sitting: say it, no traceback."""


@dataclass
class ExamBlock:
    kind: str = 'exam'
    quit_token: str = ''
    seb_file: str = ''
    also_allow: list = field(default_factory=list)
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
        if key in ('kind', 'state'):
            choices = EXAM_KINDS if key == 'kind' else EXAM_STATES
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
        elif key == 'seb_file':
            text = str(raw).strip() if raw is not None else ''
            if not text.lower().endswith('.seb') or '/' in text or '\\' in text:
                problems.append(('error', "exam: seb_file: expected a file name ending in .seb, "
                                          f"in the sitting folder, got {raw!r}"))
                continue
            block.seb_file = text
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


def seb_quiz_ids(data):
    """The assignment ids a .seb's URL filter lets through."""
    ids = set()
    for rule in (data or {}).get('URLFilterRules') or []:
        m = re.search(r'/assignments/(\d+)$', str((rule or {}).get('expression', '')))
        if m and (rule or {}).get('action') == 1:
            ids.add(m.group(1))
    return ids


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
            p.append(('warning', f"{s.exam.seb_file} does not exist yet. The quiz is synced, so "
                                 f"it can be made: cqs exam seb \"{s.dir}\""))
        else:
            data = read_seb(s.seb_path)
            if data is None:
                p.append(('error', f"{s.exam.seb_file} could not be read as a .seb file."))
            else:
                if not str(data.get('quitURL', '')).endswith(f"/pages/{QUIT_SLUG_PREFIX}{s.exam.quit_token}"):
                    p.append(('error', f"{s.exam.seb_file} has another quit URL than this sitting's "
                                       f"seb:quit, so the receipt page cannot close SEB. Make it "
                                       f"again: cqs exam seb \"{s.dir}\""))
                if str(quiz_id) not in seb_quiz_ids(data):
                    p.append(('error', f"{s.exam.seb_file} lets another quiz through, not this "
                                       f"sitting's (assignment {quiz_id}): the quiz was made again "
                                       f"since. Make the file again: cqs exam seb \"{s.dir}\""))
    return p


def mapped_id(sync_map, rel):
    entry = (sync_map or {}).get(rel) if rel else None
    if isinstance(entry, dict):
        return entry.get('id')
    return entry if isinstance(entry, (int, str)) and entry != '' else None


_LINK_RE = re.compile(r'(?<!\!)\[(?:.*?)\]\((.*?)\)')


def course_sitting_problems(root, layout, sync_map=None):
    """``{course-relative path: [(level, message)]}`` for every sitting, and for
    files elsewhere that link seb:quit or a closed sitting's .seb."""
    from handlers.module_settings import MODULE_SETTINGS_FILE
    out = {}
    sittings = find_sittings(root, layout)
    receipts = set()
    for s in sittings:
        problems = sitting_problems(s, sync_map)
        if problems:
            out.setdefault(s.rel(MODULE_SETTINGS_FILE), []).extend(problems)
        if s.is_module and not s.exam.closed:
            receipts.update(s.rel(r).lower() for r in s.receipt_pages)

    included = [p for m in layout.modules for p in m.item_paths()] + list(layout.root_items)
    closed_seb = {os.path.normcase(os.path.normpath(s.seb_path)): s
                  for s in sittings if s.exam.closed and s.seb_path}
    for rel in included:
        path = os.path.join(root, rel)
        if os.path.splitext(rel)[1].lower() not in ('.qmd', '.md'):
            continue
        if rel.lower() not in receipts and links_quit(path):
            out.setdefault(rel, []).append(
                ('error', "links seb:quit, which belongs only on the receipt page of an open exam "
                          "sitting. Anywhere else it is a way out of SEB."))
        if not closed_seb:
            continue
        try:
            with open(path, 'r', encoding='utf-8') as f:
                text = _FENCED_RE.sub('', f.read())
        except (OSError, UnicodeDecodeError):
            continue
        for target in _LINK_RE.findall(text):
            target = target.partition('#')[0].strip()
            if not target or re.match(r'^[a-zA-Z][a-zA-Z0-9+.-]*:', target):
                continue
            abs_t = os.path.normcase(os.path.normpath(os.path.join(os.path.dirname(path), target)))
            if abs_t in closed_seb:
                s = closed_seb[abs_t]
                out.setdefault(rel, []).append(
                    ('warning', f"links {target}, the .seb file of the closed sitting \"{s.dir}\". "
                                "Remove the link, so no student starts SEB with the wrong file."))
    return out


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
