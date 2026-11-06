import pytest
from test_shot import png_bytes

from overlai import document
from overlai.document import Document, DocumentError, read_file
from overlai.shot import Shot


def pdf_bytes(*pages: str) -> bytes:
    """A minimal PDF with one line of Helvetica per page, built by hand.

    An empty string makes a page with no text layer, as a scan has.
    """
    objects: list[bytes] = []
    kids = []
    font = 3 + 2 * len(pages)
    for index, text in enumerate(pages):
        page, content = 3 + 2 * index, 4 + 2 * index
        kids.append(f"{page} 0 R")
        stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode() if text else b""
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 {font} 0 R >> >> "
            f"/Contents {content} 0 R >>".encode()
        )
        objects.append(
            f"<< /Length {len(stream)} >>\nstream\n".encode()
            + stream
            + b"\nendstream"
        )
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(pages)} >>".encode(),
        *objects,
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]

    out = b"%PDF-1.4\n"
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{offset:010d} 00000 n \n".encode() for offset in offsets)
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
        f"startxref\n{xref}\n%%EOF\n"
    ).encode()
    return out


def test_a_text_file_is_read_whole(tmp_path):
    path = tmp_path / "notes.md"
    path.write_text("# Notes\n\nbuy milk\n", encoding="utf-8")

    doc = read_file(path)

    assert doc == Document("notes.md", "# Notes\n\nbuy milk\n")


def test_a_byte_order_mark_is_not_part_of_the_text(tmp_path):
    path = tmp_path / "export.csv"
    path.write_bytes("﻿a,b\n1,2\n".encode())

    assert read_file(path).text == "a,b\n1,2\n"


def test_a_file_that_is_not_utf8_is_read_as_latin1(tmp_path):
    path = tmp_path / "old.txt"
    path.write_bytes("Grüße".encode("latin-1"))

    assert read_file(path).text == "Grüße"


def test_a_binary_file_is_refused(tmp_path):
    path = tmp_path / "program"
    path.write_bytes(b"\x7fELF\x00\x00\x01")

    with pytest.raises(DocumentError, match="not a text file"):
        read_file(path)


def test_an_empty_file_is_refused(tmp_path):
    path = tmp_path / "empty.txt"
    path.write_text("  \n")

    with pytest.raises(DocumentError, match="holds no text"):
        read_file(path)


def test_a_folder_is_refused(tmp_path):
    with pytest.raises(DocumentError, match="is a folder"):
        read_file(tmp_path)


def test_a_missing_file_is_refused_with_its_name(tmp_path):
    with pytest.raises(DocumentError, match=r"gone\.txt"):
        read_file(tmp_path / "gone.txt")


def test_a_document_over_the_limit_is_refused_not_cut(tmp_path, monkeypatch):
    monkeypatch.setattr(document, "MAX_DOCUMENT_CHARS", 10)
    path = tmp_path / "long.txt"
    path.write_text("x" * 11)

    with pytest.raises(DocumentError, match="too long"):
        read_file(path)


def test_a_pdf_is_read_page_by_page(tmp_path):
    path = tmp_path / "report.pdf"
    path.write_bytes(pdf_bytes("Revenue rose", "Costs fell"))

    doc = read_file(path)

    assert doc.pages == 2
    assert doc.text == "[page 1]\nRevenue rose\n\n[page 2]\nCosts fell"
    assert doc.label() == "report.pdf · 2 pages, 42 chars"


def test_a_pdf_page_with_no_text_is_skipped_but_counted(tmp_path):
    path = tmp_path / "mixed.pdf"
    path.write_bytes(pdf_bytes("", "Second"))

    doc = read_file(path)

    assert doc.pages == 2
    assert doc.text == "[page 2]\nSecond"


def test_a_pdf_with_no_text_layer_points_at_a_screenshot(tmp_path):
    path = tmp_path / "scan.pdf"
    path.write_bytes(pdf_bytes(""))

    with pytest.raises(DocumentError, match="screenshot"):
        read_file(path)


def test_a_broken_pdf_is_refused(tmp_path):
    path = tmp_path / "broken.pdf"
    path.write_bytes(b"%PDF-1.4\nnot really")

    with pytest.raises(DocumentError, match=r"broken\.pdf"):
        read_file(path)


def test_a_png_becomes_the_shot(tmp_path):
    path = tmp_path / "diagram.png"
    path.write_bytes(png_bytes(40, 30))

    shot = read_file(path)

    assert isinstance(shot, Shot)
    assert (shot.width, shot.height) == (40, 30)


def test_a_jpeg_becomes_a_png_shot(tmp_path):
    gi = pytest.importorskip("gi")
    gi.require_version("GdkPixbuf", "2.0")
    from gi.repository import GdkPixbuf

    pixbuf = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, 20, 10)
    pixbuf.fill(0x336699FF)
    _ok, jpeg = pixbuf.save_to_bufferv("jpeg", [], [])
    path = tmp_path / "photo.jpg"
    path.write_bytes(bytes(jpeg))

    shot = read_file(path)

    assert isinstance(shot, Shot)
    assert (shot.width, shot.height) == (20, 10)


def test_a_corrupt_image_is_refused(tmp_path):
    path = tmp_path / "photo.jpg"
    path.write_bytes(b"\xff\xd8 not a jpeg")

    with pytest.raises(DocumentError, match=r"photo\.jpg"):
        read_file(path)


def test_a_document_repr_does_not_dump_its_text():
    assert repr(Document("a.txt", "x" * 10_000)) == "Document('a.txt', 10000 chars)"
