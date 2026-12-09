"""Subheaders and external links get a sync record (#46).

They exist only as module items, so the record holds the module item id
(``module_item_id``), never ``id``, which everything else reads as a content id.
With it, the sync follows a renamed subheader or a link given a new URL, and the
Course Board can say whether they are in sync instead of "Unknown".
"""

from types import SimpleNamespace

import pytest

import handlers.content_utils as cu
from handlers.content_utils import load_sync_map, save_sync_map
from handlers.external_link_handler import ExternalLinkHandler
from handlers.module_structure import fetch_module_structure, module_only_drift
from handlers.subheader_handler import SubHeaderHandler


class _Item(SimpleNamespace):
    def edit(self, module_item):
        self.edits = getattr(self, "edits", []) + [module_item]
        for k, v in module_item.items():
            setattr(self, k, v)


class _Module:
    name = "Intro"

    def __init__(self, items=()):
        self.items = list(items)
        self.created = []

    def get_module_items(self, **kwargs):
        return list(self.items)

    def create_module_item(self, module_item):
        self.created.append(module_item)
        item = _Item(**module_item, id=700 + len(self.created), published=False)
        self.items.append(item)
        return item


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _subheader(root, title="Week 1", rel="01_Intro/01_Week.qmd", indent=0):
    return _write(root / rel, f'---\ntitle: "{title}"\ncanvas:\n  type: subheader\n'
                              f'  indent: {indent}\n---\n')


def _link(root, url="https://example.com/a", rel="01_Intro/02_Link.qmd", extra=""):
    return _write(root / rel, f'---\ntitle: "Docs"\ncanvas:\n  type: external_url\n'
                              f'  url: "{url}"\n{extra}---\n')


def _entry(root, rel):
    return load_sync_map(str(root)).get(rel)


# --- The record ---------------------------------------------------------------

class TestRecord:

    def test_a_synced_subheader_is_recorded_by_module_item_id(self, tmp_path):
        f = _subheader(tmp_path)
        module = _Module()
        item = SubHeaderHandler().sync(str(f), None, module=module, content_root=str(tmp_path))

        entry = _entry(tmp_path, "01_Intro/01_Week.qmd")
        assert entry["module_item_id"] == item.id
        assert entry["canvas_kind"] == "subheader"
        assert entry["source_hash"] and entry["last_synced_at"]
        # No "id": readers take it for a page, assignment or quiz id.
        assert "id" not in entry

    def test_an_external_link_is_recorded_too(self, tmp_path):
        f = _link(tmp_path)
        item = ExternalLinkHandler().sync(str(f), None, module=_Module(), content_root=str(tmp_path))
        entry = _entry(tmp_path, "01_Intro/02_Link.qmd")
        assert entry["module_item_id"] == item.id and entry["canvas_kind"] == "external_url"

    def test_an_unchanged_item_does_not_rewrite_the_map(self, tmp_path, monkeypatch):
        """A shared map changes only when something is published."""
        f = _subheader(tmp_path)
        module = _Module()
        SubHeaderHandler().sync(str(f), None, module=module, content_root=str(tmp_path))
        first = _entry(tmp_path, "01_Intro/01_Week.qmd")

        monkeypatch.setattr(cu, "_now_iso", lambda: "2099-01-01T00:00:00Z")
        SubHeaderHandler().sync(str(f), None, module=module, content_root=str(tmp_path))
        assert _entry(tmp_path, "01_Intro/01_Week.qmd") == first

    def test_a_changed_file_updates_the_record(self, tmp_path, monkeypatch):
        f = _subheader(tmp_path)
        module = _Module()
        SubHeaderHandler().sync(str(f), None, module=module, content_root=str(tmp_path))
        old_hash = _entry(tmp_path, "01_Intro/01_Week.qmd")["source_hash"]

        _subheader(tmp_path, title="Week one")
        monkeypatch.setattr(cu, "_now_iso", lambda: "2099-01-01T00:00:00Z")
        SubHeaderHandler().sync(str(f), None, module=module, content_root=str(tmp_path))
        entry = _entry(tmp_path, "01_Intro/01_Week.qmd")
        assert entry["source_hash"] != old_hash
        assert entry["last_synced_at"] == "2099-01-01T00:00:00Z"


# --- Following the item by its id ---------------------------------------------

class TestFollowById:

    def test_a_renamed_subheader_is_renamed_not_duplicated(self, tmp_path):
        f = _subheader(tmp_path, title="Week one")
        existing = _Item(type="SubHeader", title="Week 1", id=612, indent=0, published=True)
        module = _Module([existing])
        save_sync_map(str(tmp_path), {"01_Intro/01_Week.qmd": {
            "module_item_id": 612, "canvas_kind": "subheader", "source_hash": "old"}})

        got = SubHeaderHandler().sync(str(f), None, module=module, content_root=str(tmp_path))

        assert module.created == []
        assert got is existing and existing.title == "Week one"

    def test_a_link_with_a_new_url_is_updated_not_duplicated(self, tmp_path):
        f = _link(tmp_path, url="https://example.com/new")
        existing = _Item(type="ExternalUrl", title="Docs", external_url="https://example.com/old",
                         id=613, indent=0, published=False, new_tab=False)
        module = _Module([existing])
        save_sync_map(str(tmp_path), {"01_Intro/02_Link.qmd": {
            "module_item_id": 613, "canvas_kind": "external_url", "source_hash": "old"}})

        ExternalLinkHandler().sync(str(f), None, module=module, content_root=str(tmp_path))

        assert module.created == []
        assert existing.edits == [{"external_url": "https://example.com/new"}]

    def test_without_a_record_it_still_matches_by_title(self, tmp_path):
        f = _subheader(tmp_path)
        existing = _Item(type="SubHeader", title="Week 1", id=614, indent=0, published=True)
        module = _Module([existing])
        assert SubHeaderHandler().sync(str(f), None, module=module,
                                       content_root=str(tmp_path)) is existing
        assert module.created == []

    def test_a_record_pointing_at_a_deleted_item_falls_back(self, tmp_path):
        f = _subheader(tmp_path)
        module = _Module()
        save_sync_map(str(tmp_path), {"01_Intro/01_Week.qmd": {
            "module_item_id": 99999, "canvas_kind": "subheader", "source_hash": "old"}})
        item = SubHeaderHandler().sync(str(f), None, module=module, content_root=str(tmp_path))
        assert len(module.created) == 1
        assert _entry(tmp_path, "01_Intro/01_Week.qmd")["module_item_id"] == item.id


class TestNewTab:

    def _existing(self, new_tab):
        return _Item(type="ExternalUrl", title="Docs", external_url="https://example.com/a",
                     id=615, indent=0, published=False, new_tab=new_tab)

    def test_set_by_hand_in_canvas_is_kept_when_the_file_is_silent(self, tmp_path):
        f = _link(tmp_path)
        existing = self._existing(True)
        ExternalLinkHandler().sync(str(f), None, module=_Module([existing]))
        assert not getattr(existing, "edits", None) and existing.new_tab is True

    def test_the_file_wins_when_it_says(self, tmp_path):
        f = _link(tmp_path, extra="  new_tab: false\n")
        existing = self._existing(True)
        ExternalLinkHandler().sync(str(f), None, module=_Module([existing]))
        assert existing.edits == [{"new_tab": False}]


# --- Canvas compared with the file --------------------------------------------

class TestDrift:

    def test_agreeing_item_has_no_differences(self, tmp_path):
        f = _subheader(tmp_path)
        item = _Item(type="SubHeader", title="Week 1", indent=0)
        assert module_only_drift(item, str(f)) == []

    @pytest.mark.parametrize("attrs,fragment", [
        ({"title": "Vecka 1"}, 'title in Canvas is "Vecka 1"'),
        ({"indent": 2}, "indent in Canvas is 2"),
    ])
    def test_subheader_differences(self, tmp_path, attrs, fragment):
        f = _subheader(tmp_path)
        item = _Item(**{"type": "SubHeader", "title": "Week 1", "indent": 0, **attrs})
        assert any(fragment in d for d in module_only_drift(item, str(f)))

    def test_link_url_compared_as_canvas_stores_it(self, tmp_path):
        f = _link(tmp_path, url="example.com/a")
        same = _Item(type="ExternalUrl", title="Docs", indent=0, external_url="http://example.com/a")
        other = _Item(type="ExternalUrl", title="Docs", indent=0, external_url="http://example.com/b")
        assert module_only_drift(same, str(f)) == []
        assert any("URL in Canvas" in d for d in module_only_drift(other, str(f)))

    def test_new_tab_counts_only_when_the_file_sets_it(self, tmp_path):
        silent = _link(tmp_path, rel="01_Intro/a.qmd")
        says = _link(tmp_path, rel="01_Intro/b.qmd", extra="  new_tab: false\n")
        item = _Item(type="ExternalUrl", title="Docs", indent=0,
                     external_url="https://example.com/a", new_tab=True)
        assert module_only_drift(item, str(silent)) == []
        assert module_only_drift(item, str(says)) == ["opens in a new tab in Canvas"]


# --- The Course Board's data ---------------------------------------------------

class _Course:
    name, id, course_code = "Training", 74, "T101"
    workflow_state, time_zone = "unpublished", "Europe/Stockholm"

    def __init__(self, modules):
        self._modules = modules

    def get_modules(self, **kwargs):
        return self._modules

    def get_pages(self, **kwargs):
        return []


class _CanvasModule:
    def __init__(self, name, items, id=1):
        self.name, self.id, self.published, self._items = name, id, False, items

    def get_module_items(self, **kwargs):
        return self._items


def _canvas_item(**kw):
    base = dict(type="SubHeader", id=612, title="Week 1", published=True, indent=0,
                content_id=None, page_url=None, html_url="https://canvas.test/items/612")
    return SimpleNamespace(**{**base, **kw})


def _synced_subheader(tmp_path):
    from handlers.fingerprint import source_fingerprint
    f = _subheader(tmp_path)
    save_sync_map(str(tmp_path), {"01_Intro/01_Week.qmd": {
        "module_item_id": 612, "canvas_kind": "subheader",
        "source_hash": source_fingerprint(str(f), str(tmp_path)),
        "last_synced_at": "2026-12-01T10:00:00Z"}})


class TestBoardRows:

    def _row(self, tmp_path, item):
        out = fetch_module_structure(_Course([_CanvasModule("Intro", [item])]), str(tmp_path))
        return out["modules"][0]["items"][0]

    def test_a_synced_subheader_has_a_sync_time_and_no_drift(self, tmp_path):
        _synced_subheader(tmp_path)
        row = self._row(tmp_path, _canvas_item())
        assert row["local_path"] == "01_Intro/01_Week.qmd"
        assert row["last_synced_at"] == "2026-12-01T10:00:00Z"
        assert row["local_changed"] is False
        assert row["canvas_drift"] is False

    def test_renamed_in_canvas_is_drift_with_the_difference(self, tmp_path):
        _synced_subheader(tmp_path)
        row = self._row(tmp_path, _canvas_item(title="Vecka 1"))
        assert row["local_path"] == "01_Intro/01_Week.qmd"   # followed by id, not title
        assert row["canvas_drift"] is True
        assert 'title in Canvas is "Vecka 1"' in row["drift_detail"]

    def test_changed_locally_is_not_drift(self, tmp_path):
        _synced_subheader(tmp_path)
        _subheader(tmp_path, title="Week one")
        row = self._row(tmp_path, _canvas_item())
        assert row["local_changed"] is True
        assert row["canvas_drift"] is None

    def test_a_page_id_equal_to_the_module_item_id_is_not_confused(self, tmp_path):
        """Module item ids and page ids come from different tables and can coincide."""
        _synced_subheader(tmp_path)
        _write(tmp_path / "01_Intro/03_Page.qmd", '---\ntitle: "Some page"\ncanvas:\n  type: page\n---\n')
        sync_map = load_sync_map(str(tmp_path))
        sync_map["01_Intro/03_Page.qmd"] = {"id": 612, "canvas_kind": "page"}
        save_sync_map(str(tmp_path), sync_map)
        row = self._row(tmp_path, _canvas_item())
        assert row["local_path"] == "01_Intro/01_Week.qmd"

    def test_an_unrecorded_item_that_agrees_matches_the_file(self, tmp_path):
        """Imported before the import recorded them: no record, yet comparable."""
        _subheader(tmp_path)
        row = self._row(tmp_path, _canvas_item())
        assert row["local_path"] == "01_Intro/01_Week.qmd"
        assert row["local_changed"] is None
        assert row["matches_file"] is True

    def test_an_unrecorded_item_that_differs_says_how(self, tmp_path):
        _link(tmp_path)
        row = self._row(tmp_path, _canvas_item(type="ExternalUrl", title="Docs",
                                               external_url="https://example.com/b"))
        assert row["matches_file"] is False
        assert "URL in Canvas" in row["drift_detail"]

    def test_a_recorded_item_has_no_matches_file(self, tmp_path):
        _synced_subheader(tmp_path)
        assert "matches_file" not in self._row(tmp_path, _canvas_item())
