from abc import ABC, abstractmethod
import os
import subprocess
import re
import time
import html as html_lib
import urllib.parse
from handlers.content_utils import safe_delete_file, safe_delete_dir
from handlers.render_workspace import render_dir, real_text
from handlers.config import load_config
from handlers.log import logger
from handlers.table_styles import inline_table_styles, load_table_settings

def _url_key(url):
    """An external URL as Canvas stores it, for comparing.

    Canvas adds ``http://`` to a URL written without a scheme
    (``mechanics.ju.se`` is saved as ``http://mechanics.ju.se``). Scheme and
    host are case-insensitive, and a bare trailing slash means nothing.
    """
    url = (url or '').strip()
    if not url:
        return ''
    if not re.match(r'^[A-Za-z][A-Za-z0-9+.-]*://', url):
        url = 'http://' + url
    parts = urllib.parse.urlsplit(url)
    path = parts.path.rstrip('/')
    return urllib.parse.urlunsplit(
        (parts.scheme.lower(), parts.netloc.lower(), path, parts.query, parts.fragment))


def same_external_url(canvas_url, local_url):
    """True if the module item's URL is the file's ``canvas.url``."""
    a, b = _url_key(canvas_url), _url_key(local_url)
    return bool(a) and a == b


# Default callout styles (used when no branding.css defines them)
_DEFAULT_CALLOUT_STYLES = {
    'callout-tip':       {'border': '#198754', 'bg': '#d1e7dd', 'icon': '\U0001f4a1'},
    'callout-important': {'border': '#dc3545', 'bg': '#f8d7da', 'icon': '\u2757'},
    'callout-warning':   {'border': '#ffc107', 'bg': '#fff3cd', 'icon': '\u26a0\ufe0f'},
    'callout-note':      {'border': '#0d6efd', 'bg': '#cfe2ff', 'icon': '\U0001f4dd'},
    'callout-caution':   {'border': '#fd7e14', 'bg': '#ffe5d0', 'icon': '\U0001f536'},
}

_callout_cache = {}

# Quarto prints one of these per cross-reference it cannot resolve, renders the
# reference as literal "?@fig-x" text, and still exits 0. Without reading stderr
# the broken reference goes straight to Canvas.
_CROSSREF_WARNING_RE = re.compile(r'Unable to resolve crossref @(\S+)')
# The same thing seen from the rendered body: what a student would read.
_CROSSREF_UNRESOLVED_RE = re.compile(r'\?@([\w:-]*\w)')

def _load_callout_styles(content_root):
    """Parse callout styles from branding.css, with defaults as fallback."""
    if content_root in _callout_cache:
        return _callout_cache[content_root]

    styles = dict(_DEFAULT_CALLOUT_STYLES)

    cfg = load_config(content_root)
    css_path = cfg.get('branding', {}).get('css', '')
    if css_path:
        if not os.path.isabs(css_path):
            css_path = os.path.join(content_root, css_path)
        if os.path.exists(css_path):
            with open(css_path, 'r', encoding='utf-8') as f:
                css = f.read()
            for cls in list(styles.keys()):
                m = re.search(
                    r'\.' + cls + r'\s*\{([^}]+)\}', css
                )
                if m:
                    block = m.group(1)
                    border = re.search(r'border-color:\s*(#[0-9a-fA-F]{3,8})', block)
                    bg = re.search(r'background-color:\s*(#[0-9a-fA-F]{3,8})', block)
                    icon = re.search(r'--callout-icon:\s*"([^"]+)"', block)
                    if border:
                        styles[cls]['border'] = border.group(1)
                    if bg:
                        styles[cls]['bg'] = bg.group(1)
                    if icon:
                        # Decode Unicode escapes like \U0001f4a1 or \2757
                        styles[cls]['icon'] = icon.group(1).encode().decode('unicode_escape')

    _callout_cache[content_root] = styles
    return styles

class BaseHandler(ABC):
    """
    Abstract base class for all synchronization handlers.
    """

    @abstractmethod
    def can_handle(self, file_path: str) -> bool:
        pass

    @abstractmethod
    def sync(self, file_path: str, course, module=None, canvas_obj=None, content_root=None):
        pass

    def add_to_module(self, module, item_dict, indent=0):
        """
        Helper to add or update an item in a module with indentation support.

        Args:
            module: The canvasapi.Module object.
            item_dict: Dictionary containing 'type', 'content_id' (or 'page_url'), 'title', and 'published'.
            indent: Integer (0-5) for indentation level.
        """
        title = item_dict.get('title')
        item_type = item_dict.get('type')
        content_id = item_dict.get('content_id')
        page_url = item_dict.get('page_url')
        external_url = item_dict.get('external_url')
        new_tab = item_dict.get('new_tab', False)
        published = item_dict.get('published') # Optional, might be None
        # Applied only when the item is created. For files with no frontmatter
        # (PDF, ZIP), whose state is then the Course Board's to change.
        initial_published = item_dict.get('initial_published')

        # Recorded for subheaders and external links (#46): with it, a renamed
        # subheader or a link given a new URL is the same item, not a new one.
        known_item_id = item_dict.get('module_item_id')

        # Validate indent
        indent = max(0, min(5, int(indent)))

        items = list(module.get_module_items())

        existing_item = None
        if known_item_id is not None:
            existing_item = next((i for i in items if i.type == item_type
                                  and str(i.id) == str(known_item_id)), None)
        for item in ([] if existing_item else items):
            if item.type != item_type:
                continue

            # Match Logic
            match = False
            if item_type == 'Page' and item.page_url == page_url:
                match = True
            elif item_type == 'SubHeader' and item.title == title:
                match = True
            elif item_type in ['Assignment', 'Quiz', 'File']:
                try:
                    if int(item.content_id) == int(content_id):
                        match = True
                except (ValueError, TypeError):
                    if str(item.content_id) == str(content_id):
                        match = True
            elif (item_type == 'ExternalUrl'
                  and same_external_url(getattr(item, 'external_url', None), external_url)):
                match = True

            if match:
                existing_item = item
                break
        if existing_item:
            logger.debug("    Module item found: %s", title)
            updates = {}

            # Check Title
            if existing_item.title != title:
                logger.debug("      Updating title: %s -> %s", existing_item.title, title)
                updates['title'] = title

            # Check Indent
            if existing_item.indent != indent:
                logger.debug("      Updating indent: %s -> %s", existing_item.indent, indent)
                updates['indent'] = indent

            # An external link's target and new-tab setting. Matched by its
            # recorded id, the URL may have changed in the file.
            if item_type == 'ExternalUrl':
                if external_url and not same_external_url(
                        getattr(existing_item, 'external_url', None), external_url):
                    logger.debug("      Updating URL: %s", external_url)
                    updates['external_url'] = external_url
                if (new_tab is not None
                        and bool(getattr(existing_item, 'new_tab', False)) != bool(new_tab)):
                    updates['new_tab'] = bool(new_tab)

            # Check Published (If provided)
            # Note: SubHeaders rely on this heavily.
            if published is not None and getattr(existing_item, 'published', None) != published:
                logger.info("    %s: %s", 'Published' if published else 'Unpublished', title)
                updates['published'] = published

            if updates:
                existing_item.edit(module_item=updates)
            return existing_item
        else:
            logger.info("    [green]Adding to module:[/green] %s", module.name)
            payload = {
                'type': item_type,
                'title': title,
                'indent': indent
            }
            if content_id:
                payload['content_id'] = content_id
            if page_url:
                payload['page_url'] = page_url
            if external_url:
                payload['external_url'] = external_url
            if new_tab:
                payload['new_tab'] = True
            # Note: Canvas API ignores 'published' during create, so we don't include it here

            new_item = module.create_module_item(module_item=payload)

            # Canvas API ignores 'published' during creation, so we must update it separately
            if published is None:
                published = initial_published
            if published is not None:
                logger.debug("      Setting published: %s", published)
                new_item.edit(module_item={'published': published})
            return new_item

    def sync_module_only_item(self, file_path, content_root, module, kind, item_dict, indent=0):
        """Add or update a subheader or external link, and record it in the sync map.

        These exist only as module items, so the record holds the module item
        id, which the next sync follows (``save_module_item_record``).
        """
        from handlers.content_utils import mapped_module_item_id, save_module_item_record
        from handlers.fingerprint import source_fingerprint
        known = mapped_module_item_id(content_root, file_path)
        item = self.add_to_module(module, {**item_dict, 'module_item_id': known}, indent=indent)
        if item is not None and content_root and getattr(item, 'id', None) is not None:
            save_module_item_record(content_root, file_path, item.id, kind,
                                    source_fingerprint(file_path, content_root))
        return item

    def _cleanup(self, qmd_path, html_path, files_dir):
        """Clean up temporary files from Quarto render."""
        if qmd_path:
            safe_delete_file(qmd_path)
        if html_path:
            safe_delete_file(html_path)
        if files_dir:
            safe_delete_dir(files_dir)

    def render_quarto_pdf(self, processed_content, base_path, filename, content_root=None):
        """
        Renders a processed QMD document to PDF via Quarto.
        Returns the path to the rendered PDF file, or None on failure.
        The caller is responsible for deleting the PDF after use.

        The render runs in the course mirror (see render_workspace), so the
        returned PDF lives there. Call this inside ``render_workspace`` when
        the PDF is used after the call returns; outside one the mirror, and
        the PDF with it, is gone again.
        """
        with render_dir(base_path, content_root) as work_dir:
            return self._render_pdf_in(processed_content, work_dir, base_path, filename)

    def _render_pdf_in(self, processed_content, work_dir, base_path, filename):
        temp_qmd = os.path.join(work_dir, f"tmp-pdf-{filename}")
        temp_stem = os.path.splitext(f"tmp-pdf-{filename}")[0]
        temp_files_dir = os.path.join(work_dir, f"{temp_stem}_files")
        temp_pdf = os.path.join(work_dir, f"{temp_stem}.pdf")

        started = time.time()
        try:
            with open(temp_qmd, 'w', encoding='utf-8') as f:
                f.write(processed_content)

            cmd = ["quarto", "render", temp_qmd, "--to", "pdf"]
            subprocess.run(cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

            if not os.path.exists(temp_pdf):
                logger.error("    Expected PDF output from Quarto render but file not found")
                self._cleanup(temp_qmd, None, temp_files_dir)
                return None

            # Clean up temp QMD and auxiliary files, but keep the PDF
            self._cleanup(temp_qmd, None, temp_files_dir)
            return temp_pdf

        except subprocess.CalledProcessError as e:
            stderr_text = e.stderr.decode('utf-8', errors='replace') if e.stderr else ''
            stderr_text = real_text(stderr_text, work_dir, base_path)
            # Quarto exits non-zero when only its cleanup fails (a folder held
            # open by Dropbox, os error 32), after the PDF is written. A PDF
            # from this render is good: keep it.
            if self._fresh_file(temp_pdf, started):
                tail = ' | '.join(stderr_text.strip().splitlines()[-3:])
                logger.warning("    [yellow]Quarto reported an error after writing the PDF; "
                               "using the PDF.[/yellow] %s", tail)
                self._cleanup(temp_qmd, None, temp_files_dir)
                return temp_pdf
            if 'no such file' in stderr_text.lower() and ('latex' in stderr_text.lower() or 'tinytex' in stderr_text.lower()):
                logger.error("    PDF render failed: LaTeX not found. Install with: quarto install tinytex")
            else:
                logger.error("    PDF render failed: %s", stderr_text or e)
            self._cleanup(temp_qmd, None, temp_files_dir)
            return None
        except Exception as e:
            logger.error("    PDF render failed: %s", real_text(str(e), work_dir, base_path))
            self._cleanup(temp_qmd, None, temp_files_dir)
            return None

    @staticmethod
    def _fresh_file(path, since):
        """True if ``path`` exists and was written at or after ``since``."""
        try:
            # One second of slack for file systems with coarse timestamps.
            return os.path.getsize(path) > 0 and os.path.getmtime(path) >= since - 1
        except OSError:
            return False

    def render_quarto_document(self, processed_content, base_path, filename, content_root=None):
        """
        Renders a processed QMD document to HTML via Quarto.
        Extracts the <main> content block and cleans up temp files.
        """
        with render_dir(base_path, content_root) as work_dir:
            return self._render_html_in(processed_content, work_dir, base_path, filename, content_root)

    def _render_html_in(self, processed_content, work_dir, base_path, filename, content_root):
        temp_qmd = os.path.join(work_dir, f"tmp-html-{filename}")
        temp_stem = os.path.splitext(f"tmp-html-{filename}")[0]
        temp_files_dir = os.path.join(work_dir, f"{temp_stem}_files")
        temp_html = None

        try:
            with open(temp_qmd, 'w', encoding='utf-8') as f:
                f.write(processed_content)

            cmd = ["quarto", "render", temp_qmd, "--to", "html"]
            result = subprocess.run(cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            stderr_text = result.stderr.decode('utf-8', errors='replace') if result.stderr else ''
            for line in stderr_text.splitlines():
                if 'WARNING' in line:
                    logger.debug("    quarto: %s", real_text(line.strip(), work_dir, base_path))

            temp_html = temp_qmd.replace('.qmd', '.html')

            if not os.path.exists(temp_html):
                 logger.error("    Expected HTML output from Quarto render but file not found")
                 self._cleanup(temp_qmd, None, temp_files_dir)
                 return None

            with open(temp_html, 'r', encoding='utf-8') as f:
                full_html = f.read()

            # Extract Content
            main_match = re.search(r'<main[^>]*id="quarto-document-content"[^>]*>(.*?)</main>', full_html, re.DOTALL)

            if main_match:
                html_body = main_match.group(1)
                html_body = re.sub(r'<header[^>]*id="title-block-header"[^>]*>.*?</header>', '', html_body, flags=re.DOTALL)
            else:
                html_body = full_html
                html_body = re.sub(r'<header[^>]*id="title-block-header"[^>]*>.*?</header>', '', html_body, flags=re.DOTALL)

            unresolved = self._unresolved_crossrefs(stderr_text, html_body)
            if unresolved:
                shown = ', '.join('@' + label for label in unresolved)
                strict = bool(load_config(content_root).get('strict_crossrefs')) if content_root else False
                if strict:
                    logger.error(
                        "    [red]Unresolved cross-reference(s):[/red] %s - not uploaded "
                        "(strict_crossrefs is on in config.toml)", shown)
                    self._cleanup(temp_qmd, temp_html, temp_files_dir)
                    return None
                logger.warning(
                    "    [yellow]Unresolved cross-reference(s):[/yellow] %s - students will "
                    "see '?@...' in Canvas. Usually a label typo, or an image with {#fig-...} "
                    "that is not alone between blank lines. Set strict_crossrefs = true in "
                    "config.toml to block the upload instead.", shown)

            # Inline styles for Canvas compatibility
            callout_styles = _load_callout_styles(content_root) if content_root else _DEFAULT_CALLOUT_STYLES
            html_body = self._inline_callout_styles(html_body, callout_styles)
            html_body = self._inline_figure_alignment(html_body)
            html_body = self._inline_syntax_highlighting(html_body)
            html_body = self._inline_math(html_body)
            table_settings = load_table_settings(content_root, warn=True) if content_root else None
            html_body = inline_table_styles(html_body, table_settings)

            # Cleanup
            self._cleanup(temp_qmd, temp_html, temp_files_dir)
            return html_body

        except subprocess.CalledProcessError as e:
            stderr_text = e.stderr.decode('utf-8', errors='replace') if e.stderr else ''
            logger.error("    Quarto render failed: %s",
                         real_text(stderr_text, work_dir, base_path) or e)
            self._cleanup(temp_qmd, None, temp_files_dir)
            return None
        except Exception as e:
            logger.error("    Quarto render failed: %s", real_text(str(e), work_dir, base_path))
            self._cleanup(temp_qmd, None, temp_files_dir)
            return None

    @staticmethod
    def _unresolved_crossrefs(stderr_text, html_body):
        """Labels Quarto could not resolve, in the order it reported them.

        Quarto's stderr warning is the primary source; the rendered body is
        scanned as well so nothing slips through if the wording changes."""
        labels = _CROSSREF_WARNING_RE.findall(stderr_text or '')
        for label in _CROSSREF_UNRESOLVED_RE.findall(html_body or ''):
            if label not in labels:
                labels.append(label)
        return labels

    @staticmethod
    def _inline_callout_styles(html, callout_styles):
        """Replace Quarto callout divs with inline-styled HTML for Canvas."""
        for cls, style in callout_styles.items():
            pattern = (
                r'<div class="callout callout-style-default ' + cls + r' callout-titled">\s*'
                r'<div class="callout-header d-flex align-content-center">\s*'
                r'<div class="callout-icon-container">\s*<i class="callout-icon"></i>\s*</div>\s*'
                r'<div class="callout-title-container flex-fill">\s*(.*?)\s*</div>\s*'
                r'</div>\s*'
                r'<div class="callout-body-container callout-body">\s*(.*?)\s*</div>\s*'
                r'</div>'
            )

            def make_replacement(match, s=style):
                title = match.group(1)
                body = match.group(2)
                # Quarto injects <span class="screen-reader-only">Note</span> before
                # the custom title for accessibility — strip it so it doesn't render
                # as visible text in Canvas where Quarto's CSS is absent.
                title = re.sub(r'<span[^>]*class="screen-reader-only"[^>]*>.*?</span>', '', title, flags=re.DOTALL).strip()
                return (
                    f'<div style="border-left: 4px solid {s["border"]}; '
                    f'background-color: {s["bg"]}; '
                    f'padding: 12px 16px; margin: 16px 0; border-radius: 4px;">'
                    f'<p style="margin: 0 0 8px 0; font-weight: bold;">'
                    f'{s["icon"]} {title}</p>'
                    f'{body}'
                    f'</div>'
                )

            html = re.sub(pattern, make_replacement, html, flags=re.DOTALL)

        return html

    @staticmethod
    def _inline_figure_alignment(html):
        """Inline text-align onto Quarto's fig-align figures so centering
        survives on Canvas where Quarto's stylesheet is absent.

        Canvas's HTML sanitizer is unpredictable about which wrapper
        elements/attributes survive, so we style every level — the wrapper
        div, the figure, the <p> around the img, and the figcaption."""
        for cls, align in (
            ('quarto-figure-center', 'center'),
            ('quarto-figure-left', 'left'),
            ('quarto-figure-right', 'right'),
        ):
            wrapper_pattern = (
                r'<div class="quarto-figure ' + re.escape(cls) + r'">\s*'
                r'<figure class="figure">(.*?)</figure>\s*'
                r'</div>'
            )

            def style_inner(inner, a=align):
                inner = re.sub(
                    r'<p>(\s*<img)',
                    f'<p style="text-align: {a};">\\1',
                    inner,
                )
                inner = inner.replace(
                    '<figcaption>',
                    f'<figcaption style="text-align: {a};">',
                )
                return inner

            html = re.sub(
                wrapper_pattern,
                lambda m, a=align: (
                    f'<div style="text-align: {a};">'
                    f'<figure class="figure" style="text-align: {a};">'
                    f'{style_inner(m.group(1), a)}'
                    f'</figure>'
                    f'</div>'
                ),
                html,
                flags=re.DOTALL,
            )
        return html

    @staticmethod
    def _inline_math(html):
        """Convert Quarto's MathJax spans into Canvas equation images.

        Quarto renders LaTeX as ``<span class="math inline">\\(..\\)</span>`` and
        ``<span class="math display">\\[..\\]</span>`` plus a MathJax ``<head>``
        script. Since we only ship the ``<main>`` body to Canvas (no scripts),
        those delimiters would display as raw text. Canvas instead renders LaTeX
        natively via ``/equation_images/<double-url-encoded latex>`` (the same
        format import_from_canvas.py decodes), so we emit that here.
        """
        def equation_img(latex, display):
            # Quarto puts the LaTeX as HTML text, so unescape entities (&amp; etc.)
            latex = html_lib.unescape(latex).strip()
            # Whitespace is insignificant in math; collapse it to keep URLs clean.
            latex = re.sub(r'\s+', ' ', latex)
            if not latex:
                return ''
            # Canvas double-url-encodes the LaTeX in the image path.
            encoded = urllib.parse.quote(urllib.parse.quote(latex, safe=''), safe='')
            attr = html_lib.escape(latex, quote=True)
            img = (
                f'<img class="equation_image" title="{attr}" '
                f'src="/equation_images/{encoded}" alt="LaTeX: {attr}" '
                f'data-equation-content="{attr}" />'
            )
            if display:
                return f'<p style="text-align: center;">{img}</p>'
            return img

        def display_repl(match):
            inner = match.group(1).strip()
            inner = re.sub(r'^\\\[', '', inner)
            inner = re.sub(r'\\\]$', '', inner)
            return equation_img(inner, display=True)

        def inline_repl(match):
            inner = match.group(1).strip()
            inner = re.sub(r'^\\\(', '', inner)
            inner = re.sub(r'\\\)$', '', inner)
            return equation_img(inner, display=False)

        html = re.sub(
            r'<span class="math display"[^>]*>(.*?)</span>',
            display_repl, html, flags=re.DOTALL,
        )
        html = re.sub(
            r'<span class="math inline"[^>]*>(.*?)</span>',
            inline_repl, html, flags=re.DOTALL,
        )
        return html

    @staticmethod
    def _inline_syntax_highlighting(html):
        """Inline Quarto syntax highlighting colors onto code spans for Canvas."""
        # Quarto default token colors (from quarto-syntax-highlighting.css)
        token_styles = {
            'ot': 'color:#003B4F',               # Other
            'at': 'color:#657422',               # Attribute
            'ss': 'color:#20794D',               # Special String
            'an': 'color:#5E5E5E',               # Annotation
            'fu': 'color:#4758AB',               # Function
            'st': 'color:#20794D',               # String
            'cf': 'color:#003B4F;font-weight:bold',  # Control Flow
            'op': 'color:#5E5E5E',               # Operator
            'er': 'color:#AD0000',               # Error
            'bn': 'color:#AD0000',               # Base N
            'al': 'color:#AD0000',               # Alert
            'va': 'color:#111111',               # Variable
            'pp': 'color:#AD0000',               # Preprocessor
            'in': 'color:#5E5E5E',               # Information
            'vs': 'color:#20794D',               # Verbatim String
            'wa': 'color:#5E5E5E;font-style:italic',  # Warning
            'do': 'color:#5E5E5E;font-style:italic',  # Documentation
            'im': 'color:#00769E',               # Import
            'ch': 'color:#20794D',               # Char
            'dt': 'color:#AD0000',               # Data Type
            'fl': 'color:#AD0000',               # Float
            'co': 'color:#5E5E5E',               # Comment
            'cv': 'color:#5E5E5E;font-style:italic',  # Comment Var
            'cn': 'color:#8f5902',               # Constant
            'sc': 'color:#5E5E5E',               # Special Char
            'dv': 'color:#AD0000',               # Decimal Value
            'kw': 'color:#003B4F;font-weight:bold',  # Keyword
        }

        # Inline style onto each <span class="xx">
        for token, style in token_styles.items():
            html = html.replace(
                f'<span class="{token}">',
                f'<span style="{style}">'
            )

        # Style the code block container: light grey background, padding, rounded
        html = re.sub(
            r'<div class="sourceCode"[^>]*>\s*<pre class="sourceCode[^"]*">',
            '<div><pre style="background-color:#f7f7f7; padding:12px 16px; '
            'border-radius:4px; overflow-x:auto; font-size:0.9em; '
            'color:#003B4F;">',
            html
        )

        # Remove the copy button Quarto adds
        html = re.sub(
            r'<button[^>]*class="code-copy-button"[^>]*>.*?</button>',
            '', html, flags=re.DOTALL
        )

        # Clean up line-number anchor links inside code spans
        html = re.sub(
            r'<a href="#cb\d+-\d+"[^>]*></a>',
            '', html
        )

        return html
