"""Clipboard traffic in both directions.

See docs/adr/0002-dual-format-clipboard.md. Note that Wayland's clipboard is
owner-based: what we copy stays available only while the Daemon lives.
"""

from collections.abc import Callable

import gi

gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, GLib, GObject  # noqa: E402

from .richtext import markdown_to_html


def copy_reply(clipboard: Gdk.Clipboard, markdown: str) -> None:
    """Offer a Reply as both rich HTML and the raw Markdown behind it.

    Word, LibreOffice and Slack take the HTML and render real formatting;
    editors and terminals take the plain text and get the Markdown verbatim.
    """
    html = markdown_to_html(markdown)
    rich = Gdk.ContentProvider.new_for_bytes(
        "text/html", GLib.Bytes.new(html.encode("utf-8"))
    )
    plain = Gdk.ContentProvider.new_for_value(GObject.Value(str, markdown))
    clipboard.set_content(Gdk.ContentProvider.new_union([rich, plain]))


def read_text(clipboard: Gdk.Clipboard, on_text: Callable[[str], None]) -> None:
    """Read the clipboard as text, reporting "" for anything unreadable.

    Images and empty clipboards are not errors here: the caller simply keeps
    whatever the Context field already held.
    """

    def finished(source: Gdk.Clipboard, result) -> None:
        try:
            text = source.read_text_finish(result)
        except GLib.Error:
            text = ""
        on_text(text or "")

    clipboard.read_text_async(None, finished)
