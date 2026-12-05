"""Files outside modules may live in a folder (#71).

``_modules.yml`` lists ``Folder/file.qmd``: synced outside any module, where it
is, so its relative links and its sync map key do not change. A closed exam
sitting keeps its quiz this way (#68).
"""

from handlers import course_layout as cl
from validate_content import validate_path


def _page(path, title="T"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f'---\ntitle: "{title}"\ncanvas:\n  type: page\n---\n\nBody.\n', encoding="utf-8")
    return path


def _modules(root, *lines):
    (root / cl.MODULES_FILE).write_text("".join(f"- {l}\n" for l in lines), encoding="utf-8")


def _course(tmp_path):
    """A module, a root page, and a sitting folder whose quiz is listed on its own."""
    _page(tmp_path / "Intro" / "Welcome.qmd")
    _page(tmp_path / "Start.qmd")
    _page(tmp_path / "Tentamen 2027-01-15" / "tentaquiz.qmd")
    _page(tmp_path / "Tentamen 2027-01-15" / "kvitto.qmd")
    _modules(tmp_path, "Intro", "Start.qmd", '"Tentamen 2027-01-15/tentaquiz.qmd"')
    return tmp_path


class TestLoading:

    def test_a_file_in_a_folder_is_an_item_outside_modules(self, tmp_path):
        layout = cl.load_layout(str(_course(tmp_path)))
        assert layout.root_items == ["Start.qmd", "Tentamen 2027-01-15/tentaquiz.qmd"]
        assert [m.dir for m in layout.modules] == ["Intro"]
        assert not [p for p in layout.problems if p.level == "error"]

    def test_matched_case_insensitively_and_kept_as_on_disk(self, tmp_path):
        _page(tmp_path / "Sitting" / "Quiz.qmd")
        _modules(tmp_path, "sitting/quiz.QMD")
        assert cl.load_layout(str(tmp_path)).root_items == ["Sitting/Quiz.qmd"]

    def test_the_folder_is_not_reported_as_an_unlisted_module(self, tmp_path):
        layout = cl.load_layout(str(_course(tmp_path)))
        assert "Tentamen 2027-01-15" not in layout.unlisted_dirs

    def test_a_missing_file_is_skipped_with_a_warning(self, tmp_path):
        _page(tmp_path / "Sitting" / "Quiz.qmd")
        _modules(tmp_path, "Sitting/Gone.qmd")
        layout = cl.load_layout(str(tmp_path))
        assert layout.root_items == []
        assert any("does not exist" in p.message for p in layout.problems)

    def test_a_folder_inside_a_folder_is_not_a_module(self, tmp_path):
        _page(tmp_path / "A" / "B" / "x.qmd")
        _modules(tmp_path, "A/B")
        layout = cl.load_layout(str(tmp_path))
        assert layout.modules == [] and layout.root_items == []
        assert any("folder inside a folder" in p.message for p in layout.problems)

    def test_a_file_in_a_module_folder_stays_in_the_module(self, tmp_path):
        _page(tmp_path / "Intro" / "Welcome.qmd")
        _modules(tmp_path, "Intro", "Intro/Welcome.qmd")
        layout = cl.load_layout(str(tmp_path))
        assert layout.root_items == []
        assert layout.module("Intro").items == ["Welcome.qmd"]
        errors = [p.message for p in layout.problems if p.level == "error"]
        assert errors and "stays in that module" in errors[0]


class TestLocate:

    def test_located_outside_modules_and_included(self, tmp_path):
        layout = cl.load_layout(str(_course(tmp_path)))
        assert layout.locate("Tentamen 2027-01-15/tentaquiz.qmd") == (None, True)
        assert layout.why_excluded("Tentamen 2027-01-15/tentaquiz.qmd") is None

    def test_an_unlisted_neighbour_is_excluded_with_a_hint(self, tmp_path):
        layout = cl.load_layout(str(_course(tmp_path)))
        assert layout.locate("Tentamen 2027-01-15/kvitto.qmd") == (None, False)
        why = layout.why_excluded("Tentamen 2027-01-15/kvitto.qmd")
        assert "'Tentamen 2027-01-15/kvitto.qmd'" in why and "outside any module" in why

    def test_absolute_paths_work_too(self, tmp_path):
        root = _course(tmp_path)
        layout = cl.load_layout(str(root))
        assert layout.locate(str(root / "Tentamen 2027-01-15" / "tentaquiz.qmd")) == (None, True)


class TestRewritesKeepTheEntry:
    """Board actions rewrite _modules.yml; a 'Folder/file' line must survive them."""

    def test_module_entries_resolve_paths(self, tmp_path):
        root = _course(tmp_path)
        assert ("Tentamen 2027-01-15/tentaquiz.qmd", None) in cl.module_entries(str(root))

    def test_reordering_modules(self, tmp_path):
        root = _course(tmp_path)
        _page(root / "Labs" / "L1.qmd")
        cl.add_module(str(root), "Labs")
        cl.set_module_order(str(root), ["Labs", "Intro"])
        assert cl.load_layout(str(root)).root_items == ["Start.qmd", "Tentamen 2027-01-15/tentaquiz.qmd"]

    def test_removing_a_module(self, tmp_path):
        root = _course(tmp_path)
        cl.remove_module(str(root), "Intro")
        assert "Tentamen 2027-01-15/tentaquiz.qmd" in cl.load_layout(str(root)).root_items


class TestRemoveItem:

    def test_a_deleted_file_is_dropped_from_modules_yml(self, tmp_path):
        root = _course(tmp_path)
        (root / "Tentamen 2027-01-15" / "tentaquiz.qmd").unlink()
        assert cl.remove_item(str(root), "Tentamen 2027-01-15/tentaquiz.qmd") is True
        assert "tentaquiz" not in (root / cl.MODULES_FILE).read_text(encoding="utf-8")

    def test_also_for_a_file_at_the_root(self, tmp_path):
        root = _course(tmp_path)
        (root / "Start.qmd").unlink()
        assert cl.remove_item(str(root), "Start.qmd") is True
        assert "Start.qmd" not in (root / cl.MODULES_FILE).read_text(encoding="utf-8")

    def test_other_entries_stay_as_written(self, tmp_path):
        root = _course(tmp_path)
        (root / "Start.qmd").unlink()
        cl.remove_item(str(root), "Start.qmd")
        text = (root / cl.MODULES_FILE).read_text(encoding="utf-8")
        assert "- Intro" in text and "Tentamen 2027-01-15/tentaquiz.qmd" in text


class TestCheck:

    def test_cqs_check_accepts_the_listed_file(self, tmp_path):
        root = _course(tmp_path)
        messages = [i.message for r in validate_path(str(root)) for i in r.issues]
        assert not [m for m in messages if "tentaquiz" in m]

    def test_cqs_check_reports_the_conflict(self, tmp_path):
        _page(tmp_path / "Intro" / "Welcome.qmd")
        _modules(tmp_path, "Intro", "Intro/Welcome.qmd")
        errors = [i.message for r in validate_path(str(tmp_path)) for i in r.errors]
        assert any("stays in that module" in m for m in errors)
