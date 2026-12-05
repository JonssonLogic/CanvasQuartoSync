"""End-to-end: changing completion requirements on modules that already exist (#64).

The main suite creates everything from scratch. This checks the update path,
and the rule the feature rests on: only what a file declares is sent, so a
requirement made by hand in Canvas survives a sync.

Steps, re-syncing after each:
  1. Set a requirement by hand on the Group project, which declares none.
     Turn the Statics module's sequential order off in _module.yml, and remove
     the Reflection's requirement with ``completion_requirement: none``.
  2. Put the fixture back. Sequential order and the Reflection's requirement
     return; the hand-made requirement is still there, and is then removed.

The fixture files are restored on the way out whatever happens. Runs after
test_full_sync.py (alphabetical) and leaves the course as that suite expects.
"""

import os

import pytest

from tests.e2e.canvas_helpers import run_sync
from tests.e2e.conftest import E2E_CONTENT_DIR

pytestmark = pytest.mark.canvas

STATICS = os.path.join(E2E_CONTENT_DIR, "02_Statics")
MODULE_YML = os.path.join(STATICS, "_module.yml")
REFLECTION = os.path.join(STATICS, "02_Reflection.qmd")


def _read(path):
    with open(path, "r", encoding="utf-8", newline="") as f:
        return f.read()


def _write(path, text):
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)


def _statics(course):
    return next(m for m in course.get_modules() if m.name == "Statics")


def _item(module, needle):
    return next(i for i in module.get_module_items() if needle in i.title)


def _req(item):
    return (getattr(item, "completion_requirement", None) or {}).get("type")


@pytest.fixture(scope="module")
def restore_fixture():
    originals = {p: _read(p) for p in (MODULE_YML, REFLECTION)}
    yield originals
    for path, text in originals.items():
        _write(path, text)


@pytest.fixture(scope="module")
def states(canvas_course, e2e_credentials, restore_fixture):
    """Canvas's view of the Statics module after each step."""
    def sync():
        result = run_sync(E2E_CONTENT_DIR, e2e_credentials["course_id"],
                          e2e_credentials["api_url"], e2e_credentials["api_token"])
        assert result.returncode == 0, f"Sync failed:\n{result.stderr}"

    def snapshot():
        module = _statics(canvas_course)
        return {
            "sequential": bool(module.require_sequential_progress),
            "reflection": _req(_item(module, "Weekly Reflection")),
            "group": _req(_item(module, "Group Design Project")),
        }

    # Step 1
    group = _item(_statics(canvas_course), "Group Design Project")
    group.edit(module_item={"completion_requirement": {"type": "must_view"}})
    _write(MODULE_YML, restore_fixture[MODULE_YML].replace(
        "require_sequential_progress: true", "require_sequential_progress: false"))
    _write(REFLECTION, restore_fixture[REFLECTION].replace(
        "completion_requirement: must_mark_done", "completion_requirement: none"))
    sync()
    after_change = snapshot()

    # Step 2
    for path, text in restore_fixture.items():
        _write(path, text)
    sync()
    after_restore = snapshot()

    # Leave the course as the main suite expects: no hand-made requirement.
    _item(_statics(canvas_course), "Group Design Project").edit(
        module_item={"completion_requirement": ""})
    return after_change, after_restore


class TestChangingRequirements:

    def test_sequential_order_turned_off(self, states):
        assert states[0]["sequential"] is False

    def test_none_removes_a_requirement(self, states):
        assert states[0]["reflection"] is None

    def test_hand_made_requirement_survives_a_sync(self, states):
        assert states[0]["group"] == "must_view"
        assert states[1]["group"] == "must_view"

    def test_restored(self, states):
        assert states[1]["sequential"] is True
        assert states[1]["reflection"] == "must_mark_done"
