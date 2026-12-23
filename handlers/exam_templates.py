"""The files ``cqs exam new`` writes for a sitting, in Swedish and English (#68).

The start and receipt pages follow the SEB process the design was worked out
with: students leave SEB through the receipt page, which opens only after the
quiz is submitted. It shows a control word; the student raises their hand and shows
it to the exam supervisor, who ticks them off as done, before quitting SEB.
"""

import json
import os
import re
import secrets

from handlers.exam_sitting import PEOPLE_KEYS, ExamBlock

FILE_NAMES = {
    'swedish': ('seb_start.qmd', 'tentaquiz.qmd', 'kvitto.qmd'),
    'english': ('seb_start.qmd', 'exam_quiz.qmd', 'receipt.qmd'),
}

# SEB's home button, drawn as SEB for Windows draws it (Images/Home.xaml, under the
# MPL-2.0, see LICENSE): a triangle pointing left against a bar, |◀. cqs exam new
# copies it into the sitting folder, and the start page and the quiz's instructions
# show it, so students know which button takes them back to the start page.
HOME_ICON = 'seb_home_button.png'
HOME_ICON_SOURCE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'assets', HOME_ICON)
_ICON_STYLE = 'height:1.4em;vertical-align:middle'
_ICON_MD = f'![|◀]({HOME_ICON}){{style="{_ICON_STYLE}"}}'
_ICON_HTML = f'<img src="{HOME_ICON}" alt="|◀" style="{_ICON_STYLE}">'

# Control words for the receipt page: short, plain, unlike each other. A
# number is added, so two sittings rarely share one.
_WORDS = {
    'swedish': (
        'ANKA', 'BJÖRK', 'EKORRE', 'FALK', 'GRAN', 'HAVSÖRN', 'IGELKOTT', 'JÄRV', 'KORP',
        'LODJUR', 'MÅS', 'NÄKTERGAL', 'ORRE', 'PILFINK', 'RÅDJUR', 'SÄL', 'TRANA', 'UGGLA',
        'VARG', 'ÄLG', 'BÄVER', 'DUVA', 'FASAN', 'GÖK', 'HARE', 'KRÅKA', 'LÄRKA', 'MURKLA',
        'NÄSSLA', 'ORMBUNKE', 'PION', 'SALVIA', 'TALL', 'VIDE', 'ASP', 'LIND', 'LÖNN', 'ALM',
        'HASSEL', 'TIMJAN', 'LAVENDEL', 'KANTARELL', 'BLÅBÄR', 'LINGON', 'HJORTRON',
    ),
    'english': (
        'OTTER', 'FALCON', 'BIRCH', 'MAPLE', 'HERON', 'BADGER', 'LYNX', 'RAVEN', 'WILLOW',
        'CEDAR', 'PLOVER', 'BEAVER', 'MARTEN', 'SPRUCE', 'THISTLE', 'CLOVER', 'HAZEL', 'LARCH',
        'ROWAN', 'SPARROW', 'WREN', 'ROBIN', 'MAGPIE', 'PUFFIN', 'ORCHID', 'FERN', 'ASPEN',
        'ALDER', 'JUNIPER', 'SAGE', 'THYME', 'BASIL', 'QUAIL', 'EGRET', 'IBIS', 'CONDOR',
        'GECKO', 'WALRUS', 'BISON', 'MOOSE',
    ),
}


def control_word(language):
    return f"{secrets.choice(_WORDS[language])} {secrets.randbelow(90) + 10}"


# Words for the access code, from mechanical engineering (#80). Students type the code,
# some on a foreign keyboard, so only the letters a to z, and no two words that are easily
# mixed up. None that would be a bad omen in an exam room, such as "brott" or "stress".
_CODE_WORDS = {
    'swedish': (
        'axel', 'balk', 'borr', 'bricka', 'brons', 'bult', 'cylinder', 'densitet', 'drev',
        'effekt', 'energi', 'fackverk', 'friktion', 'gjutform', 'hydraulik', 'hylsa', 'impuls',
        'kedja', 'kolv', 'konsol', 'koppling', 'kraft', 'kugghjul', 'kullager', 'legering',
        'moment', 'motor', 'mutter', 'packning', 'propeller', 'pump', 'remskiva', 'resonans',
        'ritning', 'skruv', 'spak', 'spindel', 'svarv', 'svets', 'talja', 'titan', 'tolerans',
        'torsion', 'turbin', 'ventil', 'verktyg', 'vevstake', 'vibration', 'vinsch',
    ),
    'english': (
        'alloy', 'beam', 'bearing', 'bolt', 'bracket', 'bronze', 'chain', 'clutch', 'coupling',
        'crank', 'cylinder', 'density', 'drill', 'energy', 'flange', 'friction', 'gasket',
        'gear', 'hinge', 'impulse', 'lathe', 'lever', 'momentum', 'motor', 'nozzle', 'piston',
        'propeller', 'pulley', 'pump', 'resonance', 'rivet', 'shaft', 'spindle', 'spring',
        'sprocket', 'titanium', 'tolerance', 'torque', 'torsion', 'truss', 'turbine', 'valve',
        'washer', 'weld', 'winch',
    ),
}


def access_code(language, unlike=None):
    """The code that opens the quiz, such as ``kugghjul-moment-538``: easy to read out, to
    write on a board and to type, and not to be mistaken for the control word (#80).

    No word from ``unlike``, the code of the sitting this one is copied from: students
    know that one.
    """
    known = str(unlike).split('-')
    words = [w for w in _CODE_WORDS[language] if w not in known]
    first, second = secrets.SystemRandom().sample(words, 2)
    return f"{first}-{second}-{secrets.randbelow(900) + 100}"


# Written after the code in the quiz's frontmatter, where a teacher who wants an exam
# without one would edit it.
ACCESS_CODE_NOTE = {
    'swedish': 'tentavakten ger ut koden. Tenta utan kod: skriv "" här, för om raden tas '
               'bort har Canvas kvar koden',
    'english': 'the exam supervisor gives it out. For an exam without a code write "" here: '
               'if the line is deleted, Canvas keeps the code',
}


def quit_password(language, unlike=''):
    """The password that closes SEB in an emergency, such as ``kolv42``: the exam
    supervisor types it on a student's computer, so it is short and easy to spell.

    No word from ``unlike``, the sitting's access code, which stands on the board.
    """
    known = str(unlike).split('-')
    words = [w for w in _CODE_WORDS[language] if len(w) <= 6 and w not in known]
    return f"{secrets.choice(words)}{secrets.randbelow(90) + 10}"


def quit_token():
    """Ten random lowercase letters and digits: this sitting's quit URL."""
    alphabet = 'abcdefghijkmnpqrstuvwxyz23456789'
    return ''.join(secrets.choice(alphabet) for _ in range(10))


_BOX = ('{style="font-size: 2.5em; font-weight: bold; text-align: center; '
        'letter-spacing: 0.1em; border: 3px solid #003865; padding: 0.4em; margin: 1em 0;"}')


def start_page(language, name, quiz, receipt):
    if language == 'swedish':
        return f"""---
title: "SEB-start: {name}"
# SEB:s startsida: SEB öppnar den först. Den är modulens första objekt, och
# ordningskravet låser aldrig det första objektet.
lang: sv
canvas:
  type: page
  published: false
---

Du är i Safe Exam Browser. Härifrån når du bara tentan och sidan för inlämnad tenta.

## 1. Öppna tentan

1. Vänta tills tentavakten säger att tentan börjar. Öppna sedan [tentan]({quiz}).
2. Frågar Canvas efter en kod: skriv koden som tentavakten ger dig, precis som den är
   skriven, och tryck på *Lämna in*. Den knappen skickar bara koden och öppnar tentan.
   Den lämnar inte in tentan.
3. När du är klar: lämna in tentan och bekräfta.

## 2. Jag har lämnat in

1. Tryck på knappen {_ICON_MD} längst upp till vänster i SEB. Då kommer du tillbaka hit.
2. Öppna [Jag har lämnat in]({receipt}). Säger Canvas att sidan är låst: vänta en halv
   minut och ladda om sidan.
3. Sidan visar ett kontrollord. Räck upp handen och visa kontrollordet för tentavakten.
   Vakten prickar då av på sin lista att du är klar. Du får gå när vakten har sett ordet.

## Om något krånglar

Räck upp handen. Starta inte om datorn på egen hand: efter en omstart måste du logga in
igen.
"""
    return f"""---
title: "SEB start: {name}"
# SEB's start page: SEB opens it first. It is the module's first item, and
# sequential order never locks the first item.
lang: en
canvas:
  type: page
  published: false
---

You are in Safe Exam Browser. From here you can reach only the exam and the page for a
submitted exam.

## 1. Open the exam

1. Wait until the exam supervisor says the exam has started. Then open [the exam]({quiz}).
2. If Canvas asks for a code, type the code the exam supervisor gives you, exactly as it
   is written, and press *Submit*. That button only sends the code and opens the exam. It
   does not submit the exam.
3. When you are done, submit the exam and confirm.

## 2. I have submitted

1. Press the {_ICON_MD} button at the top left of SEB. That brings you back here.
2. Open [I have submitted]({receipt}). If Canvas says the page is locked, wait half a
   minute and reload the page.
3. The page shows a control word. Raise your hand and show the control word to the exam
   supervisor, who then ticks you off on their list as done. You may leave once the
   supervisor has seen the word.

## If something goes wrong

Raise your hand. Do not restart the computer yourself: after a restart you must log in
again.
"""


_WORD_BOX_RE = re.compile(r'^:::+[ \t]*\{style=[^\n]*\}[ \t]*\n\s*(\S[^\n]*?)[ \t]*\n\s*:::', re.M)


def read_control_word(text):
    """The control word on a receipt page written by ``receipt_page``, or None."""
    m = _WORD_BOX_RE.search(text)
    return m.group(1) if m else None


def receipt_page(language, name, word):
    if language == 'swedish':
        return f"""---
title: "Inlämnad: {name}"
# Kvittosidan. Den ligger efter quizet, och ordningskravet håller den låst tills quizet
# är inlämnat. Synken skriver seb:quit som det här tillfällets egen avslutslänk.
# Kontrollordet är nytt för varje tillfälle; tentavakten har det på sin lista.
lang: sv
canvas:
  type: page
  published: false
---

## Tentan är inlämnad

Ditt kontrollord:

::: {_BOX}
{word}
:::

Räck upp handen och visa kontrollordet för tentavakten. Vakten prickar då av på sin lista
att du är klar. Stäng inte SEB förrän vakten har sett ordet.

När vakten har sett ordet: [Avsluta SEB](seb:quit). SEB frågar om du vill avsluta. Svara
*Ja*.
"""
    return f"""---
title: "Submitted: {name}"
# The receipt page. It comes after the quiz, and sequential order keeps it locked
# until the quiz is submitted. The sync writes seb:quit as this sitting's own quit link.
# The control word is new for every sitting; the exam supervisor has it on their list.
lang: en
canvas:
  type: page
  published: false
---

## Your exam is submitted

Your control word:

::: {_BOX}
{word}
:::

Raise your hand and show the control word to the exam supervisor, who then ticks you off on
their list as done. Do not close SEB until the supervisor has seen the word.

Once the supervisor has seen the word: [Quit SEB](seb:quit). SEB asks whether you want to
quit. Answer *Yes*.
"""


# The quiz's instructions, which New Quizzes shows before the student starts:
# how to reach the receipt page once the quiz is submitted. The sync uploads the
# icon they show, as it does the images on a page.
QUIZ_INSTRUCTIONS = {
    'swedish': (f"<p><strong>När du har lämnat in:</strong> tryck på knappen {_ICON_HTML} längst "
                "upp till vänster i SEB. Då kommer du tillbaka till startsidan. Öppna <em>Jag har "
                "lämnat in</em> där. Sidan visar ett kontrollord. Räck upp handen och visa det "
                "för tentavakten.</p>"),
    'english': (f"<p><strong>When you have submitted:</strong> press the {_ICON_HTML} button at "
                "the top left of SEB. That takes you back to the start page. Open <em>I have "
                "submitted</em> there. The page shows a control word. Raise your hand and show it to "
                "the exam supervisor.</p>"),
}


QUIZ_HEADER = {
    'swedish': """# Tentaquizet. Frågorna skrivs under frontmatter, en per block, till exempel:
#
#   :::: {.question name="Fråga 1" points_possible="1"}
#   Frågetexten.
#
#   - [x] Rätt svar
#   - [ ] Fel svar
#   ::::
#
# time_limit är i sekunder. Se användarguiden, "New Quizzes".
""",
    'english': """# The exam quiz. Write the questions below the frontmatter, one per block, e.g.:
#
#   :::: {.question name="Question 1" points_possible="1"}
#   The question.
#
#   - [x] Right answer
#   - [ ] Wrong answer
#   ::::
#
# time_limit is in seconds. See the user guide, "New Quizzes".
""",
}


NO_EXTENDED_TIME = {'swedish': 'Ingen student har förlängd skrivtid.',
                    'english': 'No student has extended writing time.'}


def cover_settings(language, earlier=None):
    """The lines of the exam: block that are for the cover sheet, without their indent. The credits
    and the points are the same as in ``earlier``, the exam: block of the exam that is copied. Not every
    cover sheet asks for the other grades, so they have a line only when that exam had them."""
    points = (earlier or ExamBlock()).cover
    return [f'credits: {json.dumps(points["credits"], ensure_ascii=False)}                '
            '# on the cover sheet, such as 4 hp; empty: those of the whole course',
            '# For the cover sheet, which has a dotted line for each one that is empty:',
            'room: ""                   # where the exam is',
            'students: ""               # how many students',
            f'extended_time: ""          # who has it, or "{NO_EXTENDED_TIME[language]}"',
            f'pass_points: "{points["pass_points"]}"            # points needed to pass',
            *(f'{name}: "{points[name]}"              # points needed for grade {name[-1]}'
              for name in ('grade_4', 'grade_5') if points[name])]


def people_settings(earlier=None):
    """The lines of the exam: block with this exam's own examiner and contact person, the same as
    in ``earlier``, without their indent."""
    own = earlier or ExamBlock()
    examiner, contact, phone = (json.dumps(getattr(own, name), ensure_ascii=False) for name in PEOPLE_KEYS)
    return ['# When these are empty, the ones under [exam] in config.toml are used:',
            f'examiner: {examiner}',
            f'contact: {contact}                # whom the exam supervisor calls',
            f'contact_phone: {phone}          # their phone number, in quotes']


def module_settings(language, kind, token, password, seb_file, computers='both', earlier=None):
    """The _module.yml of a new sitting. ``earlier`` is the exam: block of the one it is copied from."""
    earlier = earlier or ExamBlock()
    allow = '[' + ', '.join(f'"{a}"' for a in earlier.also_allow) + ']'
    to_fill_in = '\n'.join(f'  {line}' for line in (*cover_settings(language, earlier),
                                                    *people_settings(earlier)))
    return f"""# An exam sitting under Safe Exam Browser. See the user guide, "Exam sittings".
# Students go through the module in order: the start page, the quiz, and the receipt
# page, which stays locked until the quiz is submitted.
require_sequential_progress: true
exam:
  kind: {kind}
  quit_token: {token}           # makes this sitting's quit URL; leave it as it is
  quit_password: {password}            # closes SEB in an emergency; only for the exam supervisor
  seb_file: "{seb_file}"
  also_allow: {allow}              # more pages SEB may open, e.g. a formula sheet
  computers: {computers}            # own, loan or both: what the students write on, for the guides
{to_fill_in}
  state: open
"""
