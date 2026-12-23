"""The download box for a sitting's ``.seb`` file, on a page outside the sitting (#68).

Students download the ``.seb`` file in an ordinary browser before SEB starts, so
the link must be on a page they can reach then: not in the sitting's own module.
``cqs exam seb`` puts a box with the link on the course's front page, or on the
page ``[exam] link_page`` in config.toml names, between two comment lines that
name the sitting. ``cqs exam link --remove`` takes it out again, and so does
``cqs exam close``, so no student starts SEB with a closed sitting's file. The sync
publishes both changes: it uploads the file with the page, and deletes it from
Canvas once nothing links it.

The link is a choice of its own: a teacher can send the file instead, or hand it
out on a USB stick (#79). ``cqs exam seb --no-link`` makes only the file, as the
Exams panel does, and ``cqs exam link`` puts the box there afterwards. With
``link_page = false`` no page can get one.
"""

import os

from handlers.content_utils import read_lines, write_lines

# A link the teacher puts on a page of their own.
LINK_TEXT = {'swedish': 'Ladda ned SEB-filen', 'english': 'Download the SEB file'}

TEXT = {
    'swedish': ("## {name} i Safe Exam Browser",
                "[Ladda ned SEB-filen]({link}) och lägg den på skrivbordet. Öppna den först när "
                "du är på plats vid tentan: då startar Safe Exam Browser och låser datorn."),
    'english': ("## {name} in Safe Exam Browser",
                "[Download the SEB file]({link}) and put it on your desktop. Do not open it until "
                "you are in the exam room: it starts Safe Exam Browser, which locks the computer."),
}


# The comment lines name the sitting by its folder, which stays the same while
# its name in Canvas may change.
def begin_line(key):
    return f"<!-- cqs exam seb: {key}. cqs exam close removes this box. -->"


def end_line(key):
    return f"<!-- /cqs exam seb: {key} -->"


def box_lines(language, key, title, link):
    """The box for the sitting in folder ``key``, called ``title`` in Canvas, as
    lines of a .qmd, its two comment lines included."""
    heading, body = TEXT.get(language, TEXT['english'])
    # Only on the page in Canvas: a study guide is also made into a PDF, where the
    # link would lead nowhere. On an ordinary page the outer div changes nothing.
    return [begin_line(key), "",
            ':::: {.content-visible when-format="html"}',
            "::: {.callout-important}",
            heading.format(name=title), "",
            body.format(link=link),
            ":::",
            "::::", "",
            end_line(key)]


def link_from(page_path, seb_path):
    """The link to ``seb_path`` as written in the page at ``page_path``."""
    return os.path.relpath(seb_path, os.path.dirname(page_path)).replace('\\', '/')


def _find(lines, key):
    """``(first, last)`` line index of the box for the sitting ``key``, or None."""
    begin, end = begin_line(key), end_line(key)
    for i, line in enumerate(lines):
        if line.strip() == begin:
            for j in range(i + 1, len(lines)):
                if lines[j].strip() == end:
                    return i, j
            return None
    return None


def has_box(path, key):
    try:
        lines, _ = read_lines(path)
    except (OSError, UnicodeDecodeError):
        return False
    return _find(lines, key) is not None


def put_box(path, key, box):
    """Put ``box`` into the page at ``path``: in place of the sitting's box if it
    has one, else at the top, right after the frontmatter.

    Returns 'added', 'updated' or 'unchanged'.
    """
    lines, nl = read_lines(path)
    found = _find(lines, key)
    if found:
        first, last = found
        if lines[first:last + 1] == box:
            return 'unchanged'
        lines[first:last + 1] = box
        write_lines(path, lines, nl)
        return 'updated'
    at = 0
    if lines and lines[0].strip() == '---':
        end = next((i for i in range(1, len(lines)) if lines[i].strip() in ('---', '...')), None)
        if end is not None:
            at = end + 1
    # A blank line before the box and one after it; the one before is the
    # page's own if it has one, so taking the box out restores the page.
    if at < len(lines) and not lines[at].strip():
        at += 1
    elif at:
        box = [""] + box
    lines[at:at] = box + [""]
    write_lines(path, lines, nl)
    return 'added'


def remove_box(path, key):
    """Take the sitting's box out of the page at ``path``. True if it had one."""
    try:
        lines, nl = read_lines(path)
    except (OSError, UnicodeDecodeError):
        return False
    found = _find(lines, key)
    if not found:
        return False
    first, last = found
    if last + 1 < len(lines) and not lines[last + 1].strip():
        last += 1
    del lines[first:last + 1]
    write_lines(path, lines, nl)
    return True


def synced_pages(root, layout):
    """The course-relative paths of every .qmd and .md file the sync includes."""
    included = [p for m in layout.modules for p in m.item_paths()] + list(layout.root_items)
    return [rel for rel in included if rel.lower().endswith(('.qmd', '.md'))]


def pages_linking(root, layout, seb_path):
    """The course-relative paths of synced pages that link the ``.seb`` file at
    ``seb_path``: with the box, or with a link the teacher wrote."""
    from handlers.exam_sitting import linked_files, same_path
    return [rel for rel in synced_pages(root, layout)
            if same_path(seb_path) in dict(linked_files(os.path.join(root, rel)))]


def link_page(root, layout, wanted):
    """``(course-relative path, how it was chosen)`` of the page the box goes on,
    or ``(None, why not)``.

    ``wanted`` is ``[exam] link_page``: a page's path, True for the course's front
    page (``canvas.front_page: true``), or False for no page at all.
    """
    from handlers.exam_sitting import canvas_meta
    if wanted is False:
        return None, "[exam] link_page is false in config.toml"
    pages = synced_pages(root, layout)
    if wanted is not True:
        wanted = wanted.strip().replace('\\', '/')
        hit = next((p for p in pages if p.lower() == wanted.lower()), None)
        if hit:
            return hit, "[exam] link_page"
        return None, (f"[exam] link_page is {wanted}, which is not a page the sync includes "
                      "(check the path, from the course folder, and _modules.yml)")
    for rel in pages:
        if canvas_meta(os.path.join(root, rel)).get('front_page') is True:
            return rel, "the course's front page"
    return None, ("the course has no front page (canvas.front_page: true) and config.toml no "
                  "[exam] link_page")


def pages_with_box(root, layout, key):
    """The course-relative paths of synced pages that hold the sitting's box."""
    return [rel for rel in synced_pages(root, layout) if has_box(os.path.join(root, rel), key)]
