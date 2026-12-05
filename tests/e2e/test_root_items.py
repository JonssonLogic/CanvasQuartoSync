"""End-to-end: a file outside modules gets a full Course Board row (#60).

The fixture's 00_Exam_Information.qmd is a page at the course root, synced
outside any module. Its row is matched to the page by the id in the sync map,
and the publish toggle acts on the page itself, as it has no module item.

The publish test puts the page and the file back as they were. Runs after
test_full_sync.py (alphabetical) and leaves the course as that suite expects.
"""

import json
import os

import frontmatter
import pytest

from handlers.module_structure import fetch_module_structure
from tests.e2e.conftest import E2E_CONTENT_DIR

pytestmark = pytest.mark.canvas

REL = "00_Exam_Information.qmd"
PATH = os.path.join(E2E_CONTENT_DIR, REL)


def _row(course):
    rows = fetch_module_structure(course, E2E_CONTENT_DIR)["root_rows"]
    return next((r for r in rows if r["local_path"] == REL), None)


def _page(course):
    return next((p for p in course.get_pages() if p.title == "Exam Information"), None)


class TestRootRow:

    def test_the_row_is_matched_to_its_page(self, canvas_course):
        row = _row(canvas_course)
        assert row is not None, "no row for the root page"
        assert row["root"] is True and row["canvas_kind"] == "page" and row["type"] == "Page"
        assert row["local_only"] is False, "the synced page shows as not synced"
        assert row["content_id"] == _page(canvas_course).page_id
        assert row["html_url"]
        assert row["last_synced_at"] and row["local_changed"] is False

    def test_the_page_is_in_no_module(self, canvas_course):
        page_url = _page(canvas_course).url
        for module in canvas_course.get_modules():
            assert all(getattr(i, "page_url", None) != page_url for i in module.get_module_items()), module.name

    def test_published_state_comes_from_canvas(self, canvas_course):
        assert _row(canvas_course)["published"] is False


class TestPublishToggle:

    def test_publishing_acts_on_the_page_and_writes_the_file(self, canvas_course, e2e_credentials):
        import sync_to_canvas
        original = open(PATH, encoding="utf-8", newline="").read()
        row = _row(canvas_course)

        def toggle(published):
            return sync_to_canvas._set_published(canvas_course, json.dumps({
                "target": "content", "kind": row["canvas_kind"], "id": row["content_id"],
                "published": published, "local_path": REL}), E2E_CONTENT_DIR)

        try:
            res = toggle(True)
            assert res["success"], res
            assert _page(canvas_course).published is True
            assert frontmatter.load(PATH).metadata["canvas"]["published"] is True
        finally:
            res = toggle(False)
            with open(PATH, "w", encoding="utf-8", newline="") as f:
                f.write(original)
        assert res["success"], res
        assert _page(canvas_course).published is False
