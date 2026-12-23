"""
Offline validation for CanvasQuartoSync content.

Checks local content files without touching Canvas: no credentials, no network,
no Quarto. Intended as a fast feedback loop while authoring - especially for an
AI assistant working in a content folder, which needs to know *before* a sync
whether what it wrote will actually sync, and as what.

Usage:
    python validate_content.py 01_Introduction/02_Welcome.qmd
    python validate_content.py .                 # whole content root

Exit code is 1 if any ERROR was reported, else 0.

The CANVAS_SCHEMA dict below is the single source of truth for which
``canvas.*`` keys exist for each content type. The kit reference, the user
guide, and tests/unit/test_doc_consistency.py are all checked against it.
"""

import argparse
import datetime
import difflib
import json
import os
import re
import sys
from dataclasses import dataclass, field

import frontmatter

from handlers.content_utils import is_valid_name
from handlers.course_layout import load_layout, MODULES_FILE, ORDER_FILE
from handlers.ip_filter import parse_ip_filter
from handlers.module_settings import (MODULE_SETTINGS_FILE, REQUIREMENTS_BY_KIND,
                                      declared_requirement, load_module_settings,
                                      parse_requirement)
from handlers.single_sync import build_handlers
from handlers.table_styles import (TABLE_VALUES, WRAPPER_CLASS, check_value,
                                   load_table_settings, names, resolve_vars)


# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Key:
    """One ``canvas.*`` key: its value kind and, where closed, its choices."""
    kind: str                    # bool | int | number | str | list | str_or_list | date | dict
    choices: tuple = ()
    note: str = ""


GRADING_TYPES = ("points", "percentage", "pass_fail", "letter_grade", "gpa_scale", "not_graded")
SUBMISSION_TYPES = (
    "online_upload", "online_text_entry", "online_url", "media_recording",
    "student_annotation", "none", "external_tool", "on_paper",
)

# Keys every module item shares.
_COMMON = {
    "type": Key("str"),
    "published": Key("bool"),
    "indent": Key("int", note="0-5"),
}

# Every module item but a text header can carry a completion requirement (#64).
_REQUIREMENT = {
    "completion_requirement": Key("requirement", note="must_view, must_submit, ..., {min_score: N} or none"),
}

# Settings shared by both quiz engines (same YAML keys; the tool translates).
_QUIZ_COMMON = {
    **_COMMON,
    **_REQUIREMENT,
    "title": Key("str"),
    "due_at": Key("date"),
    "unlock_at": Key("date"),
    "lock_at": Key("date"),
    "shuffle_answers": Key("bool"),
    "allowed_attempts": Key("int", note="1 = single, -1 = unlimited"),
    "time_limit": Key("int"),
    "one_question_at_a_time": Key("bool"),
    "cant_go_back": Key("bool"),
    "access_code": Key("str"),
    "ip_filter": Key("str_or_list", note="IPv4 addresses, ranges a-b, or CIDR blocks"),
}

RESULT_VIEW_KEYS = {
    "restricted": Key("bool"),
    "show_questions": Key("bool"),
    "show_student_responses": Key("bool"),
    "show_responses_frequency": Key(
        "str", ("always", "once_per_attempt", "after_last_attempt", "once_after_last_attempt")),
    "show_responses_at": Key("date"),
    "hide_responses_at": Key("date"),
    "show_correctness": Key("bool"),
    "show_correctness_frequency": Key("str", ("always", "after_last_attempt")),
    "show_correctness_at": Key("date"),
    "hide_correctness_at": Key("date"),
    "show_correct_answers": Key("bool"),
    "show_feedback": Key("bool"),
    "show_points_awarded": Key("bool"),
    "show_points_possible": Key("bool"),
}

PDF_KEYS = {
    "target_module": Key("str"),
    "filename": Key("str"),
    "title": Key("str"),
    "published": Key("bool"),
}

# Nested under ``rollup:``. See handlers/rollup.py.
ROLLUP_KEYS = {
    "requires": Key("list", note="paths relative to this file"),
    "pass_at": Key("number", note="score at or above which a requirement counts"),
}

CANVAS_SCHEMA = {
    "page": {
        **_COMMON,
        **_REQUIREMENT,
        "front_page": Key("bool"),
    },
    "assignment": {
        **_COMMON,
        **_REQUIREMENT,
        "points": Key("number"),
        "due_at": Key("date"),
        "unlock_at": Key("date"),
        "lock_at": Key("date"),
        "grading_type": Key("str", GRADING_TYPES),
        "submission_types": Key("list", SUBMISSION_TYPES),
        "allowed_extensions": Key("list"),
        "omit_from_final_grade": Key("bool"),
        "hide_in_gradebook": Key("bool"),
        "group_assignment": Key("bool"),
        "group_set": Key("str"),
        "rollup": Key("dict"),
    },
    "study_guide": {
        **_COMMON,
        **_REQUIREMENT,
        "front_page": Key("bool"),
        "preprocess": Key("bool"),
        "preprocessor": Key("str", ("yh",)),
        "pdf": Key("dict"),
    },
    "subheader": {
        **_COMMON,
    },
    "external_url": {
        **_COMMON,
        **_REQUIREMENT,
        "url": Key("str"),
        "new_tab": Key("bool"),
    },
    "quiz": {
        **_QUIZ_COMMON,
        "quiz_type": Key("str", ("practice_quiz", "assignment", "graded_survey", "survey")),
        "description": Key("str"),
        "description_file": Key("str"),
        "show_correct_answers": Key("bool"),
        "omit_from_final_grade": Key("bool"),
    },
    "new_quiz": {
        **_QUIZ_COMMON,
        "quiz_engine": Key("str", ("new",)),
        "points": Key("number"),
        "instructions": Key("str"),
        "shuffle_questions": Key("bool"),
        "calculator_type": Key("str", ("none", "basic", "scientific")),
        "score_to_keep": Key("str", ("highest", "latest", "average", "first")),
        "cooling_period_seconds": Key("int"),
        "grading_type": Key("str", GRADING_TYPES),
        "omit_from_final_grade": Key("bool"),
        "hide_in_gradebook": Key("bool"),
        "result_view": Key("dict"),
    },
}

# Content types whose title comes from ``canvas.title`` rather than the
# top-level frontmatter ``title:``.
_CANVAS_TITLE_TYPES = ("quiz", "new_quiz")

# Settings a type genuinely does not support, but that an author would
# reasonably reach for. Saying why - and what to use instead - is worth more
# than the generic "unknown setting" warning.
UNSUPPORTED_KEYS = {
    "quiz": {
        "hide_in_gradebook": (
            "not available on classic quizzes. Canvas only allows hiding something "
            "worth 0 points, and a classic quiz takes its points from its questions - "
            "so it would only qualify with every question worth 0. Use "
            "'quiz_type: practice_quiz' for a quiz that should stay out of the "
            "gradebook entirely, or switch to 'type: new_quiz'."
        ),
    },
}

QUESTION_TYPES = (
    "multiple_choice_question", "true_false_question", "short_answer_question",
    "fill_in_multiple_blanks_question", "multiple_answers_question",
    "multiple_dropdowns_question", "matching_question", "numerical_question",
    "numeric_question", "calculated_question", "formula_question",
    "essay_question", "file_upload_question", "text_only_question",
)

# Question types that must carry at least one answer.
_NEEDS_ANSWERS = (
    "multiple_choice_question", "true_false_question", "multiple_answers_question",
    "numeric_question", "numerical_question", "short_answer_question",
)


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------

ERROR = "ERROR"
WARN = "WARN"


@dataclass
class Issue:
    level: str
    message: str


@dataclass
class FileReport:
    path: str
    kind: str = "unknown"          # what this file will sync as
    issues: list = field(default_factory=list)

    def error(self, msg):
        self.issues.append(Issue(ERROR, msg))

    def warn(self, msg):
        self.issues.append(Issue(WARN, msg))

    @property
    def errors(self):
        return [i for i in self.issues if i.level == ERROR]

    @property
    def warnings(self):
        return [i for i in self.issues if i.level == WARN]


# ---------------------------------------------------------------------------
# Handler detection
# ---------------------------------------------------------------------------

_HANDLER_TYPES = {
    "StudyGuideHandler": "study_guide",
    "PageHandler": "page",
    "AssignmentHandler": "assignment",
    "NewQuizHandler": "new_quiz",
    "QuizHandler": "quiz",
    "ExternalLinkHandler": "external_url",
    "SubHeaderHandler": "subheader",
}

_SKIP_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".css", ".yml", ".toml"}


def detect_kind(file_path, handlers=None):
    """Return the content type the sync would treat this file as.

    Mirrors the real dispatch: the first handler whose ``can_handle()`` returns
    True wins. Anything unclaimed with an ``NN_`` prefix inside a module becomes
    a solo file upload.
    """
    handlers = handlers or build_handlers()
    for handler in handlers:
        try:
            if handler.can_handle(file_path):
                return _HANDLER_TYPES.get(type(handler).__name__, "unknown")
        except Exception:
            continue
    if os.path.basename(file_path).lower() == "schedule.yaml":
        return "calendar"
    ext = os.path.splitext(file_path)[1].lower()
    if ext in (".qmd", ".json", ".md"):
        return "unclaimed"
    return "file"


# ---------------------------------------------------------------------------
# Value checking
# ---------------------------------------------------------------------------

_ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}([T ]\d{2}:\d{2}(:\d{2})?(Z|[+-]\d{2}:?\d{2})?)?$")


def _configured_zone(content_root):
    """The timezone declared in config.toml, or None.

    The validator runs offline, so only the local declaration is visible - a
    course that relies on the Canvas course timezone simply gets no DST check
    here. That is deliberate: warning about every naive time would fire
    constantly for the intended workflow.
    """
    if not content_root:
        return None
    try:
        from handlers.config import load_config
        from handlers.dates import get_zone
        return get_zone(load_config(content_root).get("timezone"))
    except Exception:
        return None


# Keys where a bare date (meaning midnight) is very likely a mistake: a deadline
# at 00:00 falls at the *start* of the day, not the end. `unlock_at` is left out -
# "available from the 17th" genuinely does mean midnight.
_END_OF_DAY_KEYS = {"due_at", "lock_at"}


def _check_midnight(report, dotted_name, value):
    """Warn when a deadline is written as a bare date, which means 00:00."""
    if dotted_name not in _END_OF_DAY_KEYS:
        return
    if isinstance(value, datetime.datetime):
        return
    if isinstance(value, datetime.date):
        bare = True
    else:
        bare = isinstance(value, str) and len(value.strip()) == 10
    if bare:
        report.warn(
            f"canvas.{dotted_name}: {value} means midnight (00:00), so this falls at "
            f"the START of that day. For an end-of-day deadline write "
            f"'{str(value).strip()}T23:59:00'."
        )


def _check_dst(report, dotted_name, value, tz):
    """Warn about local times daylight saving makes non-existent or ambiguous.

    Advisory: both still resolve to some instant, so this never fails a file.
    """
    if tz is None:
        return
    try:
        from handlers.dates import dst_anomaly, naive_local
        flag = dst_anomaly(naive_local(value), tz)
    except Exception:
        return
    if flag == "gap":
        report.warn(
            f"canvas.{dotted_name}: {value} never happens - the clocks jump forward "
            f"over that hour when daylight saving starts. Canvas will store a shifted time."
        )
    elif flag == "ambiguous":
        report.warn(
            f"canvas.{dotted_name}: {value} happens twice - the clocks go back that "
            f"night. The earlier of the two is used."
        )


def _check_value(report, dotted_name, key, value, tz=None):
    """Validate one value against its Key spec."""
    if value is None:
        return

    if key.kind == "bool" and not isinstance(value, bool):
        report.error(f"canvas.{dotted_name}: expected true/false, got {value!r}")
        return
    if key.kind == "int" and (isinstance(value, bool) or not isinstance(value, int)):
        report.error(f"canvas.{dotted_name}: expected a whole number, got {value!r}")
        return
    if key.kind == "number" and (isinstance(value, bool) or not isinstance(value, (int, float))):
        report.error(f"canvas.{dotted_name}: expected a number, got {value!r}")
        return
    if key.kind == "str" and not isinstance(value, str):
        report.error(f"canvas.{dotted_name}: expected text, got {value!r}")
        return
    if key.kind == "list" and not isinstance(value, list):
        report.error(f"canvas.{dotted_name}: expected a list, got {value!r}")
        return
    if key.kind == "str_or_list" and not isinstance(value, (str, list)):
        report.error(f"canvas.{dotted_name}: expected text or a list, got {value!r}")
        return
    if key.kind == "dict" and not isinstance(value, dict):
        report.error(f"canvas.{dotted_name}: expected a nested block, got {value!r}")
        return
    if key.kind == "requirement":
        _, err = parse_requirement(value)
        if err:
            report.error(f"canvas.{dotted_name}: {err}")
        return
    if key.kind == "date":
        if isinstance(value, (datetime.date, datetime.datetime)):
            _check_midnight(report, dotted_name, value)
            _check_dst(report, dotted_name, value, tz)
            return
        if not isinstance(value, str) or not _ISO_RE.match(value.strip()):
            report.error(
                f"canvas.{dotted_name}: expected an ISO 8601 date "
                f"(e.g. 2026-03-15T23:59:00Z), got {value!r}"
            )
            return
        _check_midnight(report, dotted_name, value)
        _check_dst(report, dotted_name, value, tz)

    if key.choices:
        values = value if isinstance(value, list) else [value]
        for v in values:
            if v not in key.choices:
                report.error(
                    f"canvas.{dotted_name}: {v!r} is not valid. "
                    f"Choose from: {', '.join(key.choices)}"
                )

    if dotted_name == "indent" and isinstance(value, int) and not 0 <= value <= 5:
        report.error(f"canvas.indent: must be between 0 and 5, got {value}")


def _check_keys(report, meta, schema, prefix="", tz=None):
    """Check every key in a canvas metadata block against a schema."""
    for name, value in meta.items():
        dotted = f"{prefix}{name}"
        key = schema.get(name)
        if key is None:
            # A known-but-unsupported setting gets its own explanation instead of
            # the generic warning, and only one message either way.
            unsupported = {} if prefix else UNSUPPORTED_KEYS.get(report.kind, {})
            if name in unsupported:
                report.error(f"canvas.{dotted}: {unsupported[name]}")
                continue
            suggestion = difflib.get_close_matches(name, list(schema), n=1)
            hint = f" Did you mean '{suggestion[0]}'?" if suggestion else ""
            report.warn(f"canvas.{dotted}: unknown setting - it will be ignored.{hint}")
            continue
        _check_value(report, dotted, key, value, tz=tz)

        if key.kind == "dict" and isinstance(value, dict):
            nested = ({"pdf": PDF_KEYS,
                       "result_view": RESULT_VIEW_KEYS,
                       "rollup": ROLLUP_KEYS}.get(name))
            if nested:
                _check_keys(report, value, nested, prefix=f"{dotted}.", tz=tz)


# ---------------------------------------------------------------------------
# Naming
# ---------------------------------------------------------------------------

_LAYOUTS = {}


def _layout(content_root):
    """The course layout, read once per root for one check. validate_path and validate_exams
    begin by forgetting the last one: the course may have changed since, as when an exam
    sitting is closed."""
    key = os.path.normcase(os.path.abspath(content_root or '.'))
    if key not in _LAYOUTS:
        _LAYOUTS[key] = load_layout(content_root or '.')
    return _LAYOUTS[key]


def _included(content_root, path):
    """Will the sync pick ``path`` up? Asked of the course layout."""
    if not content_root:
        return is_valid_name(os.path.basename(path))
    return _layout(content_root).locate(os.path.abspath(path))[1]


def _check_naming(report, file_path, content_root, has_canvas_meta):
    """Flag files that carry canvas metadata but would be skipped by the sync."""
    filename = os.path.basename(file_path)
    if not has_canvas_meta:
        return

    layout = _layout(content_root) if content_root else None
    if layout is not None and layout.ordered:
        # A closed exam sitting keeps its pages as the record of the sitting;
        # only its quiz is synced still (#68).
        exam = load_module_settings(os.path.dirname(os.path.abspath(file_path))).exam
        if exam is not None and exam.closed:
            return
        why = layout.why_excluded(os.path.abspath(file_path))
        if why:
            report.error(f"'{filename}' has canvas metadata but the sync skips it: {why}.")
        return

    if not is_valid_name(filename):
        report.error(
            f"'{filename}' has canvas metadata but no NN_ prefix - the sync will "
            f"ignore it. Rename it to e.g. '01_{filename}'."
        )

    parent = os.path.dirname(os.path.abspath(file_path))
    if content_root and os.path.abspath(parent) != os.path.abspath(content_root):
        parent_name = os.path.basename(parent)
        if not is_valid_name(parent_name):
            report.error(
                f"parent folder '{parent_name}' has no NN_ prefix - the sync will "
                f"not walk into it, so this file is unreachable."
            )


# ---------------------------------------------------------------------------
# Links & assets
# ---------------------------------------------------------------------------

_IMAGE_RE = re.compile(r"!\[(.*?)\]\((.*?)\)")
_LINK_RE = re.compile(r"(?<!\!)\[(.*?)\]\((.*?)\)")
_EXTERNAL_PREFIXES = ("http://", "https://", "data:", "#", "mailto:")


def _check_links(report, body, base_path):
    """Confirm local link and image targets exist on disk."""
    # Fenced code blocks are not processed by the sync, so skip them here too.
    body = re.sub(r"```[\s\S]*?```", "", body)

    for label, target in _IMAGE_RE.findall(body):
        if not target or target.startswith(_EXTERNAL_PREFIXES):
            continue
        if not os.path.exists(os.path.normpath(os.path.join(base_path, target))):
            report.error(f"image not found: {target}")

    for label, target in _LINK_RE.findall(body):
        if not target or target.startswith(_EXTERNAL_PREFIXES):
            continue
        if target.strip().lower() == "seb:quit":
            # The sync writes the sitting's quit URL here (#68). Whether this
            # page is the sitting's receipt page is a course-level check.
            exam = load_module_settings(base_path).exam
            if exam is None or not exam.quit_token:
                report.error("seb:quit works only on the receipt page of an exam sitting: a "
                             "module folder whose _module.yml has an exam: block with a quit_token.")
            continue
        # Links to a section carry a fragment: KursPM.qmd#projektredovisning.
        # It is not part of the filename, so strip it before looking on disk.
        # Reported errors still show the link as the author wrote it.
        path = target.partition('#')[0]
        if not path:
            continue
        abs_target = os.path.normpath(os.path.join(base_path, path))
        if not os.path.exists(abs_target):
            report.error(f"link target not found: {target}")
            continue
        if os.path.splitext(path)[1].lower() in (".qmd", ".json"):
            _check_cross_link(report, abs_target, target)


# Quarto cross-references. An @fig-x in the text needs a {#fig-x} (or a
# "#| label: fig-x" cell option) in the same file; otherwise Quarto renders it as
# literal "?@fig-x", reports success, and the sync uploads it as-is.
_XREF_PREFIXES = ("fig", "tbl", "eq", "sec", "lst",
                  "thm", "lem", "cor", "prp", "cnj", "def", "exm", "exr")
_XREF_LABEL = r"(?:%s)-[\w-]*\w" % "|".join(_XREF_PREFIXES)
# "@Fig-x" is Quarto for a capitalised "Figure"; the label is still fig-x.
_XREF_REF_RE = re.compile(r"(?<![\w@.])@(" + _XREF_LABEL + r")", re.IGNORECASE)
_XREF_DEF_RE = re.compile(
    r"\{#(" + _XREF_LABEL + r")[\s}]"
    r"|^\s*#\|\s*label:\s*(" + _XREF_LABEL + r")\s*$",
    re.MULTILINE,
)
_FIG_IMAGE_RE = re.compile(r"!\[[^\]]*\]\([^)]*\)\{[^}]*#(fig-[\w-]*\w)[^}]*\}")
_FIG_IMAGE_ALONE_RE = re.compile(r"^\s*!\[[^\]]*\]\([^)]*\)\{[^}]*\}\s*$")


def _normalise_label(label):
    prefix, sep, rest = label.partition("-")
    return prefix.lower() + sep + rest


def _check_crossrefs(report, body, raw_text):
    """Every @fig-/@tbl-/@eq-/... reference must have a target in this file.

    `body` is the text without frontmatter; `raw_text` is the whole file, so
    the line numbers in the figure check match what the author sees."""
    defined = {_normalise_label(a or b) for a, b in _XREF_DEF_RE.findall(body)}

    # References inside code, inline code or HTML comments are never resolved
    # by Quarto, so they cannot be broken either.
    text = re.sub(r"```[\s\S]*?```", "", body)
    text = re.sub(r"`[^`\n]*`", "", text)
    text = re.sub(r"<!--[\s\S]*?-->", "", text)

    seen = set()
    for label in _XREF_REF_RE.findall(text):
        label = _normalise_label(label)
        if label in defined or label in seen:
            continue
        seen.add(label)
        report.error(
            f"cross-reference @{label} has no matching {{#{label}}} in this file - "
            f"Quarto renders it as '?@{label}'"
        )

    _check_figure_paragraphs(report, raw_text)


def _check_figure_paragraphs(report, body):
    """An image only becomes a numbered figure when it is alone in its
    paragraph. Stacked on adjacent lines, the images are inline and every
    @fig- reference to them comes out as '?@fig-...'. The exception is a
    figure div (::: {#fig-panel layout-ncol=2}), where stacking is the syntax."""
    lines = body.splitlines()
    in_code = False
    div_depth = 0       # inside any fenced div
    figure_div = 0      # depth at which a figure/layout div was opened, 0 = none
    for n, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("```"):
            in_code = not in_code
            continue
        if in_code:
            continue
        if stripped.startswith(":::"):
            opener = stripped.lstrip(":").strip()
            if opener:
                div_depth += 1
                if not figure_div and ("#fig-" in opener or "layout" in opener):
                    figure_div = div_depth
            else:
                if figure_div == div_depth:
                    figure_div = 0
                div_depth = max(div_depth - 1, 0)
            continue
        if figure_div:
            continue

        m = _FIG_IMAGE_RE.search(line)
        if not m:
            continue
        prev_blank = n == 0 or not lines[n - 1].strip()
        next_blank = n == len(lines) - 1 or not lines[n + 1].strip()
        if _FIG_IMAGE_ALONE_RE.match(line) and prev_blank and next_blank:
            continue
        label = m.group(1)
        report.error(
            f"line {n + 1}: figure {label} is not alone in its paragraph - put a "
            f"blank line before and after the image, or @{label} renders as '?@{label}'"
        )


_PANDOC_ATTR_RE = re.compile(r"""([\w-]+)=(?:"([^"]*)"|'([^']*)'|([^\s"'}]+))""")
# A pipe table row, a grid table border, or a hand-written HTML table.
_TABLE_LINE_RE = re.compile(r"^\s*\||^\s*\+[-=:]|<table\b", re.IGNORECASE)


def _check_table_wrappers(report, text, custom=None):
    """A ::: {.cqs-table ...} wrapper sets the look of the table inside it, and
    the sync removes it. So a wrapper with no table, or anything it carries
    besides the table settings, does nothing. ``custom`` holds the course's
    :root properties, which a value may name with var()."""
    in_code = False
    open_divs = []      # one per open fenced div: a wrapper's details, or None
    for n, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        if stripped.startswith("```"):
            in_code = not in_code
            continue
        if in_code:
            continue
        if stripped.startswith(":::"):
            opener = stripped.lstrip(":").strip()
            if opener:
                open_divs.append(_open_table_wrapper(report, n, opener, custom or {}))
            elif open_divs:
                wrapper = open_divs.pop()
                if wrapper and not wrapper["table"]:
                    report.warn(f"line {wrapper['line']}: this .{WRAPPER_CLASS} wrapper has "
                                f"no table inside, so it does nothing.")
            continue
        if _TABLE_LINE_RE.search(line):
            for wrapper in open_divs:
                if wrapper:
                    wrapper["table"] = True


def _open_table_wrapper(report, n, opener, custom):
    """Check a fenced div's opening line; its details if it is a wrapper, else None."""
    if opener.startswith("{"):
        attrs = opener.strip("{}")
        classes = re.findall(r"(?:^|\s)\.([\w-]+)", attrs)
    else:
        attrs, classes = "", opener.split()
    if WRAPPER_CLASS not in classes:
        return None
    for m in _PANDOC_ATTR_RE.finditer(attrs):
        key = m.group(1)
        value = next(v for v in m.groups()[1:] if v is not None)
        if key not in TABLE_VALUES:
            report.warn(f"line {n}: {key}= is not a table setting, so it does nothing "
                        f"(the wrapper is removed at sync). The settings are: "
                        f"{names(TABLE_VALUES)}.")
            continue
        try:
            check_value(key, resolve_vars(value, custom))
        except ValueError as e:
            report.warn(f"line {n}: .{WRAPPER_CLASS} {key}=: {e}; the sync ignores it.")
    return {"line": n, "table": False}


def _check_cross_link(report, abs_target, shown):
    """A .qmd/.json link resolves to a Canvas item only if it has canvas metadata."""
    try:
        if abs_target.lower().endswith(".json"):
            with open(abs_target, "r", encoding="utf-8") as f:
                data = json.load(f)
            has_meta = bool(data.get("canvas")) or "questions" in data
        else:
            has_meta = bool(frontmatter.load(abs_target).metadata.get("canvas"))
    except Exception:
        return
    if not has_meta:
        report.warn(
            f"'{shown}' has no canvas metadata, so this link uploads it as a "
            f"downloadable file rather than linking to a Canvas item."
        )


# ---------------------------------------------------------------------------
# Quizzes
# ---------------------------------------------------------------------------

def _check_quiz(report, file_path, kind, canvas_meta, raw_text=None):
    """Validate quiz questions using the real parser the sync uses."""
    from handlers.exam_sitting import total_problem
    from handlers.qmd_quiz_parser import parse_qmd_quiz, question_points, _extract_question_blocks

    if file_path.lower().endswith(".json"):
        try:
            with open(file_path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except json.JSONDecodeError as e:
            report.error(f"invalid JSON: {e}")
            return
        questions = data.get("questions", data if isinstance(data, list) else [])
    else:
        try:
            _, questions = parse_qmd_quiz(raw_text)
        except Exception as e:
            report.error(f"quiz could not be parsed: {e}")
            return

        # Mixing checklist and div answers silently drops the checklist ones.
        for attrs, block in _extract_question_blocks(raw_text):
            has_checklist = re.search(r"^\s*-\s*\[[ xX]\]", block, re.MULTILINE)
            has_divs = re.search(r"^:::+\s*\{\.answer", block, re.MULTILINE)
            if has_checklist and has_divs:
                report.error(
                    "a question mixes checklist answers (- [x]) with ::: {.answer} "
                    "blocks - use one style per question; the checklist answers "
                    "would be dropped."
                )

    if not questions:
        report.error("quiz has no questions.")
        return

    worth = []
    for i, q in enumerate(questions, start=1):
        try:
            worth.append(question_points(q))
        except ValueError as e:
            report.error(f"{q.get('question_name') or f'question {i}'}: {e}.")
    item_points = sum(worth)

    if kind == "new_quiz" and canvas_meta.get("hide_in_gradebook"):
        # A New Quiz's gradebook points come from its items, not just the
        # `points` key - and questions default to 1 point each. The hide is
        # applied while the quiz is still empty, so Canvas accepts it and the
        # items push the points up afterwards, leaving a state it would have
        # refused outright. (Seen since: Canvas keeps `points: 0` as the total
        # with items worth 2. Nobody has tried a hide on such a quiz.)
        if item_points:
            report.error(
                f"hide_in_gradebook needs the quiz to be worth 0, but its questions "
                f"total {item_points:g} points (each defaults to 1). Add "
                f"points_possible=\"0\" to every question, or drop hide_in_gradebook."
            )
    elif kind == "new_quiz" and len(worth) == len(questions):
        exam = load_module_settings(os.path.dirname(os.path.abspath(file_path))).exam
        problem = total_problem(exam, canvas_meta, item_points)
        if problem:
            report.warn(problem)

    for i, q in enumerate(questions, start=1):
        label = q.get("question_name") or f"question {i}"
        q_type = q.get("question_type", "multiple_choice_question")

        if q_type not in QUESTION_TYPES:
            report.error(f"{label}: unknown question type '{q_type}'.")
            continue

        if kind == "quiz" and q_type in ("numeric_question", "formula_question"):
            report.error(
                f"{label}: '{q_type}' is only supported on the New Quizzes engine. "
                f"Set canvas.type to new_quiz."
            )
            continue

        answers = q.get("answers") or []
        correct = [a for a in answers
                   if a.get("answer_weight") == 100 or a.get("weight") == 100]

        if q_type in _NEEDS_ANSWERS and not answers:
            report.error(f"{label}: '{q_type}' needs at least one answer.")
        elif q_type in ("multiple_choice_question", "true_false_question"):
            if len(correct) != 1:
                report.error(
                    f"{label}: '{q_type}' needs exactly one correct answer, found "
                    f"{len(correct)}."
                )
        elif q_type == "multiple_answers_question" and not correct:
            report.error(f"{label}: needs at least one correct answer.")

        if q_type == "formula_question":
            _check_formula(report, label, q)


def _check_formula(report, label, q):
    """Evaluate a formula question the way the sync will, so bad math fails here."""
    if not q.get("formula"):
        report.error(f"{label}: formula question needs a ::: {{.formula}} block.")
        return
    variables = q.get("variables") or []
    if not variables:
        report.error(f"{label}: formula question needs at least one ::: {{.variable}} block.")
        return

    declared = {v.get("name") for v in variables if v.get("name")}
    used = set(re.findall(r"\[([A-Za-z_]\w*)\]", q.get("question_text", "")))
    for name in sorted(used - declared):
        report.warn(f"{label}: [{name}] in the text has no matching .variable block.")

    try:
        from handlers.new_quiz_handler import NewQuizHandler
        NewQuizHandler()._generate_formula_solutions(
            str(q["formula"]), variables, 3, str(q.get("distribution", "random"))
        )
    except ImportError as e:
        report.warn(f"{label}: could not evaluate formula ({e}).")
    except Exception as e:
        report.error(f"{label}: formula does not evaluate - {e}")


# ---------------------------------------------------------------------------
# Per-file validation
# ---------------------------------------------------------------------------

def validate_file(file_path, content_root=None, handlers=None):
    """Validate one content file. Returns a FileReport."""
    report = FileReport(path=file_path)
    ext = os.path.splitext(file_path)[1].lower()
    base_path = os.path.dirname(os.path.abspath(file_path))

    if ext in _SKIP_EXTENSIONS:
        report.kind = "file"
        return report

    raw_text = None
    canvas_meta = {}
    root_meta = {}

    if ext in (".qmd", ".md"):
        try:
            with open(file_path, "r", encoding="utf-8") as f:
                raw_text = f.read()
            post = frontmatter.loads(raw_text)
            root_meta = post.metadata or {}
            canvas_meta = root_meta.get("canvas") or {}
        except Exception as e:
            report.error(f"frontmatter could not be parsed: {e}")
            return report
        if not isinstance(canvas_meta, dict):
            report.error("'canvas:' must be a nested block of settings.")
            return report
    elif ext == ".json":
        try:
            with open(file_path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except json.JSONDecodeError as e:
            report.error(f"invalid JSON: {e}")
            return report
        canvas_meta = (data.get("canvas") or {}) if isinstance(data, dict) else {}

    report.kind = detect_kind(file_path, handlers)
    _check_naming(report, file_path, content_root, bool(canvas_meta))

    if report.kind == "unclaimed":
        declared = canvas_meta.get("type")
        if declared:
            report.error(
                f"canvas.type '{declared}' is not recognised. Valid types: "
                f"{', '.join(sorted(CANVAS_SCHEMA))}."
            )
        elif ext in (".qmd", ".md") and _included(content_root, file_path):
            # Only files in the course layout are walked by the sync; without a
            # canvas type they fall through to the solo-asset upload path.
            report.warn(
                "no canvas.type - this file uploads as a downloadable attachment, "
                "not a Canvas page. Add 'canvas:' with a 'type:' if that wasn't intended."
            )
        return report

    schema = CANVAS_SCHEMA.get(report.kind)
    if schema:
        _check_keys(report, canvas_meta, schema, tz=_configured_zone(content_root))

        if report.kind == "external_url" and not canvas_meta.get("url"):
            report.error("external_url needs 'canvas.url'.")

        # Title lives in different places depending on the type.
        if report.kind in _CANVAS_TITLE_TYPES:
            if root_meta.get("title") and not canvas_meta.get("title"):
                report.warn(
                    "for quizzes the title goes under 'canvas.title'; the top-level "
                    "'title:' is ignored and the filename would be used instead."
                )
        elif canvas_meta.get("title"):
            report.warn(
                f"'{report.kind}' takes its title from the top-level 'title:', not "
                f"'canvas.title'."
            )

        if canvas_meta.get("hide_in_gradebook") and canvas_meta.get("points"):
            report.error(
                "hide_in_gradebook requires points to be 0 or unset - Canvas rejects "
                "it otherwise, so the sync will skip the setting and leave this "
                "visible in the gradebook."
            )
        if (report.kind == "quiz" and "omit_from_final_grade" in canvas_meta
                and canvas_meta.get("quiz_type") not in ("assignment", "graded_survey")):
            report.warn(
                "omit_from_final_grade only applies to graded quizzes - practice "
                "quizzes and ungraded surveys never reach the gradebook, so there is "
                "nothing to omit. Set quiz_type: assignment or graded_survey."
            )
        _check_requirement(report, file_path, content_root, canvas_meta)
        if canvas_meta.get("cant_go_back") and not canvas_meta.get("one_question_at_a_time"):
            report.warn("cant_go_back has no effect without one_question_at_a_time: true.")
        if (report.kind == "new_quiz" and canvas_meta.get("cooling_period_seconds")
                and canvas_meta.get("allowed_attempts", 1) == 1):
            report.warn(
                "cooling_period_seconds has no effect with a single attempt - set "
                "allowed_attempts to more than 1, or -1 for unlimited."
            )
        # Parse with the helper the sync uses. A wrong type (e.g. a number) was
        # already reported by _check_keys; None is not, and the sync rejects it.
        ip_filter = canvas_meta.get("ip_filter")
        if (report.kind in ("quiz", "new_quiz") and "ip_filter" in canvas_meta
                and (ip_filter is None or isinstance(ip_filter, (str, list)))):
            try:
                parse_ip_filter(ip_filter)
            except ValueError as e:
                report.error(f"canvas.{e}")

    if report.kind in ("quiz", "new_quiz"):
        _check_quiz(report, file_path, report.kind, canvas_meta, raw_text)
        desc = canvas_meta.get("description_file")
        if desc:
            desc_path = os.path.join(base_path, desc)
            if not os.path.exists(desc_path):
                report.error(f"description_file not found: {desc}")
            elif content_root and _layout(content_root).ordered:
                if _included(content_root, desc_path):
                    report.warn(
                        f"description_file '{desc}' is listed in {ORDER_FILE}, so it will "
                        f"also sync as its own page. Remove it from the list."
                    )
            elif is_valid_name(os.path.basename(desc)):
                report.warn(
                    f"description_file '{desc}' has an NN_ prefix, so it will also "
                    f"sync as its own page. Remove the prefix."
                )

    rollup = canvas_meta.get("rollup")
    if isinstance(rollup, dict):
        _check_rollup(report, rollup, base_path, file_path)

    if raw_text is not None:
        body = frontmatter.loads(raw_text).content
        _check_links(report, body, base_path)
        _check_crossrefs(report, body, raw_text)
        custom = load_table_settings(content_root).custom if content_root else {}
        _check_table_wrappers(report, raw_text, custom)

    return report


def _check_requirement(report, file_path, content_root, canvas_meta):
    """A completion requirement Canvas cannot apply to this item, or that has
    no module to live in."""
    if canvas_meta.get("completion_requirement") is None:
        return
    req, err = parse_requirement(canvas_meta["completion_requirement"])
    if err or not req.type:
        return
    offered = REQUIREMENTS_BY_KIND.get(report.kind, ())
    if req.type not in offered:
        report.warn(
            f"canvas.completion_requirement: Canvas offers no '{req.type}' for a "
            f"{report.kind}; it may refuse it. Choose from: {', '.join(offered)}."
        )
    if content_root and _layout(content_root).ordered:
        mod, included = _layout(content_root).locate(os.path.abspath(file_path))
        if included and mod is None:
            report.warn(
                "canvas.completion_requirement has no effect here: this file is synced "
                "outside any module, and requirements belong to module items."
            )


def _check_module_settings(root, layout):
    """``_module.yml`` in each module folder, and the two files easily swapped.

    Returns one FileReport per file worth a word.
    """
    reports = []
    if os.path.isfile(os.path.join(root, MODULE_SETTINGS_FILE)):
        r = FileReport(path=os.path.join(root, MODULE_SETTINGS_FILE), kind="module settings")
        r.warn(f"{MODULE_SETTINGS_FILE} belongs inside a module folder, where it holds that "
               f"module's settings; at the course root it is ignored. The module list is "
               f"{MODULES_FILE}.")
        reports.append(r)
    handlers = build_handlers()
    for mod in layout.modules:
        mod_dir = os.path.join(root, mod.dir)
        if os.path.isfile(os.path.join(mod_dir, MODULES_FILE)):
            swapped = FileReport(path=os.path.join(mod_dir, MODULES_FILE), kind="module settings")
            swapped.warn(f"{MODULES_FILE} only means something at the course root. A module's "
                         f"own settings go in {MODULE_SETTINGS_FILE}.")
            reports.append(swapped)
        settings = load_module_settings(mod_dir)
        if not settings.exists:
            continue
        r = FileReport(path=settings.path, kind="module settings")
        for level, message in settings.problems:
            (r.error if level == "error" else r.warn)(message)

        items = {f.lower(): f for f in mod.items}
        declares = set()
        for f in mod.items:
            declared, value = declared_requirement(os.path.join(mod_dir, f))
            if declared and value is not None:
                req, _ = parse_requirement(value)
                if req is not None and req.type:
                    declares.add(f.lower())
        for key, name in settings.names.items():
            req = settings.completion_requirements[key]
            if key not in items:
                r.warn(f"completion_requirements: '{name}' is not an item of this module, "
                       f"so its requirement is never used.")
                continue
            if key in declares:
                r.warn(f"completion_requirements: '{name}' declares its own "
                       f"canvas.completion_requirement, which wins. Keep one of them.")
            kind = detect_kind(os.path.join(mod_dir, items[key]), handlers)
            kind = "file" if kind in ("unclaimed", "file") else kind
            offered = REQUIREMENTS_BY_KIND.get(kind, ())
            if req.type and req.type not in offered:
                r.warn(f"completion_requirements: '{name}': Canvas offers no '{req.type}' for a "
                       f"{kind}. Choose from: {', '.join(offered) or 'nothing'}.")
            if req.type:
                declares.add(key)
        if settings.require_sequential_progress and not declares:
            r.warn("require_sequential_progress has nothing to put in order: no item of this "
                   "module declares a completion requirement, so nothing is locked. If they are "
                   "set by hand in Canvas, declare them here or in the items, so a sync can "
                   "restore them.")
        if r.issues:
            reports.append(r)
    return reports


def _check_sittings(root, layout):
    """Exam sittings (#68): each one's shape, quiz and .seb, and seb:quit or a closed
    sitting's .seb linked from anywhere else."""
    from handlers.content_utils import load_sync_map
    from handlers.exam_sitting import course_sitting_problems
    reports = []
    for rel, problems in course_sitting_problems(root, layout, load_sync_map(root)).items():
        r = FileReport(path=os.path.join(root, rel), kind="exam sitting")
        for level, message in problems:
            (r.error if level == "error" else r.warn)(message)
        reports.append(r)
    return reports


def validate_exams(content_root):
    """The reports of ``cqs check`` that concern exam sittings, for the Exams panel (#69):
    each sitting's files and _module.yml, the [exam] settings, and pages elsewhere that
    link seb:quit or a closed sitting's .seb."""
    from handlers.exam_sitting import find_sittings
    _LAYOUTS.clear()
    root = os.path.abspath(content_root)
    layout, handlers = _layout(root), build_handlers()
    sittings = find_sittings(root, layout)
    dirs = {os.path.normcase(s.path) for s in sittings}
    reports = [validate_file(s.file(f), root, handlers) for s in sittings for f in s.items
               if os.path.splitext(f)[1].lower() in _CHECKABLE]
    reports += [r for r in _check_module_settings(root, layout)
                if os.path.normcase(os.path.dirname(r.path)) in dirs]
    reports += _check_sittings(root, layout) + _check_exam_settings(root, layout)
    return [r for r in reports if r.issues]


def _check_exam_settings(root, layout):
    """The [exam] and [seb] settings in config.toml, which is not a content file (#79, #80)."""
    from handlers.exam_settings import load_exam_settings
    from handlers.seb_link import link_page
    report = FileReport(path=os.path.join(root, "config.toml"), kind="exam settings")
    settings = load_exam_settings(root)
    for message in settings.errors:
        report.error(message)
    for message in settings.unknown:
        report.warn(message)
    if isinstance(settings.link_page, str):
        page, why = link_page(root, layout, settings.link_page)
        if page is None:
            report.warn(why)
    return [report] if report.issues else []


def _layout_ordered(base_path):
    """The course root above ``base_path`` if that course uses order files."""
    root = _guess_content_root(os.path.join(base_path, 'x'))
    return root if os.path.isfile(os.path.join(root, MODULES_FILE)) else None


def _check_rollup(report, rollup, base_path, file_path):
    """Check that a rollup can actually be run before anyone tries.

    A rollup that names a file which does not exist fails silently at run
    time: no student ever satisfies the requirement, and the tool has nothing
    to complain about because it did exactly what it was told. Catching the
    typo here is the whole reason the rule lives in frontmatter.
    """
    requires = rollup.get("requires")
    if not requires:
        report.error("canvas.rollup.requires is missing - a rollup with no "
                     "requirements can never be satisfied.")
        return
    if not isinstance(requires, list):
        report.error("canvas.rollup.requires must be a list of paths.")
        return

    for item in requires:
        if not isinstance(item, str):
            report.error(f"canvas.rollup.requires: not a path: {item!r}")
            continue
        target = os.path.normpath(os.path.join(base_path, item))
        if not os.path.exists(target):
            report.error(
                f"canvas.rollup.requires: file not found: {item}. Paths are "
                f"relative to this file, the same as links in the body."
            )
        elif os.path.normcase(target) == os.path.normcase(os.path.abspath(file_path)):
            report.error("canvas.rollup.requires lists the rollup's own file, "
                         "which can never be satisfied.")
        elif _layout_ordered(base_path):
            why = _layout(_layout_ordered(base_path)).why_excluded(target)
            if why:
                report.warn(
                    f"canvas.rollup.requires: '{item}' is not synced ({why}), so it "
                    f"never exists in Canvas and can hold no grade."
                )
        elif not is_valid_name(os.path.basename(item)):
            report.warn(
                f"canvas.rollup.requires: '{item}' has no NN_ prefix, so the sync "
                f"never creates it in Canvas and it can hold no grade."
            )


# ---------------------------------------------------------------------------
# Walking
# ---------------------------------------------------------------------------

_IGNORED_DIRS = {".git", ".claude", "__pycache__",
                 ".canvas_snapshots", ".canvas_diff_temp",
                 "assets", "graphics"}
_IGNORED_FILES = {
    ".canvas_sync_map.json", "_quarto.yml", "config.toml",
    "CLAUDE.md", "README.md",          # kit / project docs, not course content
}
_CHECKABLE = {".qmd", ".md", ".json"}


def validate_path(target, content_root=None):
    """Validate a single file or an entire content directory."""
    _LAYOUTS.clear()
    target = os.path.abspath(target)
    handlers = build_handlers()
    one_file = os.path.isfile(target)
    root = content_root or (_guess_content_root(target) if one_file else target)

    from handlers.config import config_error, course_id_txt_notice
    why = config_error(root)
    if why:                                     # the checks below all read it
        report = FileReport(path=os.path.join(root, "config.toml"), kind="course settings")
        report.error(f"{why} Nothing else was checked.")
        return [report]

    if one_file:
        return [validate_file(target, root, handlers)]

    reports = []
    for dirpath, dirnames, filenames in os.walk(target):
        dirnames[:] = [d for d in dirnames if d not in _IGNORED_DIRS]
        for name in sorted(filenames):
            if os.path.splitext(name)[1].lower() not in _CHECKABLE:
                continue
            if (name in _IGNORED_FILES or name.startswith(("_temp_", "tmp-", ".canvas_sync_map."))):
                continue
            reports.append(validate_file(os.path.join(dirpath, name), root, handlers))

    # Course-level, so only on a whole-course check: one file's check should
    # not repeat it every time.
    layout = _layout(root)
    if layout.problems:
        report = FileReport(path=os.path.join(root, MODULES_FILE), kind="course layout")
        for p in layout.problems:
            (report.error if p.level == 'error' else report.warn)(f"{p.path}: {p.message}")
        reports.append(report)

    reports.extend(_check_module_settings(root, layout))
    reports.extend(_check_sittings(root, layout))
    reports.extend(_check_exam_settings(root, layout))

    notice = course_id_txt_notice(root)
    if notice:
        report = FileReport(path=os.path.join(root, "course_id.txt"), kind="legacy setting")
        report.warn(notice)
        reports.append(report)

    # Table settings live in config.toml and branding.css, which are not
    # content files; the sync ignores what it cannot use, so say so here.
    table_reports = {}
    for file, message in load_table_settings(root).problems:
        if file not in table_reports:
            table_reports[file] = FileReport(path=os.path.join(root, file), kind="table styling")
            reports.append(table_reports[file])
        table_reports[file].warn(f"{message} - the sync ignores it.")
    return reports


def _guess_content_root(file_path):
    """Walk up from a file to the folder holding config.toml / course_id.txt."""
    d = os.path.dirname(os.path.abspath(file_path))
    for _ in range(4):
        if any(os.path.exists(os.path.join(d, m))
               for m in ("config.toml", "course_id.txt", ".canvas_sync_map.json")):
            return d
        parent = os.path.dirname(d)
        if parent == d:
            break
        d = parent
    return os.path.dirname(os.path.abspath(file_path))


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def render(reports, base=None, show_clean=True):
    """Format reports as plain text. Returns (text, error_count)."""
    lines = []
    errors = warnings = 0

    for r in reports:
        shown = os.path.relpath(r.path, base) if base else r.path
        if not r.issues:
            if show_clean:
                lines.append(f"  OK    {shown}  [{r.kind}]")
            continue
        lines.append(f"        {shown}  [{r.kind}]")
        for issue in r.issues:
            lines.append(f"  {issue.level:<5} {issue.message}")
            if issue.level == ERROR:
                errors += 1
            else:
                warnings += 1

    summary = f"{len(reports)} file(s) checked, {errors} error(s), {warnings} warning(s)"
    lines.append("")
    lines.append(summary)
    return "\n".join(lines), errors


def main():
    parser = argparse.ArgumentParser(
        description="Validate CanvasQuartoSync content offline (no Canvas needed)."
    )
    parser.add_argument("target", nargs="?", default=".",
                        help="File or content directory to check (default: current dir).")
    parser.add_argument("--content-root",
                        help="Content root, if it can't be inferred from the target.")
    parser.add_argument("--errors-only", action="store_true",
                        help="Hide files that passed cleanly.")
    args = parser.parse_args()

    if not os.path.exists(args.target):
        print(f"Not found: {args.target}")
        return 2

    reports = validate_path(args.target, args.content_root)
    base = args.target if os.path.isdir(args.target) else os.path.dirname(os.path.abspath(args.target))
    text, errors = render(reports, base=base, show_clean=not args.errors_only)
    print(text)
    note = layout_note(args.content_root or (args.target if os.path.isdir(args.target) else None))
    if note:
        print()
        print(note)
    return 1 if errors else 0


def layout_note(root):
    """Advice for a course still ordered by NN_ prefixes, or None.

    A note, not a warning: nothing is wrong with the course, and it must not
    count against a clean check.
    """
    if not root:
        return None
    try:
        layout = _layout(root)
    except Exception:
        return None
    if layout.ordered or not layout.modules:
        return None
    return ("Note: this course orders modules with NN_ prefixes. 'cqs migrate --dry-run' shows "
            f"how it would move to {MODULES_FILE} and {ORDER_FILE} files, so the order can be "
            "changed by dragging in the Course Board without renaming anything. Canvas is not affected.")


if __name__ == "__main__":
    sys.exit(main())
