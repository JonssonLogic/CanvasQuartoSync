"""Files outside modules get full rows on the Course Board (#60).

Each is matched to its own Canvas object by the id in the sync map, so the board
can show its sync status, publish it, and delete it like a module item.
"""

import json
from types import SimpleNamespace

import frontmatter

from handlers.content_utils import load_sync_map, save_sync_map
from handlers.module_structure import fetch_module_structure, pull_published
import sync_to_canvas


class _Obj(SimpleNamespace):
    def edit(self, **kw):
        self.edits = getattr(self, "edits", []) + [kw]

    def delete(self):
        self.deleted = True


class _Course:
    name, id, course_code = "Training", 74, "T101"
    workflow_state, time_zone = "unpublished", "Europe/Stockholm"

    def __init__(self, pages=(), assignments=(), quizzes=()):
        self.pages, self.assignments, self.quizzes = list(pages), list(assignments), list(quizzes)
        self.calls = []

    def get_modules(self, **kw):
        return []

    def get_pages(self, **kw):
        return self.pages

    def get_assignments(self, **kw):
        self.calls.append("assignments")
        return self.assignments

    def get_quizzes(self, **kw):
        self.calls.append("quizzes")
        return self.quizzes

    def get_page(self, pid):
        return next(p for p in self.pages if str(p.page_id) == str(pid))

    def get_assignment(self, aid):
        return next(a for a in self.assignments if str(a.id) == str(aid))


def _file(root, rel, ctype="page", published=True, title="T"):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(f'---\ntitle: "{title}"\ncanvas:\n  type: {ctype}\n  published: {str(published).lower()}\n---\n',
                 encoding="utf-8")
    return p


def _modules(root, *lines):
    (root / "_modules.yml").write_text("".join(f'- "{l}"\n' for l in lines), encoding="utf-8")


def _page(page_id=4242, published=True, slug="start"):
    return _Obj(page_id=page_id, url=slug, title="Start page", published=published,
                updated_at="2026-12-01T10:00:00Z", html_url=f"https://canvas.test/pages/{slug}")


def _rows(course, root, **kw):
    return fetch_module_structure(course, str(root), **kw)["root_rows"]


class TestRows:

    def test_a_synced_page_outside_modules_gets_a_full_row(self, tmp_path):
        _file(tmp_path, "Start.qmd")
        _modules(tmp_path, "Start.qmd")
        save_sync_map(str(tmp_path), {"Start.qmd": {"id": 4242, "canvas_kind": "page",
                                                    "last_synced_at": "2026-12-01T09:00:00Z"}})
        row, = _rows(_Course(pages=[_page()]), tmp_path)
        assert row["root"] is True and row["canvas_kind"] == "page"
        assert row["type"] == "Page" and row["title"] == "Start page"
        assert row["published"] is True and row["content_id"] == 4242
        assert row["local_only"] is False
        assert row["html_url"] == "https://canvas.test/pages/start"
        assert row["last_synced_at"] == "2026-12-01T09:00:00Z"
        assert row["module_item_id"] is None

    def test_never_synced_is_not_synced(self, tmp_path):
        _file(tmp_path, "Start.qmd")
        _modules(tmp_path, "Start.qmd")
        row, = _rows(_Course(), tmp_path)
        assert row["local_only"] is True and row["root"] is True

    def test_gone_from_canvas_is_not_synced(self, tmp_path):
        _file(tmp_path, "Start.qmd")
        _modules(tmp_path, "Start.qmd")
        save_sync_map(str(tmp_path), {"Start.qmd": {"id": 4242, "canvas_kind": "page"}})
        row, = _rows(_Course(pages=[]), tmp_path)
        assert row["local_only"] is True

    def test_a_quiz_in_a_folder(self, tmp_path):
        """A closed exam sitting's quiz (#68, #71): a New Quiz is its assignment."""
        _file(tmp_path, "Tentamen/tentaquiz.qmd", ctype="new_quiz", published=False)
        _modules(tmp_path, "Tentamen/tentaquiz.qmd")
        save_sync_map(str(tmp_path), {"Tentamen/tentaquiz.qmd": {"id": 900, "canvas_kind": "new_quiz"}})
        course = _Course(assignments=[_Obj(id=900, name="Tentamen", published=False,
                                           html_url="https://canvas.test/assignments/900")])
        row, = _rows(course, tmp_path)
        assert row["local_path"] == "Tentamen/tentaquiz.qmd"
        assert row["type"] == "Quiz" and row["canvas_kind"] == "new_quiz"
        assert row["published"] is False and row["local_only"] is False

    def test_only_the_listings_needed_are_fetched(self, tmp_path):
        _file(tmp_path, "Start.qmd")
        _modules(tmp_path, "Start.qmd")
        course = _Course(pages=[_page()])
        _rows(course, tmp_path)
        assert course.calls == []

    def test_kind_from_the_file_when_the_map_does_not_say(self, tmp_path):
        _file(tmp_path, "Lab.qmd", ctype="assignment")
        _modules(tmp_path, "Lab.qmd")
        save_sync_map(str(tmp_path), {"Lab.qmd": {"id": 5}})
        course = _Course(assignments=[_Obj(id=5, name="Lab", published=True, html_url="")])
        row, = _rows(course, tmp_path)
        assert row["canvas_kind"] == "assignment" and row["local_only"] is False

    def test_drift_reported_only_when_checked(self, tmp_path, monkeypatch):
        _file(tmp_path, "Start.qmd")
        _modules(tmp_path, "Start.qmd")
        save_sync_map(str(tmp_path), {"Start.qmd": {"id": 4242, "canvas_kind": "page"}})
        import handlers.module_structure as ms
        monkeypatch.setattr(ms, "check_all_drift", lambda *a, **k: [{"file": "Start.qmd"}])
        assert _rows(_Course(pages=[_page()]), tmp_path)[0]["canvas_drift"] is None
        assert _rows(_Course(pages=[_page()]), tmp_path, with_drift=True)[0]["canvas_drift"] is True

    def test_offline_rows(self, tmp_path):
        _file(tmp_path, "Start.qmd")
        _modules(tmp_path, "Start.qmd")
        row, = fetch_module_structure(None, str(tmp_path))["root_rows"]
        assert row["offline"] is True and row["local_path"] == "Start.qmd"

    def test_json_serialisable(self, tmp_path):
        _file(tmp_path, "Start.qmd")
        _modules(tmp_path, "Start.qmd")
        save_sync_map(str(tmp_path), {"Start.qmd": {"id": 4242, "canvas_kind": "page"}})
        json.dumps(fetch_module_structure(_Course(pages=[_page()]), str(tmp_path)))


class TestPullPublished:

    def test_canvas_state_is_copied_into_a_root_file(self, tmp_path):
        f = _file(tmp_path, "Start.qmd", published=False)
        _modules(tmp_path, "Start.qmd")
        save_sync_map(str(tmp_path), {"Start.qmd": {"id": 4242, "canvas_kind": "page"}})
        structure = fetch_module_structure(_Course(pages=[_page(published=True)]), str(tmp_path))
        assert pull_published(structure, str(tmp_path)) == ["Start.qmd"]
        assert frontmatter.load(f).metadata["canvas"]["published"] is True

    def test_a_not_synced_root_file_is_left_alone(self, tmp_path):
        f = _file(tmp_path, "Start.qmd", published=False)
        _modules(tmp_path, "Start.qmd")
        structure = fetch_module_structure(_Course(), str(tmp_path))
        assert pull_published(structure, str(tmp_path)) == []
        assert frontmatter.load(f).metadata["canvas"]["published"] is False


class TestBoardActions:

    def test_publish_a_page_outside_modules(self, tmp_path):
        f = _file(tmp_path, "Start.qmd", published=False)
        page = _page(published=False)
        res = sync_to_canvas._set_published(_Course(pages=[page]), json.dumps(
            {"target": "content", "kind": "page", "id": 4242, "published": True,
             "local_path": "Start.qmd"}), str(tmp_path))
        assert res["success"], res
        assert page.edits == [{"wiki_page": {"published": True}}]
        assert frontmatter.load(f).metadata["canvas"]["published"] is True

    def test_publish_a_new_quiz_goes_through_its_assignment(self, tmp_path):
        a = _Obj(id=900, name="Q", published=False)
        res = sync_to_canvas._set_published(_Course(assignments=[a]), json.dumps(
            {"target": "content", "kind": "new_quiz", "id": 900, "published": True}), str(tmp_path))
        assert res["success"], res
        assert a.edits == [{"assignment": {"published": True}}]

    def test_delete_a_page_outside_modules(self, tmp_path):
        _file(tmp_path, "Start.qmd")
        _file(tmp_path, "Intro/Welcome.qmd")
        _modules(tmp_path, "Intro", "Start.qmd")
        save_sync_map(str(tmp_path), {"Start.qmd": {"id": 4242, "canvas_kind": "page"}})
        page = _page()
        res = sync_to_canvas._delete_items(_Course(pages=[page]), str(tmp_path), json.dumps(
            {"items": [{"target": "content", "kind": "page", "id": 4242, "local_path": "Start.qmd"}]}))
        assert res["deleted"] == 1 and not res["failed"], res
        assert page.deleted is True
        assert not (tmp_path / "Start.qmd").exists()
        assert "Start.qmd" not in load_sync_map(str(tmp_path))
        text = (tmp_path / "_modules.yml").read_text(encoding="utf-8")
        assert "Start.qmd" not in text and "Intro" in text
