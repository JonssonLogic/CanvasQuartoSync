"""A file imported from Canvas is recorded in the sync map.

Without the entry, the next sync took the imported PDF for a new file,
uploaded a second copy and added it to the module next to the original.
"""

import json
from types import SimpleNamespace

from handlers import content_utils
from handlers.content_utils import record_file


def test_record_file_lets_upload_skip_the_imported_file(tmp_path, monkeypatch):
    pdf = tmp_path / "Mod" / "L1.pdf"
    pdf.parent.mkdir()
    pdf.write_bytes(b"%PDF-1.4 imported")

    record_file(str(tmp_path), str(pdf), 2741843, "https://canvas/files/2741843/download")

    saved = json.loads((tmp_path / ".canvas_sync_map.json").read_text(encoding="utf-8"))
    assert saved["Mod/L1.pdf"]["id"] == 2741843

    monkeypatch.setattr(content_utils, "get_or_create_folder",
                        lambda *a: (_ for _ in ()).throw(AssertionError("uploaded again")))
    url, file_id = content_utils.upload_file(SimpleNamespace(), str(pdf), "synced-files",
                                             content_root=str(tmp_path))
    assert file_id == 2741843


def test_an_imported_link_is_recorded_as_its_module_item(tmp_path):
    """Without it the board had nothing to compare and showed the link as Unknown."""
    import import_from_canvas as imp
    from handlers.module_structure import _local_changed

    mod_dir = tmp_path / "Mod"
    mod_dir.mkdir()
    content = imp.generate_external_link_qmd("Docs", "https://example.com/a", True, True)
    name = imp._write_qmd(str(mod_dir), "", "Docs", content, False)
    imp._record_module_item(str(tmp_path), str(mod_dir), name,
                            SimpleNamespace(id=612), "external_url", False)

    entry = json.loads((tmp_path / ".canvas_sync_map.json").read_text(encoding="utf-8"))["Mod/Docs.qmd"]
    assert entry["module_item_id"] == 612 and "id" not in entry
    assert entry["canvas_kind"] == "external_url"
    # The board compares the same fingerprint, so the fresh import reads as unchanged.
    assert _local_changed(str(tmp_path), "Mod/Docs.qmd", entry) is False


def test_a_dry_run_import_records_nothing(tmp_path):
    import import_from_canvas as imp
    imp._record_module_item(str(tmp_path), str(tmp_path), "Docs.qmd",
                            SimpleNamespace(id=612), "external_url", True)
    assert not (tmp_path / ".canvas_sync_map.json").exists()
