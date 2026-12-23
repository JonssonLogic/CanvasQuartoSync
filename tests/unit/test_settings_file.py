"""Changing one setting in a file that a teacher writes in too (#69)."""

import re

import pytest

from handlers.content_utils import write_lines
from handlers.settings_file import CannotChange, with_settings

# The names a section can have here, in order, each with the comment that a new line gets.
KNOWN = {'start': '', 'end': '', 'students': 'how many students', 'room': 'where the exam is', 'hosts': '',
         'open': ''}

CONFIG = """\
course_id = 1   # the course
start = "05:00"

# What holds for every exam.
[exam]
# How the exams begin.
start = "08:00"                        # when the quiz opens
# end = "12:00"                        # and when it closes
room = 'A1'
hosts = ["a.se", "b.se",               # two of them
         "c.se"]

[seb]
start = "06:00"
"""

MODULE = """\
# A sitting.
require_sequential_progress: true
exam:
  kind: exam
  start: 08:00am           # when it opens
  # For the cover sheet:
  room: ""                 # where the exam is

  state: open
start: 05:00am
"""


def _change(tmp_path, text, values, section='exam', name='config.toml', known=KNOWN):
    path = tmp_path / name
    path.write_bytes(text.encode('utf-8'))
    write_lines(str(path), *with_settings(str(path), section, values, known))
    return path.read_bytes().decode('utf-8')


def _differences(before, after):
    """The lines that went and came, as {before: after}, for changes that keep the number of lines."""
    before, after = before.split('\n'), after.split('\n')
    assert len(before) == len(after)
    return {a: b for a, b in zip(before, after) if a != b}


class TestConfigToml:

    @pytest.mark.parametrize("values, changed", [
        # The comment stays, in its column.
        ({'start': '09:15'}, {'start = "08:00"                        # when the quiz opens':
                              'start = "09:15"                        # when the quiz opens'}),
        # A line that is turned off with a # is used again.
        ({'end': '13:00'}, {'# end = "12:00"                        # and when it closes':
                            'end = "13:00"                          # and when it closes'}),
        # A comment that no longer has room moves.
        ({'start': 'x' * 40}, {'start = "08:00"                        # when the quiz opens':
                               f'start = "{"x" * 40}"   # when the quiz opens'}),
        ({'room': 'Sal "B" #2 \\ å'}, {"room = 'A1'": 'room = "Sal \\"B\\" #2 \\\\ å"'}),
        ({'start': '08:00', 'room': 'A1', 'end': None}, {}),
    ])
    def test_only_the_settings_own_line_changes(self, tmp_path, values, changed):
        assert _differences(CONFIG, _change(tmp_path, CONFIG, values)) == changed

    def test_a_new_setting_goes_after_the_nearest_one_before_it(self, tmp_path):
        after = _change(tmp_path, CONFIG, {'students': '53'})
        assert after == CONFIG.replace('# end =', 'students = "53"   # how many students\n# end =')
        first = _change(tmp_path, '[exam]\n# Words.\nroom = "A1"\n', {'start': '08:00'})
        assert first == '[exam]\nstart = "08:00"\n# Words.\nroom = "A1"\n'

    def test_a_list_over_several_lines(self, tmp_path):
        assert _change(tmp_path, CONFIG, {'hosts': ['d.se']}) == CONFIG.replace(
            'hosts = ["a.se", "b.se",               # two of them\n         "c.se"]', 'hosts = ["d.se"]')

    def test_taking_a_setting_away(self, tmp_path):
        """Its comment says what the setting is for, so it stays for the next time."""
        assert _differences(CONFIG, _change(tmp_path, CONFIG, {'start': None})) == {
            'start = "08:00"                        # when the quiz opens':
            '# start = ""                           # when the quiz opens'}
        assert _change(tmp_path, CONFIG, {'room': None}) == CONFIG.replace("room = 'A1'\n", '')
        back = _change(tmp_path, _change(tmp_path, CONFIG, {'start': None}), {'start': '08:00'})
        assert back == CONFIG

    def test_other_values(self, tmp_path):
        after = _change(tmp_path, CONFIG, {'open': True, 'students': 53})
        assert 'open = true\n' in after and 'students = 53   # how many students\n' in after
        assert 'open = false\n' in _change(tmp_path, after, {'open': False})
        assert 'open = 1\n' in _change(tmp_path, after, {'open': 1})        # to Python, True == 1

    def test_a_section_that_is_turned_off(self, tmp_path):
        """As in the starter config.toml: a comment, with every setting in it a comment too."""
        text = 'course_id = 1\n\n# Exams.\n# [exam]\n# start = "08:00"   # opens\n#                   # the quiz\n# [seb]\n'
        assert _change(tmp_path, text, {'start': '09:00'}) == text.replace('# [exam]\n# start = "08:00"',
                                                                           '[exam]\nstart = "09:00"  ')

    @pytest.mark.parametrize("before, after", [
        ('course_id = 1\n', 'course_id = 1\n\n[exam]\nstart = "09:00"\n'),
        ('course_id = 1', 'course_id = 1\n\n[exam]\nstart = "09:00"\n'),
        ('[seb]\nstart = "1"\n\n\n', '[seb]\nstart = "1"\n\n[exam]\nstart = "09:00"\n'),
        ('', '[exam]\nstart = "09:00"\n'),
    ])
    def test_a_section_that_is_not_there(self, tmp_path, before, after):
        assert _change(tmp_path, before, {'start': '09:00'}) == after

    def test_nothing_to_take_away(self, tmp_path):
        assert _change(tmp_path, 'course_id = 1\n', {'start': None}) == 'course_id = 1\n'

    @pytest.mark.parametrize("text", ['exam = { start = "08:00" }\n', 'exam.start = "08:00"\n', 'exam = 1\n',
                                      '[exam]\n"st\\u0061rt" = "08:00"\n'])
    def test_a_way_of_writing_that_is_not_understood(self, tmp_path, text):
        with pytest.raises(CannotChange, match=re.escape('config.toml is written in a way that cannot be changed '
                                                         'from here. Open it, and write start = "09:00" under [exam]')):
            _change(tmp_path, text, {'start': '09:00'})
        assert (tmp_path / 'config.toml').read_text(encoding='utf-8') == text


class TestModuleYml:

    def _change(self, tmp_path, text, values):
        return _change(tmp_path, text, values, name='_module.yml')

    @pytest.mark.parametrize("values, changed", [
        ({'room': 'Sal 5'}, {'  room: ""                 # where the exam is':
                             '  room: "Sal 5"            # where the exam is'}),
        # Text without quotes stays that way, when it still means the same.
        ({'start': '09:30am'}, {'  start: 08:00am           # when it opens':
                                '  start: 09:30am           # when it opens'}),
        ({'start': '9'}, {'  start: 08:00am           # when it opens':
                          '  start: "9"               # when it opens'}),
        ({'start': 'no'}, {'  start: 08:00am           # when it opens':
                           '  start: "no"              # when it opens'}),
        ({'start': 'a: b # c'}, {'  start: 08:00am           # when it opens':
                                 '  start: "a: b # c"        # when it opens'}),
        ({'room': None}, {'  room: ""                 # where the exam is':
                          '  # room: ""               # where the exam is'}),
        ({'room': ''}, {}),
    ])
    def test_only_the_settings_own_line_changes(self, tmp_path, values, changed):
        assert _differences(MODULE, self._change(tmp_path, MODULE, values)) == changed

    def test_a_new_setting_goes_after_the_nearest_one_before_it(self, tmp_path):
        after = self._change(tmp_path, MODULE, {'students': '53'})
        assert after == MODULE.replace('  # For', '  students: "53"   # how many students\n  # For')
        assert self._change(tmp_path, 'exam:\n    kind: exam\n', {'room': 'A1'}) == (
            'exam:\n    room: "A1"   # where the exam is\n    kind: exam\n')

    def test_text_over_several_lines(self, tmp_path):
        text = 'exam:\n  room: |\n    A1\n\n    A2\n\n  kind: exam\n'
        assert self._change(tmp_path, text, {'room': 'B1'}) == 'exam:\n  room: B1\n\n  kind: exam\n'

    def test_a_setting_without_a_value(self, tmp_path):
        text = 'exam:\n  room:   # where\n  kind: exam\n'
        assert self._change(tmp_path, text, {'room': 'B1'}) == 'exam:\n  room: "B1"   # where\n  kind: exam\n'

    def test_a_comment_with_the_settings_name_first(self, tmp_path):
        """Words are not a setting that is turned off, though YAML would read them as one."""
        text = 'exam:\n  # room: ask the caretaker\n  # students: 12\n  kind: exam\n'
        after = self._change(tmp_path, text, {'room': 'B1', 'students': '53'})
        assert after == ('exam:\n  # room: ask the caretaker\n  students: "53"\n  room: "B1"   # where the exam is\n'
                         '  kind: exam\n')

    @pytest.mark.parametrize("text", ['exam: {kind: exam}\n', 'kind: exam\n', 'exam: exam\n', '- exam\n',
                                      'exam:\n  room: A1\n  room: A2\n', 'exam: &a\n  kind: exam\n'])
    def test_a_way_of_writing_that_is_not_understood(self, tmp_path, text):
        with pytest.raises(CannotChange, match='write room: "B1" under exam:'):
            self._change(tmp_path, text, {'room': 'B1'})
        assert (tmp_path / '_module.yml').read_text(encoding='utf-8') == text


class TestFrontmatter:
    QUIZ = ('---\n# time_limit: in seconds\ntitle: "Quiz"\ncanvas:\n  time_limit: 14400\n'
            '  unlock_at: "2026-12-23T09:00"\n  result_view:\n    time_limit: 1\n---\n\n'
            'canvas:\n  time_limit: 5\n\n---\n')
    KNOWN = {'time_limit': '', 'unlock_at': '', 'lock_at': ''}

    def _change(self, tmp_path, text, values):
        return _change(tmp_path, text, values, 'canvas', 'quiz.qmd', self.KNOWN)

    def test_only_the_frontmatter(self, tmp_path):
        after = self._change(tmp_path, self.QUIZ, {'time_limit': 5400, 'unlock_at': '2026-12-23T13:00'})
        assert _differences(self.QUIZ, after) == {
            '  time_limit: 14400': '  time_limit: 5400',
            '  unlock_at: "2026-12-23T09:00"': '  unlock_at: "2026-12-23T13:00"'}

    @pytest.mark.parametrize("text", ['canvas:\n  time_limit: 5\n', 'Hej.\n\n---\ncanvas:\n  time_limit: 5\n---\n',
                                      '---\ncanvas:\n  time_limit: 5\n', '---\ntitle: a\n---\n', ''])
    def test_a_file_without_the_section(self, tmp_path, text):
        with pytest.raises(CannotChange, match='quiz.qmd is written in a way'):
            self._change(tmp_path, text, {'time_limit': 60})


@pytest.mark.parametrize("name, text, says", [('config.toml', 'course_id = 1\nstart 08:00\n', '(at line 2'),
                                              ('_module.yml', 'exam:\n  room: "A1\n', 'line 2')])
def test_a_file_with_an_error(tmp_path, name, text, says):
    with pytest.raises(CannotChange) as e:
        _change(tmp_path, text, {'room': 'B1'}, name=name)
    assert str(e.value).startswith(f'{name} has an error in it') and says in str(e.value)


@pytest.mark.parametrize("name, text", [('config.toml', CONFIG), ('_module.yml', MODULE)])
def test_the_files_line_endings_stay(tmp_path, name, text):
    dos = text.replace('\n', '\r\n')
    values = {'room': 'Å 1', 'start': None, 'students': '53'}
    assert _change(tmp_path, dos, values, name=name) == _change(tmp_path, text, values, name=name).replace('\n', '\r\n')
