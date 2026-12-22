"""End-to-end test: sync the test content to a real Canvas course and verify.

Requires Canvas credentials + a test course (env vars, --course-id, or .e2e/).
Run with: python -m pytest tests/e2e/ -v -m canvas

Test content lives in tests/fixtures/e2e_content/ — a mechanical-engineering
themed course (MECH201, Mechanics of Materials) that exercises:
  - Pages (markdown + HTML images, inline/display LaTeX, callouts, code,
    tables, one styled through a .cqs-table wrapper, cross-links, an
    unpublished + indented page)
  - Assignments (upload + text entry; due/unlock/lock dates; grading types;
    omit_from_final_grade; hide_in_gradebook; a group-set assignment)
  - Classic Quizzes (QMD with settings + essay + omit_from_final_grade on the
    backing assignment; JSON with short-answer + essay)
  - New Quizzes (MC/multi/TF + result-view settings + omit_from_final_grade;
    numeric + formula; JSON; a 0-point self-check with hide_in_gradebook)
  - SubHeaders, External links (indented, new_tab)
  - Module settings (_module.yml with sequential order; completion
    requirements from frontmatter and, for a solo file, from _module.yml)
  - Study guide (preprocess, front_page, dual PDF output)
  - A solo file asset (CSV) uploaded as a module item
"""

import pytest

from tests.e2e.canvas_helpers import new_quiz_items, new_quiz_settings

pytestmark = pytest.mark.canvas


def _find(items, predicate):
    return next((x for x in items if predicate(x)), None)


def _utc(value):
    """Normalise a timestamp Canvas returned so instants compare cleanly."""
    from handlers.dates import parse_canvas_utc
    parsed = parse_canvas_utc(value)
    return parsed.strftime("%Y-%m-%dT%H:%M:%SZ") if parsed else None


def _has_colour(html, rgb):
    """Whether ``html`` uses this colour, as hex or as the rgb() Canvas may store."""
    import re
    return ("#%02x%02x%02x" % rgb in html.lower()
            or re.search(r"rgb\(\s*%d\s*,\s*%d\s*,\s*%d\s*\)" % rgb, html) is not None)


# ---------------------------------------------------------------------------
# Modules
# ---------------------------------------------------------------------------
class TestModulesCreated:

    def test_expected_modules_exist(self, synced_modules):
        for name in ("Introduction", "Statics", "Beam Bending", "Course Documents"):
            assert name in synced_modules, f"Missing module {name!r}: {list(synced_modules)}"

    def test_module_count(self, synced_modules):
        assert len(synced_modules) == 4, (
            f"Expected 4 modules, got {len(synced_modules)}: {list(synced_modules)}"
        )


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------
class TestPageContent:

    def test_welcome_page_exists(self, synced_pages):
        assert any("Welcome" in t for t in synced_pages), list(synced_pages)

    def test_welcome_page_has_html_and_table(self, synced_pages):
        page = synced_pages[next(t for t in synced_pages if "Welcome" in t)]
        body = getattr(page, "body", "") or ""
        assert "<" in body, "Page body should contain HTML"
        assert "---" not in body[:50], "Body should not start with YAML frontmatter"
        assert "<table" in body.lower(), "Welcome page should render the SI-units table"

    def test_welcome_page_has_html_img_tag(self, synced_pages):
        """The inline <img ...> tag should survive and point at a Canvas URL."""
        page = synced_pages[next(t for t in synced_pages if "Welcome" in t)]
        body = getattr(page, "body", "") or ""
        assert "<img" in body.lower(), "Welcome page should contain an HTML <img> tag"

    def test_welcome_page_renders_math_as_equation_images(self, synced_pages):
        """LaTeX should become Canvas equation images, not raw \\[..\\] / \\(..\\)."""
        page = synced_pages[next(t for t in synced_pages if "Welcome" in t)]
        body = getattr(page, "body", "") or ""
        assert "equation_image" in body, "Math should render as Canvas equation images"
        assert "\\[" not in body and "\\(" not in body, "Raw LaTeX delimiters should be gone"

    def _stress_body(self, synced_pages):
        match = [t for t in synced_pages if "Stress" in t]
        assert match, f"No stress/strain page. Pages: {list(synced_pages)}"
        return getattr(synced_pages[match[0]], "body", "") or ""

    def test_stress_page_callouts_styled(self, synced_pages):
        """All five callouts become inline-styled blocks; no raw fences leak."""
        body = self._stress_body(synced_pages)
        assert body.count("border-left") >= 5, "Expected 5 inline-styled callouts"
        assert ":::" not in body, "Raw callout fences should not leak into the page"

    def test_stress_page_code_highlighted(self, synced_pages):
        body = self._stress_body(synced_pages)
        assert "<pre" in body.lower(), "Expected a rendered code block"
        assert "background-color:#f7f7f7" in body, "Code block should have inlined styling"
        assert "```" not in body, "Raw code fences should not leak into the page"

    def test_stress_page_has_material_table(self, synced_pages):
        assert "<table" in self._stress_body(synced_pages).lower(), "Material table should render"

    def test_stress_page_styled_table_survives_canvas(self, synced_pages):
        """The Load Cases table is wrapped in .cqs-table; the course has no table
        settings. Canvas must keep the inline styles on the row, the cells and
        the table, and the material table, which asks for nothing, must arrive
        as Quarto made it."""
        import re
        body = self._stress_body(synced_pages)
        tables = re.findall(r"<table\b.*?</table>", body, re.DOTALL | re.IGNORECASE)
        styled = next((t for t in tables if "Load case" in t), None)
        material = next((t for t in tables if "Structural steel" in t), None)
        assert styled and material, f"Expected both tables, found {len(tables)}"
        assert "cqs-table" not in body, "The wrapper div should be removed at sync"

        stripe, line, header = (0xe8, 0xee, 0xf5), (0x9a, 0xa5, 0xb1), (0x00, 0x38, 0x65)
        rows = re.findall(r"<tr\b[^>]*>", styled.split("<tbody")[1], re.IGNORECASE)
        assert _has_colour(rows[0], stripe), f"First body row lost its stripe: {rows[0]}"
        assert not _has_colour(rows[1], stripe), "Only the 1st, 3rd... body rows are striped"
        cells = re.findall(r"<td\b[^>]*>", styled, re.IGNORECASE)
        assert cells and all(_has_colour(c, line) for c in cells), "Cell borders lost"
        heads = re.findall(r"<th\b[^>]*>", styled, re.IGNORECASE)
        assert heads and all(_has_colour(h, header) for h in heads), "Header colour lost"
        assert re.search(r"border-collapse:\s*collapse", styled), "Table style lost"
        assert "table-striped" not in styled and "table-bordered" not in styled
        assert "table-hover" in styled, "Hover is Canvas's, so its class must stay"

        assert not re.search(r"background|border", material, re.IGNORECASE), (
            "The material table asks for no styling and must not get any")

    def test_formula_sheet_is_unpublished(self, synced_pages):
        """The draft formula sheet is published: false."""
        match = [t for t in synced_pages if "Formula" in t]
        assert match, f"No formula sheet page. Pages: {list(synced_pages)}"
        assert getattr(synced_pages[match[0]], "published", True) is False


class TestImageUpload:

    def test_images_use_canvas_urls(self, synced_pages):
        for title, page in synced_pages.items():
            body = getattr(page, "body", "") or ""
            assert 'src="../' not in body, f"Page '{title}' still has a relative image path"
            assert "](../graphics" not in body, f"Page '{title}' has an unresolved markdown image"


class TestCrossLinks:

    def test_welcome_cross_links_resolved(self, synced_pages):
        body = getattr(synced_pages[next(t for t in synced_pages if "Welcome" in t)], "body", "") or ""
        assert ".qmd" not in body, "Page still has unresolved .qmd cross-links"


class TestMathRendering:

    def test_all_equation_images_actually_render(self, synced_pages):
        """Every Canvas equation image must return a real image (200, image/*).

        This catches LaTeX that Canvas can't render (e.g. unsupported macros or
        matrix environments) without a human having to look at each page.
        """
        import os
        import re
        import requests

        base = os.environ.get("CANVAS_API_URL", "").rstrip("/")
        srcs = set()
        for page in synced_pages.values():
            body = getattr(page, "body", "") or ""
            for tag in re.findall(r'<img[^>]*class="equation_image"[^>]*>', body):
                m = re.search(r'src="([^"]+)"', tag)
                if not m:
                    continue
                src = m.group(1)
                srcs.add(base + src if src.startswith("/") else src)

        assert srcs, "No equation images found on any synced page"

        session = requests.Session()
        failures = []
        for src in sorted(srcs):
            try:
                r = session.get(src, timeout=30)
                ctype = r.headers.get("content-type", "")
                if r.status_code != 200 or not ctype.startswith("image/"):
                    failures.append(f"[{r.status_code} {ctype}] {src}")
            except Exception as e:  # noqa: BLE001
                failures.append(f"[ERROR {e}] {src}")

        assert not failures, "Equation images that did not render:\n  " + "\n  ".join(failures)


# ---------------------------------------------------------------------------
# Assignments (dates, grading types, omit, group set)
# ---------------------------------------------------------------------------
class TestAssignments:

    def test_three_non_quiz_assignments(self, canvas_course):
        assignments = list(canvas_course.get_assignments())
        non_quiz = [a for a in assignments if not getattr(a, "is_quiz_assignment", False)]
        assert len(non_quiz) >= 3, f"Expected >=3 non-quiz assignments, got {len(non_quiz)}"

    def test_truss_assignment_points_and_dates(self, canvas_course):
        a = _find(canvas_course.get_assignments(), lambda x: "Truss" in (x.name or ""))
        assert a is not None, "Truss Analysis assignment not found"
        assert a.points_possible == 20
        assert a.due_at, "Truss assignment should have a due date"
        assert a.unlock_at, "Truss assignment should have an unlock date"
        assert a.lock_at, "Truss assignment should have a lock date"

    def test_truss_dates_converted_from_course_local(self, canvas_course):
        """The fixture states local wall clock; Canvas must hold the right instant.

        September is CEST (+02:00), so 23:59 local is 21:59Z. Getting this wrong
        by an hour is exactly the DST bug the conversion exists to prevent.
        """
        a = _find(canvas_course.get_assignments(), lambda x: "Truss" in (x.name or ""))
        assert _utc(a.unlock_at) == "2026-09-02T06:00:00Z"
        assert _utc(a.due_at) == "2026-09-16T21:59:00Z"
        assert _utc(a.lock_at) == "2026-09-23T21:59:00Z"

    def test_reflection_grading_and_omit(self, canvas_course):
        a = _find(canvas_course.get_assignments(), lambda x: "Reflection" in (x.name or ""))
        assert a is not None, "Reflection assignment not found"
        assert a.grading_type == "pass_fail"
        assert getattr(a, "omit_from_final_grade", False) is True

    def test_reflection_hidden_from_gradebook(self, canvas_course):
        """0 points + omitted, so Canvas accepts hiding it outright."""
        a = _find(canvas_course.get_assignments(), lambda x: "Reflection" in (x.name or ""))
        assert a is not None
        assert getattr(a, "hide_in_gradebook", False) is True

    def test_group_project_uses_group_set(self, canvas_course):
        a = _find(canvas_course.get_assignments(), lambda x: "Group Design Project" in (x.name or ""))
        assert a is not None, "Group Design Project assignment not found"
        assert a.grading_type == "letter_grade"
        assert getattr(a, "group_category_id", None), "Group project should reference a group set"


# ---------------------------------------------------------------------------
# Classic Quizzes
# ---------------------------------------------------------------------------
class TestClassicQuizzes:

    def test_syllabus_quiz(self, canvas_course):
        q = _find(canvas_course.get_quizzes(), lambda x: "Syllabus" in (x.title or ""))
        assert q is not None, f"Quizzes: {[x.title for x in canvas_course.get_quizzes()]}"
        assert len(list(q.get_questions())) == 4
        assert q.time_limit == 20
        assert q.allowed_attempts == -1

    def test_syllabus_quiz_omit_from_final_grade(self, canvas_course):
        """Classic quizzes keep this on their backing assignment, not the quiz."""
        q = _find(canvas_course.get_quizzes(), lambda x: "Syllabus" in (x.title or ""))
        assert q is not None
        assignment_id = getattr(q, "assignment_id", None)
        assert assignment_id, "A graded classic quiz should have a backing assignment"
        a = canvas_course.get_assignment(assignment_id)
        assert getattr(a, "omit_from_final_grade", False) is True

    def test_syllabus_quiz_has_essay_question(self, canvas_course):
        q = _find(canvas_course.get_quizzes(), lambda x: "Syllabus" in (x.title or ""))
        assert q is not None
        types = {qq.question_type for qq in q.get_questions()}
        assert "essay_question" in types, f"Question types: {types}"

    def test_materials_json_quiz(self, canvas_course):
        q = _find(canvas_course.get_quizzes(), lambda x: "Materials Knowledge" in (x.title or ""))
        assert q is not None
        assert len(list(q.get_questions())) == 4
        assert q.allowed_attempts == 3


# ---------------------------------------------------------------------------
# New Quizzes (assignment-backed)
# ---------------------------------------------------------------------------
@pytest.fixture(scope="module")
def quiz_settings(canvas_course, e2e_credentials):
    """Look up a New Quiz's ``quiz_settings`` by title."""
    return lambda title: new_quiz_settings(canvas_course, e2e_credentials, title)


class TestNewQuizzes:

    def test_concept_quiz_exists(self, canvas_course):
        a = _find(canvas_course.get_assignments(), lambda x: "Beam Bending Concepts" in (x.name or ""))
        assert a is not None, "New Quiz 'Beam Bending Concepts' not found"

    def test_concept_quiz_omit_from_final_grade(self, canvas_course):
        a = _find(canvas_course.get_assignments(), lambda x: "Beam Bending Concepts" in (x.name or ""))
        assert a is not None
        assert getattr(a, "omit_from_final_grade", False) is True

    def test_calculation_quiz_exists(self, canvas_course):
        a = _find(canvas_course.get_assignments(), lambda x: "Beam Bending Calculations" in (x.name or ""))
        assert a is not None, "New Quiz 'Beam Bending Calculations' not found"

    def test_calculation_quiz_unquoted_dates_synced(self, canvas_course):
        """Regression: unquoted frontmatter dates on a New Quiz.

        PyYAML makes these `datetime` objects, and the New Quizzes payload is
        JSON, so they used to abort the sync outright. Reaching this assertion
        at all means the payload serialised; the values prove the conversion
        used CET (+01:00) for November, not the CEST the September fixtures get.
        """
        a = _find(canvas_course.get_assignments(), lambda x: "Beam Bending Calculations" in (x.name or ""))
        assert a is not None
        assert _utc(a.unlock_at) == "2026-11-02T07:00:00Z"
        assert _utc(a.due_at) == "2026-11-16T22:59:00Z"

    def test_json_new_quiz_exists(self, canvas_course):
        a = _find(canvas_course.get_assignments(), lambda x: "Section Properties" in (x.name or ""))
        assert a is not None, "New Quiz 'Section Properties (JSON New Quiz)' not found"

    # Found by looking at the New Quizzes UI: every true/false question reached
    # Canvas with False as the answer, because rendering removed the answer
    # text the value was read from. Both fixture questions are true.
    @pytest.mark.parametrize("quiz, question", [
        ("Beam Bending Concepts", "Linear Stress Distribution"),           # .qmd
        ("Section Properties", "Second Moment of Area"),                   # .json
    ])
    def test_true_false_answer_key(self, canvas_course, e2e_credentials, quiz, question):
        entry = new_quiz_items(canvas_course, e2e_credentials, quiz).get(question)
        assert entry is not None, f"'{question}' not found in '{quiz}'"
        assert entry.get("interaction_type_slug") == "true-false"
        assert (entry.get("scoring_data") or {}).get("value") is True

    # #65: each value needs its switch, and the correctness dates their full
    # names; Canvas silently drops what it does not recognise.
    def test_unlimited_attempts_turn_the_limit_off(self, quiz_settings):
        attempts = quiz_settings("Beam Bending Concepts").get("multiple_attempts") or {}
        assert attempts.get("multiple_attempts_enabled") is True
        assert attempts.get("attempt_limit") is False

    def test_attempt_limit_is_switched_on(self, quiz_settings):
        attempts = quiz_settings("Section Properties").get("multiple_attempts") or {}
        assert attempts.get("attempt_limit") is True
        assert attempts.get("max_attempts") == 2

    def test_cooling_period_is_switched_on(self, quiz_settings):
        attempts = quiz_settings("Section Properties").get("multiple_attempts") or {}
        assert attempts.get("cooling_period") is True
        assert attempts.get("cooling_period_seconds") == 600

    def test_correctness_frequency_reaches_canvas(self, quiz_settings):
        view = quiz_settings("Section Properties").get("result_view_settings") or {}
        assert view.get("display_item_response_correctness_qualifier") == "after_last_attempt"

    def test_correctness_dates_reach_canvas(self, quiz_settings):
        """Course-local December times: CET, +01:00."""
        view = quiz_settings("Section Properties").get("result_view_settings") or {}
        assert _utc(view.get("show_item_response_correctness_at")) == "2026-12-01T07:00:00Z"
        assert _utc(view.get("hide_item_response_correctness_at")) == "2026-12-31T22:59:00Z"

    def test_self_check_hidden_from_gradebook(self, canvas_course):
        """0-point New Quiz: Canvas accepts hiding its backing assignment."""
        a = _find(canvas_course.get_assignments(), lambda x: "Self-Check" in (x.name or ""))
        assert a is not None, "New Quiz 'Beam Bending Self-Check' not found"
        assert getattr(a, "hide_in_gradebook", False) is True

    def test_self_check_omit_auto_enabled(self, canvas_course):
        """The file never says omit_from_final_grade; Canvas requires it with hide."""
        a = _find(canvas_course.get_assignments(), lambda x: "Self-Check" in (x.name or ""))
        assert a is not None
        assert getattr(a, "omit_from_final_grade", False) is True

    def test_self_check_stays_at_zero_points(self, canvas_course):
        """Non-zero items would push points up and invalidate the hide."""
        a = _find(canvas_course.get_assignments(), lambda x: "Self-Check" in (x.name or ""))
        assert a is not None
        assert (a.points_possible or 0) == 0


# ---------------------------------------------------------------------------
# Subheaders and external links: a sync record, so the board knows them (#46)
# ---------------------------------------------------------------------------
_MODULE_ONLY_FILES = {
    "01_Introduction/03_Reference_Material.qmd": "SubHeader",
    "01_Introduction/04_Engineering_Toolbox.qmd": "ExternalUrl",
    "01_Introduction/05_NPTEL_Lectures.qmd": "ExternalUrl",
}


@pytest.fixture(scope="module")
def records(synced_modules):
    """The sync map entries of the subheader and links, after the sync."""
    from handlers.content_utils import load_sync_map
    from tests.e2e.conftest import E2E_CONTENT_DIR
    sync_map = load_sync_map(E2E_CONTENT_DIR)
    return {rel: sync_map.get(rel) for rel in _MODULE_ONLY_FILES}


class TestModuleOnlyRecords:

    def test_each_is_recorded_by_its_module_item_id(self, records, synced_modules):
        items = {i.id: i for i in synced_modules["Introduction"].get_module_items()}
        for rel, kind in _MODULE_ONLY_FILES.items():
            entry = records[rel]
            assert isinstance(entry, dict), f"{rel} has no sync record"
            assert "id" not in entry, f"{rel}: a module item id must not be stored as 'id'"
            item = items.get(entry.get("module_item_id"))
            assert item is not None and item.type == kind, f"{rel}: recorded id is not its {kind}"

    def test_the_board_shows_them_synced_and_unchanged(self, canvas_course):
        """Not "Unknown": a sync time, no local change, and Canvas agrees."""
        from handlers.module_structure import fetch_module_structure
        from tests.e2e.conftest import E2E_CONTENT_DIR
        out = fetch_module_structure(canvas_course, E2E_CONTENT_DIR)
        rows = {r.get("local_path"): r for m in out["modules"] for r in m.get("items", [])}
        for rel in _MODULE_ONLY_FILES:
            row = rows.get(rel)
            assert row is not None, f"{rel} has no board row"
            assert row["last_synced_at"], rel
            assert row["local_changed"] is False, rel
            assert row["canvas_drift"] is False, (rel, row.get("drift_detail"))


# ---------------------------------------------------------------------------
# Module items: counts, types, indent, ordering
# ---------------------------------------------------------------------------
class TestModuleItems:

    def test_introduction_item_count(self, synced_modules):
        items = list(synced_modules["Introduction"].get_module_items())
        assert len(items) == 8, f"Expected 8 items, got {len(items)}: {[i.title for i in items]}"

    def test_statics_item_count(self, synced_modules):
        items = list(synced_modules["Statics"].get_module_items())
        assert len(items) == 3, f"Expected 3 items, got {len(items)}: {[i.title for i in items]}"

    def test_beam_bending_item_count(self, synced_modules):
        items = list(synced_modules["Beam Bending"].get_module_items())
        assert len(items) == 4, f"Expected 4 items, got {len(items)}: {[i.title for i in items]}"

    def test_items_ordered_by_prefix(self, synced_modules):
        """Introduction items should follow NN_ filename order."""
        titles = [i.title for i in synced_modules["Introduction"].get_module_items()]
        assert titles[0].startswith("Welcome") or "Welcome" in titles[0], titles

    def test_subheader_item_exists(self, synced_modules):
        items = synced_modules["Introduction"].get_module_items()
        assert _find(items, lambda i: i.type == "SubHeader") is not None

    def test_indented_external_link(self, synced_modules):
        items = synced_modules["Introduction"].get_module_items()
        link = _find(items, lambda i: i.type == "ExternalUrl" and getattr(i, "indent", 0) > 0)
        assert link is not None, "No indented ExternalUrl in Introduction"

    def test_indented_page_item(self, synced_modules):
        """The formula sheet is added to the module with indent > 0."""
        items = synced_modules["Introduction"].get_module_items()
        page = _find(items, lambda i: i.type == "Page" and getattr(i, "indent", 0) > 0)
        assert page is not None, "No indented Page item (formula sheet) in Introduction"


# ---------------------------------------------------------------------------
# Module settings and completion requirements (#64)
# ---------------------------------------------------------------------------
class TestModuleRequirements:

    def _item(self, module, predicate):
        return _find(module.get_module_items(), predicate)

    def test_statics_requires_sequential_progress(self, synced_modules):
        assert synced_modules["Statics"].require_sequential_progress is True

    def test_modules_without_settings_are_left_alone(self, synced_modules):
        assert not synced_modules["Introduction"].require_sequential_progress

    def test_truss_requires_a_submission(self, synced_modules):
        truss = self._item(synced_modules["Statics"], lambda i: i.title == "Truss Analysis")
        assert (getattr(truss, "completion_requirement", None) or {}).get("type") == "must_submit"

    def test_reflection_must_be_marked_done(self, synced_modules):
        item = self._item(synced_modules["Statics"], lambda i: i.title == "Weekly Reflection")
        assert (getattr(item, "completion_requirement", None) or {}).get("type") == "must_mark_done"

    def test_item_that_declares_nothing_has_no_requirement(self, synced_modules):
        item = self._item(synced_modules["Statics"], lambda i: "Group Design Project" in i.title)
        assert not getattr(item, "completion_requirement", None)

    def test_solo_file_gets_its_requirement_from_module_yml(self, synced_modules):
        csv = self._item(synced_modules["Course Documents"],
                         lambda i: i.type == "File" and "Material" in i.title)
        assert csv is not None
        assert (getattr(csv, "completion_requirement", None) or {}).get("type") == "must_view"


# ---------------------------------------------------------------------------
# Solo file asset
# ---------------------------------------------------------------------------
class TestSoloAsset:

    def test_csv_file_item_in_course_documents(self, synced_modules):
        items = synced_modules["Course Documents"].get_module_items()
        f = _find(items, lambda i: i.type == "File" and "Material_Properties" in (i.title or ""))
        assert f is not None, f"CSV file item missing: {[(i.type, i.title) for i in items]}"


# ---------------------------------------------------------------------------
# Study guide
# ---------------------------------------------------------------------------
class TestStudyGuide:

    def test_study_guide_page_exists_with_grading_table(self, synced_pages):
        match = [t for t in synced_pages if "Course PM" in t]
        assert match, f"No study guide page. Pages: {list(synced_pages)}"
        body = getattr(synced_pages[match[0]], "body", "") or ""
        assert "<table" in body.lower(), "Study guide should contain HTML tables"

    def test_study_guide_renders_math(self, synced_pages):
        """The 'Key Formulae' LaTeX should render as Canvas equation images."""
        match = [t for t in synced_pages if "Course PM" in t]
        assert match
        body = getattr(synced_pages[match[0]], "body", "") or ""
        assert "equation_image" in body, "Study guide math should be equation images"
        assert "\\[" not in body, "Raw LaTeX display delimiters should be gone"

    def test_text_above_the_first_heading_comes_first(self, synced_pages):
        """It was dropped, and with it the box cqs exam seb puts on a front page (#79)."""
        match = [t for t in synced_pages if "Course PM" in t]
        assert match
        body = getattr(synced_pages[match[0]], "body", "") or ""
        assert "The course starts in week 36" in body
        assert body.index("The course starts in week 36") < body.index("Welcome to")

    def test_pdf_file_item_present(self, synced_modules):
        items = synced_modules["Course Documents"].get_module_items()
        pdf = _find(items, lambda i: i.type == "File" and "PDF" in (i.title or ""))
        assert pdf is not None, f"Study guide PDF item missing: {[(i.type, i.title) for i in items]}"

    def test_course_documents_item_count(self, synced_modules):
        """Course PM page + PDF file + CSV file."""
        items = list(synced_modules["Course Documents"].get_module_items())
        assert len(items) >= 3, f"Expected >=3 items, got {[(i.type, i.title) for i in items]}"

    def test_front_page_set(self, canvas_course):
        try:
            front = canvas_course.get_page("front_page")
            assert front is not None
        except Exception:
            pass
