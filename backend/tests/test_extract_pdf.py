"""PDF text extraction (no database)."""

import pytest

from app.ingestion.extract import ExtractionError
from app.ingestion.extract.pdf import PARSER, extract_pdf
from tests.pdf_builder import make_pdf


def test_pages_are_joined_with_form_feeds() -> None:
    data = make_pdf([["Laporan audit 2026", "Baris kedua"], ["Halaman dua"]])

    result = extract_pdf(data)

    assert result.text == "Laporan audit 2026\nBaris kedua\fHalaman dua"
    assert result.page_count == 2
    assert result.parser == PARSER
    assert PARSER.startswith("pypdfium2/")


def test_an_empty_page_keeps_page_numbering() -> None:
    result = extract_pdf(make_pdf([["Satu"], [], ["Tiga"]]))

    pages = result.text.split("\f")
    assert pages == ["Satu", "", "Tiga"]


def test_no_text_on_any_page_is_empty_not_form_feeds() -> None:
    # Like a scanned PDF without OCR: pages exist, but carry no text layer.
    result = extract_pdf(make_pdf([[], []]))

    assert result.text == ""
    assert result.page_count == 2


def test_metadata_title_and_author() -> None:
    data = make_pdf([["x"]], title="  Laporan   Banjir ", author="Dinas PU (Kota)")

    result = extract_pdf(data)

    assert result.title == "Laporan Banjir"
    assert result.author == "Dinas PU (Kota)"
    # The PDF creation date is not a publication date and is never used as one.
    assert result.published_at is None


def test_missing_metadata_is_none() -> None:
    result = extract_pdf(make_pdf([["x"]]))

    assert (result.title, result.author) == (None, None)


def test_special_characters_survive() -> None:
    result = extract_pdf(make_pdf([["Kurung (a) dan garis \\ miring"]]))

    assert result.text == "Kurung (a) dan garis \\ miring"


@pytest.mark.parametrize("data", [b"%PDF-1.7 not really", b"", b"plain words"])
def test_unreadable_pdf_raises(data: bytes) -> None:
    with pytest.raises(ExtractionError, match="not a readable PDF"):
        extract_pdf(data)


def test_truncated_pdf_raises_or_returns_partial_text_without_crashing() -> None:
    data = make_pdf([["Satu"], ["Dua"]])
    try:
        result = extract_pdf(data[: len(data) // 2])
    except ExtractionError:
        return
    assert isinstance(result.text, str)


def test_page_limit() -> None:
    with pytest.raises(ExtractionError, match="3 pages; the limit is 2"):
        extract_pdf(make_pdf([["a"], ["b"], ["c"]]), max_pages=2)
