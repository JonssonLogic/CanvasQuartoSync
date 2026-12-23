"""Read the Canvas module structure and reconcile it with local files.

A GUI, a script or a dry run all need the same question answered before
anything is written: what does Canvas currently hold, which of it corresponds
to a file on disk, and what exists on only one side.

``sync_to_canvas.py --module-structure`` prints the result as JSON on stdout.
Nothing here writes to Canvas.

The answer is in **local order**: modules and items come in the order the
course layout gives them (``handlers/course_layout.py``), because that is the
order a sync will produce and the order the Course Board lets you change.
Whatever exists only in Canvas is slotted in after the item it follows there.

Without a Canvas connection (``course=None``) the local half is still
returned, with the reason in ``problems``, so the board can show the course
and say what to fix instead of showing nothing.

Matching is deliberately layered, because none of the three signals is
reliable on its own:

1. the sync map, by Canvas id, which is exact when it is present
2. the filename, normalised
3. the frontmatter title, normalised

A fresh clone has no sync map (see the discussion in #8), so 2 and 3 are what
keep the answer useful there.
"""

import json
import os
import re
from datetime import datetime, timezone

import frontmatter as fm

from handlers.content_utils import (all_sync_map_paths, load_sync_map, parse_module_name, read_sync_map_file,
                                    save_sync_map, write_published, write_sync_map_file)
from handlers.course_layout import load_layout
from handlers.drift_detector import check_all_drift
from handlers.fingerprint import file_fingerprint, source_fingerprint
from handlers.module_settings import canvas_requirement, load_module_settings, requirement_for


def _normalize_name(name: str) -> str:
    """Normalize a name for fuzzy matching: lowercase, strip special chars, collapse spaces."""
    name = re.sub(r'^\d+_', '', name)  # strip leading NN_ prefix
    name = os.path.splitext(name)[0]   # strip file extension
    name = re.sub(r'[^a-z0-9åäöéü]', '', name.lower())  # keep only alphanumeric + common Swedish
    return name


def _backfill_last_synced(sync_map: dict):
    """Fill in last_synced_at for entries synced before this field existed.

    In memory only: 'now' is the baseline for this read, so the item shows as
    in sync. Writing it back left the map changed after every board refresh,
    after team mode had already committed it. The sync stamps the entries.
    """
    now_iso = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    for entry in sync_map.values():
        if not isinstance(entry, dict):
            continue
        if entry.get('last_synced_at'):
            continue
        # Only backfill entries that have been synced (have canvas_hash or id)
        if not entry.get('canvas_hash') and not entry.get('id'):
            continue
        entry['last_synced_at'] = now_iso


def _iso_mtime(path):
    try:
        mt = os.path.getmtime(path)
        return datetime.fromtimestamp(mt, tz=timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    except Exception:
        return ''


def _canvas_meta(abs_path):
    """The ``canvas:`` block of a .qmd/.md frontmatter or a quiz .json, or {}."""
    try:
        if abs_path.endswith('.json'):
            with open(abs_path, 'r', encoding='utf-8') as f:
                data = json.load(f)
            meta = data.get('canvas', {}) if isinstance(data, dict) else {}
        else:
            meta = fm.load(abs_path).metadata.get('canvas', {})
        return meta if isinstance(meta, dict) else {}
    except Exception:
        return {}


def _current_fingerprint(abs_path, content_root):
    """The fingerprint the sync would compute for this file right now.

    It has to be computed the way the handler that published the file
    computed it, or every comparison fails. Content files fingerprint their
    source and its dependencies; uploaded files (PDF, pptx, images) their
    bytes. A classic quiz also counts its ``description_file``, which only
    the classic quiz handler adds (``quiz_handler.py``).
    """
    if not abs_path.endswith(('.qmd', '.md', '.json')):
        return file_fingerprint(abs_path)
    extra = ()
    meta = _canvas_meta(abs_path)
    desc = meta.get('description_file')
    is_new_quiz = meta.get('type') == 'new_quiz' or meta.get('quiz_engine') == 'new'
    if desc and not is_new_quiz:
        extra = (os.path.join(os.path.dirname(abs_path), desc),)
    return source_fingerprint(abs_path, content_root, extra_paths=extra)


def _local_changed(content_root, rel_path, entry):
    """Has the local source changed since it was last synced?

    The same question the sync asks before it skips a file, answered the same
    way: by content fingerprint, never by mtime. A pull, a checkout or a merge
    stamps new mtimes on files whose content did not change, and the board
    then claimed "Local newer" for files nobody had touched.

    True or False when the map records a fingerprint; None when it does not
    (entries written before fingerprints), and the caller falls back to
    timestamps.
    """
    if not isinstance(entry, dict) or not entry.get('source_hash'):
        return None
    abs_p = os.path.join(content_root, rel_path.replace('/', os.sep))
    if not os.path.isfile(abs_p):
        return None
    try:
        return _current_fingerprint(abs_p, content_root) != entry['source_hash']
    except OSError:
        return None


def write_published_synced(content_root, rel_path, published, keys=('canvas', 'published')):
    """``write_published``, keeping the sync record in step with it.

    A publish toggle sets the state in Canvas and then writes it into the file.
    The fingerprint covers the whole file, so the written value alone made the
    file differ from its sync record: the board showed "Local newer" and the
    next sync re-rendered and re-sent content Canvas already had. When the file
    was in sync before the write, Canvas and the file still agree after it, so
    the record takes the new fingerprint. A file with edits not yet synced keeps
    its old record and stays "Local newer".

    Returns None on success, or why the file was left alone.
    """
    abs_path = os.path.join(content_root, rel_path.replace('/', os.sep))
    sync_map = load_sync_map(content_root)
    entry = sync_map.get(rel_path)
    was_in_sync = _local_changed(content_root, rel_path, entry) is False
    why = write_published(abs_path, published, keys)
    if why is None and was_in_sync:
        try:
            entry['source_hash'] = _current_fingerprint(abs_path, content_root)
        except OSError:
            return None
        save_sync_map(content_root, sync_map)
    return why


def keep_synced(content_root, write):
    """Call ``write``, for a change to config.toml that no page shows, and let every file that was
    in sync stay in sync.

    config.toml counts in the fingerprint of each file. Without this, another start time for the
    exams to come would send the whole course again, with the quizzes that students have taken. A
    file with edits not yet synced keeps its old record. In every sync map: the folder may be
    synced to more than one course.
    """
    in_sync = []
    for path in all_sync_map_paths(content_root):
        sync_map = read_sync_map_file(path)
        in_sync.append((path, sync_map, [rel for rel, entry in sync_map.items()
                                         if _local_changed(content_root, rel, entry) is False]))
    write()
    for path, sync_map, files in in_sync:
        for rel in files:
            sync_map[rel]['source_hash'] = _current_fingerprint(
                os.path.join(content_root, rel.replace('/', os.sep)), content_root)
        if files:
            write_sync_map_file(path, sync_map)


def _title_of(abs_path):
    """The frontmatter title of a .qmd/.md file, or ''."""
    if not abs_path.endswith(('.qmd', '.md')):
        return ''
    try:
        return fm.load(abs_path).metadata.get('title', '') or ''
    except Exception:
        return ''


def _display_title(rel_path, title):
    stem = os.path.splitext(rel_path.split('/')[-1])[0]
    return title or parse_module_name(stem).replace('_', ' ')


def _interleave(local, canvas, match_of, key=id):
    """Local entries in local order, Canvas-only ones after what they follow.

    ``canvas`` is in Canvas order. ``match_of(c)`` is the local entry a Canvas
    entry corresponds to, or None. A Canvas-only entry is anchored to the
    nearest matched entry before it in Canvas; with none, it goes first.
    ``key`` identifies a local entry: ``id`` for records, the value itself for
    paths. Returns ``[(local or None, canvas or None)]``.
    """
    after = {}      # key(local entry) -> [canvas-only entries]
    head = []
    anchor = None
    pair = {}
    for c in canvas:
        m = match_of(c)
        if m is not None:
            pair[key(m)] = c
            anchor = m
        elif anchor is None:
            head.append(c)
        else:
            after.setdefault(key(anchor), []).append(c)
    out = [(None, c) for c in head]
    for l in local:
        out.append((l, pair.get(key(l))))
        out += [(None, c) for c in after.get(key(l), [])]
    return out


# Module items that exist only in a module: no page, assignment or file behind them.
MODULE_ONLY_TYPES = ('SubHeader', 'ExternalUrl')


def module_only_drift(item, abs_path):
    """How a subheader or external link in Canvas differs from its file.

    A list of differences, empty when they agree, or None when the file cannot
    be read. Published is left out: the board shows it on its own, and Refresh
    copies Canvas's state into the file. ``new_tab`` counts only when the file
    sets it, as the sync only enforces it then.
    """
    from handlers.base_handler import same_external_url
    try:
        if item.type == 'SubHeader':
            from handlers.subheader_handler import subheader_fields
            want = subheader_fields(abs_path)
        else:
            from handlers.external_link_handler import external_link_fields
            want = external_link_fields(abs_path)
    except Exception:
        return None
    differences = []
    canvas_title = getattr(item, 'title', '')
    if canvas_title != want['title']:
        differences.append(f'title in Canvas is "{canvas_title}", the file says "{want["title"]}"')
    try:
        want_indent = max(0, min(5, int(want.get('indent') or 0)))
    except (TypeError, ValueError):
        want_indent = 0
    if int(getattr(item, 'indent', 0) or 0) != want_indent:
        differences.append(f'indent in Canvas is {getattr(item, "indent", 0)}, the file says {want_indent}')
    if item.type == 'ExternalUrl':
        if want.get('url') and not same_external_url(getattr(item, 'external_url', None), want['url']):
            differences.append(f'URL in Canvas is {getattr(item, "external_url", "")}, the file says {want["url"]}')
        if want.get('new_tab') is not None and bool(getattr(item, 'new_tab', False)) != want['new_tab']:
            differences.append('opens in a new tab in Canvas' if getattr(item, 'new_tab', False)
                               else 'does not open in a new tab in Canvas')
    return differences


# Files outside modules: what each kind is called on the board, and which can be
# published on their own (a file's state is its module item's, and it has none).
_ROOT_TYPES = {'page': 'Page', 'assignment': 'Assignment', 'new_quiz': 'Quiz',
               'classic_quiz': 'Quiz', 'file': 'File'}
PUBLISHABLE_KINDS = ('page', 'assignment', 'new_quiz', 'classic_quiz')


def root_kind(abs_path, entry):
    """What a file outside modules is in Canvas: page, assignment, new_quiz,
    classic_quiz or file. From the sync map when it says, else from the file."""
    if isinstance(entry, dict) and entry.get('canvas_kind') in _ROOT_TYPES:
        return entry['canvas_kind']
    if not abs_path.endswith(('.qmd', '.md', '.json')):
        return 'file'
    meta = _canvas_meta(abs_path)
    ctype = meta.get('type')
    if ctype == 'new_quiz' or meta.get('quiz_engine') == 'new':
        return 'new_quiz'
    if ctype == 'quiz' or abs_path.endswith('.json'):
        return 'classic_quiz'
    if ctype == 'assignment':
        return 'assignment'
    return 'page'


# A New Quiz is its assignment, so it goes through the assignments API.
_GET = {'page': 'get_page', 'assignment': 'get_assignment', 'new_quiz': 'get_assignment',
        'classic_quiz': 'get_quiz', 'file': 'get_file'}


def content_object(course, kind, canvas_id):
    """What a file is in Canvas, by its kind (root_kind) and its id in the sync map."""
    return getattr(course, _GET[kind])(canvas_id)


def _root_rows(course, content_root, layout, sync_map, root_lm, path_to_last_synced,
               drifted_paths, pages_by_key, page_updated, local_item, with_drift=False):
    """One row per file outside modules, shaped like a module item row (#60).

    Their Canvas object is looked up by the id in the sync map: pages from the
    listing already fetched, assignments and classic quizzes with one listing
    each, and only when a file of that kind is there. A file with no id, or
    whose object is gone from Canvas, is "Not synced".
    """
    if not layout.root_items:
        return []
    kinds = {}
    for rel in layout.root_items:
        kinds[rel] = root_kind(os.path.join(content_root, rel.replace('/', os.sep)), sync_map.get(rel))
    needed = set(kinds.values())
    assignments, quizzes = {}, {}
    if needed & {'assignment', 'new_quiz'}:
        assignments = {str(a.id): a for a in course.get_assignments()}
    if 'classic_quiz' in needed:
        quizzes = {str(q.id): q for q in course.get_quizzes()}

    rows = []
    for rel in layout.root_items:
        entry = sync_map.get(rel)
        canvas_id = entry.get('id') if isinstance(entry, dict) else entry
        kind = kinds[rel]
        obj = None
        if canvas_id is not None:
            key = str(canvas_id)
            if kind == 'page':
                obj = pages_by_key.get(key)
            elif kind in ('assignment', 'new_quiz'):
                obj = assignments.get(key)
            elif kind == 'classic_quiz':
                obj = quizzes.get(key)
            elif kind == 'file':
                try:
                    obj = course.get_file(canvas_id)
                except Exception:
                    obj = None
        row = local_item(root_lm, rel, True)
        row.update({'root': True, 'canvas_kind': kind})
        if obj is None:
            rows.append(row)
            continue
        slug = (getattr(obj, 'url', '') or '').rsplit('/', 1)[-1] if kind == 'page' else None
        if kind == 'file':
            published = not getattr(obj, 'locked', False)
        else:
            published = bool(getattr(obj, 'published', False))
        row.update({
            'title': (getattr(obj, 'title', None) or getattr(obj, 'name', None)
                      or getattr(obj, 'display_name', None) or row['title']),
            'type': _ROOT_TYPES[kind],
            'published': published,
            'content_id': canvas_id,
            'page_url': slug,
            'html_url': getattr(obj, 'html_url', None) or '',
            'updated_at': page_updated.get(slug, '') if slug else '',
            'local_only': False,
            'canvas_drift': (rel in drifted_paths) if with_drift else None,
        })
        rows.append(row)
    return rows


def _left_out(local_mod):
    """The files of a module folder that the sync leaves out, which the board offers to add.
    Not those an exam sitting makes for itself: the .seb file goes up with the page that
    links it, and the exam supervisor's guide, with the codes, must never be added."""
    mod, settings = local_mod['mod'], local_mod['settings']
    if settings.exam is None:
        return mod.unlisted
    from handlers.exam_guides import own_files
    from handlers.exam_sitting import Sitting
    own = {n.lower() for n in own_files(Sitting('', mod.dir, mod.name, settings.exam, settings))}
    return [f for f in mod.unlisted if f.lower() not in own]


def fetch_module_structure(course, content_root: str,
                          with_drift: bool = False, problems=None) -> dict:
    """Fetch Canvas module structure and match against local files.

    Returns a dict with course info and modules, each with items annotated
    with whether they exist locally.

    ``with_drift`` additionally reports, per item, whether Canvas has been
    edited since the last sync, as ``canvas_drift``. It is off by default
    because it costs one Canvas request per synced item, which would make
    opening a panel several seconds slower for an answer nobody asked for.
    Without it every item reports ``canvas_drift: None``, meaning "not
    checked" rather than "no drift".

    This is the only reliable answer for assignments. ``updated_at`` is
    fetched for pages alone, because Canvas bumps an assignment's timestamp
    for submissions, grading and due date edits, so it says nothing about
    the content. A content hash does.

    ``course`` may be None: the result then holds the local layout only, and
    ``problems`` (passed in by the caller) says why Canvas is missing.
    """
    problems = list(problems or [])
    layout = load_layout(content_root)
    sync_map = load_sync_map(content_root)

    if course is not None:
        # Backfill last_synced_at for legacy entries that were synced before this field existed
        _backfill_last_synced(sync_map)

    # Build reverse map: canvas_id -> local rel_path
    # Build last_synced lookup: rel_path -> last_synced_at ISO string
    id_to_local = {}
    path_to_last_synced = {}
    pdf_owner = {}      # str(Canvas file id) -> the study guide that renders it
    # Subheaders and external links are recorded by module item id (#46), a
    # number from another table than page/assignment ids: kept apart, so one
    # can never be taken for the other.
    module_item_to_local = {}

    def _still_on_disk(rel: str) -> bool:
        return os.path.isfile(os.path.join(content_root, rel.replace('/', os.sep)))

    def _claim(key, rel_path: str):
        """Bind a Canvas id to a local path, preferring one that still exists.

        Two paths can carry the same id. Renaming a file leaves the old key in
        the map, and the title-search fallback in the handlers then re-attaches
        the new name to the same Canvas page, so both keys point at it. Plain
        last-write-wins let whichever sorted later win, which is how a deleted
        file came to be listed as the synced one while the file actually on
        disk was reported local-only.
        """
        incumbent = id_to_local.get(key)
        if incumbent is None or (_still_on_disk(rel_path) and not _still_on_disk(incumbent)):
            id_to_local[key] = rel_path

    for rel_path, entry in sync_map.items():
        if isinstance(entry, dict):
            canvas_id = entry.get('id')
            if canvas_id is not None:
                _claim(canvas_id, rel_path)
                _claim(str(canvas_id), rel_path)
                try:
                    _claim(int(canvas_id), rel_path)
                except (ValueError, TypeError):
                    pass
            if entry.get('module_item_id') is not None:
                module_item_to_local[str(entry['module_item_id'])] = rel_path
            # A study guide's PDF is rendered from the guide, so its Canvas
            # file belongs to the guide's source, not to a path of its own.
            if entry.get('pdf_file_id') is not None:
                pdf_owner[str(entry['pdf_file_id'])] = rel_path
            last_synced = entry.get('last_synced_at', '')
            if last_synced:
                path_to_last_synced[rel_path] = last_synced

    # One record per local module, in layout order. 'files' are every file the
    # module could match a Canvas item to: what the sync includes, plus files
    # in the folder it does not (a PDF not yet listed), so an item uploaded
    # before still finds its source.
    local_mods = []
    for mod in layout.modules:
        files = mod.items + mod.unlisted
        titles = {}
        for f in files:
            t = _title_of(os.path.join(content_root, mod.dir, f))
            if t:
                titles[f"{mod.dir}/{f}"] = t
        local_mods.append({'mod': mod, 'titles': titles,
                           'settings': load_module_settings(os.path.join(content_root, mod.dir)),
                           'paths': [f"{mod.dir}/{f}" for f in files]})

    base = {
        'course_name': None, 'course_code': '', 'course_id': None,
        'total_students': None, 'term': '', 'workflow_state': '',
        'default_view': '', 'time_zone': '', 'storage_quota_mb': None, 'created_at': '',
        'connected': course is not None,
        'problems': problems,
        'layout': {
            'mode': layout.mode,
            'problems': [p.__dict__ for p in layout.problems],
            'unlisted_dirs': layout.unlisted_dirs,
            'root_items': layout.root_items,
        },
    }

    # Titles of the files outside modules, for their rows (#60).
    root_lm = {'titles': {rel: t for rel in layout.root_items
                          for t in [_title_of(os.path.join(content_root, rel.replace('/', os.sep)))] if t}}

    def _local_item(lm, rel, canvas_known):
        """A row for a file with no Canvas item (yet)."""
        abs_p = os.path.join(content_root, rel.replace('/', os.sep))
        synced = rel in sync_map
        # Outside a module there is nothing to require it for.
        requirement = requirement_for(abs_p, lm['settings']) if 'settings' in lm else None
        return {
            'title': _display_title(rel, lm['titles'].get(rel)),
            'type': 'LocalOnly',
            'published': None,
            'indent': 0,
            'local_path': rel,
            'content_id': None,
            'page_url': None,
            'module_item_id': None,
            'html_url': None,
            'local_mtime': _iso_mtime(abs_p),
            'local_changed': _local_changed(content_root, rel, sync_map.get(rel)),
            'last_synced_at': path_to_last_synced.get(rel, ''),
            # Offline we cannot say it is missing from Canvas, only whether the
            # map remembers syncing it.
            'local_only': canvas_known or not synced,
            'offline': not canvas_known,
            'included': True,
            'requirement': requirement.label if requirement else '',
        }

    if course is None:
        modules = []
        for lm in local_mods:
            mod = lm['mod']
            modules.append({
                'name': mod.name, 'id': None, 'published': None,
                'local_dir': mod.dir, 'in_layout': True,
                'sequential': lm['settings'].require_sequential_progress is True,
                'exam': lm['settings'].exam is not None,
                'items': [_local_item(lm, p, False) for p in mod.item_paths()],
                'unlisted': _left_out(lm),
            })
        base['modules'] = modules
        base['root_rows'] = [_local_item(root_lm, rel, False) for rel in layout.root_items]
        return base

    # Batch-fetch updated_at for pages only (1 API call).
    #
    # It is not a content timestamp for anything, and the comment here used to
    # imply it was reliable for pages. It is not: publishing a page bumps it,
    # so the panel reported "Canvas newer" on a page immediately after
    # publishing it from the panel. For assignments it is worse still, moving
    # for submissions, grading and due date changes, which is why it is not
    # fetched for them at all.
    #
    # Treat it as "something happened here", never as "the content differs".
    # A content hash answers that; see with_drift above.
    page_updated = {}
    # A module item for a Page carries no content_id, only page_url, while the
    # sync map records the numeric page_id. Without this bridge a page can
    # never be matched by id, and falls back to matching on name inside its
    # module: the moment somebody renames the module in Canvas, the page looks
    # Canvas-only and its local file looks orphaned.
    page_id_by_slug = {}
    pages_by_key = {}   # page_id and slug -> the page, for files outside modules
    for p in course.get_pages():
        url = getattr(p, 'url', '') or ''
        page_updated[url] = getattr(p, 'updated_at', '')
        pages_by_key[str(getattr(p, 'page_id', ''))] = p
        pages_by_key[url.rsplit('/', 1)[-1] if url else ''] = p
        page_id = getattr(p, 'page_id', None)
        if page_id is not None:
            page_id_by_slug[url] = page_id
        slug = url.rsplit('/', 1)[-1] if url else ''
        if slug:
            page_updated[slug] = getattr(p, 'updated_at', '')
            if page_id is not None:
                page_id_by_slug[slug] = page_id

    # One pass over the sync map, not one per item. Empty and never consulted
    # unless the caller asked, so the default path makes no extra requests.
    drifted_paths = set()
    if with_drift:
        for d in check_all_drift(course, content_root, include_diff=False):
            drifted_paths.add(d['file'])

    def _id_match(item):
        """The local file for an item, from the sync map alone. No guessing."""
        if item.type in MODULE_ONLY_TYPES:
            # No content id of their own: only their recorded module item id
            # says which file they are. Looking their id up among content ids
            # could hit an unrelated page or assignment.
            return module_item_to_local.get(str(getattr(item, 'id', '')))
        item_id = (getattr(item, 'content_id', None)
                   or getattr(item, 'page_url', None)
                   or getattr(item, 'id', None))
        hit = None
        if item_id is not None:
            hit = id_to_local.get(item_id) or id_to_local.get(str(item_id))
        if not hit and item.type == 'Page':
            slug = getattr(item, 'page_url', None)
            if slug:
                hit = id_to_local.get(slug)
                if not hit:
                    pid = page_id_by_slug.get(slug)
                    if pid is not None:
                        hit = id_to_local.get(pid) or id_to_local.get(str(pid))
        return hit

    canvas_mods = []
    for module in course.get_modules():
        canvas_mods.append((module, list(module.get_module_items())))

    # Which local module is each Canvas module? By name first, because that is
    # what the sync itself uses. Renaming a module in Canvas breaks that, so
    # fall back to asking the items: whichever directory holds the files they
    # already map to is this module's directory, whatever it is called.
    by_norm = {}
    for lm in local_mods:
        by_norm.setdefault(_normalize_name(lm['mod'].name), lm)
        by_norm.setdefault(_normalize_name(lm['mod'].dir), lm)
    by_dir = {lm['mod'].dir: lm for lm in local_mods}
    mod_match = {}
    taken = set()
    for module, items in canvas_mods:
        lm = by_norm.get(_normalize_name(module.name))
        if lm is None:
            votes = {}
            for it in items:
                hit = _id_match(it)
                if hit and '/' in hit:
                    d = hit.split('/')[0]
                    votes[d] = votes.get(d, 0) + 1
            if votes:
                lm = by_dir.get(max(votes, key=votes.get))
        if lm is not None and id(lm) not in taken:
            taken.add(id(lm))
            mod_match[module.id] = lm

    def _match_item(item, lm, claimed):
        """The local path of a Canvas item inside module ``lm``, or None."""
        local_path = _id_match(item)
        if local_path:
            return local_path
        if lm is None:
            return None
        item_type = item.type
        item_title = getattr(item, 'title', 'Untitled')
        free = [p for p in lm['paths'] if p not in claimed]
        names = {_normalize_name(p.split('/')[-1]): p for p in free}
        titles = {_normalize_name(lm['titles'][p]): p for p in free if p in lm['titles']}

        norm_title = _normalize_name(item_title)
        # For File items with "(PDF)" — strip it and match against source QMD
        norm_title_alt = None
        if item_type == 'File' and '(PDF)' in item_title:
            norm_title_alt = _normalize_name(item_title.replace('(PDF)', ''))

        # Strategy 2: match by normalized filename
        for t in (norm_title, norm_title_alt):
            if t and t in names:
                return names[t]
        # Strategy 3: match by frontmatter title
        if norm_title in titles:
            return titles[norm_title]
        # Strategy 4: substring match on filename or frontmatter title
        check = [t for t in (norm_title, norm_title_alt) if t]
        for table in (names, titles):
            for local_norm, local_rel in table.items():
                if local_norm and any(local_norm in t or t in local_norm for t in check):
                    return local_rel
        return None

    def _canvas_row(module, item, local_path):
        item_type = item.type
        updated_at = ''
        if item_type == 'Page':
            # Look up updated_at, pages only. A hint that something moved,
            # not evidence that the content did. See the note above.
            updated_at = page_updated.get(getattr(item, 'page_url', ''), '')
        row = {
            'title': getattr(item, 'title', 'Untitled'),
            'type': item_type,
            'published': getattr(item, 'published', False),
            'indent': getattr(item, 'indent', 0),
            'local_path': local_path,
            'content_id': getattr(item, 'content_id', None),
            'page_url': getattr(item, 'page_url', None),
            'module_item_id': getattr(item, 'id', None),
            'html_url': getattr(item, 'html_url', None) or '',
            'updated_at': updated_at,
            'local_mtime': _iso_mtime(os.path.join(content_root, local_path.replace('/', os.sep))) if local_path else '',
            # True changed, False unchanged, None no fingerprint to compare.
            'local_changed': _local_changed(content_root, local_path, sync_map.get(local_path)) if local_path else None,
            'last_synced_at': path_to_last_synced.get(local_path, '') if local_path else '',
            # True drifted, False checked and clean, None not checked.
            'canvas_drift': (local_path in drifted_paths) if (with_drift and local_path) else None,
            'requirement': canvas_requirement(getattr(item, 'completion_requirement', None)).label,
        }
        external_url = getattr(item, 'external_url', None)
        if external_url:
            row['external_url'] = external_url
        if item_type in MODULE_ONLY_TYPES and local_path and row['local_changed'] is False:
            # The file is as it was synced, so Canvas should say what it says.
            # These items have nothing but these fields, all already fetched,
            # so this is a full drift check at no cost (#46).
            differences = module_only_drift(item, os.path.join(content_root, local_path.replace('/', os.sep)))
            if differences is not None:
                row['canvas_drift'] = bool(differences)
                if differences:
                    row['drift_detail'] = '; '.join(differences)
        elif item_type in MODULE_ONLY_TYPES and local_path and row['local_changed'] is None:
            # No sync record (an imported link, or one synced before #46), so
            # there is no last sync to say which side moved. The comparison
            # itself needs none: Canvas and the file either agree or not.
            differences = module_only_drift(item, os.path.join(content_root, local_path.replace('/', os.sep)))
            if differences is not None:
                row['matches_file'] = not differences
                if differences:
                    row['drift_detail'] = '; '.join(differences)
        return row

    def _module_rows(module, items, lm):
        mod = lm['mod'] if lm else None
        included = set(mod.item_paths()) if mod else set()
        claimed = set()
        matched = {}
        guide_pdfs = {}     # id(item) -> guide path, for a study guide's PDF
        for it in items:
            owner = pdf_owner.get(str(getattr(it, 'content_id', None))) \
                if it.type == 'File' else None
            if owner:
                # Shown with its guide, but not claiming the guide's path: the
                # page item matches that, and the PDF keeps its Canvas place.
                guide_pdfs[id(it)] = owner
                continue
            p = _match_item(it, lm, claimed)
            if p and p not in claimed:
                claimed.add(p)
                matched[id(it)] = p
        if mod is None:
            return [_canvas_row(module, it, matched.get(id(it)) or guide_pdfs.get(id(it)))
                    for it in items]

        local_paths = mod.item_paths()
        # Canvas items matched to a file the layout does not include (a PDF
        # nobody listed) keep their Canvas place, flagged.
        rows = []
        for l, c in _interleave(local_paths, items, lambda it: matched.get(id(it)) if matched.get(id(it)) in included else None,
                                 key=lambda p: p):
            if c is None:
                rows.append(_local_item(lm, l, True))
            else:
                row = _canvas_row(module, c, l or matched.get(id(c)) or guide_pdfs.get(id(c)))
                if row['local_path'] and row['local_path'] not in included:
                    row['included'] = False
                rows.append(row)
        return rows

    modules = []
    pairs = _interleave(local_mods, canvas_mods, lambda cm: mod_match.get(cm[0].id))
    for lm, cm in pairs:
        if cm is None:
            mod = lm['mod']
            modules.append({
                'name': mod.name, 'id': None, 'published': None,
                'local_dir': mod.dir, 'in_layout': True,
                'sequential': lm['settings'].require_sequential_progress is True,
                'exam': lm['settings'].exam is not None,
                'items': [_local_item(lm, p, True) for p in mod.item_paths()],
                'unlisted': _left_out(lm),
            })
            continue
        module, items = cm
        modules.append({
            'name': module.name,
            'id': module.id,
            'published': getattr(module, 'published', False),
            'local_dir': lm['mod'].dir if lm else '',
            'in_layout': lm is not None,
            # As Canvas has it, which is what students meet: it can be set by hand there.
            'sequential': bool(getattr(module, 'require_sequential_progress', False)),
            'exam': lm is not None and lm['settings'].exam is not None,
            'items': _module_rows(module, items, lm),
            'unlisted': _left_out(lm) if lm else [],
        })

    base['root_rows'] = _root_rows(course, content_root, layout, sync_map, root_lm,
                                   path_to_last_synced, drifted_paths, pages_by_key,
                                   page_updated, _local_item, with_drift)

    base.update({
        'course_name': course.name,
        'course_code': getattr(course, 'course_code', ''),
        'course_id': course.id,
        'total_students': getattr(course, 'total_students', None),
        'term': getattr(course, 'term', {}).get('name', '') if isinstance(getattr(course, 'term', None), dict) else '',
        'workflow_state': getattr(course, 'workflow_state', ''),
        'default_view': getattr(course, 'default_view', ''),
        'time_zone': getattr(course, 'time_zone', ''),
        'storage_quota_mb': getattr(course, 'storage_quota_mb', None),
        'created_at': getattr(course, 'created_at', ''),
        'modules': modules,
    })
    return base


def _file_published(abs_path, keys):
    """The published value a content file holds now (False when it has none)."""
    try:
        if abs_path.lower().endswith('.json'):
            import json
            with open(abs_path, 'r', encoding='utf-8') as f:
                node = json.load(f)
        else:
            node = fm.load(abs_path).metadata
    except Exception:
        return None
    for k in keys:
        if not isinstance(node, dict):
            return False
        node = node.get(k)
    return bool(node)


def pull_published(structure: dict, content_root: str) -> list:
    """Write Canvas's published state into the files that disagree with it.

    Publishing in Canvas leaves the file's ``canvas.published`` behind, and the
    next sync would put the old state back. Only items that exist in Canvas and
    match a local file are touched, and only when the values differ. Canvas
    wins: a published change made in the file and not yet synced is replaced.

    Returns the relative paths that were changed.
    """
    changed = []
    # Files outside modules have no module item; their own Canvas object
    # carries the state (#60).
    root = [r for r in structure.get('root_rows', [])
            if r.get('content_id') is not None and r.get('published') is not None
            and r.get('canvas_kind') in PUBLISHABLE_KINDS]
    for mod in structure.get('modules', []) + [{'items': root}]:
        for row in mod.get('items', []):
            rel = row.get('local_path')
            if not rel or row.get('included') is False:
                continue
            if not row.get('module_item_id') and not row.get('root'):
                continue
            if row.get('type') == 'SubHeader':
                continue
            abs_path = os.path.join(content_root, rel.replace('/', os.sep))
            if not os.path.isfile(abs_path):
                continue
            keys = ('canvas', 'published')
            if row.get('type') == 'File' and abs_path.lower().endswith('.qmd'):
                keys = ('canvas', 'pdf', 'published')   # a study guide's PDF
            current = _file_published(abs_path, keys)
            want = bool(row.get('published'))
            if current is None or current == want:
                continue
            if write_published_synced(content_root, rel, want, keys) is None:
                changed.append(rel)
    return changed

