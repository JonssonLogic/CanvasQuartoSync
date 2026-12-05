"""End-to-end: changing attempt settings on an *already synced* New Quiz (#65).

The main suite creates every quiz from scratch. An update replaces Canvas's
``multiple_attempts`` object whole, so this checks that the update path sends
it complete: the JSON quiz goes from 2 attempts with a waiting time to
unlimited attempts without one, and back, re-syncing after each step.

The fixture file is restored on the way out whatever happens. Runs after
test_full_sync.py (alphabetical) and leaves the course as that suite expects.
"""

import os

import pytest

from tests.e2e.canvas_helpers import new_quiz_settings, run_sync
from tests.e2e.conftest import E2E_CONTENT_DIR

pytestmark = pytest.mark.canvas

FIXTURE = os.path.join(E2E_CONTENT_DIR, "03_Beam Bending", "03_Quiz_From_JSON.json")
TITLE = "Section Properties"


def _read(path):
    with open(path, "r", encoding="utf-8", newline="") as f:
        return f.read()


def _write(path, text):
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)


@pytest.fixture(scope="module")
def restore_fixture():
    original = _read(FIXTURE)
    yield original
    _write(FIXTURE, original)


@pytest.fixture(scope="module")
def attempts(canvas_course, e2e_credentials, restore_fixture):
    """Canvas's ``multiple_attempts`` after each step."""
    original = restore_fixture

    def sync_and_read():
        result = run_sync(E2E_CONTENT_DIR, e2e_credentials["course_id"],
                          e2e_credentials["api_url"], e2e_credentials["api_token"])
        assert result.returncode == 0, f"Sync failed:\n{result.stderr}"
        settings = new_quiz_settings(canvas_course, e2e_credentials, TITLE)
        return settings.get("multiple_attempts") or {}

    # Step 1: unlimited attempts, no waiting time.
    changed = original.replace('"allowed_attempts": 2,', '"allowed_attempts": -1,')
    changed = changed.replace('"cooling_period_seconds": 600,', '')
    assert changed.count('"allowed_attempts": -1,') == 1 and "cooling_period" not in changed
    _write(FIXTURE, changed)
    unlimited = sync_and_read()

    # Step 2: the fixture as it was.
    _write(FIXTURE, original)
    restored = sync_and_read()
    return unlimited, restored


class TestAttemptsOnUpdate:

    def test_limit_turned_off(self, attempts):
        unlimited, _ = attempts
        assert unlimited.get("multiple_attempts_enabled") is True
        assert unlimited.get("attempt_limit") is False

    def test_waiting_time_gone(self, attempts):
        unlimited, _ = attempts
        assert not unlimited.get("cooling_period")

    def test_limit_and_waiting_time_restored(self, attempts):
        _, restored = attempts
        assert restored.get("attempt_limit") is True
        assert restored.get("max_attempts") == 2
        assert restored.get("cooling_period") is True
        assert restored.get("cooling_period_seconds") == 600
