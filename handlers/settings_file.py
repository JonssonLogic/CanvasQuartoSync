"""Change settings in files that a teacher writes in too (#69): a section of config.toml, the
``exam:`` block of a _module.yml, and ``canvas:`` in the frontmatter of a .qmd.

Only the lines of a setting that changes are touched. The rest of the file keeps its order, its
comments and its quotes. Then the new text is read back: it has to say what the file said before,
with the new value in it. If it does not, the file is written in a way that is not understood here,
such as ``exam: {kind: exam}`` on one line, and nothing is changed.
"""

import copy
import json
import os
import re
import tomllib

import yaml

from handlers.content_utils import read_lines


class CannotChange(Exception):
    """The file cannot be read, or is written in a way that is not understood here. Says what to do."""


class _Toml:
    sep = ' = '
    header = r'\s*\[\s*{}\s*\]\s*(#.*)?$'
    entry = r'\s*(["\']?){}\1\s*='
    next_section = r'\s*\['
    place = '[{}]'

    @staticmethod
    def read(text):
        return tomllib.loads(text)

    @staticmethod
    def after(lines, i, stop):
        """The line after the setting on line ``i``. A list may go on over several lines."""
        for j in range(i + 1, stop + 1):
            try:
                tomllib.loads('\n'.join(lines[i:j]))
                return j
            except ValueError:
                continue
        return i + 1


class _Yaml:
    sep = ': '
    header = r'{}\s*:\s*(#.*)?$'
    entry = r'(["\']?){}\1\s*:(?=\s|$)'
    next_section = r'[^\s#]'
    place = '{}:'

    @staticmethod
    def read(text):
        try:
            return yaml.safe_load(text) or {}
        except yaml.YAMLError as e:
            raise ValueError(e)

    @staticmethod
    def after(lines, i, stop):
        j = i + 1
        while j < stop and (not lines[j].strip() or _indent(lines[j]) > _indent(lines[i])):
            j += 1
        while not lines[j - 1].strip():
            j -= 1
        return j


def with_settings(path, section, values, known):
    """``(lines, line ending)`` of the file at ``path`` with ``values`` in its ``section``:
    name -> value, or None to take the setting away.

    ``known`` has the names a section can have, in the order they are written in, each with the
    comment that a new line gets ('' for none). Nothing is written here, so that a command that
    changes two files can change both or neither.
    """
    lines, nl = read_lines(path)
    fmt, first, last = _Toml if path.lower().endswith('.toml') else _Yaml, 0, len(lines)
    if path.lower().endswith('.qmd'):
        ends = [i for i, line in enumerate(lines) if line.strip() in ('---', '...')]
        first, last = (1, ends[1]) if ends[:1] == [0] and ends[1:] else (0, 0)
    part = lines[first:last]
    try:
        fmt.read('\n'.join(part))
    except ValueError as e:
        raise CannotChange(f"{os.path.basename(path)} has an error in it, so nothing can be changed from here: {e}")
    for name, value in sorted(values.items(), key=lambda item: list(known).index(item[0])):
        try:
            part = _with(fmt, part, section, name, value, known)
        except CannotChange:
            do = f"remove {name}" if value is None else f'write {name}{fmt.sep}{_shown(fmt, name, value, "")}'
            raise CannotChange(f"{os.path.basename(path)} is written in a way that cannot be changed from here. "
                               f"Open it, and {do} under {fmt.place.format(section)}")
    return [*lines[:first], *part, *lines[last:]], nl


def _with(fmt, lines, section, name, value, known):
    now = fmt.read('\n'.join(lines))
    if not isinstance(now, dict) or not isinstance(now.get(section) or {}, dict):
        raise CannotChange()
    wanted = copy.deepcopy(now)
    wanted[section] = wanted.get(section) or {}
    if value is None:
        wanted[section].pop(name, None)
    else:
        wanted[section][name] = value
    if _same(wanted[section], now.get(section) or {}):
        return lines
    for new in _ways(fmt, lines, section, name, value, known):
        try:
            if _same(fmt.read('\n'.join(new)), wanted):
                return new
        except ValueError:
            continue
    raise CannotChange()


def _ways(fmt, lines, section, name, value, known):
    """The lines with the new value, for each place it could be written in, the best first."""
    header = fmt.header.format(re.escape(section))
    at = _first(lines, header)
    if at is None:
        if fmt is _Toml:
            # In the starter config.toml the whole section is a comment to begin with.
            off = _first(lines, r'\s*#\s*' + header)
            if off is not None:
                yield from _ways(fmt, [*lines[:off], _uncommented(lines[off]), *lines[off + 1:]],
                                 section, name, value, known)
            kept = '\n'.join(lines).rstrip().split('\n') if ''.join(lines).strip() else []
            yield [*kept, *([''] if kept else []), f'[{section}]', *_entry(fmt, '', name, value), '']
        return
    stop = _first(lines, fmt.next_section, at + 1)
    stop = len(lines) if stop is None else stop
    child = next((line for line in lines[at + 1:stop] if line.strip() and not line.lstrip().startswith('#')), '  ')
    indent = '' if fmt is _Toml else ' ' * _indent(child)

    def find(key):
        i = _first(lines, indent + fmt.entry.format(re.escape(key)), at + 1, stop)
        return None if i is None else (i, fmt.after(lines, i, stop))

    there = find(name)
    if there:
        i, j = there
        old = '\n'.join(lines[i:j]).strip()
        yield [*lines[:i], *_entry(fmt, re.match(r'\s*', lines[i]).group(), name, value, old, len(lines[j - 1].rstrip())),
               *lines[j:]]
        return
    for i in range(at + 1, stop):
        if _turned_off(fmt, name, lines[i]):
            yield [*lines[:i], *_entry(fmt, indent, name, value, _uncommented(lines[i]), len(lines[i].rstrip())),
                   *lines[i + 1:]]
    names = list(known)
    place = next(filter(None, map(find, reversed(names[:names.index(name)]))), (at, at + 1))[1]
    yield [*lines[:place], *_entry(fmt, indent, name, value, note=known[name]), *lines[place:]]


def _entry(fmt, indent, name, value, old='', width=0, note=''):
    """The line for a setting, as a list. It keeps the comment of the text it replaces, ``old``,
    in the column it had: ``width`` is the length of the line that the comment ends."""
    comment = _comment(fmt, old) if old else f'# {note}' if note else ''
    if value is None and not comment:
        return []
    head = indent + (f'# {name}{fmt.sep}""' if value is None else        # the comment is there for the next time
                     f'{name}{fmt.sep}{_shown(fmt, name, value, old)}')
    if not comment:
        return [head]
    column = width - len(comment)
    return [f'{head:<{column}}{comment}' if len(head) < column else f'{head}   {comment}']


def _shown(fmt, name, value, old):
    """``value`` as it is written. Text is in quotes, unless what it replaces was not and it means
    the same without them."""
    if isinstance(value, str) and _written(fmt, old)[:1] not in ('', '#', '"', "'"):
        try:
            if fmt.read(f'{name}{fmt.sep}{value}') == {name: value}:
                return value
        except ValueError:
            pass
    return json.dumps(value, ensure_ascii=False)        # both formats read what JSON writes


def _written(fmt, text):
    """What stands after the name of the setting ``text``."""
    return text.partition(fmt.sep.strip())[2].strip()


def _turned_off(fmt, name, line):
    """Is ``line`` the setting ``name`` with a # before it? YAML would read ordinary words after a
    colon as a value, so there it has to be in quotes, or something else than text."""
    if not line.lstrip().startswith('#'):
        return False
    try:
        value = fmt.read(_uncommented(line))[name]
    except (ValueError, TypeError, KeyError):
        return False
    return value is not None and (not isinstance(value, str) or _written(fmt, _uncommented(line))[:1] in ('"', "'"))


def _comment(fmt, text):
    """The comment after a setting: from the first # that can go, with all after it, and leave
    the same value."""
    said = fmt.read(text)
    for m in re.finditer('#', text):
        try:
            if fmt.read(text[:m.start()]) == said:
                return text[m.start():]
        except ValueError:
            continue
    return ''


def _same(a, b):
    """Equal, and of the same types: to Python, 1 == True."""
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(_same(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(map(_same, a, b))
    return a == b


def _first(lines, pattern, start=0, stop=None):
    return next((i for i in range(start, len(lines) if stop is None else stop) if re.match(pattern, lines[i])), None)


def _indent(line):
    return len(line) - len(line.lstrip(' '))


def _uncommented(line):
    return re.sub(r'^\s*#\s*', '', line)
