"""Plain-text decoding and the normalization every extractor applies."""

import codecs
import re
import unicodedata

import charset_normalizer

from app.ingestion.extract import Extraction, ExtractionError

PARSER = "text/1"

_BOMS = (
    (codecs.BOM_UTF8, "utf-8-sig"),
    (codecs.BOM_UTF32_LE, "utf-32"),
    (codecs.BOM_UTF32_BE, "utf-32"),
    (codecs.BOM_UTF16_LE, "utf-16"),
    (codecs.BOM_UTF16_BE, "utf-16"),
)
# Control characters except tab, newline, and form feed. Form feed is reserved as the
# PDF page separator (DATA_MODEL.md §5.9); in other text it becomes a line break.
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0e-\x1f\x7f-\x9f]")
_TRAILING_SPACE = re.compile(r"[ \t]+\n")
_BLANK_RUNS = re.compile(r"\n{3,}")


def normalize(text: str, *, keep_form_feed: bool = False) -> str:
    text = unicodedata.normalize("NFC", text).replace("\r\n", "\n").replace("\r", "\n")
    text = _CONTROL.sub("", text)
    if not keep_form_feed:
        text = text.replace("\f", "\n")
    text = _TRAILING_SPACE.sub("\n", text)
    text = _BLANK_RUNS.sub("\n\n", text)
    return text.strip()


def decode(data: bytes, declared_charset: str | None = None) -> str:
    """Decode bytes to str: BOM, then the declared charset, then UTF-8, then detection."""
    for bom, encoding in _BOMS:
        if data.startswith(bom):
            return data.decode(encoding)
    candidates = [c for c in (declared_charset, "utf-8") if c]
    for encoding in candidates:
        try:
            return data.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
    best = charset_normalizer.from_bytes(data).best()
    if best is None:
        raise ExtractionError("The text encoding could not be determined.")
    return str(best)


def extract_text(data: bytes, declared_charset: str | None = None) -> Extraction:
    if b"\x00" in data[:65536] and not data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        raise ExtractionError("The file looks binary, not text.")
    return Extraction(text=normalize(decode(data, declared_charset)), parser=PARSER)
