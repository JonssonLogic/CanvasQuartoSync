"""Connect to the course in Canvas for a view that must open even when it cannot.

The Course Board and the Exams panel show the local course whatever happens, and
say what to fix, instead of failing. So the reasons are returned, not raised or
logged, each with what to do about it.
"""

import os

from handlers.config import course_id_error, dead_token_path, token_hint
from handlers.content_utils import verify_sync_map_course


def problem(level, code, message, action=''):
    return {'level': level, 'code': code, 'message': message, 'action': action}


def connect_course(content_root, api_url, api_token, course_id):
    """``(course, problems)``: the canvasapi Course, or None and why not."""
    problems = []
    if not course_id and not os.path.isfile(os.path.join(content_root, 'config.toml')):
        problems.append(problem('error', 'no_config',
            'This folder has no config.toml, so it is not known which Canvas course it belongs to.',
            'Create config.toml with course_id and canvas_api_url. New Project in the sidebar sets one up.'))
    elif not course_id and course_id_error(content_root):
        problems.append(problem('error', 'unknown_course',
            course_id_error(content_root),
            'Open config.toml and fix course_id or the [courses] table.'))
    elif not course_id:
        problems.append(problem('error', 'no_course_id',
            'No course_id in config.toml.',
            'Open config.toml and set course_id to the number in the Canvas course URL (…/courses/12345).'))
    elif not api_url:
        problems.append(problem('error', 'no_credentials',
            'No canvas_api_url in config.toml, so Canvas cannot be reached.',
            'Open config.toml and set canvas_api_url to your Canvas address.'))
    elif not api_token:
        dead = dead_token_path(content_root)
        problems.append(problem('error', 'no_credentials',
            (f'config.toml points to a Canvas token at {dead}, which is not on this computer, '
             if dead else 'No Canvas API token, ') + 'so Canvas cannot be reached.',
            token_hint()))
    if problems:
        return None, problems

    from canvasapi import Canvas
    try:
        course = Canvas(api_url, api_token).get_course(course_id, include=['total_students', 'term'])
    except Exception as e:
        text = str(e)
        if 'Invalid access token' in text or '401' in text:
            return None, [problem('error', 'bad_token',
                'Canvas refused the API token.',
                'Create a new token in Canvas (Account > Settings > New access token). ' + token_hint())]
        if 'Not Found' in text or '404' in text:
            return None, [problem('error', 'course_not_found',
                f'Canvas has no course {course_id}, or this token cannot see it.',
                'Check course_id in config.toml.')]
        return None, [problem('error', 'connect_failed',
            f'Could not reach Canvas: {text[:200]}',
            'Check the network and canvas_api_url in config.toml, then Refresh.')]
    if not verify_sync_map_course(content_root, course_id, getattr(course, 'name', None)):
        return None, [problem('error', 'wrong_course',
            f'The sync map in this folder belongs to another course than {course_id}.',
            'Check course_id in config.toml. To sync this folder to both courses, list them '
            'in a [courses] table (e.g. live = 17671, training = 74) and each keeps its own sync map.')]
    return course, []
