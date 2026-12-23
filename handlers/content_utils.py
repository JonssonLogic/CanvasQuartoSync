import os
import re
from urllib.parse import unquote_plus
import frontmatter
import json
import shutil
from canvasapi import Canvas
from handlers.fingerprint import file_fingerprint
from handlers.log import logger
from handlers.render_workspace import real_path

# Global cache for folder names to IDs to avoid redundant API lookups
FOLDER_CACHE = {}

def is_valid_name(name):
    """
    Checks if the name starts with exactly two digits followed by an underscore.
    Example: '01_Intro' -> True, 'Intro' -> False, '1_Intro' -> False
    """
    return bool(re.match(r'^\d{2}_', name))

def parse_module_name(text):
    """
    Removes leading digits and underscore from a name (e.g. '01_Intro' -> 'Intro').
    Strictly matches 'NN_' where N is a digit.
    """
    if not text:
        return text
    match = re.match(r'^(\d{2})_(.*)', text)
    if match:
        return match.group(2)
    return text

# Handlers that title from the top-level frontmatter `title:`.
_TOP_LEVEL_TITLE_TYPES = {'page', 'assignment', 'study_guide', 'subheader', 'external_url'}
# Quiz handlers title from `canvas.title` and ignore the top-level `title:`.
_CANVAS_TITLE_TYPES = {'quiz', 'new_quiz'}


def _is_structural_quiz(file_path):
    """Mirror QuizHandler.can_handle()'s fallback scan for `:::: {.question` blocks."""
    try:
        with open(file_path, 'r', encoding='utf-8') as f:
            head = f.read(4096)
    except Exception:
        return False
    return ':::: {.question' in head or '::::{.question' in head


def expected_canvas_title(file_path):
    """
    Compute the Canvas module-item title a file would receive, WITHOUT rendering.

    Mirrors the title rule of whichever handler would claim the file, because
    `compute_insert_position()` matches local files to module items by title.
    The rule is not uniform across handlers:

      - quizzes (both engines) title from `canvas.title`;
      - every other content type titles from the top-level `title:`;
      - a file no handler claims is uploaded as a solo asset, whose module-item
        title keeps the file extension.

    Handler order matters: StudyGuideHandler runs first and also claims files
    whose name contains 'studyguide'/'kurspm', regardless of declared type.

    NOTE: this duplicates the per-handler title rules. If a handler's rule
    changes, update this helper too — tests/unit/test_single_sync.py covers the
    agreement between them.
    """
    filename = os.path.basename(file_path)
    stem, ext = os.path.splitext(filename)
    ext = ext.lower()
    # A file no handler claims is uploaded as a solo asset, extension and all.
    solo_title = parse_module_name(filename)

    try:
        if ext in ('.qmd', '.md'):
            post = frontmatter.load(file_path)
            canvas_meta = post.metadata.get('canvas') or {}
            declared = canvas_meta.get('type')

            name_lower = filename.lower()
            if (declared == 'study_guide'
                    or 'studyguide' in name_lower or 'kurspm' in name_lower):
                return post.metadata.get('title') or parse_module_name(stem)

            if declared in _CANVAS_TITLE_TYPES:
                return canvas_meta.get('title') or parse_module_name(stem)

            if declared in _TOP_LEVEL_TITLE_TYPES:
                return post.metadata.get('title') or parse_module_name(stem)

            # Classic quizzes may carry no canvas.type and are detected structurally.
            if declared is None and _is_structural_quiz(file_path):
                return canvas_meta.get('title') or parse_module_name(stem)

            return solo_title

        if ext == '.json':
            with open(file_path, 'r', encoding='utf-8') as f:
                data = json.load(f)
            if isinstance(data, dict):
                canvas_meta = data.get('canvas') or {}
                if 'questions' in data or canvas_meta.get('quiz_engine') == 'new':
                    return canvas_meta.get('title') or parse_module_name(stem)
            elif isinstance(data, list) and data and 'question_name' in data[0]:
                # Legacy list format carries no metadata, so the stem is the title.
                return parse_module_name(stem)
            return solo_title
    except Exception:
        return parse_module_name(stem)

    return solo_title

def clean_title(filename):
    """
    Removes NN_ prefix and file extension.
    Example: '05_Syllabus.pdf' -> 'Syllabus.pdf' or '02_Intro.qmd' -> 'Intro'
    """
    return parse_module_name(filename)

# System-managed namespaces for orphan cleanup
FOLDER_IMAGES = "synced-images"
FOLDER_FILES = "synced-files"

# Global set of asset IDs currently referenced in synced content
ACTIVE_ASSET_IDS = set()

def get_or_create_folder(course, folder_path, parent_folder_id=None):
    """
    Finds or creates a folder in the Canvas course files.
    """
    global FOLDER_CACHE

    # 1. Check cache first (normalized)
    cache_key = folder_path.lower()
    if cache_key in FOLDER_CACHE:
        return FOLDER_CACHE[cache_key]

    # 2. Fetch all folders and populate cache if empty
    logger.debug("    Checking for folder: %s", folder_path)
    folders = course.get_folders()
    for f in folders:
        FOLDER_CACHE[f.name.lower()] = f

    # 3. Check cache again after populating
    if cache_key in FOLDER_CACHE:
        return FOLDER_CACHE[cache_key]

    # 4. Not found, create
    logger.info("    [green]Creating folder:[/green] %s", folder_path)
    try:
        if parent_folder_id:
            new_folder = course.create_folder(name=folder_path, parent_folder_id=parent_folder_id)
        else:
            new_folder = course.create_folder(name=folder_path)

        FOLDER_CACHE[new_folder.name.lower()] = new_folder
        return new_folder
    except Exception as e:
        logger.error("    Failed to create folder '%s': %s", folder_path, e)
        raise

def record_file(content_root, local_path, file_id, file_url, fingerprint=None):
    """Record that ``local_path`` is Canvas file ``file_id``, as of its current content.

    Written after an upload, and after an import downloads a file from Canvas:
    without it the next sync takes the imported file for a new one, uploads a
    second copy and adds it to the module next to the original.
    """
    rel_path = os.path.relpath(local_path, content_root).replace('\\', '/')
    entry = {
        'source_hash': fingerprint or file_fingerprint(local_path),
        'url': file_url,
        'id': file_id,
        'last_synced_at': _now_iso(),
    }
    if _SYNC_IDENTITY:
        entry['last_synced_by'] = _SYNC_IDENTITY
    sync_map = load_sync_map(content_root)
    sync_map[rel_path] = entry
    save_sync_map(content_root, sync_map)


def upload_file(course, local_path, target_folder_name="course_files", content_root=None):
    """
    Uploads a file (image or asset) to Canvas.
    Returns a tuple (file_url, file_id).
    """
    global ACTIVE_ASSET_IDS
    if not os.path.exists(local_path):
        logger.error("    File not found: %s", local_path)
        return local_path, None

    filename = os.path.basename(local_path)

    from handlers.exam_guides import is_supervisor_guide
    if is_supervisor_guide(local_path):
        logger.error("    [red]Not uploaded:[/red] %s is a guide for the exam supervisor, with the "
                     "exam's codes. Students would see it.", filename)
        return local_path, None

    # Smart Upload Logic: skip if this exact content was uploaded before
    fingerprint = file_fingerprint(local_path)
    # A file rendered in the course mirror is recorded under its course path.
    map_path = real_path(local_path)
    if content_root:
        sync_map = load_sync_map(content_root)
        rel_path = os.path.relpath(map_path, content_root).replace('\\', '/')
        cached_entry = sync_map.get(rel_path)

        if isinstance(cached_entry, dict):
            # We strictly check url too in case it failed previously
            if cached_entry.get('url') and source_unchanged(
                    content_root, map_path, cached_entry, fingerprint,
                    legacy_mtime=os.path.getmtime(local_path)):
                # Track as active even if cached
                asset_id = cached_entry.get('id')
                if asset_id:
                    ACTIVE_ASSET_IDS.add(asset_id)
                # Entries written before files carried a sync time get one now,
                # during the sync, so the map is committed with it. Reloaded:
                # source_unchanged may have saved the map in between.
                if not cached_entry.get('last_synced_at'):
                    sync_map = load_sync_map(content_root)
                    entry = sync_map.get(rel_path)
                    if isinstance(entry, dict):
                        entry['last_synced_at'] = _now_iso()
                        save_sync_map(content_root, sync_map)
                return cached_entry.get('url'), asset_id

    folder = get_or_create_folder(course, target_folder_name)

    logger.info("    [yellow]Uploading file:[/yellow] %s", filename)
    try:
        success, json_response = folder.upload(local_path, on_duplicate='overwrite')
        if success:
            file_url = json_response.get('url')
            file_id = json_response.get('id')

            # Track as active
            if file_id:
                ACTIVE_ASSET_IDS.add(file_id)

            if content_root:
                record_file(content_root, map_path, file_id, file_url, fingerprint)

            return file_url, file_id
        else:
            logger.error("    Upload failed for %s", filename)
            return local_path, None
    except Exception as e:
        logger.error("    Failed to upload file %s: %s", filename, e)
        return local_path, None

def resolve_cross_link(course, current_file_path, link_target, base_path):
    """
    Resolves a link to a local content file (.qmd, .json) into a Canvas object URL.
    Implements JIT Stubbing: Creates the target object if it doesn't exist.
    """
    # 1. Resolve absolute local path
    if os.path.isabs(link_target):
        abs_target_path = link_target
    else:
        abs_target_path = os.path.normpath(os.path.join(base_path, link_target))

    if not os.path.exists(abs_target_path):
        logger.warning("    Link target not found: %s", link_target)
        return link_target

    filename = os.path.basename(abs_target_path)
    ext = os.path.splitext(filename)[1].lower()

    # 2. Determine Title and Type
    target_title = None
    target_type = None

    try:
        if ext == '.qmd':
            post = frontmatter.load(abs_target_path)
            canvas_meta = post.metadata.get('canvas', {})
            if not canvas_meta:
                # No canvas metadata — this is a downloadable file, not a Canvas content item
                return None
            # Title can be under canvas or at root
            target_title = canvas_meta.get('title') or post.metadata.get('title') or parse_module_name(os.path.splitext(filename)[0])
            target_type = canvas_meta.get('type')
            if not target_type:
                # Classic quizzes carry no `canvas.type` (they're detected
                # structurally). Recognise them by a `quiz_type` setting or inline
                # question blocks; otherwise default to a page.
                body = post.content or ''
                if 'quiz_type' in canvas_meta or re.search(r':::+\s*\{\.question', body):
                    target_type = 'quiz'
                else:
                    target_type = 'page'

        elif ext == '.json':
            # Check if New Quiz JSON
            with open(abs_target_path, 'r', encoding='utf-8') as f:
                data = json.load(f)
            canvas_meta = data.get('canvas', {})
            target_title = canvas_meta.get('title', parse_module_name(os.path.splitext(filename)[0]))
            if canvas_meta.get('quiz_engine') == 'new':
                target_type = 'new_quiz'
            else:
                target_type = 'quiz'

        else:
            return link_target

    except Exception as e:
        logger.error("    Failed to parse target %s: %s", filename, e)
        return link_target

    # 3. Find or Create Stub in Canvas
    canvas_url = link_target # Fallback

    if target_type == 'page':
        pages = course.get_pages(search_term=target_title)
        target_obj = None
        for p in pages:
            if p.title == target_title:
                target_obj = p
                break

        if not target_obj:
            logger.info("    [green]Creating stub page:[/green] %s", target_title)
            target_obj = course.create_page(wiki_page={'title': target_title, 'published': False, 'body': '<i>Placeholder for future sync.</i>'})

        canvas_url = target_obj.html_url

    elif target_type == 'assignment':
        assignments = course.get_assignments(search_term=target_title)
        target_obj = None
        for a in assignments:
            if a.name == target_title:
                target_obj = a
                break

        if not target_obj:
            logger.info("    [green]Creating stub assignment:[/green] %s", target_title)
            target_obj = course.create_assignment(assignment={'name': target_title, 'published': False})

        canvas_url = target_obj.html_url

    elif target_type == 'quiz':
        quizzes = course.get_quizzes(search_term=target_title)
        target_obj = None
        for q in quizzes:
            if q.title == target_title:
                target_obj = q
                break

        if not target_obj:
             logger.info("    [green]Creating stub quiz:[/green] %s", target_title)
             target_obj = course.create_quiz(quiz={'title': target_title, 'published': False, 'quiz_type': 'assignment'})

        canvas_url = target_obj.html_url

    elif target_type == 'new_quiz':
        assignments = course.get_assignments(search_term=target_title)
        target_obj = None
        for a in assignments:
            if a.name == target_title:
                target_obj = a
                break

        if not target_obj:
            logger.info("    [green]Creating stub new quiz:[/green] %s", target_title)
            from handlers.new_quiz_api import NewQuizAPIClient, resolve_credentials
            # New Quizzes use a separate REST API. No content_root here, so
            # credentials come from the env or the course's own connection.
            api_url, api_token = resolve_credentials(course)
            client = NewQuizAPIClient(api_url, api_token)

            quiz_payload = {
                'title': target_title,
                'published': False
            }
            try:
                created_quiz = client.create_quiz(course.id, quiz_payload)
                target_obj = course.get_assignment(created_quiz['id'])
            except Exception as e:
                logger.error("    Failed to create new quiz stub: %s", e)
                return canvas_url

        canvas_url = target_obj.html_url

    return canvas_url

def process_content(content, base_path, course, content_root=None):
    """
    Main entry point. Scans for images AND file/content links.
    Fenced code blocks are protected from processing.
    """

    # --- 0. Protect fenced code blocks from link/image processing ---
    code_blocks = {}
    block_counter = [0]

    def protect_code_block(match):
        placeholder = f"\x00CODE_BLOCK_{block_counter[0]}\x00"
        code_blocks[placeholder] = match.group(0)
        block_counter[0] += 1
        return placeholder

    content = re.sub(r'```[\s\S]*?```', protect_code_block, content)

    # --- 1. Process Images (![...](...)) ---
    def image_replacer(match):
        alt_text = match.group(1)
        rel_path = match.group(2)

        if rel_path.startswith(('http://', 'https://', 'data:')):
            return match.group(0)

        if os.path.isabs(rel_path):
            abs_path = rel_path
        else:
            abs_path = os.path.normpath(os.path.join(base_path, rel_path))

        # Upload to namespaced folder
        new_url, file_id = upload_file(course, abs_path, FOLDER_IMAGES, content_root=content_root)

        if file_id and new_url:
            ext = os.path.splitext(abs_path)[1].lower()
            if '?' in new_url:
                base_part, query_part = new_url.split('?', 1)
                if not base_part.endswith(ext):
                    new_url = f"{base_part}{ext}?{query_part}"

            return f"![{alt_text}]({new_url})"

        return f"![{alt_text}]({rel_path})"

    # Regex for images
    content = re.sub(r'!\[(.*?)\]\((.*?)\)', image_replacer, content)

    # --- 1b. Process HTML <img src="..."> tags ---
    def img_tag_replacer(match):
        full_tag = match.group(0)
        src = match.group(1)

        if src.startswith(('http://', 'https://', 'data:')):
            return full_tag

        if os.path.isabs(src):
            abs_path = src
        else:
            abs_path = os.path.normpath(os.path.join(base_path, src))

        new_url, file_id = upload_file(course, abs_path, FOLDER_IMAGES, content_root=content_root)

        if file_id and new_url:
            ext = os.path.splitext(abs_path)[1].lower()
            if '?' in new_url:
                base_part, query_part = new_url.split('?', 1)
                if not base_part.endswith(ext):
                    new_url = f"{base_part}{ext}?{query_part}"
            return full_tag.replace(src, new_url)

        return full_tag

    content = re.sub(r'<img\s[^>]*?src=["\']([^"\']+)["\']', img_tag_replacer, content)

    # --- 2. Process File/Content Links ([...](...)) ---
    def link_replacer(match):
        link_text = match.group(1)
        rel_path = match.group(2)

        if rel_path.startswith(('http://', 'https://', 'data:', '#', 'mailto:')):
            return match.group(0)

        # An exam sitting's receipt page: the sitting's own quit URL (#68).
        if rel_path.strip().lower() == 'seb:quit':
            from handlers.exam_sitting import sitting_quit_url
            url = sitting_quit_url(course, base_path)
            if url:
                return f"[{link_text}]({url})"
            logger.error("    [red]seb:quit only works on the receipt page of an exam sitting[/red] "
                         "(a module folder whose _module.yml has an exam: block with a "
                         "quit_token). The link is left as it is.")
            return match.group(0)

        # A cross-link may carry a fragment: KursPM.qmd#projektredovisning.
        # Split it off before anything touches the path. Without this,
        # os.path.splitext() below reads the extension as
        # ".qmd#projektredovisning", which is not in content_extensions, so the
        # link never resolves to a Canvas page and the file is uploaded as an
        # attachment instead. The fragment is reattached to the resolved URL:
        # Canvas keeps heading ids and in-page anchor hrefs, verified against a
        # live course, so it still works once the page is synced.
        rel_path, sep, frag = rel_path.partition('#')
        fragment = sep + frag if sep else ''

        if os.path.isabs(rel_path):
            abs_path = rel_path
        else:
            abs_path = os.path.normpath(os.path.join(base_path, rel_path))

        ext = os.path.splitext(rel_path)[1].lower()

        content_extensions = ['.qmd', '.json']

        if ext in content_extensions:
            new_url = resolve_cross_link(course, os.path.join(base_path, "current_context"), rel_path, base_path)
            if new_url is not None:
                return f"[{link_text}]({new_url}{fragment})"
            # resolve_cross_link returned None — no canvas metadata, fall through to file upload

        # Asset Upload (PDF, ZIP, DOCX, PY, IPYNB, QMD templates, etc)
        new_url, file_id = upload_file(course, abs_path, FOLDER_FILES, content_root=content_root)
        if file_id:
            api_url = course._requester.original_url
            preview_url = f"{api_url}/courses/{course.id}/files/{file_id}"
            return f"[{link_text}]({preview_url}{fragment})"
        return f"[{link_text}]({new_url}{fragment})"

    pattern_links = r'(?<!\!)\[(.*?)\]\((.*?)\)'
    content = re.sub(pattern_links, link_replacer, content)

    # --- 3. Restore protected code blocks ---
    for placeholder, original in code_blocks.items():
        content = content.replace(placeholder, original)

    return content

import time
import shutil

def safe_delete_file(path, retries=5, delay=0.5):
    """
    Attempts to delete a file multiple times if it's locked by another process.
    """
    if not os.path.exists(path):
        return

    for i in range(retries):
        try:
            os.remove(path)
            logger.debug("    Deleted file: %s", os.path.basename(path))
            return
        except PermissionError:
            if i < retries - 1:
                logger.debug("    File locked, retrying %d/%d...", i + 1, retries)
                time.sleep(delay)
            else:
                logger.error("    Could not delete %s after %d attempts", path, retries)
        except Exception as e:
            logger.error("    Failed to delete file %s: %s", path, e)
            break

def safe_delete_dir(path, retries=5, delay=0.5):
    """
    Attempts to delete a directory and its contents multiple times.
    """
    if not os.path.exists(path):
        return

    for i in range(retries):
        try:
            shutil.rmtree(path)
            logger.debug("    Deleted directory: %s", os.path.basename(path))
            return
        except PermissionError:
            if i < retries - 1:
                logger.debug("    Directory locked, retrying %d/%d...", i + 1, retries)
                time.sleep(delay)
            else:
                logger.error("    Could not delete directory %s after %d attempts", path, retries)
        except Exception as e:
            logger.error("    Failed to delete directory %s: %s", path, e)
            break

# --- Sync Mapping Utilities ---

# The sync map stores Canvas object ids: page_id, assignment id, file id. Those
# numbers only mean anything inside the course they came from. Page 191522 in
# one course is an unrelated page, or nothing at all, in another.
#
# The map never recorded which course it described. So nothing stopped a content
# folder being synced to one course and then pointed at another: every lookup
# returns an id from the first course, and the sync either edits objects in that
# course or, where the id no longer resolves, creates duplicates alongside the
# real ones. Neither outcome reports an error, because from the tool's point of
# view every id resolved fine. The damage is silent and lands in a live course.
#
# This stopped being theoretical once authors started keeping a personal sandbox
# course next to the course they teach, which is the normal setup as soon as more
# than one person edits the same content.
#
# The id lives under a reserved top-level key, deliberately not a dict. The one
# place that walks the map (drift_detector.check_all_drift) skips it through its
# existing isinstance(entry, dict) guard, and every other reader looks entries up
# by relative path, so no existing consumer sees it.

MAP_COURSE_KEY = "_course_id"


def get_map_course_id(sync_map):
    """Return the Canvas course id a sync map was built against, or None."""
    raw = sync_map.get(MAP_COURSE_KEY)
    if raw is None:
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def sync_map_has_entries(sync_map):
    """True if the map holds at least one real file entry."""
    return any(key != MAP_COURSE_KEY for key in sync_map)


def verify_sync_map_course(content_root, course_id, course_name=None):
    """Refuse to sync when this folder's sync map belongs to a different course.

    Returns True when it is safe to continue, False when the caller must stop.
    Also makes ``course_id`` the folder's active course, so every later
    load_sync_map reads the map this check approved.

    First, the folder may already hold a map for another course and none for
    this one. That is a second course only when config.toml names it in
    [courses]: it then starts its own map, and the other course's map is kept
    as it is. A course that is not named is refused, as below, because a typo
    in course_id must not quietly start publishing a whole course somewhere.

    Then, for the map this course uses, four cases:

    No map, or a map with no file entries yet
        Nothing can be wrong. Stamp the course and continue.

    Entries but no stamp
        Every map written before this check existed looks like this, so refusing
        would wall off every current user on their first run after upgrading.
        The current course is adopted instead, with a warning that names it. The
        warning fires once per folder, at the only moment the author can still
        say "that is not the course I built this in".

    Stamped, and it matches
        Continue silently.

    Stamped, and it does not match
        Stop. This is the case the function exists for.
    """
    try:
        course_id = int(course_id)
    except (TypeError, ValueError):
        return True  # No usable id to compare against; other checks handle this.

    from handlers.config import set_active_course, clear_active_course

    ok = _verify_map_for(content_root, course_id, course_name)
    # Approved: every later read and write uses this course's map. Refused:
    # readers such as the Course Board keep seeing the map that is there.
    if ok:
        set_active_course(content_root, course_id)
    else:
        clear_active_course(content_root)
    return ok


def _verify_map_for(content_root, course_id, course_name):
    from handlers.config import get_course_targets, course_name_for

    label = f"'{course_name}' (id {course_id})" if course_name else f"id {course_id}"
    path = get_sync_map_path(content_root, course_id)
    default = os.path.join(content_root, SYNC_MAP_NAME)

    if path != default and not os.path.exists(path):
        other = _map_file_course(default)
        if course_id not in get_course_targets(content_root).values():
            _log_wrong_course(content_root, other, label, course_id)
            return False
        logger.info(
            "    [cyan]First sync to %s.[/cyan] It gets its own sync map, %s. "
            "Course %s%s keeps %s.",
            label, os.path.basename(path), other,
            _named(course_name_for(content_root, other)), SYNC_MAP_NAME,
        )

    sync_map = read_sync_map_file(path)
    mapped = get_map_course_id(sync_map)

    if mapped == course_id:
        return True

    if mapped is None:
        if sync_map_has_entries(sync_map):
            logger.warning(
                "    [yellow]This sync map has no course recorded.[/yellow] Adopting %s. "
                "If this folder was ever synced to a different course, stop now and delete "
                "%s, or the next sync will edit the wrong course.",
                label, path,
            )
        sync_map[MAP_COURSE_KEY] = course_id
        write_sync_map_file(path, sync_map)
        return True

    # A per-course map stamped with another course: someone copied or renamed
    # a map file by hand. Same danger, same answer.
    _log_wrong_course(content_root, mapped, label, course_id)
    return False


def _named(name):
    return f' ("{name}")' if name else ''


def _log_wrong_course(content_root, mapped, label, course_id):
    from handlers.config import course_name_for
    logger.error(
        "    [red]Wrong course.[/red] This folder's sync map was built against course %s%s, "
        "but the target is %s. Its Canvas ids do not exist in the target course, so syncing "
        "would edit the wrong objects or create duplicates.\n"
        "    To sync this folder to both courses, name them in config.toml, and each keeps "
        "its own sync map:\n\n"
        "        course_id = \"live\"\n\n"
        "        \\[courses]\n"      # escaped: rich would read [courses] as markup
        "        live     = %s\n"
        "        training = %s\n\n"
        "    Pick the course with course_id (or --course-id training). "
        "Or set course_id back to %s.",
        mapped, _named(course_name_for(content_root, mapped)), label,
        course_id, mapped, mapped,
    )


# One folder can be synced to several courses (the [courses] table in
# config.toml), and each needs its own map. The first course a folder is
# synced to keeps the plain name, so a folder with one course looks exactly as
# it always did. Any other course gets a file named after its id:
#
#     .canvas_sync_map.json         the first course, e.g. the sandbox (74)
#     .canvas_sync_map.17671.json   a second course
#
# Which file a course uses follows from the files themselves: its own file if
# it has one, else the plain map if that is unclaimed or stamped with this
# course, else a new file of its own. No setting to keep in step, and renaming
# a course in [courses] changes nothing.

SYNC_MAP_NAME = ".canvas_sync_map.json"


def course_sync_map_name(course_id):
    return f".canvas_sync_map.{course_id}.json"


def is_sync_map_file(name):
    """True for the plain sync map and every per-course one."""
    return name == SYNC_MAP_NAME or bool(re.fullmatch(r"\.canvas_sync_map\.\d+\.json", name))


def all_sync_map_paths(content_root):
    """Every sync map in the folder, the plain one first."""
    try:
        names = os.listdir(content_root)
    except OSError:
        return []
    found = sorted(n for n in names if is_sync_map_file(n) and n != SYNC_MAP_NAME)
    if SYNC_MAP_NAME in names:
        found.insert(0, SYNC_MAP_NAME)
    return [os.path.join(content_root, n) for n in found]


def _map_file_course(path):
    """The course a map file is stamped with, or None (missing, unstamped, unreadable)."""
    if not os.path.exists(path):
        return None
    return get_map_course_id(read_sync_map_file(path))


def get_sync_map_path(content_root, course_id=None):
    """The map file for ``course_id``, by default the folder's active course."""
    if course_id is None:
        from handlers.config import get_active_course
        course_id = get_active_course(content_root)
    default = os.path.join(content_root, SYNC_MAP_NAME)
    if course_id is None:
        return default
    try:
        course_id = int(course_id)
    except (TypeError, ValueError):
        return default
    own = os.path.join(content_root, course_sync_map_name(course_id))
    if os.path.exists(own):
        return own
    claimed = _map_file_course(default)
    if claimed is None or claimed == course_id:
        return default
    return own


def rekey_all_sync_maps(content_root, renames, skip=None):
    """Apply {old rel path: new rel path} to every sync map but ``skip``.

    A rename is a fact about the folder, not about one course, so every
    course's map follows it. Returns the number of keys moved.
    """
    moved = 0
    for path in all_sync_map_paths(content_root):
        if skip and os.path.normcase(os.path.abspath(path)) == os.path.normcase(os.path.abspath(skip)):
            continue
        sync_map = read_sync_map_file(path)
        changed = False
        for old, new in renames.items():
            if old != new and old in sync_map:
                sync_map[new] = sync_map.pop(old)
                changed = True
                moved += 1
        if changed:
            write_sync_map_file(path, sync_map)
    return moved


def load_sync_map(content_root):
    return read_sync_map_file(get_sync_map_path(content_root))


def read_sync_map_file(path):
    if os.path.exists(path):
        try:
            with open(path, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception as e:
            logger.error("    Failed to load sync map: %s", e)
    return {}


def save_sync_map(content_root, sync_map):
    write_sync_map_file(get_sync_map_path(content_root), sync_map)


def write_sync_map_file(path, sync_map):
    # Sorted, UTF-8 and LF so the file is stable under git: two people's syncs
    # change entries in predictable places, and a diff reads "Föreläsningar"
    # rather than "Föreläsningar".
    try:
        with open(path, 'w', encoding='utf-8', newline='\n') as f:
            json.dump(sync_map, f, indent=4, sort_keys=True, ensure_ascii=False)
            f.write('\n')
    except Exception as e:
        logger.error("    Failed to save sync map: %s", e)

def get_mapped_id(content_root, file_path):
    """
    Returns the Canvas ID for a local file path.
    Also returns metadata if available (e.g. source_hash).
    """
    rel_path = os.path.relpath(file_path, content_root).replace('\\', '/')
    sync_map = load_sync_map(content_root)
    entry = sync_map.get(rel_path)

    if isinstance(entry, dict):
        return entry.get('id'), entry
    return entry, None


# Who is syncing, as Canvas knows them. Set once per run by sync_to_canvas
# after connecting, and written next to last_synced_at so a shared map can say
# who published what. Empty when unknown (tests, older callers).
_SYNC_IDENTITY = ''


def set_sync_identity(name):
    global _SYNC_IDENTITY
    _SYNC_IDENTITY = name or ''


def sync_identity():
    return _SYNC_IDENTITY


def _now_iso():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def save_mapped_id(content_root, file_path, canvas_id, source_hash=None):
    """
    Saves the Canvas ID and the source fingerprint it was published from.
    """
    rel_path = os.path.relpath(file_path, content_root).replace('\\', '/')
    sync_map = load_sync_map(content_root)

    if source_hash is not None:
        entry = {
            'id': canvas_id,
            'source_hash': source_hash,
            'last_synced_at': _now_iso(),
        }
        if _SYNC_IDENTITY:
            entry['last_synced_by'] = _SYNC_IDENTITY
        sync_map[rel_path] = entry
    else:
        # Backward compatibility / simple ID
        sync_map[rel_path] = canvas_id

    save_sync_map(content_root, sync_map)


def save_module_item_record(content_root, file_path, module_item_id, kind, source_hash):
    """Record a subheader or external link: items that exist only in a module (#46).

    They have no content object of their own, so the entry keeps the *module item*
    id as ``module_item_id`` and has no ``id``: everything that reads ``id`` takes
    it for a page, assignment, quiz or file id, and a module item id would be
    mistaken for one. Written only when something changed, so a shared map is
    not rewritten on every sync. Returns True if it was written.
    """
    rel_path = os.path.relpath(file_path, content_root).replace('\\', '/')
    sync_map = load_sync_map(content_root)
    old = sync_map.get(rel_path)
    if (isinstance(old, dict) and str(old.get('module_item_id')) == str(module_item_id)
            and old.get('source_hash') == source_hash and old.get('canvas_kind') == kind):
        return False
    entry = {
        'module_item_id': module_item_id,
        'canvas_kind': kind,
        'source_hash': source_hash,
        'last_synced_at': _now_iso(),
    }
    if _SYNC_IDENTITY:
        entry['last_synced_by'] = _SYNC_IDENTITY
    sync_map[rel_path] = entry
    save_sync_map(content_root, sync_map)
    return True


def mapped_module_item_id(content_root, file_path):
    """The module item id recorded for a subheader or external link, or None."""
    if not content_root:
        return None
    rel_path = os.path.relpath(file_path, content_root).replace('\\', '/')
    entry = load_sync_map(content_root).get(rel_path)
    return entry.get('module_item_id') if isinstance(entry, dict) else None


def source_unchanged(content_root, file_path, map_entry, fingerprint, legacy_mtime=None):
    """Has the source been published exactly as it is now?

    Compares the fingerprint recorded at the last publish (see
    handlers/fingerprint.py) with the current one.

    Maps written before fingerprints have an ``mtime`` instead. If that still
    matches, the file is unchanged since it was published on this machine, so
    its fingerprint is recorded and the mtime dropped, without re-rendering.
    Otherwise the file renders once and gets a fingerprint the normal way. No
    user action, and the map converts itself one entry at a time.
    """
    if not isinstance(map_entry, dict):
        return False
    stored = map_entry.get('source_hash')
    if stored is not None:
        return stored == fingerprint
    if legacy_mtime is not None and map_entry.get('mtime') == legacy_mtime:
        if content_root:
            rel_path = os.path.relpath(file_path, content_root).replace('\\', '/')
            sync_map = load_sync_map(content_root)
            entry = sync_map.get(rel_path)
            if isinstance(entry, dict):
                entry['source_hash'] = fingerprint
                entry.pop('mtime', None)
                save_sync_map(content_root, sync_map)
        return True
    return False

def prune_orphaned_assets(course):
    """
    Deletes files from namespaced folders that are no longer in ACTIVE_ASSET_IDS.
    """
    global ACTIVE_ASSET_IDS
    logger.info("[bold cyan]Cleaning up unused files...[/bold cyan]")
    logger.debug("  Tracking %d active assets", len(ACTIVE_ASSET_IDS))

    deleted_count = 0
    managed_folders = [FOLDER_IMAGES, FOLDER_FILES]

    for folder_name in managed_folders:
        try:
            folder = get_or_create_folder(course, folder_name)
            files = folder.get_files()
            for f in files:
                if f.id not in ACTIVE_ASSET_IDS:
                    logger.info("  [red]Deleting unused file:[/red] %s (ID: %s) from %s", f.filename, f.id, folder_name)
                    f.delete()
                    deleted_count += 1
        except Exception as e:
            logger.error("  Failed to clean up folder %s: %s", folder_name, e)

    if deleted_count > 0:
        logger.info("  [green]Cleanup complete.[/green] Removed %d unused files.", deleted_count)
    else:
        logger.info("  [green]Cleanup complete.[/green] No unused files found.")


def read_lines(path):
    """A text file's lines without their endings, and the ending to write them back with.

    For edits that change one line and keep the rest as written. A file need
    not use one line ending throughout: a question appended on Windows brings
    CRLF into a file written with LF. So lines are split at either ending, and
    ``write_lines`` writes them all back with the ending of the first line.
    """
    with open(path, 'r', encoding='utf-8', newline='') as f:
        text = f.read()
    first = text.find('\n')
    nl = '\r\n' if first > 0 and text[first - 1] == '\r' else '\n'
    return text.replace('\r\n', '\n').split('\n'), nl


def write_lines(path, lines, nl):
    """Write lines from ``read_lines`` back, each ending in ``nl``."""
    with open(path, 'w', encoding='utf-8', newline='') as f:
        f.write(nl.join(lines))


def write_published(file_path, published, keys=('canvas', 'published')):
    """Write a published state into a content file, so the next sync agrees.

    The Course Board's publish toggle changes Canvas directly. Without this
    the file keeps its old value and the next sync puts it back (#48).

    A .qmd is edited line by line inside its frontmatter: only the one value
    changes, and the author's key order, comments and quoting stay. ``keys``
    is the path to the value, ``('canvas', 'pdf', 'published')`` for a study
    guide's PDF. A .json quiz is rewritten with its ``canvas.published`` set.

    Returns None on success, or why the file was left alone.
    """
    value = 'true' if published else 'false'
    if file_path.lower().endswith('.json'):
        try:
            with open(file_path, 'r', encoding='utf-8') as f:
                data = json.load(f)
        except (OSError, ValueError) as e:
            return f'could not read {os.path.basename(file_path)}: {e}'
        node = data
        for k in keys[:-1]:
            node = node.setdefault(k, {})
            if not isinstance(node, dict):
                return f'"{k}" in {os.path.basename(file_path)} is not an object'
        node[keys[-1]] = bool(published)
        with open(file_path, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=4, ensure_ascii=False)
            f.write('\n')
        return None

    if not file_path.lower().endswith('.qmd'):
        return f'{os.path.basename(file_path)} has no frontmatter to hold the published state'

    lines, nl = read_lines(file_path)

    if not lines or lines[0].strip() != '---':
        # No frontmatter yet: give it one holding just this value.
        head = ['---']
        for depth, k in enumerate(keys[:-1]):
            head.append('  ' * depth + f'{k}:')
        head.append('  ' * (len(keys) - 1) + f'{keys[-1]}: {value}')
        head.append('---')
        lines = head + lines
    else:
        end = next((i for i in range(1, len(lines)) if lines[i].strip() in ('---', '...')), None)
        if end is None:
            return f'the frontmatter in {os.path.basename(file_path)} is not closed'

        def indent_of(line):
            return len(line) - len(line.lstrip(' '))

        # Walk down the key path. [start, stop) is the block that holds the
        # children of the key found so far, and ``indent`` their indentation.
        start, stop, indent, parent = 1, end, 0, None
        for depth, k in enumerate(keys):
            found = None
            for i in range(start, stop):
                s = lines[i].strip()
                if not s or s.startswith('#'):
                    continue
                if indent_of(lines[i]) == indent and re.match(rf'{re.escape(k)}\s*:', s):
                    found = i
                    break
            last = depth == len(keys) - 1
            if found is None:
                # Add the rest of the path at the end of the current block,
                # after its last non-blank line.
                at = start
                for i in range(start, stop):
                    if lines[i].strip():
                        at = i + 1
                new = []
                for d, kk in enumerate(keys[depth:-1]):
                    new.append(' ' * (indent + 2 * d) + f'{kk}:')
                new.append(' ' * (indent + 2 * (len(keys) - 1 - depth)) + f'{keys[-1]}: {value}')
                lines[at:at] = new
                break
            if last:
                m = re.match(r'^(\s*[^:]+:\s*)([^#]*?)(\s*#.*)?$', lines[found])
                lines[found] = m.group(1) + value + (m.group(3) or '')
                break
            rest = lines[found].split(':', 1)[1].split('#', 1)[0].strip()
            if rest:
                return (f'"{k}:" in {os.path.basename(file_path)} is written on one line; '
                        f'set {".".join(keys)} by hand')
            # The child block runs until a line at this key's indentation or less.
            child_stop = stop
            child_indent = None
            for i in range(found + 1, stop):
                s = lines[i].strip()
                if not s or s.startswith('#'):
                    continue
                if indent_of(lines[i]) <= indent:
                    child_stop = i
                    break
                if child_indent is None:
                    child_indent = indent_of(lines[i])
            start, stop = found + 1, child_stop
            indent = child_indent if child_indent is not None else indent + 2

    write_lines(file_path, lines, nl)
    return None


def canvas_file_name(name):
    """The real name of a Canvas file.

    Canvas's ``filename`` is the upload name URL-encoded (``+`` for a space,
    ``%C3%A4`` for ``ä``); ``display_name`` is what teachers see but can be
    renamed. Decoding ``filename`` gives the name the file was uploaded with.
    """
    return unquote_plus(name or '')


def extract_div_by_id(html, div_id):
    """The inner HTML of ``<div id="div_id">``, up to its own ``</div>``.

    Nested divs are counted, so a Quarto figure (``<div class="quarto-figure">``)
    inside the div does not end it early. Returns None when the id is missing.
    """
    start = re.search(rf'<div\s+id="{re.escape(div_id)}"[^>]*>', html)
    if not start:
        return None
    depth = 1
    for tag in re.finditer(r'<(/?)div\b[^>]*>', html[start.end():]):
        depth += -1 if tag.group(1) else 1
        if depth == 0:
            return html[start.end():start.end() + tag.start()].strip()
    return html[start.end():].strip()
