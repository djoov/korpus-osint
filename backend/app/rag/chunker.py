"""Splits a document's extracted text into chunks for embedding (RAG_DESIGN.md §2).

Rules:
- A form feed (`\\f`, the PDF page separator) is a hard boundary: a chunk lies on one page.
- Within a page, text is cut at the strongest boundary available (blank line, line
  break, sentence end, whitespace; a hard cut only for runs without whitespace) and
  packed greedily up to `TARGET_CHARS`, never above `MAX_CHARS`.
- Each chunk after the first on a page starts with the last whole sentence(s) of the
  previous chunk, up to `OVERLAP_CHARS`.
- Every chunk is a verbatim slice: `chunk.text == text[chunk.char_start:chunk.char_end]`.
  Leading and trailing whitespace is left out; whitespace-only chunks are dropped.

The output depends only on the input text, so re-chunking is deterministic. Changing a
constant is a new chunker version (`CHUNKER_NAME`) and re-indexes documents.
"""

import re
import unicodedata
from dataclasses import dataclass, replace

TARGET_CHARS = 1600
MAX_CHARS = 2400
OVERLAP_CHARS = 300
CHUNKER_NAME = f"paragraph/1 target={TARGET_CHARS} max={MAX_CHARS} overlap={OVERLAP_CHARS}"

PAGE_BREAK = "\f"

# A piece longer than this is cut further, so that piece + overlap still fits MAX_CHARS.
_PIECE_MAX = MAX_CHARS - OVERLAP_CHARS
# When a chunk is closed early to end at a stronger boundary, it keeps at least this much.
_MIN_CHARS = TARGET_CHARS // 2

# Boundary strengths, strongest first. A boundary is the position right after the
# separator, i.e. where the next piece starts.
_PAGE_END = -1
_PARAGRAPH, _LINE, _SENTENCE, _WORD, _HARD = range(5)
_SEPARATORS = {
    _PARAGRAPH: re.compile(r"\n[^\S\n]*\n\s*"),
    _LINE: re.compile(r"\n\s*"),
    # CJK full stops end a sentence without following whitespace.
    _SENTENCE: re.compile(r"[.!?…][\"'”’»)\]]*\s+|[。！？][\"'”’」』)\]]*\s*"),
    _WORD: re.compile(r"\s+"),
}


@dataclass(frozen=True)
class TextChunk:
    ordinal: int
    char_start: int
    char_end: int
    page: int | None  # 1-based PDF page; None for text without pages
    text: str


@dataclass(frozen=True)
class _Piece:
    start: int
    end: int
    strength: int  # of the boundary at `end` (lower is stronger)


def chunk_text(text: str, *, paged: bool) -> list[TextChunk]:
    """Chunk `text`. `paged` (PDF text) numbers the pages separated by form feeds."""
    chunks: list[TextChunk] = []
    page_start = 0
    for number, page in enumerate(text.split(PAGE_BREAK), start=1):
        page_end = page_start + len(page)
        for start, end in _chunk_page(text, page_start, page_end):
            chunks.append(
                TextChunk(
                    ordinal=len(chunks),
                    char_start=start,
                    char_end=end,
                    page=number if paged else None,
                    text=text[start:end],
                )
            )
        page_start = page_end + len(PAGE_BREAK)
    return chunks


def split_in_two(text: str, chunk: TextChunk) -> tuple[TextChunk, TextChunk]:
    """Split a chunk that is too long for the embedding model (RAG_DESIGN.md §2.5).

    Cuts at the strongest boundary in the middle half of the chunk, nearest the middle;
    a hard cut at the middle if there is none. Both halves keep the chunk's ordinal and
    page; the caller renumbers. Raises ValueError if the chunk cannot be split.
    """
    start, end = chunk.char_start, chunk.char_end
    if end - start < 2:
        raise ValueError("A chunk shorter than two characters cannot be split.")
    middle = (start + end) // 2
    low, high = start + (end - start) // 4, end - (end - start) // 4
    cut = _safe_cut(text, middle, start, end)
    for strength in (_PARAGRAPH, _LINE, _SENTENCE, _WORD):
        candidates = [
            m.end()
            for m in _SEPARATORS[strength].finditer(text, start, end)
            if low <= m.end() <= high
        ]
        if candidates:
            cut = min(candidates, key=lambda c: (abs(c - middle), c))
            break
    halves = [_trim(text, start, cut), _trim(text, cut, end)]
    if any(h is None for h in halves):
        raise ValueError("Splitting the chunk would leave an empty half.")
    first, second = (
        replace(chunk, char_start=s, char_end=e, text=text[s:e])
        for s, e in halves  # type: ignore[misc]  # None excluded above
    )
    return first, second


# --- one page ----------------------------------------------------------------------


def _chunk_page(text: str, start: int, end: int) -> list[tuple[int, int]]:
    pieces = _pieces(text, start, end, _PAGE_END, _PARAGRAPH)
    spans: list[tuple[int, int]] = []
    previous: tuple[int, int] | None = None
    i = 0
    while i < len(pieces):
        span_start = _overlap_start(text, previous) if previous else pieces[i].start
        last = i
        while last + 1 < len(pieces) and pieces[last + 1].end - span_start <= TARGET_CHARS:
            last += 1
        if last + 1 < len(pieces):
            last = _strongest_end(pieces, i, last, span_start)
        previous = (span_start, pieces[last].end)
        trimmed = _trim(text, *previous)
        if trimmed is not None:
            spans.append(trimmed)
        i = last + 1
    return spans


def _pieces(text: str, start: int, end: int, end_strength: int, level: int) -> list[_Piece]:
    """Cut [start, end) at the strongest boundaries needed to make every piece fit."""
    if end - start <= _PIECE_MAX:
        return [_Piece(start, end, end_strength)]
    if level == _HARD:
        pieces = []
        position = start
        while end - position > _PIECE_MAX:
            cut = _safe_cut(text, position + _PIECE_MAX, position + 1, end)
            pieces.append(_Piece(position, cut, _HARD))
            position = cut
        pieces.append(_Piece(position, end, end_strength))
        return pieces
    cuts = [m.end() for m in _SEPARATORS[level].finditer(text, start, end) if m.end() < end]
    bounds = [start, *(c for c in cuts if c > start), end]
    pieces = []
    for k in range(len(bounds) - 1):
        strength = end_strength if k == len(bounds) - 2 else level
        pieces.extend(_pieces(text, bounds[k], bounds[k + 1], strength, level + 1))
    return pieces


def _strongest_end(pieces: list[_Piece], first: int, last: int, span_start: int) -> int:
    """Index of the piece to end the chunk on: the strongest boundary that still leaves
    at least `_MIN_CHARS`, preferring the latest. Always at least `first`."""
    best = last
    for k in range(last - 1, first - 1, -1):
        if pieces[k].end - span_start < _MIN_CHARS:
            break
        if pieces[k].strength < pieces[best].strength:
            best = k
    return best


def _overlap_start(text: str, previous: tuple[int, int]) -> int:
    """Start of the last whole sentence(s) of the previous chunk within OVERLAP_CHARS,
    or the previous chunk's end (no overlap) if its last sentence is longer. The overlap
    never covers the whole previous chunk."""
    prev_start, prev_end = previous
    while prev_start < prev_end and text[prev_start].isspace():
        prev_start += 1
    sentence_starts = [
        m.end()
        for separator in (_SEPARATORS[_SENTENCE], _SEPARATORS[_LINE])
        for m in separator.finditer(text, prev_start, prev_end)
        if prev_start < m.end() < prev_end and prev_end - m.end() <= OVERLAP_CHARS
    ]
    return min(sentence_starts, default=prev_end)


def _trim(text: str, start: int, end: int) -> tuple[int, int] | None:
    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    return (start, end) if start < end else None


def _safe_cut(text: str, position: int, low: int, high: int) -> int:
    """Move a hard cut back so it does not separate a combining mark from its base."""
    cut = min(max(position, low), high)
    while low < cut < len(text) and unicodedata.combining(text[cut]):
        cut -= 1
    return cut
