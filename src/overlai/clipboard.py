"""Clipboard traffic in both directions.

See docs/adr/0002-dual-format-clipboard.md. Note that Wayland's clipboard is
owner-based: what we copy stays available only while the Daemon lives. Both
directions also need the Overlay to hold the keyboard: the compositor offers
the clipboard, and accepts a new one, only from the focused window.

Raven's own clipboard is text only; ``Rclipboard_set_html`` is our patch to it
(third_party/raven/patches).
"""

from .richtext import markdown_to_html
from .rv import r


def copy_reply(markdown: str) -> None:
    """Offer a Reply as both rich HTML and the raw Markdown behind it.

    Word, LibreOffice and Slack take the HTML and render real formatting;
    editors and terminals take the plain text and get the Markdown verbatim.
    """
    r.Rclipboard_set_html(markdown, markdown_to_html(markdown))


def read_text() -> str:
    """The clipboard as text, "" for anything unreadable.

    Images and empty clipboards are not errors here: the caller simply keeps
    whatever the Context field already held.
    """
    try:
        return r.Rclipboard_get_text() or ""
    except Exception:
        return ""
