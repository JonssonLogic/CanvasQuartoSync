"""End-to-end: editing a subheader and an external link that already exist (#46).

Without a record they were found by title (subheader) and URL (link), so a
renamed subheader or a link given a new URL became a second module item. The
sync now follows the module item id it recorded.

Steps, re-syncing after each:
  1. Rename the "Reference Material" subheader. Give the NPTEL link a new URL
     and turn its new tab off.
  2. Put the files back.

The fixture files are restored on the way out whatever happens. Runs after
test_full_sync.py (alphabetical) and leaves the course as that suite expects.
"""

import os

import pytest

from handlers.content_utils import load_sync_map
from tests.e2e.canvas_helpers import run_sync
from tests.e2e.conftest import E2E_CONTENT_DIR

pytestmark = pytest.mark.canvas

SUBHEADER = "01_Introduction/03_Reference_Material.qmd"
LINK = "01_Introduction/05_NPTEL_Lectures.qmd"
NEW_URL = "https://nptel.ac.in/courses/112105125"


def _path(rel):
    return os.path.join(E2E_CONTENT_DIR, rel.replace("/", os.sep))


def _read(rel):
    with open(_path(rel), "r", encoding="utf-8", newline="") as f:
        return f.read()


def _write(rel, text):
    with open(_path(rel), "w", encoding="utf-8", newline="") as f:
        f.write(text)


@pytest.fixture(scope="module")
def restore_fixture():
    originals = {rel: _read(rel) for rel in (SUBHEADER, LINK)}
    yield originals
    for rel, text in originals.items():
        _write(rel, text)


@pytest.fixture(scope="module")
def steps(canvas_course, e2e_credentials, restore_fixture):
    """Introduction's module items, and the recorded ids, after each step."""
    def sync():
        result = run_sync(E2E_CONTENT_DIR, e2e_credentials["course_id"],
                          e2e_credentials["api_url"], e2e_credentials["api_token"])
        assert result.returncode == 0, f"Sync failed:\n{result.stderr}"

    def snapshot():
        intro = next(m for m in canvas_course.get_modules() if m.name == "Introduction")
        sync_map = load_sync_map(E2E_CONTENT_DIR)
        return {
            "items": list(intro.get_module_items()),
            "ids": {rel: (sync_map.get(rel) or {}).get("module_item_id") for rel in (SUBHEADER, LINK)},
        }

    before = snapshot()

    # Step 1
    sub = restore_fixture[SUBHEADER].replace('title: "Reference Material"',
                                             'title: "Reference Material (edited)"')
    link = restore_fixture[LINK].replace('url: "https://nptel.ac.in/courses/112107146"',
                                         f'url: "{NEW_URL}"').replace("new_tab: true", "new_tab: false")
    assert sub != restore_fixture[SUBHEADER] and link != restore_fixture[LINK]
    _write(SUBHEADER, sub)
    _write(LINK, link)
    sync()
    edited = snapshot()

    # Step 2
    for rel, text in restore_fixture.items():
        _write(rel, text)
    sync()
    restored = snapshot()
    return before, edited, restored


def _by_id(snap, rel):
    return next((i for i in snap["items"] if i.id == snap["ids"][rel]), None)


def _count(snap, kind):
    return sum(1 for i in snap["items"] if i.type == kind)


class TestEditedInPlace:

    def test_the_same_items_are_kept(self, steps):
        before, edited, restored = steps
        assert before["ids"][SUBHEADER] and before["ids"][LINK]
        assert edited["ids"] == before["ids"] == restored["ids"]

    def test_no_duplicates(self, steps):
        before, edited, restored = steps
        for kind in ("SubHeader", "ExternalUrl"):
            assert _count(edited, kind) == _count(before, kind) == _count(restored, kind), kind

    def test_subheader_renamed(self, steps):
        _, edited, restored = steps
        assert _by_id(edited, SUBHEADER).title == "Reference Material (edited)"
        assert _by_id(restored, SUBHEADER).title == "Reference Material"

    def test_link_url_and_new_tab_updated(self, steps):
        _, edited, restored = steps
        link = _by_id(edited, LINK)
        assert link.external_url.rstrip("/") == NEW_URL
        assert getattr(link, "new_tab", None) is False
        back = _by_id(restored, LINK)
        assert back.external_url.rstrip("/") == "https://nptel.ac.in/courses/112107146"
        assert getattr(back, "new_tab", None) is True
