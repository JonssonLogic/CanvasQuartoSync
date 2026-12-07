"""Calendar events: local wall-clock in, UTC out, and Canvas follows schedule.yaml.

The sync may only replace or delete events it created itself. FakeCanvas
answers like Canvas does: in UTC, whatever was sent.
"""

from types import SimpleNamespace

import pytest
import yaml

import sync_to_canvas
from handlers.calendar_handler import MAP_EVENTS_KEY, CalendarHandler, build_payloads
from handlers.content_utils import load_sync_map, save_sync_map
from handlers.dates import get_zone

STOCKHOLM = get_zone("Europe/Stockholm")
COURSE = SimpleNamespace(id=42, time_zone="Europe/Stockholm")
LECTURE = {'title': 'Lecture', 'date': '2026-08-17', 'time': '10:15-12:00'}


class FakeCanvas:
    def __init__(self):
        self.events, self.next_id, self.fail = {}, 1, False

    def add(self, **fields):
        event = SimpleNamespace(id=self.next_id, **fields)
        event.delete = lambda: self.events.pop(event.id)
        self.events[event.id] = event
        self.next_id += 1
        return event

    def get_calendar_events(self, **kw):
        return list(self.events.values())

    def create_calendar_event(self, calendar_event):
        if self.fail:
            raise RuntimeError("no")
        fields = dict(calendar_event, location_name=calendar_event['location_name'] or None)
        return self.add(**fields)

    def titles(self):
        return sorted(e.title for e in self.events.values())


@pytest.fixture
def canvas():
    return FakeCanvas()


@pytest.fixture
def publish(tmp_path, canvas):
    def run(*events):
        path = tmp_path / 'schedule.yaml'
        path.write_text(yaml.safe_dump({'events': list(events)}), encoding='utf-8')
        return CalendarHandler().sync(str(path), COURSE, canvas_obj=canvas, content_root=str(tmp_path))
    return run


class TestLocalTimeConversion:

    def test_summer_event_uses_cest(self):
        payload, = build_payloads([LECTURE], 42, STOCKHOLM)
        assert payload['start_at'] == '2026-08-17T08:15:00Z'   # +02:00
        assert payload['end_at'] == '2026-08-17T10:00:00Z'

    def test_recurring_series_holds_local_time_across_dst(self):
        """The clocks change mid-series; 10:15 must stay 10:15 for students."""
        payloads = build_payloads(
            [{'title': 'Seminar', 'start_date': '2026-10-19', 'end_date': '2026-11-02',
              'days': ['Mon'], 'time': '10:15-12:00'}], 42, STOCKHOLM)
        assert [p['start_at'] for p in payloads] == [
            '2026-10-19T08:15:00Z',   # CEST
            '2026-10-26T09:15:00Z',   # CET
            '2026-11-02T09:15:00Z',   # CET
        ]


class TestCanvasFollowsTheSchedule:

    def test_publishing_twice_changes_nothing(self, publish, canvas):
        assert publish(LECTURE)
        before = dict(canvas.events)
        assert publish(LECTURE)
        assert canvas.events == before

    @pytest.mark.parametrize('change', [
        {'title': 'Föreläsning'}, {'date': '2026-08-18'}, {'time': '10:15-13:00'},
        {'location': 'B2'}, {'description': 'Bring a laptop'}])
    def test_a_changed_event_is_replaced(self, publish, canvas, change):
        publish(LECTURE)
        publish({**LECTURE, **change})
        assert list(canvas.events) == [2]

    def test_a_removed_event_is_deleted(self, publish, canvas):
        publish(LECTURE, {**LECTURE, 'title': 'test'})
        publish(LECTURE)
        assert canvas.titles() == ['Lecture']

    def test_an_event_moved_in_canvas_is_restored(self, publish, canvas):
        publish(LECTURE)
        canvas.events[1].start_at = '2026-08-17T06:00:00Z'
        publish(LECTURE)
        assert [e.start_at for e in canvas.events.values()] == ['2026-08-17T08:15:00Z']

    def test_an_event_deleted_in_canvas_comes_back(self, publish, canvas):
        publish(LECTURE)
        canvas.events.clear()
        publish(LECTURE)
        assert canvas.titles() == ['Lecture']


class TestOtherPeoplesEvents:

    def test_are_never_deleted(self, publish, canvas):
        canvas.add(title='By hand', start_at='2026-08-17T08:15:00Z', end_at=None, location_name='')
        publish(LECTURE)
        publish({**LECTURE, 'title': 'New'})
        assert canvas.titles() == ['By hand', 'New']

    def test_one_that_matches_is_neither_duplicated_nor_taken_over(self, publish, canvas):
        canvas.add(title='Lecture', start_at='2026-08-17T08:15:00Z', end_at=None, location_name=None)
        publish(LECTURE)
        assert list(canvas.events) == [1]
        publish({**LECTURE, 'title': 'New'})
        assert canvas.titles() == ['Lecture', 'New']


class TestFailures:

    def test_old_events_stay_when_a_replacement_fails(self, publish, canvas):
        publish(LECTURE)
        canvas.fail = True
        assert publish({**LECTURE, 'title': 'New'}) is False
        assert canvas.titles() == ['Lecture']
        canvas.fail = False
        publish({**LECTURE, 'title': 'New'})      # still known as ours
        assert canvas.titles() == ['New']

    def test_a_bad_schedule_changes_nothing(self, publish, canvas):
        publish(LECTURE)
        with pytest.raises(Exception):
            publish({**LECTURE, 'title': 'New'}, {'title': 'Bad', 'date': 'soon'})
        assert canvas.titles() == ['Lecture']

    def test_an_empty_schedule_deletes_nothing(self, publish, canvas):
        publish(LECTURE)
        publish()
        assert canvas.titles() == ['Lecture']


def test_the_rest_of_the_sync_map_is_kept(publish, tmp_path):
    save_sync_map(str(tmp_path), {'_course_id': 42, 'A/b.qmd': {'id': 7}})
    publish(LECTURE)
    sync_map = load_sync_map(str(tmp_path))
    assert sync_map['A/b.qmd'] == {'id': 7} and len(sync_map[MAP_EVENTS_KEY]) == 1


@pytest.mark.parametrize('done, code', [(True, 0), (False, 1)])
def test_only_schedule_syncs_just_the_calendar(monkeypatch, tmp_path, done, code):
    monkeypatch.setattr(sync_to_canvas, '_sync_calendar', lambda *a: done)
    monkeypatch.setattr(sync_to_canvas, '_reconcile_order_files', lambda *a: pytest.fail('content was synced'))
    args = SimpleNamespace(only='schedule.yaml', sync_calendar=False)
    assert sync_to_canvas._sync_content(args, COURSE, None, str(tmp_path)) == code
