import frontmatter
import os
from handlers.base_handler import BaseHandler
from handlers.content_utils import parse_module_name
from handlers.log import logger


def subheader_fields(file_path):
    """What the file says its module item should be: title, published, indent.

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
        'published': canvas_meta.get('published', True),
        'indent': canvas_meta.get('indent', 0),
    }


class SubHeaderHandler(BaseHandler):
    def can_handle(self, file_path: str) -> bool:
        if not (file_path.endswith('.md') or file_path.endswith('.qmd')):
            return False

        try:
            post = frontmatter.load(file_path)
            canvas_meta = post.metadata.get('canvas', {})
            return canvas_meta.get('type') == 'subheader'
        except:
            return False

    def sync(self, file_path: str, course, module=None, canvas_obj=None, content_root=None):
        fields = subheader_fields(file_path)
        logger.info("  [cyan]Syncing subheader:[/cyan] [bold]%s[/bold]", fields['title'])

        if not module:
            return

        return self.sync_module_only_item(file_path, content_root, module, 'subheader', {
            'type': 'SubHeader',
            'title': fields['title'],
            'published': fields['published'],
        }, indent=fields['indent'])
