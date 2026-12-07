"""schedule.yaml -> Canvas calendar events.

The sync makes Canvas match schedule.yaml, but only for events it created
itself. Their ids are kept in the sync map under a reserved key, so a changed
event is replaced and a removed one is deleted, while an event someone added
in Canvas is never touched.
"""

import hashlib
import json
import os

import yaml

from handlers.base_handler import BaseHandler
from handlers.content_utils import load_sync_map, save_sync_map
from handlers.dates import parse_canvas_utc, resolve_timezone, to_canvas_iso
from handlers.log import logger

# [{"id": Canvas event id, "hash": what was sent}]. Deliberately not a dict, so
# readers of the sync map skip it, like MAP_COURSE_KEY.
MAP_EVENTS_KEY = "_calendar_events"


def _text(value):
    return str(value or '').strip()


def _fingerprint(payload):
    return hashlib.sha1(json.dumps(payload, sort_keys=True).encode('utf-8')).hexdigest()


def _same_slot(event, payload):
    """Same title, start and location: the same event, as a teacher sees it."""
    return (_text(getattr(event, 'title', '')) == payload['title']
            and parse_canvas_utc(getattr(event, 'start_at', None)) == parse_canvas_utc(payload['start_at'])
            and _text(getattr(event, 'location_name', '')) == payload['location_name'])


def _same_end(event, payload):
    return parse_canvas_utc(getattr(event, 'end_at', None)) == parse_canvas_utc(payload['end_at'])


def build_payloads(events, course_id, tz):
    """Every event in schedule.yaml as a Canvas payload, series expanded.

    Times are course-local wall clock. Each occurrence is converted by itself,
    so a series spanning a DST change keeps its local time.
    """
    from ics_export import event_times, occurrences   # the same reading as `cqs ics`
    payloads = []
    for date, ev in occurrences(events):
        start, end = event_times(ev)
        payloads.append({
            'context_code': f"course_{course_id}",
            'title': _text(ev.get('title')) or 'Untitled Event',
            'start_at': to_canvas_iso(f"{date.isoformat()}T{start}:00", tz, 'time'),
            'end_at': to_canvas_iso(f"{date.isoformat()}T{end}:00", tz, 'time'),
            'location_name': _text(ev.get('location')),
            'description': _text(ev.get('description')),
        })
    return payloads


class CalendarHandler(BaseHandler):
    def can_handle(self, file_path: str) -> bool:
        return file_path.endswith('schedule.yaml')

    def sync(self, file_path: str, course, module=None, canvas_obj=None, content_root=None):
        """Returns True when everything in schedule.yaml is in Canvas.

        Raises before anything is changed if the schedule cannot be read or
        Canvas does not list its events.
        """
        logger.info("[cyan]Processing calendar schedule:[/cyan] %s", os.path.basename(file_path))

        with open(file_path, 'r', encoding='utf-8') as f:
            events = (yaml.safe_load(f) or {}).get('events') or []
        if not events:
            # Never read as "delete everything": it may be a half-saved file.
            logger.warning("  No events found in schedule.yaml. Nothing was changed in Canvas.")
            return True
        wanted = build_payloads(events, course.id, resolve_timezone(course, content_root))

        in_canvas = {e.id: e for e in canvas_obj.get_calendar_events(
            context_codes=[f"course_{course.id}"], all_events=True)}
        ours = {r['id']: r['hash'] for r in load_sync_map(content_root).get(MAP_EVENTS_KEY, [])
                if r['id'] in in_canvas}
        others = [e for i, e in in_canvas.items() if i not in ours]

        keep, created, failed = set(), {}, 0
        try:
            for payload in {_fingerprint(p): p for p in wanted}.values():
                mark = _fingerprint(payload)
                when = payload['start_at'][:10]
                same = next((i for i, h in ours.items() if i not in keep and h == mark
                             and _same_slot(in_canvas[i], payload)
                             and _same_end(in_canvas[i], payload)), None)
                if same is not None:
                    keep.add(same)
                    continue
                other = next((e for e in others if _same_slot(e, payload)), None)
                if other is not None:
                    if not _same_end(other, payload):
                        logger.warning(
                            "    [yellow]%s on %s ends at another time in Canvas.[/yellow] It is not "
                            "known to be created by this sync, so it was left alone. Delete it in "
                            "Canvas and publish again to replace it.", payload['title'], when)
                    continue
                try:
                    event = canvas_obj.create_calendar_event(calendar_event=payload)
                    created[event.id] = mark
                    logger.info("    [green]Created event:[/green] %s on %s", payload['title'], when)
                except Exception as e:
                    failed += 1
                    logger.error("    Failed to create event %s: %s", payload['title'], e)

            # Old versions go last, and only when their replacements are in place.
            for event_id in [i for i in ours if i not in keep] if not failed else []:
                event = in_canvas[event_id]
                try:
                    event.delete()
                    del ours[event_id]
                    logger.info("    [yellow]Removed event:[/yellow] %s on %s",
                                event.title, _text(getattr(event, 'start_at', ''))[:10])
                except Exception as e:
                    failed += 1
                    logger.error("    Failed to remove event %s: %s", event.title, e)
        finally:
            # Also after a crash: an event we forget is one we can never update.
            sync_map = load_sync_map(content_root)
            sync_map[MAP_EVENTS_KEY] = [{'id': i, 'hash': h} for i, h in sorted({**ours, **created}.items())]
            save_sync_map(content_root, sync_map)
        return not failed
