"""Delete an exam: all that the sync has made of it in Canvas, and what the course says about it (#69).

``cqs exam close`` is for an exam that has been held, and keeps the quiz with the students'
attempts. This is for one that is not to be kept: a dry run, or an exam that will not be held.
The folder itself is left to the one who asked. The Exams panel moves it to the Recycle Bin.

What is deleted in Canvas is what the sync map has for the files in the exam's folder, and the
module with its name. Nothing is looked for by its title, so what a teacher has made in Canvas is
safe. Everything is checked before anything is deleted, and each thing is forgotten when it is
gone: after an error halfway, the same command deletes the rest.
"""

import os
from dataclasses import dataclass
from datetime import datetime, timezone

from canvasapi.exceptions import CanvasException, ResourceDoesNotExist
from requests import RequestException

from handlers.exam_sitting import ExamError, find_sittings, linked_files, mapped_id, same_path
from handlers.module_structure import content_object, root_kind

# What each kind is called, where Canvas has its name, and what it is as an item in a module.
_KINDS = {'page': ('page', 'title', 'Page'), 'assignment': ('assignment', 'name', 'Assignment'),
          'new_quiz': ('quiz', 'name', 'Assignment'), 'classic_quiz': ('quiz', 'title', 'Quiz'),
          'file': ('file', 'display_name', 'File')}
_GRADED = ('assignment', 'new_quiz', 'classic_quiz')
# A submission in one of these states holds nothing. The last two are a classic quiz's.
_NOTHING_DONE = ('unsubmitted', 'settings_only', 'preview')


@dataclass
class Thing:
    """Something in Canvas that the sync made from a file in the exam's folder."""
    rel: str            # the file, course-relative
    kind: str
    obj: object         # as canvasapi has it
    whose: str = ''     # who has attempts or grades in it, such as '3 students'

    @property
    def graded(self):
        return self.kind in _GRADED

    def __str__(self):
        word, name, _ = _KINDS[self.kind]
        return f'the {word} "{getattr(self.obj, name, "") or os.path.basename(self.rel)}"'


# ---------------------------------------------------------------------------
# What there is
# ---------------------------------------------------------------------------

def mapped(s, sync_map):
    """``[(course-relative path, kind, id)]`` of what the sync has made in Canvas from the exam's
    files, in module order.

    Without the files that are used outside its folder too. The sync uploads them by name into one
    folder, so Canvas has a single picture of SEB's home button for all the exams. The next sync of
    the whole course deletes what nothing uses any more.
    """
    own, shared, names = {}, set(), set()
    for rel, entry in sync_map.items():
        path, inside = os.path.join(s.root, rel), rel.startswith(s.dir + '/')
        if not inside and not os.path.isfile(path):
            continue                    # nothing there can use it any more
        ids = [(root_kind(path, entry), mapped_id(sync_map, rel))]
        if isinstance(entry, dict):
            ids.append(('file', entry.get('pdf_file_id')))      # a study guide has a PDF too
        for kind, canvas_id in ids:
            if canvas_id is None:
                continue
            if inside:
                own.setdefault((kind, str(canvas_id)), (rel, kind, canvas_id))
            else:
                shared.add((kind, str(canvas_id)))
                if kind == 'file':
                    names.add(os.path.basename(rel).lower())
    place = {s.rel(name): i for i, name in enumerate(s.items)}
    return sorted((claim for key, claim in own.items() if key not in shared
                   and not (claim[1] == 'file' and os.path.basename(claim[0]).lower() in names)),
                  key=lambda claim: (place.get(claim[0], len(place)), claim[0]))


def in_canvas(course, claims):
    """The Things that ``claims`` (from ``mapped``) are in Canvas now, without what is gone already."""
    things = []
    for rel, kind, canvas_id in claims:
        try:
            obj = content_object(course, kind, canvas_id)
        except ResourceDoesNotExist:
            continue
        things.append(Thing(rel, kind, obj, _whose_work(course, obj) if kind in _GRADED else ''))
    return things


def _whose_work(course, graded):
    """Whose attempts or grades a quiz or an assignment has, as '3 students', or ''.

    Those of the test student do not count: that is the teacher, in Student View. Canvas lists the
    students who are in the course now, but it also says whether anybody at all has submitted.
    """
    done = {sub.user_id for sub in graded.get_submissions(per_page=100)
            if getattr(sub, 'workflow_state', '') not in _NOTHING_DONE}
    if not done and not getattr(graded, 'has_submitted_submissions', False):
        return ''
    students = done - {user.id for user in course.get_users(enrollment_type=['student_view'])}
    if students:
        return f"{len(students)} student{'' if len(students) == 1 else 's'}"
    return '' if done else 'a student who has left the course'


def _open_now(graded):
    """Can students be writing it now? By Canvas's times: the file may have others since the sync."""
    from handlers.dates import parse_canvas_utc
    now = datetime.now(timezone.utc)
    opens, closes = (parse_canvas_utc(getattr(graded, key, None)) for key in ('unlock_at', 'lock_at'))
    return bool(getattr(graded, 'published', True)) and (not opens or opens <= now) and (not closes or now < closes)


def others_in(module, things):
    """The titles of the content in ``module`` that is not the exam's. It outlives the module."""
    def key(kind, url, canvas_id):
        return kind, str(url if kind == 'Page' else canvas_id)

    own = {key(_KINDS[t.kind][2], getattr(t.obj, 'url', None), t.obj.id if t.kind != 'page' else None)
           for t in things}
    return [item.title for item in module.get_module_items()
            if item.type in ('Page', 'Assignment', 'Quiz', 'File', 'Discussion')
            and key(item.type, getattr(item, 'page_url', None), getattr(item, 'content_id', None)) not in own]


def other_courses(root, s):
    """The other courses that the exam has been synced to, such as 'live (17671)' or 'course 17671'. A
    folder can belong to more than one, each with a sync map of its own."""
    from handlers.config import course_name_for
    from handlers.content_utils import (all_sync_map_paths, get_map_course_id, get_sync_map_path,
                                        read_sync_map_file)
    out = []
    for path in all_sync_map_paths(root):
        sync_map = {} if path == get_sync_map_path(root) else read_sync_map_file(path)
        if any(rel.startswith(s.dir + '/') and mapped_id(sync_map, rel) is not None for rel in sync_map):
            course_id = get_map_course_id(sync_map)
            name = course_name_for(root, course_id)
            out.append(f'{name} ({course_id})' if name else f'course {course_id}')
    return out


def used_by(root, layout, s):
    """The files elsewhere in the course that need one in the exam's folder: pages that link one, and
    other exams that let students open one (``also_allow``)."""
    from handlers.module_settings import MODULE_SETTINGS_FILE
    from handlers.seb_link import synced_pages
    folder = same_path(s.path) + os.sep
    needs = [(rel, [path for path, _ in linked_files(os.path.join(root, rel))])
             for rel in synced_pages(root, layout)]
    needs += [(x.rel(MODULE_SETTINGS_FILE), [same_path(x.file(name)) for name in x.exam.also_allow])
              for x in find_sittings(root, layout)]
    return [rel for rel, paths in needs
            if not rel.startswith(s.dir + '/') and any(path.startswith(folder) for path in paths)]


# ---------------------------------------------------------------------------
# When not to
# ---------------------------------------------------------------------------

def refuse_if_used(s, things):
    """Stop where it would delete what students have done, or may be doing now.

    For a dry run that is a question, which ``--force`` answers. An exam that has been held is
    closed instead: that keeps the quiz.
    """
    def name(t):
        return 'T' + str(t)[1:]         # The quiz "Tentamen 2027-01-15"

    work = [f'{name(t)} has the attempts or grades of {t.whose}' for t in things if t.whose]
    now = [f'{name(t)} is published and open now, so somebody may be writing it'
           for t in things if t.graded and not t.whose and _open_now(t.obj)]
    if s.exam.kind == 'dry-run':
        if work or now:
            raise ExamError('. '.join([*(f'{text}, which are deleted with it' for text in work), *now]) + '.',
                            force='to delete it anyway')
    elif work:
        raise ExamError('. '.join(work) + '. ' + (
            "That is what is kept of a closed exam." if s.exam.closed else
            "An exam that has been held is closed, not deleted: that keeps the quiz with all of it.")
            + " If it is not to be kept, delete the quiz in Canvas first.")
    elif now:
        raise ExamError('. '.join(now) + ". Wait until it closes. If nobody is writing it, unpublish it "
                        "in Canvas first.")


def refuse_if_open(folder):
    """Stop if ``folder`` cannot be moved, because a program has a file in it open.

    Windows does not let go of such a folder. It does not even give it the name that it has already,
    and as that changes nothing, it can be tried beforehand.
    """
    def movable(path):
        try:
            os.rename(path, path)
            return True
        except PermissionError:
            return False

    if movable(folder):
        return
    names = [name for where, _, files in os.walk(folder) for name in files
             if not movable(os.path.join(where, name))]
    if names:
        raise ExamError(f"{' and '.join(names)} {'is' if len(names) == 1 else 'are'} open in another program, so "
                        f"the folder cannot be moved. Close {'it' if len(names) == 1 else 'them'} there and try again.")
    raise ExamError(f'"{os.path.basename(folder)}" is in use by another program, such as a PDF reader or a terminal, '
                    "so the folder cannot be moved. Close it there and try again.")


# ---------------------------------------------------------------------------
# Doing it
# ---------------------------------------------------------------------------

def delete(root, module, things):
    """Delete the exam's module, or None, and its Things in Canvas. Forgets each one when it is gone."""
    from handlers.drift_detector import forget_synced_file
    steps = [(f'the module "{module.name}"', module, None)] if module else []
    for what, obj, rel in steps + [(str(t), t.obj, t.rel) for t in things]:
        try:
            obj.delete()
        except ResourceDoesNotExist:
            pass                        # somebody was faster
        except (CanvasException, RequestException) as e:
            raise ExamError(f"Canvas did not delete {what}: {e}. Try again to delete what is left.")
        print(f"Deleted {what}.")
        if rel:
            forget_synced_file(root, rel)
