"""Module settings from ``_module.yml``, and completion requirements (#64).

A module folder may hold a ``_module.yml`` with settings for the Canvas module
made from it::

    require_sequential_progress: true     # students go through the requirements in order
    completion_requirements:              # for items that have no frontmatter
      Kursplan.pdf: must_view

An item with frontmatter declares its own requirement::

    canvas:
      type: new_quiz
      completion_requirement: must_submit     # or {min_score: 8}, or none

Only what a file declares is sent. A module or item that declares nothing
keeps whatever Canvas has, so requirements set by hand, in this course or in
any other, are never touched. ``none`` removes a requirement on purpose.

Requirements decide what students can open, so changing them on a published
module is reported: Canvas does not lock students out of what they have
already unlocked until the module is re-locked (``cqs relock``).
"""

import json
import os
from dataclasses import dataclass, field

import frontmatter
import yaml

from handlers.log import logger

MODULE_SETTINGS_FILE = '_module.yml'

# Every key _module.yml accepts: name -> (kind, note). The kit reference and
# the user guide are checked against this (tests/unit/test_doc_consistency.py).
MODULE_KEYS = {
    'require_sequential_progress': ('bool', 'students must complete the requirements in order'),
    'completion_requirements': ('dict', 'file name -> requirement, for items without frontmatter'),
    'exam': ('dict', 'makes the module an exam sitting under Safe Exam Browser (#68)'),
}

COMPLETION_TYPES = ('must_view', 'must_mark_done', 'must_contribute', 'must_submit', 'min_score')

# What Canvas offers for each kind of module item. A subheader can have none.
REQUIREMENTS_BY_KIND = {
    'page': ('must_view', 'must_mark_done', 'must_contribute'),
    'study_guide': ('must_view', 'must_mark_done', 'must_contribute'),
    'assignment': ('must_view', 'must_mark_done', 'must_submit', 'min_score'),
    'quiz': ('must_view', 'must_mark_done', 'must_submit', 'min_score'),
    'new_quiz': ('must_view', 'must_mark_done', 'must_submit', 'min_score'),
    'external_url': ('must_view', 'must_mark_done'),
    'file': ('must_view', 'must_mark_done'),
    'subheader': (),
}

# Module item types (Canvas's names) that can never carry a requirement.
_NO_REQUIREMENT_ITEMS = ('SubHeader',)


@dataclass(frozen=True)
class Requirement:
    """A completion requirement. ``type == ''`` means: no requirement."""
    type: str
    min_score: float = None

    def payload(self):
        """The ``completion_requirement`` value for the API.

        No requirement is an empty string: Canvas rejects ``{'type': ''}`` as an
        invalid type, but a blank value removes the item's requirement.
        """
        if not self.type:
            return ''
        if self.type == 'min_score':
            return {'type': 'min_score', 'min_score': self.min_score}
        return {'type': self.type}

    def matches(self, current):
        """Does Canvas's ``completion_requirement`` (a dict or None) already say this?"""
        current_type = (current or {}).get('type') or ''
        if current_type != self.type:
            return False
        if self.type != 'min_score':
            return True
        try:
            return float(current.get('min_score')) == float(self.min_score)
        except (TypeError, ValueError):
            return False

    def describe(self):
        if not self.type:
            return 'no requirement'
        if self.type == 'min_score':
            return f'min_score {self.min_score:g}'
        return self.type

    @property
    def label(self):
        """In words, for a row on the Course Board: 'Must submit'. '' for none."""
        if self.type == 'min_score':
            return 'Must score' + (f' at least {self.min_score:g}' if self.min_score is not None else '')
        return _LABELS.get(self.type, '')


_LABELS = {'must_view': 'Must view', 'must_mark_done': 'Must mark as done',
           'must_contribute': 'Must contribute', 'must_submit': 'Must submit'}

NO_REQUIREMENT = Requirement('')


def canvas_requirement(value):
    """Canvas's ``completion_requirement`` of a module item (a dict or None)."""
    if not isinstance(value, dict) or not value.get('type'):
        return NO_REQUIREMENT
    return Requirement(value['type'], value.get('min_score'))


def parse_requirement(value):
    """``(Requirement, None)`` or ``(None, error message)`` for a declared value.

    Accepts a type name (``must_submit``), ``{min_score: N}``, or ``none``.
    """
    if value is False or (isinstance(value, str) and value.strip().lower() == 'none'):
        return NO_REQUIREMENT, None
    if isinstance(value, str):
        name = value.strip()
        if name == 'min_score':
            return None, "min_score needs a score: write {min_score: 8}"
        if name in COMPLETION_TYPES:
            return Requirement(name), None
        return None, (f"{value!r} is not a requirement. Choose from: "
                      f"{', '.join(t for t in COMPLETION_TYPES if t != 'min_score')}, "
                      f"{{min_score: N}} or none")
    if isinstance(value, dict):
        if set(value) == {'min_score'}:
            score = value['min_score']
            if isinstance(score, bool) or not isinstance(score, (int, float)):
                return None, f"min_score must be a number, got {score!r}"
            return Requirement('min_score', float(score)), None
        return None, f"expected {{min_score: N}}, got {value!r}"
    return None, (f"expected a requirement such as must_view or must_submit, "
                  f"{{min_score: N}} or none, got {value!r}")


# ---------------------------------------------------------------------------
# _module.yml
# ---------------------------------------------------------------------------

@dataclass
class ModuleSettings:
    """What a module folder's ``_module.yml`` declares. Never raises on bad content:
    anything it cannot use is left out and described in ``problems``."""
    path: str = ''
    exists: bool = False
    require_sequential_progress: bool = None            # None: not declared
    completion_requirements: dict = field(default_factory=dict)  # lowercase name -> Requirement
    names: dict = field(default_factory=dict)            # lowercase name -> name as written
    exam: object = None                                  # ExamBlock, for an exam sitting (#68)
    problems: list = field(default_factory=list)         # (level, message)

    @property
    def declares_anything(self):
        return self.require_sequential_progress is not None or bool(self.completion_requirements)


def load_module_settings(module_dir):
    """Read ``_module.yml`` in ``module_dir``. A folder without one declares nothing."""
    path = os.path.join(module_dir, MODULE_SETTINGS_FILE)
    settings = ModuleSettings(path=path)
    if not os.path.isfile(path):
        return settings
    settings.exists = True
    try:
        with open(path, 'r', encoding='utf-8') as f:
            data = yaml.safe_load(f)
    except (OSError, yaml.YAMLError) as e:
        settings.problems.append(('error', f"could not be read, so none of it is used: {e}"))
        return settings
    if data is None:
        return settings
    if not isinstance(data, dict):
        settings.problems.append(('error', "must be a list of 'key: value' settings, "
                                           "so none of it is used."))
        return settings

    for key, value in data.items():
        if key not in MODULE_KEYS:
            hint = _close_match(key, MODULE_KEYS)
            settings.problems.append(('warning', f"'{key}' is not a module setting and is ignored."
                                                 + (f" Did you mean '{hint}'?" if hint else '')))
            continue
        if key == 'require_sequential_progress':
            if isinstance(value, bool):
                settings.require_sequential_progress = value
            else:
                settings.problems.append(('error', f"require_sequential_progress: expected "
                                                   f"true/false, got {value!r}"))
        elif key == 'completion_requirements':
            if value is None:
                continue
            if not isinstance(value, dict):
                settings.problems.append(('error', "completion_requirements: expected file names "
                                                   "with a requirement each, e.g. 'Kursplan.pdf: must_view'"))
                continue
            for name, raw in value.items():
                req, err = parse_requirement(raw)
                if err:
                    settings.problems.append(('error', f"completion_requirements: {name}: {err}"))
                    continue
                settings.completion_requirements[str(name).lower()] = req
                settings.names[str(name).lower()] = str(name)
        elif key == 'exam':
            from handlers.exam_sitting import parse_exam_block
            settings.exam, problems = parse_exam_block(value)
            settings.problems.extend(problems)
    return settings


def _close_match(name, choices):
    import difflib
    found = difflib.get_close_matches(str(name), list(choices), n=1)
    return found[0] if found else None


# ---------------------------------------------------------------------------
# An item's own requirement
# ---------------------------------------------------------------------------

def declared_requirement(file_path):
    """``(declared, value)`` for an item file's ``canvas.completion_requirement``.

    ``declared`` is False when the file has no frontmatter, no canvas block, or
    no such key; a JSON quiz is read from its ``canvas`` object.
    """
    ext = os.path.splitext(file_path)[1].lower()
    try:
        if ext in ('.qmd', '.md'):
            meta = (frontmatter.load(file_path).metadata or {}).get('canvas') or {}
        elif ext == '.json':
            with open(file_path, 'r', encoding='utf-8') as f:
                data = json.load(f)
            meta = (data.get('canvas') or {}) if isinstance(data, dict) else {}
        else:
            return False, None
    except Exception:
        return False, None
    if not isinstance(meta, dict) or 'completion_requirement' not in meta:
        return False, None
    return True, meta['completion_requirement']


def requirement_for(file_path, settings):
    """The requirement to apply to ``file_path``'s module item, or None to leave it.

    The file's own frontmatter wins; a file without one can be named in its
    module's ``_module.yml``. An invalid value is reported and left alone.
    """
    declared, value = declared_requirement(file_path)
    if declared:
        req, err = parse_requirement(value)
        if err:
            logger.warning("    [yellow]canvas.completion_requirement in %s ignored:[/yellow] %s",
                           os.path.basename(file_path), err)
            return None
        return req
    if settings is not None:
        return settings.completion_requirements.get(os.path.basename(file_path).lower())
    return None


# ---------------------------------------------------------------------------
# Sending them to Canvas
# ---------------------------------------------------------------------------

def apply_module_settings(module, settings):
    """Send what ``settings`` declares to a canvasapi Module. True if it changed."""
    if settings is None or settings.require_sequential_progress is None:
        return False
    wanted = settings.require_sequential_progress
    current = bool(getattr(module, 'require_sequential_progress', False))
    if wanted and getattr(module, 'requirement_count', None) == 1:
        logger.warning("    [yellow]Module %s is set to 'complete one of these requirements' in "
                       "Canvas,[/yellow] which leaves no order to follow. Choose 'complete all' "
                       "in the module's settings.", getattr(module, 'name', '?'))
    if current == wanted:
        return False
    module.edit(module={'require_sequential_progress': wanted})
    module.require_sequential_progress = wanted
    logger.info("    Sequential order %s: %s", 'on' if wanted else 'off', getattr(module, 'name', '?'))
    return True


def apply_item_requirement(item, requirement):
    """Give a canvasapi ModuleItem ``requirement``. True if it changed."""
    if item is None or requirement is None:
        return False
    if getattr(item, 'type', None) in _NO_REQUIREMENT_ITEMS:
        if requirement.type:
            logger.warning("    [yellow]%s is a text header, which cannot have a completion "
                           "requirement.[/yellow] Ignored.", getattr(item, 'title', '?'))
        return False
    current = getattr(item, 'completion_requirement', None)
    if requirement.matches(current):
        return False
    item.edit(module_item={'completion_requirement': requirement.payload()})
    item.completion_requirement = requirement.payload() or None
    logger.info("    Requirement %s: %s", requirement.describe(), getattr(item, 'title', '?'))
    return True


class ModuleRequirements:
    """One module's settings and its items' requirements, applied during a sync.

    ``start`` sends the module's own settings, ``item`` each item's requirement,
    and ``finish`` says so if a published module's requirements changed.
    """

    def __init__(self, module, module_dir):
        self.module = module
        self.settings = load_module_settings(module_dir)
        self.changed = False
        rel = os.path.join(os.path.basename(module_dir), MODULE_SETTINGS_FILE)
        for level, message in self.settings.problems:
            (logger.error if level == 'error' else logger.warning)(
                "  [yellow]%s:[/yellow] %s", rel, message)

    def start(self):
        try:
            self.changed |= apply_module_settings(self.module, self.settings)
        except Exception as e:
            logger.error("  [red]Could not set the module's settings:[/red] %s", e)

    def item(self, module_item, file_path):
        try:
            self.changed |= apply_item_requirement(module_item, requirement_for(file_path, self.settings))
        except Exception as e:
            logger.error("    [red]Could not set the completion requirement of %s:[/red] %s",
                         os.path.basename(file_path), e)

    def finish(self):
        if self.changed and getattr(self.module, 'published', False):
            name = getattr(self.module, 'name', '?')
            logger.warning(
                "  [yellow]The requirements of the published module %s changed.[/yellow] Students "
                "who already got past them keep that access until the module is re-locked: "
                "cqs relock \"%s\"", name, name)
