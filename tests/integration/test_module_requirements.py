"""Module settings and completion requirements reach Canvas (#64), with a
mocked Canvas: through a single-file sync, and the re-lock action."""

import json
import os
from types import SimpleNamespace
from unittest.mock import MagicMock

from handlers.single_sync import sync_single_file
from sync_to_canvas import _relock_module


class _Handler:
    def __init__(self, item):
        self.item = item

    def can_handle(self, file_path):
        return file_path.endswith(".qmd")

    def sync(self, file_path, course, module=None, canvas_obj=None, content_root=None):
        return self.item


def _exam_course(tmp_path, module_yml="require_sequential_progress: true\n"):
    (tmp_path / "config.toml").write_text("course_id = 1\n", encoding="utf-8")
    (tmp_path / "_modules.yml").write_text("- Tentaquiz\n", encoding="utf-8")
    mod = tmp_path / "Tentaquiz"
    mod.mkdir()
    if module_yml is not None:
        (mod / "_module.yml").write_text(module_yml, encoding="utf-8")
    (mod / "_order.yml").write_text("- tentaquiz.qmd\n- kvitto.qmd\n", encoding="utf-8")
    (mod / "tentaquiz.qmd").write_text(
        "---\ncanvas:\n  type: new_quiz\n  completion_requirement: must_submit\n---\n", encoding="utf-8")
    (mod / "kvitto.qmd").write_text("---\ntitle: Kvitto\ncanvas:\n  type: page\n---\n", encoding="utf-8")
    return mod


def _canvas_module():
    module = MagicMock(require_sequential_progress=False, requirement_count=None, published=False)
    module.name = "Tentaquiz"
    module.get_module_items.return_value = []
    return module


def _course_with(module):
    course = MagicMock()
    course.get_modules.return_value = []
    course.create_module.return_value = module
    return course


class TestSingleSyncAppliesRequirements:

    def test_quiz_gets_submit_and_module_gets_sequential_order(self, tmp_path):
        mod = _exam_course(tmp_path)
        module = _canvas_module()
        quiz_item = SimpleNamespace(type="Assignment", title="Tentaquiz", position=1, edit=MagicMock())

        result = sync_single_file(_course_with(module), str(tmp_path), str(mod / "tentaquiz.qmd"),
                                  handlers=[_Handler(quiz_item)])

        assert result.success
        module.edit.assert_any_call(module={"require_sequential_progress": True})
        quiz_item.edit.assert_any_call(module_item={"completion_requirement": {"type": "must_submit"}})

    def test_an_item_that_declares_nothing_is_not_touched(self, tmp_path):
        mod = _exam_course(tmp_path, module_yml=None)
        module = _canvas_module()
        page_item = SimpleNamespace(type="Page", title="Kvitto", position=2, edit=MagicMock(),
                                    completion_requirement={"type": "must_view"})   # set by hand

        sync_single_file(_course_with(module), str(tmp_path), str(mod / "kvitto.qmd"),
                         handlers=[_Handler(page_item)])

        module.edit.assert_not_called()
        for call in page_item.edit.call_args_list:
            assert "completion_requirement" not in call.kwargs["module_item"]


class TestRelockAction:

    def _course(self, *names):
        course = MagicMock()
        modules = []
        for i, name in enumerate(names, start=1):
            m = MagicMock(id=i)
            m.name = name
            modules.append(m)
        course.get_modules.return_value = modules
        course.get_module.side_effect = lambda mid: next(m for m in modules if m.id == int(mid))
        return course, modules

    def test_by_id(self, tmp_path):
        course, (exam,) = self._course("Tentaquiz")
        result = _relock_module(course, str(tmp_path), json.dumps({"module_id": 1}))
        assert result["success"] and result["module_id"] == 1
        exam.relock.assert_called_once()

    def test_by_canvas_name_case_insensitive(self, tmp_path):
        course, (other, exam) = self._course("Week 1", "Tentaquiz")
        result = _relock_module(course, str(tmp_path), json.dumps({"module": "tentaquiz"}))
        assert result["success"]
        exam.relock.assert_called_once()
        other.relock.assert_not_called()

    def test_by_folder_whose_module_has_another_name(self, tmp_path):
        (tmp_path / "Exam").mkdir()
        (tmp_path / "_modules.yml").write_text("- Exam: Tentamen 15 januari\n", encoding="utf-8")
        course, (exam,) = self._course("Tentamen 15 januari")
        assert _relock_module(course, str(tmp_path), json.dumps({"module": "Exam"}))["success"]
        exam.relock.assert_called_once()

    def test_unknown_module(self, tmp_path):
        course, _ = self._course("Week 1")
        result = _relock_module(course, str(tmp_path), json.dumps({"module": "Tentaquiz"}))
        assert not result["success"] and "No module" in result["error"]

    def test_two_modules_with_the_name_refuses(self, tmp_path):
        course, modules = self._course("Tentaquiz", "Tentaquiz")
        result = _relock_module(course, str(tmp_path), json.dumps({"module": "Tentaquiz"}))
        assert not result["success"] and "module id" in result["error"]
        for m in modules:
            m.relock.assert_not_called()

    def test_bad_json(self, tmp_path):
        course, _ = self._course()
        assert not _relock_module(course, str(tmp_path), "{nope")["success"]
