"""Documents: files the user adds as Context, held as the text read out of them.

A file is read once, when it is added, and only its text is kept: the bytes are
not held, the path is not followed again, and nothing is written to disk. See
docs/adr/0013 for why a Document travels with its own message.

Images are not Documents. A dropped or picked image becomes the Shot, because
the model reads it the same way it reads a screenshot (:func:`read_file`).
"""

import os
from dataclasses import dataclass
from pathlib import Path

from .shot import PNG_SIGNATURE, Shot

# Read no further than this. A guard against picking the wrong file (a disk
# image, a video), not a statement about what a model can take.
MAX_FILE_BYTES = 64 * 1024 * 1024

# Refused above this many characters of text, roughly 125k tokens. Refused
# rather than truncated: a Document silently cut in half answers questions
# about its second half with confident nonsense.
MAX_DOCUMENT_CHARS = 500_000

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff"}


class DocumentError(Exception):
    """A file that cannot become Context, with a message fit for the status line."""


@dataclass(frozen=True, repr=False)
class Document:
    name: str
    text: str
    pages: int | None = None

    def __repr__(self) -> str:
        # The default repr would dump the whole text into any traceback.
        return f"Document({self.name!r}, {len(self.text)} chars)"

    def label(self) -> str:
        size = _chars(len(self.text))
        if self.pages is None:
            return f"{self.name} · {size}"
        unit = "page" if self.pages == 1 else "pages"
        return f"{self.name} · {self.pages} {unit}, {size}"


def _chars(count: int) -> str:
    if count < 1000:
        return f"{count} chars"
    return f"{count / 1000:.0f}k chars"


def read_file(path: str | os.PathLike) -> Document | Shot:
    """Read ``path`` into a Document, or into a Shot when it is an image.

    Blocking, and sometimes slow (a long PDF): call it from a worker thread.
    Raises DocumentError for anything that cannot become Context.
    """
    path = Path(path)
    name = path.name
    try:
        if path.is_dir():
            raise DocumentError(f"{name} is a folder, not a file.")
        size = path.stat().st_size
        if size > MAX_FILE_BYTES:
            raise DocumentError(
                f"{name} is too large ({size / 1024 / 1024:.0f} MiB)."
            )
        raw = path.read_bytes()
    except OSError as error:
        raise DocumentError(f"Could not read {name}: {error.strerror}") from error

    if raw.startswith(b"%PDF-"):
        return _checked(Document(name, *_pdf_text(name, raw)))
    if raw.startswith(PNG_SIGNATURE) or path.suffix.lower() in IMAGE_SUFFIXES:
        return _image(name, raw)
    return _checked(Document(name, _plain_text(name, raw)))


def _checked(document: Document) -> Document:
    if not document.text.strip():
        raise DocumentError(f"{document.name} holds no text.")
    if len(document.text) > MAX_DOCUMENT_CHARS:
        raise DocumentError(
            f"{document.name} is too long: {_chars(len(document.text))}, "
            f"the limit is {_chars(MAX_DOCUMENT_CHARS)}."
        )
    return document


def _plain_text(name: str, raw: bytes) -> str:
    """Text files of any kind: notes, code, Markdown, CSV, JSON, logs.

    A NUL byte is the cheapest reliable sign of a binary file; UTF-8 text never
    contains one. Anything else that does not decode as UTF-8 is read as
    Latin-1 rather than refused, since old exports are often in it.
    """
    if b"\x00" in raw[:8192]:
        raise DocumentError(f"{name} is not a text file, a PDF or an image.")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def _pdf_text(name: str, raw: bytes) -> tuple[str, int]:
    """The text layer of a PDF, a page per block.

    Page breaks are marked so that "on page 4" in a Question means something
    to the model.
    """
    import io

    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(io.BytesIO(raw))
        if reader.is_encrypted and not reader.decrypt(""):
            raise DocumentError(f"{name} is password-protected.")
        pages = [page.extract_text() or "" for page in reader.pages]
    except DocumentError:
        raise
    except (PdfReadError, ValueError, KeyError, TypeError) as error:
        raise DocumentError(f"Could not read {name}: {error}") from error

    if not any(page.strip() for page in pages):
        raise DocumentError(
            f"{name} has no text to read: it may be a scan. "
            "Take a screenshot of the page instead."
        )
    text = "\n\n".join(
        f"[page {number}]\n{page.strip()}"
        for number, page in enumerate(pages, start=1)
        if page.strip()
    )
    return text, len(pages)


def _image(name: str, raw: bytes) -> Shot:
    """An image as a Shot, held to the same size guard as a Capture."""
    from .capture import _downscale

    shot = _png(name, raw) if raw.startswith(PNG_SIGNATURE) else _convert(name, raw)
    return _downscale(shot) if shot.is_oversized else shot


def _png(name: str, raw: bytes) -> Shot:
    try:
        return Shot.from_png(raw)
    except ValueError as error:
        raise DocumentError(f"Could not read {name}: {error}") from error


def _convert(name: str, raw: bytes) -> Shot:
    """Any other image format, re-encoded as the PNG a Shot holds."""

    import gi

    gi.require_version("GdkPixbuf", "2.0")
    from gi.repository import GdkPixbuf, GLib

    try:
        loader = GdkPixbuf.PixbufLoader()
        loader.write(raw)
        loader.close()
        pixbuf = loader.get_pixbuf()
        if pixbuf is None:
            raise DocumentError(f"Could not read {name} as an image.")
        _ok, png = pixbuf.save_to_bufferv("png", [], [])
    except GLib.Error as error:
        raise DocumentError(f"Could not read {name}: {error.message}") from error
    return Shot.from_png(bytes(png))
