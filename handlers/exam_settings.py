"""A course's exam settings: the ``[exam]`` and ``[seb]`` tables of config.toml.

What a teacher decides once for every exam sitting of the course (#66, #68, #79, #80),
for example::

    [exam]
    access_code = true         # a random access code for each new sitting
    computers = "loan"         # students write on the school's computers

    [seb]
    login_hosts = ["login.microsoftonline.com"]

Every setting may be left out. The user guide and the starter config.toml describe
them all (tests/unit/test_doc_consistency.py checks that).
"""

import difflib
import json
import re
from dataclasses import dataclass, field

TIME_RE = re.compile(r'^([01]?\d|2[0-3]):([0-5]\d)$')

# What the students write on: their own computers, the school's, or some on each.
COMPUTERS = ('own', 'loan', 'both')


@dataclass(frozen=True)
class Setting:
    usable: object      # value -> truthy if it can be used
    expected: str       # what it should be, for the message when it cannot


def clock(value):
    """``8:00`` as ``08:00``, or '' for what is not a time."""
    m = TIME_RE.match(str(value or '').strip())
    return f"{int(m.group(1)):02d}:{m.group(2)}" if m else ''


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _texts(value):
    return _text(value) or (isinstance(value, list) and all(_text(v) for v in value))


def _time(value):
    return _text(value) and TIME_RE.match(value.strip())


def _yes_no(value):
    return isinstance(value, bool)


SETTINGS = {
    'exam': {
        'start': Setting(_time, 'a time such as "08:00"'),
        'end': Setting(_time, 'a time such as "12:00"'),
        'access_code': Setting(_yes_no, 'true (each new sitting gets a random code of its own) '
                                        'or false'),
        'link_page': Setting(lambda v: _yes_no(v) or _text(v),
                             'a page such as "Info/Exam.qmd", or false to hand out the .seb '
                             'file yourself'),
        'computers': Setting(lambda v: v in COMPUTERS, '"own", "loan" or "both"'),
        'contact': Setting(_text, 'a name such as "Anna Berg"'),
        'contact_phone': Setting(_text, 'a phone number such as "070-174 06 05"'),
        'examiner': Setting(_text, 'a name such as "Anna Berg"'),
        'guide_templates': Setting(_text, 'a folder such as "../Exam templates"'),
        'ip_filter': Setting(_texts, 'addresses such as "193.10.1.0/24", or a list of them'),
        'calculator_type': Setting(_text, '"none", "basic" or "scientific"'),
        'file_prefix': Setting(_text, 'text such as "GM"'),
    },
    'seb': {
        'login_hosts': Setting(_texts, 'a host such as "login.microsoftonline.com", or a list '
                                       'of them'),
    },
}


@dataclass
class ExamSettings:
    start: str = None
    end: str = None
    access_code: bool = None        # None: not set, which counts as false
    link_page: object = True        # a page's path; True: the front page; False: no page
    computers: str = 'both'         # what the guides say, unless the sitting says otherwise
    contact: str = None             # whom the exam supervisor calls
    contact_phone: str = None       # that person's number
    examiner: str = None            # on the cover sheet
    guide_templates: str = None     # the folder with the course's own guide texts
    ip_filter: object = None
    calculator_type: str = None
    file_prefix: str = None
    login_hosts: object = ()
    errors: list = field(default_factory=list)      # what is wrong and so not used
    unknown: list = field(default_factory=list)     # keys that are not settings

    @property
    def hosts(self):
        hosts = [self.login_hosts] if isinstance(self.login_hosts, str) else self.login_hosts
        return tuple(h.strip() for h in hosts)


def load_exam_settings(content_root):
    """The course's ExamSettings. A setting that cannot be used keeps its default."""
    from handlers.config import load_config
    cfg = load_config(content_root)
    settings = ExamSettings()
    for table, known in SETTINGS.items():
        values = cfg.get(table)
        if values is None:
            continue
        if not isinstance(values, dict):
            settings.errors.append(f"{table} must be a section: a line [{table}], with its "
                                   "settings on the lines below it")
            continue
        for key, value in values.items():
            if key not in known:
                if not _table_of(key):          # else it is misplaced, see below
                    close = difflib.get_close_matches(key, list(known), n=1)
                    settings.unknown.append(f"[{table}] {key} is not a setting and is ignored."
                                            + (f" Did you mean {close[0]}?" if close else ""))
            elif not known[key].usable(value):
                settings.errors.append(f"[{table}] {key}: expected {known[key].expected}, "
                                       f"got {_shown(value)}")
            else:
                setattr(settings, key, value)
    settings.errors += _misplaced(cfg)
    return settings


def _table_of(key):
    return next((table for table, known in SETTINGS.items() if key in known), None)


def _misplaced(cfg):
    """Settings under another heading than their own. In TOML a line belongs to the
    last [heading] above it, so one added at the end of the file often lands in the
    wrong section, where nothing reads it.

    Looked for only above the first heading and under the tool's own ones: start and
    end are ordinary words, and in a section of the teacher's own they mean something
    else. So does a start that is a date.
    """
    out = []
    for where in (None, 'branding', 'tables', *SETTINGS):
        values = cfg if where is None else cfg.get(where)
        if not isinstance(values, dict):
            continue
        for key, value in values.items():
            table = _table_of(key)
            if table and table != where and SETTINGS[table][key].usable(value):
                out.append(f"{key} is {f'under [{where}]' if where else 'above every section'}, "
                           f"where it does nothing. Move it to a line below [{table}]")
    return out


def _shown(value):
    """A value the way config.toml writes it."""
    try:
        return json.dumps(value, ensure_ascii=False)
    except TypeError:                           # a TOML date or time
        return str(value)
