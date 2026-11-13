"""Upload helpers that need no database."""

import codecs

import pytest

from app.sources.upload import UnsupportedUpload, detect_type, display_filename

PNG_HEAD = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x01\x00"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("laporan.pdf", "laporan.pdf"),
        ("C:\\Users\\rina\\Documents\\laporan.pdf", "laporan.pdf"),
        ("../../etc/passwd", "passwd"),
        ("nama\x00jahat\x1b[31m.txt", "namajahat[31m.txt"),
        ("e\u0301.txt", "\u00e9.txt"),  # NFC
        ("  spasi.txt  ", "spasi.txt"),
        ("x" * 300 + ".pdf", "x" * 255),
        ("", None),
        (None, None),
        ("dir/", None),
    ],
)
def test_display_filename(raw: str | None, expected: str | None) -> None:
    assert display_filename(raw) == expected


@pytest.mark.parametrize(
    ("head", "filename", "declared", "expected"),
    [
        (b"%PDF-1.7\n...", "anything.bin", "application/octet-stream", "application/pdf"),
        (b"%PDF-1.4", None, None, "application/pdf"),
        (b"Siaran pers", "rilis.txt", "application/octet-stream", "text/plain"),
        (b"Siaran pers", "rilis", "text/plain; charset=utf-8", "text/plain"),
        (codecs.BOM_UTF16_LE + "hi".encode("utf-16-le"), "a.txt", None, "text/plain"),
    ],
)
def test_detect_type_accepts(
    head: bytes, filename: str | None, declared: str | None, expected: str
) -> None:
    assert detect_type(head, filename, declared) == expected


@pytest.mark.parametrize(
    ("head", "filename", "declared"),
    [
        (PNG_HEAD, "foto.png", "image/png"),
        (PNG_HEAD, "foto.txt", "text/plain"),  # binary named as text
        (b"Not a PDF", "laporan.pdf", "application/pdf"),  # signature decides
        (b"<html></html>", "page.html", "text/html"),  # HTML upload is not offered
        (b"PK\x03\x04", "doc.docx", None),
    ],
)
def test_detect_type_rejects(head: bytes, filename: str | None, declared: str | None) -> None:
    with pytest.raises(UnsupportedUpload):
        detect_type(head, filename, declared)
