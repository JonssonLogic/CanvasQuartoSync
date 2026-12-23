"""Tests for handlers/module_structure.py.

Everything here is offline. The Canvas side is a stub, the local side is a
real temp directory, and what is under test is the reconciliation between
them: which Canvas item corresponds to which file, and what exists on only
one side.
"""

import json

from handlers.content_utils import save_sync_map, MAP_COURSE_KEY
from handlers.module_structure import fetch_module_structure


# --- Canvas stubs -----------------------------------------------------------

class FakeItem:
    def __init__(self, title, type="Page", id=1, published=True, indent=0,
                 content_id=None, page_url=None, external_url=None):
        self.title = title
        self.type = type
        self.id = id
        self.published = published
        self.indent = indent
        self.content_id = content_id
        self.page_url = page_url
        self.html_url = f"https://canvas.test/items/{id}"
        if external_url is not None:
            self.external_url = external_url


class FakeModule:
    def __init__(self, name, id=1, published=False, items=()):
        self.name = name
        self.id = id
        self.published = published
        self._items = list(items)

    def get_module_items(self, **kwargs):
        return self._items


class FakeCourse:
    def __init__(self, modules=(), pages=()):
        self.name = "Training_cenmir"
        self.id = 74
        self.course_code = "TEST101"
        self.workflow_state = "unpublished"
        self.time_zone = "Europe/Stockholm"
        self._modules = list(modules)
        self._pages = list(pages)

    def get_modules(self, **kwargs):
        return self._modules

    def get_pages(self, **kwargs):
        return self._pages


def _not_in_canvas(out):
    """Local modules Canvas has no module for."""
    return [m["local_dir"] for m in out["modules"] if m["id"] is None]


def _qmd(tmp_path, rel, title):
    p = tmp_path / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(
        f'---\ntitle: "{title}"\ncanvas:\n  type: page\n---\n\nBody.\n',
        encoding="utf-8",
    )
    return p


# --- Course-level fields ----------------------------------------------------

def test_reports_the_course_it_read(tmp_path):
    out = fetch_module_structure(FakeCourse(), str(tmp_path))
    assert out["course_id"] == 74
    assert out["course_name"] == "Training_cenmir"
    assert out["time_zone"] == "Europe/Stockholm"


def test_output_is_json_serialisable(tmp_path):
    """The whole point of the flag is that a caller can parse stdout."""
    _qmd(tmp_path, "01_Intro/01_Welcome.qmd", "Welcome")
    course = FakeCourse(modules=[FakeModule("Intro", items=[FakeItem("Welcome")])])
    json.dumps(fetch_module_structure(course, str(tmp_path)))


# --- Matching Canvas items to local files -----------------------------------

def test_matches_by_sync_map_id(tmp_path):
    """The exact signal, when the map has an entry."""
    _qmd(tmp_path, "01_Intro/01_Welcome.qmd", "Something Else Entirely")
    save_sync_map(str(tmp_path), {"01_Intro/01_Welcome.qmd": {"id": 4242}})

    course = FakeCourse(modules=[FakeModule(
        "Intro", items=[FakeItem("Renamed In Canvas", content_id=4242)])])
    out = fetch_module_structure(course, str(tmp_path))

    assert out["modules"][0]["items"][0]["local_path"] == "01_Intro/01_Welcome.qmd"


def test_matches_by_filename_without_a_sync_map(tmp_path):
    """A fresh clone has no map, so the filename has to carry it."""
    _qmd(tmp_path, "01_Intro/01_Welcome.qmd", "Welcome")
    course = FakeCourse(modules=[FakeModule("Intro", items=[FakeItem("Welcome")])])

    out = fetch_module_structure(course, str(tmp_path))
    assert out["modules"][0]["items"][0]["local_path"] == "01_Intro/01_Welcome.qmd"


def test_matches_by_frontmatter_title(tmp_path):
    """Canvas shows the title, which need not resemble the filename."""
    _qmd(tmp_path, "01_Intro/01_Kickoff.qmd", "Welcome to the course")
    course = FakeCourse(modules=[
        FakeModule("Intro", items=[FakeItem("Welcome to the course")])])

    out = fetch_module_structure(course, str(tmp_path))
    assert out["modules"][0]["items"][0]["local_path"] == "01_Intro/01_Kickoff.qmd"


def test_canvas_item_with_no_local_file_is_reported_unmatched(tmp_path):
    (tmp_path / "01_Intro").mkdir()
    course = FakeCourse(modules=[
        FakeModule("Intro", items=[FakeItem("Added In The Browser")])])

    out = fetch_module_structure(course, str(tmp_path))
    assert out["modules"][0]["items"][0]["local_path"] is None


def test_local_module_absent_from_canvas_is_a_module_not_in_canvas_yet(tmp_path):
    """It is a module of the course, in its place, with nothing in Canvas.

    It used to go to a separate "no Canvas module" list with no way to sync
    it from there, although syncing any of its files creates the module.
    """
    _qmd(tmp_path, "02_NotYetSynced/01_Draft.qmd", "Draft")
    out = fetch_module_structure(FakeCourse(), str(tmp_path))

    assert _not_in_canvas(out) == ["02_NotYetSynced"]
    mod = out["modules"][0]
    assert mod["name"] == "NotYetSynced"
    assert [i["local_path"] for i in mod["items"]] == ["02_NotYetSynced/01_Draft.qmd"]
    assert mod["items"][0]["local_only"] is True


def test_folders_without_an_NN_prefix_are_ignored(tmp_path):
    """graphics/ and assets/ are not modules."""
    _qmd(tmp_path, "graphics/notes.qmd", "Notes")
    out = fetch_module_structure(FakeCourse(), str(tmp_path))
    assert out["modules"] == []


# --- Coexistence with the rest of the sync map ------------------------------

def test_reserved_course_key_is_not_mistaken_for_a_file(tmp_path):
    """The map carries _course_id since the wrong-course guard. It is a scalar,
    not an entry, and walking the map must skip it."""
    _qmd(tmp_path, "01_Intro/01_Welcome.qmd", "Welcome")
    save_sync_map(str(tmp_path), {
        MAP_COURSE_KEY: 74,
        "01_Intro/01_Welcome.qmd": {"id": 4242},
    })

    course = FakeCourse(modules=[FakeModule(
        "Intro", items=[FakeItem("Welcome", content_id=4242)])])
    out = fetch_module_structure(course, str(tmp_path))

    assert out["modules"][0]["items"][0]["local_path"] == "01_Intro/01_Welcome.qmd"
    assert _not_in_canvas(out) == []


def test_nothing_is_written_to_canvas(tmp_path):
    """Read-only. Any method that would mutate the course fails the test.

    Checked by name rather than with a blanket __getattr__ guard, because
    optional reads such as total_students legitimately go through getattr and
    a blanket guard would flag those too.
    """
    _qmd(tmp_path, "01_Intro/01_Welcome.qmd", "Welcome")

    WRITES = ("create_page", "create_module", "create_assignment", "create_quiz",
              "edit", "update", "delete", "upload")

    class NoWriteCourse(FakeCourse):
        pass

    def _forbid(name):
        def boom(*a, **kw):
            raise AssertionError(f"module structure must not call course.{name}")
        return boom

    course = NoWriteCourse(modules=[FakeModule("Intro", items=[FakeItem("Welcome")])])
    for name in WRITES:
        setattr(course, name, _forbid(name))

    out = fetch_module_structure(course, str(tmp_path))
    assert out["modules"][0]["items"][0]["local_path"] == "01_Intro/01_Welcome.qmd"


# --- Render artefacts -------------------------------------------------------

def test_render_artefacts_are_not_treated_as_content(tmp_path):
    """A sync in flight leaves tmp-pdf-*.qmd next to the file being rendered.

    Refreshing the panel at that moment matched the Canvas item to the
    artefact and reported the real file as local-only: a phantom "not synced"
    row and a local_path pointing at a file that was about to be deleted.
    Every handler and the validator already skip these prefixes.
    """
    _qmd(tmp_path, "01_Intro/01_Welcome.qmd", "Welcome")
    _qmd(tmp_path, "01_Intro/tmp-pdf-01_Welcome.qmd", "Welcome")
    _qmd(tmp_path, "01_Intro/_temp_quiz_render.qmd", "Welcome")

    course = FakeCourse(modules=[FakeModule("Intro", items=[FakeItem("Welcome")])])
    out = fetch_module_structure(course, str(tmp_path))

    item = out["modules"][0]["items"][0]
    assert item["local_path"] == "01_Intro/01_Welcome.qmd"
    # And no artefact is left over as a file with no Canvas counterpart.
    assert _not_in_canvas(out) == []
    assert not [i for i in out["modules"][0]["items"] if i.get("local_only")]


# --- Drift status -----------------------------------------------------------

def test_drift_is_not_checked_unless_asked(tmp_path, monkeypatch):
    """Opening the panel must not pay for a Canvas request per item."""
    calls = []

    def fail(*a, **k):
        calls.append(a)
        return []

    monkeypatch.setattr("handlers.module_structure.check_all_drift", fail)
    _qmd(tmp_path, "01_Intro/01_Welcome.qmd", "Welcome")
    course = FakeCourse(modules=[FakeModule("Intro", items=[FakeItem("Welcome")])])

    out = fetch_module_structure(course, str(tmp_path))

    assert calls == []
    # None means "not checked", which is not the same as "no drift".
    assert out["modules"][0]["items"][0]["canvas_drift"] is None


def test_drift_is_reported_per_item_when_asked(tmp_path, monkeypatch):
    """The only reliable Canvas-side signal for an assignment.

    updated_at is fetched for pages alone, because Canvas bumps an
    assignment's timestamp for submissions and grading. A content hash is
    what makes the Canvas-newer dot mean anything on an assignment.
    """
    _qmd(tmp_path, "01_Labs/01_Lab.qmd", "Lab")
    _qmd(tmp_path, "01_Labs/02_Other.qmd", "Other")
    save_sync_map(str(tmp_path), {
        MAP_COURSE_KEY: 74,
        "01_Labs/01_Lab.qmd": {"id": 11},
        "01_Labs/02_Other.qmd": {"id": 12},
    })
    monkeypatch.setattr(
        "handlers.module_structure.check_all_drift",
        lambda course, root, include_diff=True: [{"file": "01_Labs/01_Lab.qmd"}])

    course = FakeCourse(modules=[FakeModule("Labs", items=[
        FakeItem("Lab", type="Assignment", content_id=11),
        FakeItem("Other", type="Assignment", id=2, content_id=12),
    ])])
    out = fetch_module_structure(course, str(tmp_path), with_drift=True)

    by_title = {i["title"]: i for i in out["modules"][0]["items"]}
    assert by_title["Lab"]["canvas_drift"] is True
    assert by_title["Other"]["canvas_drift"] is False


def test_drift_status_writes_no_diff_files(tmp_path, monkeypatch):
    """A status light should not litter .canvas_diff_temp on every refresh."""
    seen = {}

    def spy(course, root, include_diff=True):
        seen["include_diff"] = include_diff
        return []

    monkeypatch.setattr("handlers.module_structure.check_all_drift", spy)
    _qmd(tmp_path, "01_Intro/01_Welcome.qmd", "Welcome")
    course = FakeCourse(modules=[FakeModule("Intro", items=[FakeItem("Welcome")])])

    fetch_module_structure(course, str(tmp_path), with_drift=True)

    assert seen["include_diff"] is False


# --- Pages, and modules renamed in Canvas -----------------------------------

class FakePage:
    """A Canvas page as get_pages() returns it: numeric id plus a slug."""

    def __init__(self, page_id, url, updated_at="2026-08-30T10:00:00Z"):
        self.page_id = page_id
        self.url = url
        self.updated_at = updated_at


def test_page_matches_through_its_slug(tmp_path):
    """A Page module item has no content_id, only page_url.

    The sync map records the numeric page_id, so matching on the item's own
    fields can never succeed. get_pages() already gives the bridge between the
    two, and without it a page falls back to matching on name inside its
    module: fine until somebody renames the module in Canvas, at which point
    the page reads as Canvas-only and its file as an orphan.
    """
    _qmd(tmp_path, "01_Intro/01_Guide.qmd", "Totally Different Title")
    save_sync_map(str(tmp_path), {
        MAP_COURSE_KEY: 74,
        "01_Intro/01_Guide.qmd": {"id": 191818},
    })
    course = FakeCourse(
        modules=[FakeModule("Intro", items=[
            FakeItem("Install the thing", type="Page", content_id=None,
                     page_url="install-the-thing"),
        ])],
        pages=[FakePage(191818, "install-the-thing")],
    )

    out = fetch_module_structure(course, str(tmp_path))

    assert out["modules"][0]["items"][0]["local_path"] == "01_Intro/01_Guide.qmd"


def test_module_renamed_in_canvas_still_finds_its_directory(tmp_path):
    """Renaming a module in Canvas must not orphan the whole directory.

    The directory is identified by name, which is what the sync itself uses,
    but the items already know where they live. Whichever directory holds the
    files they map to is this module's directory, whatever Canvas calls it.
    """
    _qmd(tmp_path, "04_Labs/01_Tensile.qmd", "Lab 1")
    _qmd(tmp_path, "04_Labs/02_Torsion.qmd", "Lab 2")
    save_sync_map(str(tmp_path), {
        MAP_COURSE_KEY: 74,
        "04_Labs/01_Tensile.qmd": {"id": 11},
        "04_Labs/02_Torsion.qmd": {"id": 12},
    })
    # Canvas says "Laboratories"; the directory is still 04_Labs.
    course = FakeCourse(modules=[FakeModule("Laboratories", items=[
        FakeItem("Lab 1", type="Assignment", content_id=11),
        FakeItem("Lab 2", type="Assignment", id=2, content_id=12),
    ])])

    out = fetch_module_structure(course, str(tmp_path))

    assert out["modules"][0]["local_dir"] == "04_Labs"
    assert _not_in_canvas(out) == []


def test_renamed_module_still_adopts_its_unsynced_files(tmp_path):
    """An unsynced file belongs to its module, not to a "no module" list.

    The reverse lookup was keyed on the Canvas module name, so a rename sent
    every unmatched file in the directory to the orphan list while the module
    it belongs to sat right there with its other items matched.
    """
    _qmd(tmp_path, "04_Labs/01_Tensile.qmd", "Lab 1")
    _qmd(tmp_path, "04_Labs/09_Setup.qmd", "Setup guide")
    save_sync_map(str(tmp_path), {
        MAP_COURSE_KEY: 74,
        "04_Labs/01_Tensile.qmd": {"id": 11},
    })
    course = FakeCourse(modules=[FakeModule("Laboratories", items=[
        FakeItem("Lab 1", type="Assignment", content_id=11),
    ])])

    out = fetch_module_structure(course, str(tmp_path))

    titles = {i["title"]: i for i in out["modules"][0]["items"]}
    assert "Setup guide" in titles
    assert titles["Setup guide"]["local_only"] is True
    assert _not_in_canvas(out) == []


def test_stale_map_entry_does_not_mask_the_file_on_disk(tmp_path):
    """Two paths, one Canvas id: the one still on disk must win.

    Renaming a file leaves the old key in the sync map, and the handlers'
    title-search fallback then re-attaches the new name to the same page, so
    both keys carry the same id. Last-write-wins used to hand the item to
    whichever key came later in the file. When that was the deleted one, the
    panel listed a file that no longer exists as synced and reported the real
    file as local-only.
    """
    _qmd(tmp_path, "06_Genomgangar/02_Click_alongs.qmd", "FEA click-alongs")
    # 03 is only in the map — it was deleted from disk.
    save_sync_map(str(tmp_path), {
        "06_Genomgangar/02_Click_alongs.qmd": {"id": 192422},
        "06_Genomgangar/03_Files.qmd": {"id": 192422},
    })

    page = FakePage(192422, "fea-click-alongs")
    item = FakeItem("FEA click-alongs", type="Page", id=1, page_url="fea-click-alongs")
    course = FakeCourse(modules=[FakeModule("Genomgangar", id=9, items=[item])],
                        pages=[page])

    result = fetch_module_structure(course, str(tmp_path))

    items = result["modules"][0]["items"]
    synced = [i for i in items if i["type"] == "Page"]
    assert len(synced) == 1
    assert synced[0]["local_path"] == "06_Genomgangar/02_Click_alongs.qmd"
    # And the live file is not also reported as local-only.
    assert not [i for i in items if i["type"] == "LocalOnly"]


# --- Local order ------------------------------------------------------------

def _ordered(tmp_path, modules, orders=None):
    (tmp_path / "_modules.yml").write_text("".join(f"- {m}\n" for m in modules), encoding="utf-8")
    for d, files in (orders or {}).items():
        (tmp_path / d / "_order.yml").write_text("".join(f"- {f}\n" for f in files), encoding="utf-8")


def test_modules_and_items_come_in_local_order(tmp_path):
    """The board shows the order a sync will produce, not Canvas's."""
    _qmd(tmp_path, "Labs/One.qmd", "One")
    _qmd(tmp_path, "Labs/Two.qmd", "Two")
    _qmd(tmp_path, "Intro/Welcome.qmd", "Welcome")
    _ordered(tmp_path, ["Intro", "Labs"], {"Labs": ["Two.qmd", "One.qmd"]})
    course = FakeCourse(modules=[
        FakeModule("Labs", id=1, items=[FakeItem("One", id=1), FakeItem("Two", id=2)]),
        FakeModule("Intro", id=2, items=[FakeItem("Welcome", id=3)]),
    ])

    out = fetch_module_structure(course, str(tmp_path))

    assert [m["name"] for m in out["modules"]] == ["Intro", "Labs"]
    assert [i["title"] for i in out["modules"][1]["items"]] == ["Two", "One"]


def test_canvas_only_entries_stay_after_what_they_follow(tmp_path):
    """A Canvas-only item is anchored to the matched item before it in Canvas."""
    _qmd(tmp_path, "Labs/One.qmd", "One")
    _qmd(tmp_path, "Labs/Two.qmd", "Two")
    _ordered(tmp_path, ["Labs"], {"Labs": ["Two.qmd", "One.qmd"]})
    course = FakeCourse(modules=[
        FakeModule("Info", id=9, items=[FakeItem("Hello", id=7)]),
        FakeModule("Labs", id=1, items=[
            FakeItem("Header", type="SubHeader", id=4),
            FakeItem("One", id=1),
            FakeItem("Extra", id=5),
            FakeItem("Two", id=2),
        ]),
    ])

    out = fetch_module_structure(course, str(tmp_path))

    assert [m["name"] for m in out["modules"]] == ["Info", "Labs"]
    assert out["modules"][0]["in_layout"] is False
    assert [i["title"] for i in out["modules"][1]["items"]] == ["Header", "Two", "One", "Extra"]


def test_unlisted_files_are_reported_per_module(tmp_path):
    _qmd(tmp_path, "Labs/One.qmd", "One")
    (tmp_path / "Labs" / "handout.pdf").write_bytes(b"%PDF")
    _ordered(tmp_path, ["Labs"])

    out = fetch_module_structure(FakeCourse(), str(tmp_path))

    assert out["modules"][0]["unlisted"] == ["handout.pdf"]
    assert out["layout"]["mode"] == "order-files"


# --- Without Canvas ---------------------------------------------------------

def test_without_a_course_the_local_course_is_still_returned(tmp_path):
    """The board opens with what it can show, and says what is missing."""
    _qmd(tmp_path, "01_Intro/01_Welcome.qmd", "Welcome")
    save_sync_map(str(tmp_path), {"01_Intro/01_Welcome.qmd": {"id": 1}})
    problems = [{"level": "error", "code": "no_course_id", "message": "No course_id.", "action": ""}]

    out = fetch_module_structure(None, str(tmp_path), problems=problems)

    assert out["connected"] is False
    assert out["problems"] == problems
    item = out["modules"][0]["items"][0]
    assert item["offline"] is True
    # Offline, "local only" can only mean "the map has never seen it".
    assert item["local_only"] is False
    json.dumps(out)


# --- A study guide's PDF ----------------------------------------------------

def test_study_guide_pdf_is_shown_with_its_guide(tmp_path):
    """The PDF is rendered from the guide, so it is not "Not in order".

    Older syncs also recorded the PDF under a path of its own, which does not
    exist; the board matched the Canvas file to that path and flagged it.
    """
    (tmp_path / "_modules.yml").write_text("- Docs\n", encoding="utf-8")
    _qmd(tmp_path, "Docs/KursPM.qmd", "KursPM")
    (tmp_path / "Docs" / "_order.yml").write_text("- KursPM.qmd\n", encoding="utf-8")
    save_sync_map(str(tmp_path), {
        "Docs/KursPM.qmd": {"id": 10, "pdf_file_id": 99},
        "Docs/KursPM.pdf": {"id": 99},
    })
    course = FakeCourse(modules=[FakeModule("Docs", items=[
        FakeItem("KursPM", id=1, content_id=10),
        FakeItem("KursPM (PDF)", type="File", id=2, content_id=99),
    ])])

    rows = fetch_module_structure(course, str(tmp_path))["modules"][0]["items"]

    page, pdf = rows
    assert page["local_path"] == "Docs/KursPM.qmd"
    assert pdf["local_path"] == "Docs/KursPM.qmd"
    assert pdf.get("included", True) is True


def test_pull_published_copies_canvas_state_into_files(tmp_path):
    from handlers.module_structure import pull_published
    (tmp_path / "Mod").mkdir()
    a = tmp_path / "Mod" / "A.qmd"
    a.write_text("---\ncanvas:\n  type: page\n  published: true\n---\nHi\n", encoding="utf-8")
    b = tmp_path / "Mod" / "B.qmd"
    b.write_text("---\ncanvas:\n  type: page\n  published: false\n---\nHi\n", encoding="utf-8")
    structure = {"modules": [{"items": [
        {"local_path": "Mod/A.qmd", "module_item_id": 1, "type": "Page", "published": False},
        {"local_path": "Mod/B.qmd", "module_item_id": 2, "type": "Page", "published": False},
        {"local_path": "Mod/C.qmd", "module_item_id": None, "type": "Page", "published": True},
    ]}]}
    assert pull_published(structure, str(tmp_path)) == ["Mod/A.qmd"]
    assert "published: false" in a.read_text(encoding="utf-8")
    assert "published: false" in b.read_text(encoding="utf-8")


# --- Publishing keeps the sync record in step --------------------------------
#
# Publishing writes the new state into the file, and the fingerprint covers
# the whole file, so every publish left the file "Local newer" even though
# Canvas and the file agreed.

def _synced_file(tmp_path, rel, text):
    from handlers.module_structure import _current_fingerprint
    p = tmp_path / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    save_sync_map(str(tmp_path), {rel: {
        "id": 7, "source_hash": _current_fingerprint(str(p), str(tmp_path)),
        "last_synced_at": "2026-01-01T00:00:00Z"}})
    return p


def _changed(tmp_path, rel):
    from handlers.content_utils import load_sync_map
    from handlers.module_structure import _local_changed
    return _local_changed(str(tmp_path), rel, load_sync_map(str(tmp_path))[rel])


def test_publishing_a_synced_file_keeps_it_in_sync(tmp_path):
    from handlers.module_structure import write_published_synced
    rel = "Mod/A.qmd"
    p = _synced_file(tmp_path, rel, "---\ncanvas:\n  type: assignment\n  published: false\n---\nHi\n")

    assert write_published_synced(str(tmp_path), rel, True) is None

    assert "published: true" in p.read_text(encoding="utf-8")
    assert _changed(tmp_path, rel) is False


def test_publishing_keeps_unsynced_edits_local_newer(tmp_path):
    from handlers.module_structure import write_published_synced
    rel = "Mod/A.qmd"
    p = _synced_file(tmp_path, rel, "---\ncanvas:\n  type: page\n  published: false\n---\nHi\n")
    p.write_text(p.read_text(encoding="utf-8") + "Edited.\n", encoding="utf-8")

    assert write_published_synced(str(tmp_path), rel, True) is None

    assert _changed(tmp_path, rel) is True


def test_publishing_a_never_synced_file_adds_no_record(tmp_path):
    from handlers.content_utils import load_sync_map
    from handlers.module_structure import write_published_synced
    p = tmp_path / "Mod" / "A.qmd"
    p.parent.mkdir()
    p.write_text("---\ncanvas:\n  type: page\n  published: false\n---\nHi\n", encoding="utf-8")

    assert write_published_synced(str(tmp_path), "Mod/A.qmd", True) is None

    assert load_sync_map(str(tmp_path)) == {}


def test_pull_published_keeps_a_synced_file_in_sync(tmp_path):
    from handlers.module_structure import pull_published
    rel = "Mod/A.qmd"
    _synced_file(tmp_path, rel, "---\ncanvas:\n  type: page\n  published: false\n---\nHi\n")
    structure = {"modules": [{"items": [
        {"local_path": rel, "module_item_id": 1, "type": "Page", "published": True},
    ]}]}

    assert pull_published(structure, str(tmp_path)) == [rel]
    assert _changed(tmp_path, rel) is False


def test_set_published_keeps_a_synced_file_in_sync(tmp_path):
    import json
    import sync_to_canvas

    class Item:
        type = "Assignment"
        def edit(self, **kw): pass

    class Module:
        def get_module_item(self, _id): return Item()

    class Course:
        def get_module(self, _id): return Module()

    rel = "Mod/A.qmd"
    _synced_file(tmp_path, rel, "---\ncanvas:\n  type: assignment\n  published: false\n---\nHi\n")

    res = sync_to_canvas._set_published(Course(), json.dumps({
        "target": "item", "module_id": 1, "item_id": 2, "published": True,
        "local_path": rel}), str(tmp_path))

    assert res["success"], res
    assert _changed(tmp_path, rel) is False


# --- Local change, by fingerprint -------------------------------------------
#
# The board used to compare the file's mtime with last_synced_at. A pull,
# checkout or merge rewrites files and moves their mtime without changing a
# byte, so every file a colleague had synced showed "Local newer". The sync
# itself compares content fingerprints, and now so does the board.

def _bump_mtime(path):
    import os
    import time
    later = time.time() + 3600
    os.utime(path, (later, later))


def _synced_row(tmp_path, rel, entry, item):
    save_sync_map(str(tmp_path), {rel: entry})
    module = rel.split("/")[0].split("_", 1)[1]
    course = FakeCourse(modules=[FakeModule(module, items=[item])])
    return fetch_module_structure(course, str(tmp_path))["modules"][0]["items"][0]


def test_touched_but_unchanged_file_is_not_local_newer(tmp_path):
    """A merge rewrites the file; the content, and so the fingerprint, stays."""
    from handlers.fingerprint import source_fingerprint
    p = _qmd(tmp_path, "01_Intro/01_Welcome.qmd", "Welcome")
    entry = {"id": 4242, "source_hash": source_fingerprint(str(p), str(tmp_path)),
             "last_synced_at": "2020-01-01T00:00:00Z"}
    _bump_mtime(p)

    row = _synced_row(tmp_path, "01_Intro/01_Welcome.qmd", entry,
                      FakeItem("Welcome", content_id=4242))

    assert row["local_changed"] is False


def test_edited_file_is_local_newer(tmp_path):
    from handlers.fingerprint import source_fingerprint
    p = _qmd(tmp_path, "01_Intro/01_Welcome.qmd", "Welcome")
    entry = {"id": 4242, "source_hash": source_fingerprint(str(p), str(tmp_path))}
    p.write_text(p.read_text(encoding="utf-8") + "\nNew paragraph.\n", encoding="utf-8")

    row = _synced_row(tmp_path, "01_Intro/01_Welcome.qmd", entry,
                      FakeItem("Welcome", content_id=4242))

    assert row["local_changed"] is True


def test_crlf_checkout_is_not_a_change(tmp_path):
    """A Windows checkout of a file synced from macOS has the same content."""
    from handlers.fingerprint import source_fingerprint
    p = _qmd(tmp_path, "01_Intro/01_Welcome.qmd", "Welcome")
    lf = p.read_bytes().replace(b"\r\n", b"\n")
    p.write_bytes(lf)
    entry = {"id": 4242, "source_hash": source_fingerprint(str(p), str(tmp_path))}
    p.write_bytes(lf.replace(b"\n", b"\r\n"))

    row = _synced_row(tmp_path, "01_Intro/01_Welcome.qmd", entry,
                      FakeItem("Welcome", content_id=4242))

    assert row["local_changed"] is False


def test_uploaded_file_is_compared_by_its_bytes(tmp_path):
    """PDFs and slides are fingerprinted as files, the way upload_file records them."""
    from handlers.fingerprint import file_fingerprint
    p = tmp_path / "01_Docs" / "Slides.pdf"
    p.parent.mkdir(parents=True)
    p.write_bytes(b"%PDF-1.7 slides")
    entry = {"id": 99, "url": "https://canvas.test/files/99",
             "source_hash": file_fingerprint(str(p))}
    _bump_mtime(p)

    row = _synced_row(tmp_path, "01_Docs/Slides.pdf", entry,
                      FakeItem("Slides.pdf", type="File", content_id=99))

    assert row["local_changed"] is False


def test_classic_quiz_counts_its_description_file(tmp_path):
    """Only the classic quiz handler adds description_file to the fingerprint."""
    from handlers.fingerprint import source_fingerprint
    d = tmp_path / "01_Quiz"
    d.mkdir()
    (d / "intro.md").write_text("Read this first.\n", encoding="utf-8")
    p = d / "Q.json"
    p.write_text(json.dumps({"canvas": {"title": "Q", "description_file": "intro.md"},
                             "questions": []}), encoding="utf-8")
    recorded = source_fingerprint(str(p), str(tmp_path), extra_paths=[str(d / "intro.md")])
    entry = {"id": 7, "source_hash": recorded}

    row = _synced_row(tmp_path, "01_Quiz/Q.json", entry,
                      FakeItem("Q", type="Quiz", content_id=7))
    assert row["local_changed"] is False

    (d / "intro.md").write_text("Read this first. Edited.\n", encoding="utf-8")
    row = _synced_row(tmp_path, "01_Quiz/Q.json", entry,
                      FakeItem("Q", type="Quiz", content_id=7))
    assert row["local_changed"] is True


def test_entry_without_a_fingerprint_leaves_it_to_the_timestamps(tmp_path):
    """None, not False: maps written before fingerprints have nothing to compare."""
    _qmd(tmp_path, "01_Intro/01_Welcome.qmd", "Welcome")

    row = _synced_row(tmp_path, "01_Intro/01_Welcome.qmd", {"id": 4242},
                      FakeItem("Welcome", content_id=4242))

    assert row["local_changed"] is None


# --- Sequential order and completion requirements (#69) ----------------------

def _locked_module(tmp_path):
    _qmd(tmp_path, "Exam/start.qmd", "Start")
    (tmp_path / "Exam" / "quiz.qmd").write_text(
        '---\ntitle: "Quiz"\ncanvas:\n  type: new_quiz\n  completion_requirement: must_submit\n---\n',
        encoding="utf-8")
    (tmp_path / "Exam" / "_module.yml").write_text(
        "require_sequential_progress: true\ncompletion_requirements:\n  notes.pdf: must_view\n",
        encoding="utf-8")
    (tmp_path / "Exam" / "notes.pdf").write_bytes(b"%PDF")
    (tmp_path / "Exam" / "_order.yml").write_text("- start.qmd\n- quiz.qmd\n- notes.pdf\n", encoding="utf-8")
    (tmp_path / "_modules.yml").write_text("- Exam\n", encoding="utf-8")


def test_a_module_not_in_canvas_shows_what_its_files_declare(tmp_path):
    _locked_module(tmp_path)
    for course in (None, FakeCourse()):
        module = fetch_module_structure(course, str(tmp_path))["modules"][0]
        assert module["sequential"] is True and module["exam"] is False
        assert [i["requirement"] for i in module["items"]] == ["", "Must submit", "Must view"]


def test_in_canvas_it_shows_what_students_meet(tmp_path):
    """Set by hand in Canvas, or taken away there: the files do not say so."""
    _locked_module(tmp_path)
    start, quiz = FakeItem("Start"), FakeItem("Quiz", type="Assignment", id=2, content_id=5)
    start.completion_requirement = {"type": "min_score", "min_score": 8.0, "completed": False}
    module = FakeModule("Exam", items=[start, quiz])
    out = fetch_module_structure(FakeCourse([module]), str(tmp_path))["modules"][0]
    assert out["sequential"] is False
    assert [i["requirement"] for i in out["items"]] == ["Must score at least 8", "", "Must view"]
    module.require_sequential_progress = True
    assert fetch_module_structure(FakeCourse([module]), str(tmp_path))["modules"][0]["sequential"] is True


def test_which_modules_are_exams(tmp_path):
    """The Course Board's delete leaves an exam's pages and quiz in Canvas, so it points to Delete exam."""
    _locked_module(tmp_path)
    with open(tmp_path / "Exam" / "_module.yml", "a", encoding="utf-8") as f:
        f.write("exam:\n  quit_token: k7f3q9xa\n")
    for course in (None, FakeCourse()):
        assert [m["exam"] for m in fetch_module_structure(course, str(tmp_path))["modules"]] == [True]
    course = FakeCourse([FakeModule("Exam", items=[]), FakeModule("Only in Canvas", id=2, items=[])])
    assert [(m["name"], m["exam"]) for m in fetch_module_structure(course, str(tmp_path))["modules"]] == [
        ("Exam", True), ("Only in Canvas", False)]


def test_a_file_outside_modules_has_no_requirement(tmp_path):
    (tmp_path / "_modules.yml").write_text("- Start.qmd\n", encoding="utf-8")
    (tmp_path / "Start.qmd").write_text(
        '---\ntitle: "S"\ncanvas:\n  type: page\n  completion_requirement: must_view\n---\n', encoding="utf-8")
    assert fetch_module_structure(None, str(tmp_path))["root_rows"][0]["requirement"] == ""
