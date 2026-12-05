import frontmatter
import os
from handlers.base_handler import BaseHandler
from handlers.content_utils import parse_module_name
from handlers.log import logger


def external_link_fields(file_path):
    """What the file says its module item should be: title, url, new_tab, published, indent.

    The sync sends these and the Course Board compares Canvas with them, so both
    read the file the same way.
    """
    post = frontmatter.load(file_path)
    title = post.metadata.get('title')
    if not title:
        title = parse_module_name(os.path.splitext(os.path.basename(file_path))[0])
    canvas_meta = post.metadata.get('canvas', {}) or {}
    return {
        'title': title,
        'url': canvas_meta.get('url'),
        # None when the file does not say: a link set to open in a new tab by
        # hand in Canvas keeps that setting.
        'new_tab': None if canvas_meta.get('new_tab') is None else bool(canvas_meta['new_tab']),
        'published': canvas_meta.get('published', False),
        'indent': canvas_meta.get('indent', 0),
    }


class ExternalLinkHandler(BaseHandler):
    def can_handle(self, file_path: str) -> bool:
        if not file_path.endswith('.qmd'):
            return False

        try:
            post = frontmatter.load(file_path)
            canvas_meta = post.metadata.get('canvas', {})
            return canvas_meta.get('type') == 'external_url'
        except:
            return False

    def sync(self, file_path: str, course, module=None, canvas_obj=None, content_root=None):
        fields = external_link_fields(file_path)
        title, url = fields['title'], fields['url']

        if not url:
            logger.error("    External link '%s' is missing 'canvas.url' in frontmatter", title)
            return

        logger.info("  [cyan]Syncing external link:[/cyan] [bold]%s[/bold] -> %s", title, url)

        if not module:
            logger.warning("    Skipping: external links can only be added to a module")
            return

        return self.sync_module_only_item(file_path, content_root, module, 'external_url', {
            'type': 'ExternalUrl',
            'title': title,
            'external_url': url,
            'new_tab': fields['new_tab'],
            'published': fields['published'],
        }, indent=fields['indent'])
