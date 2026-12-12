import os
import sys
import json
import argparse
import json
import sys
import re
from canvasapi import Canvas

from handlers.log import logger, setup_logging
from handlers.calendar_handler import CalendarHandler
from handlers.subheader_handler import SubHeaderHandler
from handlers.external_link_handler import ExternalLinkHandler
from handlers.content_utils import canvas_file_name, record_file, upload_file, prune_orphaned_assets, FOLDER_FILES, parse_module_name, is_valid_name, verify_sync_map_course, load_sync_map, save_sync_map, set_sync_identity, rekey_all_sync_maps, get_sync_map_path
from handlers.single_sync import build_handlers, find_or_create_module, arrange_modules, remove_stale_placements, sync_single_file
from handlers.course_layout import load_layout, is_ordered, free_name, append_item, add_module, remove_module, remove_item, reconcile_orders
from handlers.module_structure import fetch_module_structure, pull_published, write_published_synced
from handlers.module_settings import ModuleRequirements
from handlers import __version__, full_version
from handlers.config import get_api_credentials, get_course_id, load_config, course_id_error, token_hint, missing_credentials_message, ensure_api_credentials, dead_token_path
from handlers.drift_detector import check_all_drift, drift_report, forget_synced_file, forget_synced_dir
from handlers.sync_policy import SyncPolicy, set_policy, get_policy, SOLO, TEAM
from handlers.team import TeamSync, TeamModeError
from handlers.render_workspace import render_workspace


def _normalize_name(name: str) -> str:
    """Normalize a name for fuzzy matching: lowercase, strip special chars, collapse spaces."""
    name = re.sub(r'^\d+_', '', name)  # strip leading NN_ prefix
    name = os.path.splitext(name)[0]   # strip file extension
    name = re.sub(r'[^a-z0-9åäöéü]', '', name.lower())  # keep only alphanumeric + common Swedish
    return name


def _import_single_item(course, content_root: str, item_json: str) -> dict:
    """Import a single Canvas item to a local QMD file."""
    from import_from_canvas import (
        HtmlToMarkdown, generate_page_qmd, generate_assignment_qmd,
        generate_external_link_qmd, generate_subheader_qmd, sanitize_filename
    )

    try:
        item = json.loads(item_json)
    except json.JSONDecodeError as e:
        return {'success': False, 'error': f'Invalid JSON: {e}'}

    module_dir = item.get('module_dir', '')
    item_type = item.get('item_type', '')
    title = item.get('title', 'Untitled')
    content_id = item.get('content_id')
    page_url = item.get('page_url')
    published = item.get('published', False)
    indent = item.get('indent', 0)
    external_url = item.get('external_url', '')

    # Ensure module dir exists
    mod_path = os.path.join(content_root, module_dir)
    os.makedirs(mod_path, exist_ok=True)

    converter = HtmlToMarkdown(
        sync_map=load_sync_map(content_root),
        content_root=content_root
    )

    ordered = is_ordered(content_root)
    safe_name = sanitize_filename(title)
    if ordered:
        prefix = ''
    else:
        # Determine next file index
        existing = sorted(f for f in os.listdir(mod_path) if is_valid_name(f))
        if existing:
            last_num = int(re.match(r'^(\d+)', existing[-1]).group(1))
            next_idx = last_num + 1
        else:
            next_idx = 1
        prefix = f'{next_idx:02d}_'

    def _place(filename):
        """The path to write, and in an ordered course, list it last."""
        if ordered:
            filename = free_name(mod_path, filename)
            append_item(content_root, module_dir, filename, item.get('module_name'))
        return os.path.join(mod_path, filename)

    content = ''
    ext = '.qmd'

    try:
        if item_type == 'Page' and page_url:
            page = course.get_page(page_url)
            body_html = getattr(page, 'body', '') or ''
            body_md = converter.convert(body_html)
            content = generate_page_qmd(title, body_md, published)

        elif item_type == 'Assignment' and content_id:
            assignment = course.get_assignment(content_id)
            body_html = getattr(assignment, 'description', '') or ''
            body_md = converter.convert(body_html)
            content = generate_assignment_qmd(title, body_md, assignment)

        elif item_type == 'ExternalUrl':
            new_tab = item.get('new_tab', False)
            content = generate_external_link_qmd(title, external_url, published, new_tab)

        elif item_type == 'SubHeader':
            content = generate_subheader_qmd(title, published, indent)
            ext = '.md'

        elif item_type == 'File' and content_id:
            # Download file
            try:
                file_obj = course.get_file(content_id)
                original_name = canvas_file_name(getattr(file_obj, 'filename', safe_name))
                file_path = _place(f'{prefix}{original_name}')
                file_obj.download(file_path)
                # The file is that Canvas file already: the next sync must not
                # upload it again and add a second copy to the module.
                record_file(content_root, file_path, file_obj.id, getattr(file_obj, 'url', ''))
                rel = os.path.relpath(file_path, content_root).replace('\\', '/')
                return {'success': True, 'file': rel}
            except Exception as e:
                return {'success': False, 'error': f'File download failed: {e}'}

        else:
            return {'success': False, 'error': f'Unsupported item type: {item_type}'}

    except Exception as e:
        return {'success': False, 'error': f'Canvas API error: {e}'}

    if not content:
        return {'success': False, 'error': 'No content generated'}

    filepath = _place(f'{prefix}{safe_name}{ext}')
    with open(filepath, 'w', encoding='utf-8') as f:
        f.write(content)

    rel = os.path.relpath(filepath, content_root).replace('\\', '/')
    return {'success': True, 'file': rel}


def _set_published(course, pub_json: str, content_root: str = '') -> dict:
    """Set published state for a module, a module item, or a file outside modules.

    ``target`` is ``module`` (``module_id``), ``item`` (``module_id``,
    ``item_id``) or ``content`` (``kind``, ``id``): a page, assignment or quiz
    in no module, whose state lives on the object itself (#60).

    An item's own file gets the same value written into it (``local_path``,
    relative to the content root), or the next sync would undo the toggle.
    """
    try:
        data = json.loads(pub_json)
    except json.JSONDecodeError as e:
        return {'success': False, 'error': f'Invalid JSON: {e}'}

    target = data.get('target', '')
    published = data.get('published', False)

    try:
        if target == 'module':
            module_id = data.get('module_id')
            if not module_id:
                return {'success': False, 'error': 'Missing module_id'}
            module = course.get_module(module_id)
            module.edit(module={'published': published})
            state = 'published' if published else 'unpublished'
            return {'success': True, 'message': f'Module {state}'}

        elif target == 'item':
            module_id = data.get('module_id')
            item_id = data.get('item_id')
            if not module_id or not item_id:
                return {'success': False, 'error': 'Missing module_id or item_id'}
            module = course.get_module(module_id)
            item = module.get_module_item(item_id)
            item.edit(module_item={'published': published})
            state = 'published' if published else 'unpublished'
            message = f'Item {state}'
            local_path = data.get('local_path')
            if local_path and content_root:
                abs_path = os.path.join(content_root, local_path.replace('/', os.sep))
                # A study guide's PDF row maps to the study guide's .qmd; its
                # state lives under canvas.pdf.
                keys = ('canvas', 'published')
                if getattr(item, 'type', '') == 'File' and abs_path.lower().endswith('.qmd'):
                    keys = ('canvas', 'pdf', 'published')
                why = write_published_synced(content_root, local_path, published, keys)
                if why:
                    message += f', but {local_path} was not updated: {why}'
                else:
                    message += f' and written to {local_path}'
            return {'success': True, 'message': message}

        elif target == 'content':
            # A file outside modules: no module item, so its own object (#60).
            kind, canvas_id = data.get('kind'), data.get('id')
            if not canvas_id:
                return {'success': False, 'error': 'Missing id'}
            _canvas_content(course, kind, canvas_id, 'edit', published)
            state = 'published' if published else 'unpublished'
            message = f'{kind.replace("_", " ").capitalize()} {state}'
            local_path = data.get('local_path')
            if local_path and content_root:
                why = write_published_synced(content_root, local_path, published)
                message += (f', but {local_path} was not updated: {why}' if why
                            else f' and written to {local_path}')
            return {'success': True, 'message': message}

        else:
            return {'success': False, 'error': f'Unknown target: {target}'}

    except Exception as e:
        return {'success': False, 'error': str(e)}


def _canvas_content(course, kind, canvas_id, action, published=None):
    """Publish/unpublish (``edit``) or ``delete`` a page, assignment or quiz by id.

    For files outside modules, whose state lives on the object itself (#60).
    A New Quiz is its assignment, so it goes through the assignments API.
    """
    if kind == 'page':
        obj, field = course.get_page(canvas_id), 'wiki_page'
    elif kind in ('assignment', 'new_quiz'):
        obj, field = course.get_assignment(canvas_id), 'assignment'
    elif kind == 'classic_quiz':
        obj, field = course.get_quiz(canvas_id), 'quiz'
    elif kind == 'file' and action == 'delete':
        obj, field = course.get_file(canvas_id), None
    else:
        raise ValueError(f'cannot {action} a {kind or "file of unknown kind"} outside a module')
    if action == 'delete':
        obj.delete()
    else:
        obj.edit(**{field: {'published': bool(published)}})


def _relock_module(course, content_root: str, payload_json: str) -> dict:
    """Re-lock a module's progressions, so every student is held to its current
    requirements again (``PUT .../modules/:id/relock``).

    Canvas does not lock students out of what they have already unlocked when
    requirements are added later; this is how that is done on purpose. The
    module is named by Canvas id, or by its folder or Canvas name.
    """
    try:
        data = json.loads(payload_json)
    except json.JSONDecodeError as e:
        return {'success': False, 'error': f'Invalid JSON: {e}'}
    if not isinstance(data, dict):
        return {'success': False, 'error': 'Expected {"module_id": N} or {"module": "name"}'}

    try:
        module = None
        if data.get('module_id'):
            module = course.get_module(data['module_id'])
        elif data.get('module'):
            wanted = str(data['module']).strip().strip('/\\')
            names = {wanted.lower()}
            # A folder name stands for its module's Canvas name.
            layout_mod = load_layout(content_root).module(wanted) if content_root else None
            if layout_mod is not None:
                names.add(layout_mod.name.lower())
            matches = [m for m in course.get_modules() if m.name.lower() in names]
            if len(matches) > 1:
                return {'success': False,
                        'error': f'{len(matches)} modules are called "{wanted}". Use the module id.'}
            module = matches[0] if matches else None
            if module is None:
                return {'success': False, 'error': f'No module called "{wanted}" in Canvas.'}
        else:
            return {'success': False, 'error': 'Missing module_id or module'}
        module.relock()
        message = (f"Re-locked {module.name}: every student's progress is worked out "
                   f"again from its current requirements.")
        logger.info("[green]%s[/green]", message)
        return {'success': True, 'message': message, 'module_id': module.id}
    except Exception as e:
        return {'success': False, 'error': str(e)}


def _create_module(course, content_root: str, payload_json: str) -> dict:
    """Create a new Canvas module and matching local directory."""
    try:
        data = json.loads(payload_json)
    except json.JSONDecodeError as e:
        return {'success': False, 'error': f'Invalid JSON: {e}'}

    name = (data.get('name') or '').strip()
    published = bool(data.get('published', False))
    if not name:
        return {'success': False, 'error': 'Missing module name'}

    norm_new = _normalize_name(name)

    # Refuse if a Canvas module with the same (normalized) name already exists
    try:
        for m in course.get_modules():
            if _normalize_name(getattr(m, 'name', '')) == norm_new:
                return {'success': False, 'error': f'Canvas already has a module named "{m.name}"'}
    except Exception as e:
        return {'success': False, 'error': f'Could not list Canvas modules: {e}'}

    ordered = is_ordered(content_root)

    # Refuse if a local folder normalizes to the same name
    try:
        for d in os.listdir(content_root):
            if os.path.isdir(os.path.join(content_root, d)) and (ordered or is_valid_name(d)):
                if _normalize_name(d) == norm_new:
                    return {'success': False, 'error': f'Local folder "{d}" already matches that name'}
    except Exception:
        pass

    try:
        # Create the Canvas module
        module_obj = course.create_module(module={'name': name, 'published': published})
    except Exception as e:
        return {'success': False, 'error': f'Canvas create failed: {e}'}

    safe = re.sub(r'[^A-Za-z0-9åäöÅÄÖ _-]', '', name).strip()
    safe = re.sub(r'\s+', ' ', safe)
    if not safe:
        safe = 'Module'

    if ordered:
        dir_name = safe
    else:
        # Determine next local prefix by scanning content_root for NN_* dirs
        next_idx = 1
        try:
            existing = [d for d in os.listdir(content_root)
                        if os.path.isdir(os.path.join(content_root, d)) and re.match(r'^\d{2,}_', d)]
            max_idx = 0
            for d in existing:
                m = re.match(r'^(\d+)_', d)
                if m:
                    max_idx = max(max_idx, int(m.group(1)))
            next_idx = max_idx + 1
        except Exception:
            pass
        dir_name = f'{next_idx:02d}_{safe}'
    dir_path = os.path.join(content_root, dir_name)
    try:
        os.makedirs(dir_path, exist_ok=True)
        if ordered:
            add_module(content_root, dir_name, name)
    except Exception as e:
        return {'success': False, 'error': f'Could not create local dir: {e}', 'module_id': module_obj.id}

    return {
        'success': True,
        'message': f'Module "{name}" created',
        'module_id': module_obj.id,
        'module_dir': dir_name,
    }


def _delete_items(course, content_root: str, payload_json: str) -> dict:
    """Delete a batch of Canvas items/modules and optionally their local files.

    Payload: {"items":[{target,module_id,item_id?,local_path?,local_dir?}, ...]}
    A file outside modules is {target:"content",kind,id,local_path} (#60).
    """
    try:
        data = json.loads(payload_json)
    except json.JSONDecodeError as e:
        return {'success': False, 'error': f'Invalid JSON: {e}'}

    items = data.get('items') or []
    deleted = 0
    failed = 0
    errors = []
    import shutil

    for entry in items:
        target = entry.get('target')
        try:
            if target == 'item':
                module_id = entry.get('module_id')
                item_id = entry.get('item_id')
                if module_id and item_id:
                    module = course.get_module(module_id)
                    mi = module.get_module_item(item_id)
                    mi.delete()
                local_path = entry.get('local_path')
                if local_path:
                    abs_p = os.path.join(content_root, local_path.replace('/', os.sep))
                    if os.path.isfile(abs_p):
                        os.remove(abs_p)
                    # Unconditionally, even when the file was already gone: it
                    # is the sync map entry, not the file, that makes a deleted
                    # page keep showing up as synced in the module panel.
                    forget_synced_file(content_root, local_path)
                    if is_ordered(content_root):
                        remove_item(content_root, local_path)
                deleted += 1

            elif target == 'module':
                module_id = entry.get('module_id')
                if module_id:
                    module = course.get_module(module_id)
                    module.delete()
                local_dir = entry.get('local_dir')
                if local_dir:
                    abs_d = os.path.join(content_root, local_dir)
                    if os.path.isdir(abs_d):
                        shutil.rmtree(abs_d)
                    forget_synced_dir(content_root, local_dir)
                    if is_ordered(content_root):
                        remove_module(content_root, local_dir)
                deleted += 1

            elif target == 'content':
                # A file outside modules: delete its own Canvas object (#60).
                if entry.get('id'):
                    _canvas_content(course, entry.get('kind'), entry['id'], 'delete')
                local_path = entry.get('local_path')
                if local_path:
                    abs_p = os.path.join(content_root, local_path.replace('/', os.sep))
                    if os.path.isfile(abs_p):
                        os.remove(abs_p)
                    forget_synced_file(content_root, local_path)
                    if is_ordered(content_root):
                        remove_item(content_root, local_path)
                deleted += 1

            elif target == 'local_file':
                local_path = entry.get('local_path')
                if local_path:
                    abs_p = os.path.join(content_root, local_path.replace('/', os.sep))
                    if os.path.isfile(abs_p):
                        os.remove(abs_p)
                    forget_synced_file(content_root, local_path)
                    if is_ordered(content_root):
                        remove_item(content_root, local_path)
                    deleted += 1

            else:
                failed += 1
                errors.append(f'Unknown target: {target}')
        except Exception as e:
            failed += 1
            errors.append(str(e))

    return {'success': failed == 0, 'deleted': deleted, 'failed': failed, 'errors': errors}


def _run_board_action(content_root, workflow, identity, break_lock, verb, action):
    """Run a Course Board action; in team mode, inside a commit/pull/push like a sync.

    Returns the action's result dict. A team-mode failure before the action
    means it did not run; after it, the action stands but is not on GitHub
    yet, and the result says so.
    """
    if workflow != TEAM:
        return action()
    team = TeamSync(content_root, who=identity, break_lock=break_lock)
    try:
        team.begin()
    except TeamModeError as e:
        msg = f'Not done (team mode): {e}'
        # deleted/failed/errors: the shape the board reads for a delete.
        return {'success': False, 'error': msg, 'deleted': 0, 'failed': 1, 'errors': [msg]}
    try:
        result = action()
    finally:
        pushed = team.end_action(verb)
    if not pushed and isinstance(result, dict):
        msg = 'Done, but not committed and pushed to GitHub: see the log.'
        result = dict(result, success=False,
                      error=' '.join(filter(None, [result.get('error'), msg])),
                      errors=list(result.get('errors') or []) + [msg])
    return result


def _problem(level, code, message, action=''):
    return {'level': level, 'code': code, 'message': message, 'action': action}


def _print_module_structure(content_root, api_url, api_token, course_id, with_drift):
    """Structure mode: what Canvas holds and how it lines up with local files.

    Read-only, JSON on stdout. Always exits 0 with a document: when Canvas
    cannot be reached the document holds the local course and ``problems``
    says why, each with what to do about it.
    """
    problems = []
    course = None
    if not course_id and not os.path.isfile(os.path.join(content_root, 'config.toml')):
        problems.append(_problem('error', 'no_config',
            'This folder has no config.toml, so the board does not know which Canvas course it belongs to.',
            'Create config.toml with course_id and canvas_api_url. New Project in the sidebar sets one up.'))
    elif not course_id and course_id_error(content_root):
        problems.append(_problem('error', 'unknown_course',
            course_id_error(content_root),
            'Open config.toml and fix course_id or the [courses] table.'))
    elif not course_id:
        problems.append(_problem('error', 'no_course_id',
            'No course_id in config.toml.',
            'Open config.toml and set course_id to the number in the Canvas course URL (…/courses/12345).'))
    if not problems and (not api_url or not api_token):
        if not api_url:
            problems.append(_problem('error', 'no_credentials',
                'No canvas_api_url in config.toml, so Canvas cannot be reached.',
                'Open config.toml and set canvas_api_url to your Canvas address.'))
        else:
            dead = dead_token_path(content_root)
            problems.append(_problem('error', 'no_credentials',
                (f'config.toml points to a Canvas token at {dead}, which is not on this computer, '
                 if dead else 'No Canvas API token, ') + 'so Canvas cannot be reached.',
                token_hint()))
    if not problems:
        try:
            canvas = Canvas(api_url, api_token)
            course = canvas.get_course(course_id, include=['total_students', 'term'])
        except Exception as e:
            text = str(e)
            if 'Invalid access token' in text or '401' in text:
                problems.append(_problem('error', 'bad_token',
                    'Canvas refused the API token.',
                    'Create a new token in Canvas (Account > Settings > New access token). ' + token_hint()))
            elif 'Not Found' in text or '404' in text:
                problems.append(_problem('error', 'course_not_found',
                    f'Canvas has no course {course_id}, or this token cannot see it.',
                    'Check course_id in config.toml.'))
            else:
                problems.append(_problem('error', 'connect_failed',
                    f'Could not reach Canvas: {text[:200]}',
                    'Check the network and canvas_api_url in config.toml, then Refresh.'))
            course = None
    if course is not None and not verify_sync_map_course(content_root, course_id, getattr(course, 'name', None)):
        problems.append(_problem('error', 'wrong_course',
            f'The sync map in this folder belongs to another course than {course_id}.',
            'Check course_id in config.toml. To sync this folder to both courses, list them '
            'in a [courses] table (e.g. live = 17671, training = 74) and each keeps its own sync map.'))
        course = None

    try:
        from handlers.course_layout import is_ordered
        if not is_ordered(content_root) and load_layout(content_root).modules:
            problems.append(_problem('info', 'nn_prefix',
                'This course orders modules with NN_ prefixes in file names.',
                'Convert it to order files to rearrange the course by dragging. Nothing in Canvas changes.'))
    except Exception:
        pass

    structure = fetch_module_structure(course, content_root, with_drift=with_drift,
                                       problems=problems)
    if course is not None:
        # Canvas is where publishing happens; keep the files in step with it.
        try:
            structure['published_pulled'] = pull_published(structure, content_root)
        except Exception as e:
            problems.append(_problem('warning', 'pull_published_failed',
                f'Could not copy the published state from Canvas into the files: {e}', ''))
    print(json.dumps(structure, ensure_ascii=False))
    return 0


def main():
    parser = argparse.ArgumentParser(description="Sync local content to Canvas.")
    parser.add_argument("--version", action="version", version=f"CanvasQuartoSync {full_version()}")
    parser.add_argument("content_path", nargs="?", default=".", help="Path to the content directory (default: current dir).")
    parser.add_argument("--sync-calendar", action="store_true", help="Enable calendar synchronization (Opt-in).")
    parser.add_argument("--course-id", help="Canvas Course ID (Override).")
    parser.add_argument("--force", "-f", action="store_true", help="Force re-render all files (ignore recorded source fingerprints).")
    parser.add_argument("--accept-drift", action="append", default=[], metavar="FILE",
                        help="Publish FILE even though it was edited in Canvas since the last sync, "
                             "overwriting that edit. Repeat for several files, or pass 'all'.")
    parser.add_argument("--break-lock", action="store_true",
                        help="Team mode: take over the sync lock from a sync that crashed.")
    parser.add_argument("--check-drift", action="store_true", help="Check if Canvas content was modified outside sync (no sync performed).")
    parser.add_argument("--show-diff", action="store_true", help="Show full diff when using --check-drift.")
    parser.add_argument("--json", action="store_true", help="With --check-drift, print the result as JSON on stdout instead of a human report.")
    parser.add_argument("--exit-code", action="store_true", help="With --check-drift, exit 2 when drift is found. Without it the check reports and exits 0, as git diff does.")
    parser.add_argument("--only", help="Sync only a specific file (relative path from content dir, e.g. '01_Intro/02_Welcome.qmd'). 'schedule.yaml' syncs only the calendar.")
    parser.add_argument("--module-structure", action="store_true", help="Print the Canvas module structure as JSON, reconciled with local files. Reads only, syncs nothing.")
    parser.add_argument("--with-drift", action="store_true", help="With --module-structure: also report whether Canvas has been edited since the last sync. Costs one request per synced item.")
    parser.add_argument("--import-item", help="Import a single Canvas item as JSON: {\"module_dir\":...,\"item_type\":...,\"content_id\":...,\"page_url\":...,\"title\":...,\"published\":...,\"indent\":...,\"external_url\":...}")
    parser.add_argument("--set-published", help="Set published state as JSON: {\"target\":\"module\"|\"item\",\"module_id\":N,\"item_id\":N,\"published\":bool}")
    parser.add_argument("--create-module", help="Create a new Canvas module as JSON: {\"name\":\"...\",\"published\":bool}")
    parser.add_argument("--delete", help="Batch delete items/modules as JSON: {\"items\":[{\"target\":\"item|module|local_file\",...}]}")
    parser.add_argument("--relock-module", help="Re-lock a module's progressions for every student, as JSON: {\"module_id\":N} or {\"module\":\"folder or Canvas name\"}")

    verbosity = parser.add_mutually_exclusive_group()
    verbosity.add_argument("--verbose", "-v", action="store_true", help="Show detailed debug output.")
    verbosity.add_argument("--quiet", "-q", action="store_true", help="Only show errors.")
    parser.add_argument("--log-file", help="Write full debug log to a file.")

    args = parser.parse_args()

    # Set up logging before anything else
    # Modes that write a JSON document to stdout. The logger is a rich console
    # on stdout, so "Connecting to Canvas..." in front of the document makes it
    # unparseable. Asking for machine output implies quiet; errors still reach
    # the console and the exit code carries the verdict.
    #
    # Listed rather than or-ed together so adding a mode is one word here
    # instead of an edit to an expression every new mode has to touch.
    machine_output = any(getattr(args, flag, False)
                         for flag in ('module_structure', 'json'))
    # Quiet alone still lets errors into stdout, where the Course Board read
    # "Wrong course..." in front of its JSON and showed a parse error instead.
    setup_logging(verbose=args.verbose,
                  quiet=args.quiet or machine_output,
                  log_file=args.log_file,
                  to_stderr=machine_output)

    # Helper to resolve paths relative to content_path
    content_root = os.path.abspath(args.content_path)
    if not os.path.exists(content_root):
        logger.error("[red]Content directory not found:[/red] %s", content_root)
        return 1

    logger.info("Target content directory: [dim]%s[/dim]", content_root)

    # Advisory only: tell the user if this folder's AI authoring kit predates the
    # tool. Never blocks a sync and never rewrites anything.
    try:
        from init_content_project import kit_status
        stale = kit_status(content_root)
        if stale:
            logger.warning("[yellow]%s[/yellow]", stale)
    except Exception:
        pass

    # Resolve Context
    API_URL, API_TOKEN = get_api_credentials(content_root)
    course_id = get_course_id(content_root, args.course_id)

    # The Course Board asks for the structure even when Canvas is out of
    # reach, and shows the local course with a banner saying what to fix.
    # So this mode reports a missing setting instead of failing on it.
    if args.module_structure:
        return _print_module_structure(content_root, API_URL, API_TOKEN, course_id, args.with_drift)

    if not API_TOKEN:
        API_URL, API_TOKEN = ensure_api_credentials(content_root)

    if not API_URL or not API_TOKEN:
         logger.error("[red]%s[/red]", missing_credentials_message(content_root))
         return 1

    if not course_id:
        if not course_id_error(content_root):   # an unknown name was already reported
            logger.error("[red]Course ID not specified.[/red] Set course_id in config.toml, or pass --course-id.")
        return 1

    logger.info("[cyan]Connecting to Canvas...[/cyan]")
    try:
        canvas = Canvas(API_URL, API_TOKEN)
        course = canvas.get_course(course_id, include=['total_students', 'term'])
        logger.info("[green]Connected to course:[/green] [bold]%s[/bold] (ID: %s)", course.name, course.id)
    except Exception as e:
        logger.error("[red]Connection failed:[/red] %s", e)
        return 1

    # The sync map's Canvas ids only mean anything in the course they came from,
    # so refuse before touching anything if this folder belongs to another course.
    if not verify_sync_map_course(content_root, course_id, getattr(course, 'name', None)):
        return 1

    workflow = str(load_config(content_root).get('workflow', SOLO)).strip().lower()
    if workflow not in (SOLO, TEAM):
        logger.error('[red]Unknown workflow "%s" in config.toml.[/red] Use "solo" or "team".', workflow)
        return 1

    # Who is syncing, for the shared map and the team lock.
    identity = ''
    try:
        identity = getattr(canvas.get_current_user(), 'name', '') or ''
    except Exception:
        pass
    set_sync_identity(identity)

    accept = {('all' if p.strip().lower() == 'all' else p.replace('\\', '/'))
              for p in args.accept_drift}
    set_policy(SyncPolicy(workflow=workflow, accept=accept))

    # Course Board actions. Each changes local files as well as Canvas, so in
    # team mode it runs like a sync: commit and pull first, hold the lock, and
    # commit and push what it changed.
    board_actions = [
        (args.import_item, 'IMPORT_RESULT_JSON', 'Imported',
         lambda: _import_single_item(course, content_root, args.import_item)),
        (args.set_published, 'PUBLISH_RESULT_JSON', 'Published state set',
         lambda: _set_published(course, args.set_published, content_root)),
        (args.create_module, 'CREATE_MODULE_JSON', 'Module created',
         lambda: _create_module(course, content_root, args.create_module)),
        (args.delete, 'DELETE_RESULT_JSON', 'Deleted',
         lambda: _delete_items(course, content_root, args.delete)),
        (args.relock_module, 'RELOCK_RESULT_JSON', 'Module re-locked',
         lambda: _relock_module(course, content_root, args.relock_module)),
    ]
    for wanted, tag, verb, action in board_actions:
        if wanted:
            result = _run_board_action(content_root, workflow, identity, args.break_lock,
                                       verb, action)
            print(f'{tag}:{json.dumps(result, ensure_ascii=False)}')
            return

    # Drift check mode: only check for Canvas-side modifications, then exit
    if args.check_drift:
        logger.info("[bold cyan]Checking for Canvas-side modifications...[/bold cyan]")
        drifted = check_all_drift(course, content_root)

        # --only was accepted and then ignored here, so "check just this file"
        # checked every synced item and offered the caller a list of all of
        # them. The flag means the same thing for a drift check as it does for
        # a sync: act on this one file.
        if args.only:
            wanted = args.only.replace('\\', '/')
            drifted = [d for d in drifted if d['file'] == wanted]

        if args.json:
            print(json.dumps(
                drift_report(course, drifted, content_root, args.show_diff),
                ensure_ascii=False))
            # --exit-code applies here too: a caller redirecting the JSON to a
            # file still wants the verdict in $?, and losing it would make the
            # two flags mutually exclusive for no reason.
            return 2 if (drifted and args.exit_code) else 0

        if drifted:
            logger.warning("[yellow]%d item(s) have been modified on Canvas since last sync:[/yellow]", len(drifted))
            for item in drifted:
                logger.warning("  [yellow]DRIFTED[/yellow] [%s] %s (%s)", item['type'], item['title'], item['file'])
                if args.show_diff and item.get('diff'):
                    for line in item['diff'].split('\n'):
                        if line.startswith('+') and not line.startswith('+++'):
                            logger.warning("    [green]%s[/green]", line)
                        elif line.startswith('-') and not line.startswith('---'):
                            logger.warning("    [red]%s[/red]", line)
                        elif line.startswith('@@'):
                            logger.warning("    [cyan]%s[/cyan]", line)
                        else:
                            logger.warning("    %s", line)
            logger.warning("[yellow]Bring the change into the .qmd and sync with --accept-drift <file>, "
                           "or overwrite it with --accept-drift <file> directly.[/yellow]")
            # Findings are not a failure unless the caller asked for that. git
            # diff behaves the same way: reporting is the default, --exit-code
            # opts in. 2 rather than 1 so a caller can still tell "someone
            # edited a page" from "the check could not run".
            return 2 if args.exit_code else 0
        logger.info("[green]No drift detected. Canvas content matches last sync.[/green]")
        return 0

    team = None
    if workflow == TEAM:
        team = TeamSync(content_root, who=identity, break_lock=args.break_lock)
        try:
            team.begin()
        except TeamModeError as e:
            logger.error("[red]Not syncing (team mode).[/red] %s", e)
            return 1

    rc = 1
    team_ok = True
    try:
        _apply_force(args, content_root)
        # Every Quarto render of the run happens in one mirror of the course
        # outside the content folder, removed when the run ends.
        with render_workspace(content_root):
            rc = _sync_content(args, course, canvas, content_root)
        if get_policy().report() and rc == 0:
            rc = 2
    finally:
        if team is not None:
            team_ok = team.end()
    if not team_ok and rc == 0:
        rc = 1
    return rc


def _apply_force(args, content_root):
    """--force: forget the recorded source fingerprints, so everything re-renders.

    The rest of each entry (Canvas ids, drift baselines) is kept. Runs after the
    team-mode pull, so it edits the map everyone just agreed on.
    """
    if not args.force:
        return
    sync_map = load_sync_map(content_root)
    only_rel = args.only.replace('\\', '/') if args.only else None
    changed = False
    for rel, entry in sync_map.items():
        if only_rel and rel != only_rel:
            continue
        if isinstance(entry, dict):
            for key in ('source_hash', 'mtime'):
                if key in entry:
                    del entry[key]
                    changed = True
    if changed:
        save_sync_map(content_root, sync_map)
    if only_rel:
        logger.info("[yellow]Force mode:[/yellow] %s will re-render", only_rel)
    else:
        logger.info("[yellow]Force mode:[/yellow] all files will re-render")


def _reconcile_order_files(content_root):
    """Bring every _order.yml in step with its folder (see reconcile_orders)."""
    if not is_ordered(content_root):
        return []
    order_map = load_sync_map(content_root)
    changes = reconcile_orders(content_root, order_map)
    for c in changes:
        logger.info("[cyan]Order file:[/cyan] %s", c)
    renames = {f"{c.module}/{c.old}": f"{c.module}/{c.name}"
               for c in changes if c.kind == 'renamed'}
    if renames:
        save_sync_map(content_root, order_map)
        # The other courses this folder syncs to see the same renamed file.
        rekey_all_sync_maps(content_root, renames, skip=get_sync_map_path(content_root))
    return changes


def _renamed_to(content_root, old_path, order_changes):
    """The new path of ``old_path`` if reconciling just found it renamed, else None."""
    try:
        old_rel = os.path.relpath(old_path, content_root).replace('\\', '/').lower()
    except ValueError:      # another drive: not in the course
        return None
    for c in order_changes:
        if c.kind == 'renamed' and f"{c.module}/{c.old}".lower() == old_rel:
            return os.path.join(content_root, c.module, c.name)
    return None


def _sync_calendar(course, canvas, content_root):
    """Make the Canvas calendar match schedule.yaml. Returns True if it does."""
    logger.info("[bold cyan]Starting calendar sync...[/bold cyan]")
    schedule_path = os.path.join(content_root, "schedule.yaml")
    try:
        return CalendarHandler().sync(schedule_path, course, canvas_obj=canvas, content_root=content_root)
    except FileNotFoundError:
        logger.warning("No schedule.yaml found at %s", schedule_path)
    except Exception as e:
        logger.error("Calendar sync failed: %s", e)
    return False


def _sync_content(args, course, canvas, content_root):
    """Sync one file (--only) or the whole course. Returns the exit code."""
    # The calendar alone. It is not module content, so nothing below applies.
    if args.only and os.path.normpath(args.only) == 'schedule.yaml':
        if not _sync_calendar(course, canvas, content_root):
            return 1
        logger.info("[bold green]The calendar in Canvas is up to date.[/bold green]")
        return 0

    handlers = build_handlers()

    # The order files follow the folders first, for --only as well: the Course
    # Board syncs one file at a time, and a renamed file must keep its Canvas id
    # (moved in the sync map here) and its place in _order.yml.
    order_changes = _reconcile_order_files(content_root)

    # --only: sync a single asset and exit (delegates to the reusable function
    # so the same logic is available to a future GUI).
    if args.only:
        in_course = os.path.abspath(os.path.join(content_root, args.only))
        candidate = in_course
        if not os.path.exists(candidate):
            candidate = os.path.abspath(args.only)
        if not os.path.exists(candidate):
            # Asked for by its old name (the Course Board shows _order.yml,
            # which still had it): sync the file it was renamed to.
            renamed = _renamed_to(content_root, in_course, order_changes)
            if renamed:
                logger.info("[cyan]%s was renamed to %s; syncing that.[/cyan]",
                            os.path.basename(in_course), os.path.basename(renamed))
                candidate = renamed
        result = sync_single_file(course, content_root, candidate, canvas=canvas, handlers=handlers)
        if result.success:
            logger.info("[bold green]%s[/bold green]", result.message)
            return 0
        logger.error("[red]%s[/red]", result.message)
        return 1

    # Calendar Sync (Opt-in)
    if args.sync_calendar:
        _sync_calendar(course, canvas, content_root)
    else:
        logger.info("[dim]Skipping calendar sync (use --sync-calendar to enable)[/dim]")

    logger.info("[bold cyan]Starting content sync...[/bold cyan]")

    # 1. Walk the course in layout order: _modules.yml and _order.yml, or NN_
    # prefixes in a course that has not moved to order files.
    layout = load_layout(content_root)
    for p in layout.problems:
        log = logger.error if p.level == 'error' else logger.warning
        log("[yellow]%s[/yellow] %s", p.path, p.message)

    module_count = 0
    item_count = 0
    placed = []     # (module id, module item) for every item put in place

    # Case B: Root files, synced outside any module.
    for item in layout.root_items:
        item_path = os.path.join(content_root, item)
        for handler in handlers:
            # SubHeaders and ExternalLinks make no sense without a module.
            if isinstance(handler, (SubHeaderHandler, ExternalLinkHandler)):
                continue
            if handler.can_handle(item_path):
                logger.info("[cyan]Syncing root item:[/cyan] %s", item)
                try:
                    handler.sync(item_path, course, module=None, canvas_obj=canvas, content_root=content_root)
                    item_count += 1
                except Exception as e:
                    logger.exception("Failed to sync root item %s", item)
                break

    # Case A: Modules.
    for mod in layout.modules:
        item_path = os.path.join(content_root, mod.dir)
        module_name = mod.name
        logger.info("[cyan]Processing module:[/cyan] [bold]%s[/bold]", module_name)
        module_count += 1

        try:
            module_obj = find_or_create_module(course, module_name)

            # _module.yml and each item's completion_requirement (#64).
            requirements = ModuleRequirements(module_obj, item_path)
            requirements.start()

            # Track synced items for reordering
            synced_module_items = []

            for filename in mod.items:
                file_path = os.path.join(item_path, filename)

                # Delegation Logic
                handled = False
                for handler in handlers:
                    if handler.can_handle(file_path):
                        try:
                            mod_item = handler.sync(file_path, course, module_obj, canvas_obj=canvas, content_root=content_root)
                            if mod_item:
                                synced_module_items.append(mod_item)
                                requirements.item(mod_item, file_path)
                            item_count += 1
                        except Exception as e:
                            logger.exception("Failed to sync %s", filename)
                        handled = True
                        break

                if not handled:
                    # Case C: Solo Asset (PDF, ZIP, etc) listed in the module
                    logger.info("  [yellow]Uploading file:[/yellow] %s", filename)

                    # Upload to namespaced folder
                    file_url, file_id = upload_file(course, file_path, FOLDER_FILES, content_root=content_root)

                    if file_id and module_obj:
                        # Add to module as File item
                        mod_item = handlers[0].add_to_module(module_obj, {
                            'type': 'File',
                            'content_id': file_id,
                            'title': parse_module_name(filename),
                            'initial_published': True
                        })
                        if mod_item:
                            synced_module_items.append(mod_item)
                            requirements.item(mod_item, file_path)
                        item_count += 1

            requirements.finish()
            placed += [(module_obj.id, mi) for mi in synced_module_items]

            # Reorder Module Items
            if synced_module_items:
                logger.debug("  Verifying module item order (%d items)...", len(synced_module_items))
                for i, mod_item in enumerate(synced_module_items):
                    expected_position = i + 1
                    if mod_item.position != expected_position:
                        logger.debug("    Moving '%s' to position %d (was %d)", mod_item.title, expected_position, mod_item.position)
                        try:
                            mod_item.edit(module_item={'position': expected_position})
                            mod_item.position = expected_position
                        except Exception as e:
                            logger.error("  Failed to reorder item %s: %s", mod_item.title, e)

        except Exception as e:
             logger.error("Failed to process module %s: %s", module_name, e)

    # 2. Put the modules themselves in order. Without this a module created
    # by the sync stayed wherever Canvas appended it.
    if layout.modules:
        try:
            arrange_modules(course, [m.name for m in layout.modules])
        except Exception as e:
            logger.error("Failed to order modules: %s", e)
        # A file moved to another module folder leaves its item in the old one.
        try:
            remove_stale_placements(course, placed, {m.name for m in layout.modules})
        except Exception as e:
            logger.error("Failed to check for moved items: %s", e)

    # 3. Cleanup Orphans
    prune_orphaned_assets(course)

    logger.info("[bold green]Sync complete.[/bold green] Processed %d modules, synced %d items.", module_count, item_count)
    return 0


if __name__ == "__main__":
    sys.exit(main())
