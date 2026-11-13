import codecs
from datetime import UTC, datetime

import pytest

from app.ingestion.extract import ExtractionError
from app.ingestion.extract.html import extract_html
from app.ingestion.extract.text import decode, extract_text, normalize
from tests.http_mock import ARTICLE_HTML


def test_html_extracts_article_text_without_navigation_or_scripts() -> None:
    result = extract_html(ARTICLE_HTML.encode(), "utf-8")

    assert "selisih antara anggaran yang disetujui" in result.text
    assert "daftar penerima bantuan dibuka" in result.text
    assert "alert(" not in result.text
    assert "Beranda" not in result.text
    assert result.parser.startswith("trafilatura/")


def test_the_same_page_always_gives_the_same_text() -> None:
    # Regression: trafilatura's process-wide deduplication emptied a page seen a third time.
    first = extract_html(ARTICLE_HTML.encode())

    again = [extract_html(ARTICLE_HTML.encode()).text for _ in range(5)]

    assert first.text
    assert again == [first.text] * 5


def test_html_metadata_is_extracted() -> None:
    result = extract_html(ARTICLE_HTML.encode(), "utf-8")

    assert result.title is not None and "Anggaran banjir 2025" in result.title
    assert result.author == "Rina Wartawan"
    assert result.site_name == "Kabar Contoh"
    assert result.published_at == datetime(2026, 11, 9, tzinfo=UTC)
    assert result.published_at_raw == "2026-11-09"


def test_html_without_content_is_empty_not_an_error() -> None:
    result = extract_html(b"<html><body></body></html>", None)

    assert result.text == ""


def test_html_in_a_legacy_encoding() -> None:
    page = ARTICLE_HTML.replace('charset="utf-8"', 'charset="windows-1252"').replace(
        "Dana penanggulangan", "Dana café penanggulangan"
    )

    result = extract_html(page.encode("cp1252", errors="replace"), "windows-1252")

    assert "Dana café penanggulangan" in result.text


@pytest.mark.parametrize(
    ("data", "charset", "expected"),
    [
        (codecs.BOM_UTF8 + "Halo — dunia".encode(), None, "Halo — dunia"),
        ("Halo — dunia".encode("utf-16"), None, "Halo — dunia"),  # BOM included
        ("café".encode("latin-1"), "latin-1", "café"),
        ("Jakarta ✓".encode(), None, "Jakarta ✓"),
    ],
)
def test_decode(data: bytes, charset: str | None, expected: str) -> None:
    assert decode(data, charset) == expected


def test_decode_falls_back_to_detection() -> None:
    text = "Pemerintah daerah menyatakan akan memberikan klarifikasi pekan depan. " * 5
    assert "klarifikasi" in decode(text.encode("cp1252"), None)


def test_binary_is_not_text() -> None:
    with pytest.raises(ExtractionError):
        extract_text(b"\x89PNG\r\n\x1a\n\x00\x00\x00", None)


def test_normalize() -> None:
    raw = "Judul\r\n\r\n\r\n\r\nIsi  \t\nbaris\x00 dua\x07\fhalaman "

    # Form feed outside PDFs becomes a line break, so words never run together.
    assert normalize(raw) == "Judul\n\nIsi\nbaris dua\nhalaman"


def test_normalize_can_keep_page_breaks() -> None:
    assert normalize("satu\fdua\x07", keep_form_feed=True) == "satu\fdua"


def test_extract_text_reports_parser() -> None:
    result = extract_text(b"baris satu\r\nbaris dua\r\n", "utf-8")

    assert (result.text, result.parser) == ("baris satu\nbaris dua", "text/1")
