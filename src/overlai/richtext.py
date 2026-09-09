"""Markdown to HTML, for the rich half of the clipboard.

See docs/adr/0002-dual-format-clipboard.md: the Reply is offered as both
text/html and text/plain so Word gets real bold and editors get raw Markdown.
"""

from markdown_it import MarkdownIt

_RENDERER = MarkdownIt("commonmark", {"html": False}).enable(
    ["table", "strikethrough"]
)

_DOCUMENT = (
    '<!DOCTYPE html>\n<html><head><meta charset="utf-8"></head>\n'
    "<body>\n{body}</body></html>"
)


def markdown_to_html(markdown: str) -> str:
    """Render a Reply as a standalone HTML document.

    Receiving applications are markedly better at parsing a full document than
    a bare fragment, and ``html: False`` means any markup the model emitted is
    escaped rather than honoured.
    """
    return _DOCUMENT.format(body=_RENDERER.render(markdown))
