"""PDF text extraction with PDFium (pypdfium2).

Pages are joined with a form feed, so page n is the text between the (n-1)-th and n-th
`\\f` (DATA_MODEL.md §5.9). The PDF is only read: no JavaScript, forms, or attachments
are touched, and nothing it references is fetched.
"""

import threading

import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c

from app.ingestion.extract import Extraction, ExtractionError
from app.ingestion.extract.text import normalize

PARSER = f"pypdfium2/{pdfium.PYPDFIUM_INFO}"
DEFAULT_MAX_PAGES = 2000
_MAX_METADATA_CHARS = 500

# PDFium is not thread-safe, even across different documents. Worker threads take turns.
_LOCK = threading.Lock()


def _metadata(meta: dict[str, str], key: str) -> str | None:
    value = " ".join(meta.get(key, "").split())
    return value[:_MAX_METADATA_CHARS] or None


def _page_text(pdf: pdfium.PdfDocument, index: int) -> str:
    page = pdf[index]
    try:
        textpage = page.get_textpage()
        try:
            raw = textpage.get_text_range()
        finally:
            textpage.close()
    finally:
        page.close()
    # U+FFFE/U+FFFF are noncharacters PDFium can emit (e.g. for soft hyphens).
    return normalize(raw.replace("￾", "").replace("￿", ""))


def extract_pdf(data: bytes, max_pages: int = DEFAULT_MAX_PAGES) -> Extraction:
    with _LOCK:
        try:
            pdf = pdfium.PdfDocument(data)
        except pdfium.PdfiumError as exc:
            if getattr(exc, "err_code", None) == pdfium_c.FPDF_ERR_PASSWORD:
                raise ExtractionError(
                    "The PDF is password-protected. Korpus does not open protected files."
                ) from exc
            raise ExtractionError("The file is not a readable PDF.") from exc
        try:
            page_count = len(pdf)
            if page_count > max_pages:
                raise ExtractionError(f"The PDF has {page_count} pages; the limit is {max_pages}.")
            meta = pdf.get_metadata_dict(skip_empty=True)
            try:
                pages = [_page_text(pdf, i) for i in range(page_count)]
            except pdfium.PdfiumError as exc:
                raise ExtractionError(f"A page could not be read: {exc}") from exc
        finally:
            pdf.close()

    # No text on any page (e.g. a scan without OCR) is "empty", not a string of \f.
    text = "\f".join(pages) if any(pages) else ""
    return Extraction(
        text=text,
        parser=PARSER,
        title=_metadata(meta, "Title"),
        author=_metadata(meta, "Author"),
        page_count=page_count,
    )
