"""Chunker rules (RAG_DESIGN.md §2)."""

import random
import unicodedata

import pytest

from app.rag.chunker import (
    CHUNKER_NAME,
    MAX_CHARS,
    OVERLAP_CHARS,
    TARGET_CHARS,
    TextChunk,
    chunk_text,
    split_in_two,
)


def check_invariants(text: str, chunks: list[TextChunk], *, paged: bool) -> None:
    assert [c.ordinal for c in chunks] == list(range(len(chunks)))
    for chunk in chunks:
        assert chunk.text == text[chunk.char_start : chunk.char_end]  # verbatim slice
        assert chunk.text.strip() == chunk.text != ""
        assert "\f" not in chunk.text
        assert len(chunk.text) <= MAX_CHARS
        expected_page = text.count("\f", 0, chunk.char_start) + 1
        assert chunk.page == (expected_page if paged else None)
    for prev, nxt in zip(chunks, chunks[1:], strict=False):
        assert nxt.char_start > prev.char_start
        assert nxt.char_end > prev.char_end
        overlap = prev.char_end - nxt.char_start
        assert overlap <= OVERLAP_CHARS
        if overlap > 0:
            assert prev.page == nxt.page
    covered = set()
    for chunk in chunks:
        covered.update(range(chunk.char_start, chunk.char_end))
    missing = [i for i, ch in enumerate(text) if not ch.isspace() and i not in covered]
    assert missing == []


def sentence(rng: random.Random, words: int) -> str:
    vocab = ["anggaran", "banjir", "audit", "kecamatan", "warga", "laporan", "dana", "2025"]
    body = " ".join(rng.choice(vocab) for _ in range(words))
    return body.capitalize() + rng.choice([".", ".", "?", "!", "…", '."'])


def paragraph(rng: random.Random, sentences: int) -> str:
    return " ".join(sentence(rng, rng.randint(4, 25)) for _ in range(sentences))


def test_name_records_every_parameter() -> None:
    assert CHUNKER_NAME == "paragraph/1 target=1600 max=2400 overlap=300"


@pytest.mark.parametrize("text", ["", "   ", "\n\n\t", "\f\f", " \f \n "])
def test_blank_text_gives_no_chunks(text: str) -> None:
    assert chunk_text(text, paged=True) == []


def test_short_text_is_one_chunk_without_surrounding_whitespace() -> None:
    text = "\n  Satu paragraf pendek.  \n"
    [chunk] = chunk_text(text, paged=False)
    assert chunk.text == "Satu paragraf pendek."
    assert (chunk.char_start, chunk.char_end) == (3, 24)
    assert chunk.page is None


def test_paragraphs_are_kept_whole_and_packed_to_the_target() -> None:
    rng = random.Random(1)
    paragraphs = [paragraph(rng, 4) for _ in range(12)]
    assert all(200 < len(p) < 1000 for p in paragraphs)
    text = "\n\n".join(paragraphs)
    chunks = chunk_text(text, paged=False)
    check_invariants(text, chunks, paged=False)
    assert len(chunks) > 1
    for chunk in chunks:
        # Every chunk ends at a paragraph end, and the core of each chunk is
        # whole paragraphs (the overlap may begin mid-paragraph).
        assert any(chunk.text.endswith(p) for p in paragraphs)
        assert len(chunk.text) <= TARGET_CHARS + OVERLAP_CHARS


def test_next_chunk_starts_with_the_last_sentences_of_the_previous() -> None:
    rng = random.Random(2)
    text = paragraph(rng, 60)  # one long paragraph: cut at sentence ends
    chunks = chunk_text(text, paged=False)
    check_invariants(text, chunks, paged=False)
    assert len(chunks) >= 3
    for prev, nxt in zip(chunks, chunks[1:], strict=False):
        overlap = text[nxt.char_start : prev.char_end]
        assert 0 < len(overlap) <= OVERLAP_CHARS
        assert prev.text.endswith(overlap)
        assert overlap[0].isupper()  # starts at a sentence start
        assert overlap[-1] in '.?!…"'  # whole sentences only


def test_no_overlap_when_the_last_sentence_is_too_long() -> None:
    long_sentence = "kata " * 200 + "akhir."  # > OVERLAP_CHARS, one sentence
    text = (long_sentence + " ") * 4
    chunks = chunk_text(text, paged=False)
    check_invariants(text, chunks, paged=False)
    for prev, nxt in zip(chunks, chunks[1:], strict=False):
        assert nxt.char_start >= prev.char_end


def test_long_line_without_punctuation_is_cut_at_whitespace() -> None:
    text = " ".join(f"kata{i}" for i in range(2000))
    chunks = chunk_text(text, paged=False)
    check_invariants(text, chunks, paged=False)
    assert len(chunks) > 1
    for chunk in chunks:
        assert chunk.text.split()[0].startswith("kata")
        assert text[chunk.char_end : chunk.char_end + 1] in ("", " ")  # whole words


def test_text_without_whitespace_is_hard_cut() -> None:
    text = "x" * 10_000
    chunks = chunk_text(text, paged=False)
    check_invariants(text, chunks, paged=False)
    assert "".join(c.text for c in chunks) == text


def test_hard_cut_keeps_combining_marks_with_their_base() -> None:
    text = "é" * 3000  # "é" as base + combining acute accent
    chunks = chunk_text(text, paged=False)
    check_invariants(text, chunks, paged=False)
    assert all(not unicodedata.combining(c.text[0]) for c in chunks)


def test_cjk_sentences_without_spaces_are_cut_at_full_stops() -> None:
    text = "调查报告显示预算存在差异。" * 400
    chunks = chunk_text(text, paged=False)
    check_invariants(text, chunks, paged=False)
    assert all(c.text.endswith("。") for c in chunks)


def test_pages_are_hard_boundaries_and_numbered() -> None:
    rng = random.Random(3)
    pages = [paragraph(rng, 3), paragraph(rng, 3), "", paragraph(rng, 30)]
    text = "\f".join(pages)
    chunks = chunk_text(text, paged=True)
    check_invariants(text, chunks, paged=True)
    assert chunks[0].page == 1 and chunks[1].page == 2
    assert {c.page for c in chunks[2:]} == {4}  # the empty page 3 has no chunk
    assert chunks[0].text == pages[0] and chunks[1].text == pages[1]


def test_unpaged_text_has_no_page_numbers() -> None:
    chunks = chunk_text("Halaman satu.\fHalaman dua.", paged=False)
    assert [(c.text, c.page) for c in chunks] == [("Halaman satu.", None), ("Halaman dua.", None)]


def test_output_is_deterministic() -> None:
    rng = random.Random(4)
    text = "\n\n".join(paragraph(rng, rng.randint(1, 12)) for _ in range(20))
    assert chunk_text(text, paged=False) == chunk_text(text, paged=False)


def test_random_texts_keep_every_invariant() -> None:
    rng = random.Random(20261117)
    separators = [" ", " ", " ", "\n", "\n\n", "\n \n", "\t", "\f"]
    for _ in range(300):
        parts = []
        for _ in range(rng.randint(0, 80)):
            kind = rng.random()
            if kind < 0.7:
                parts.append(sentence(rng, rng.randint(1, 40)))
            elif kind < 0.8:
                parts.append("y" * rng.randint(1, 3000))  # tables, URLs, base64
            else:
                parts.append("数据" * rng.randint(1, 50) + "。")
            parts.append(rng.choice(separators))
        text = "".join(parts)
        paged = rng.random() < 0.5
        check_invariants(text, chunk_text(text, paged=paged), paged=paged)


# --- split_in_two ---------------------------------------------------------------


def test_split_prefers_the_strongest_boundary_near_the_middle() -> None:
    rng = random.Random(5)
    first, second = paragraph(rng, 5), paragraph(rng, 5)
    text = f"{first}\n\n{second}"
    [chunk] = chunk_text(text, paged=False)

    left, right = split_in_two(text, chunk)

    assert (left.text, right.text) == (first, second)
    assert left.text == text[left.char_start : left.char_end]
    assert right.text == text[right.char_start : right.char_end]
    assert left.ordinal == right.ordinal == chunk.ordinal


def test_split_falls_back_to_a_hard_cut_in_the_middle() -> None:
    text = "z" * 1000
    [chunk] = chunk_text(text, paged=False)
    left, right = split_in_two(text, chunk)
    assert (len(left.text), len(right.text)) == (500, 500)


def test_split_keeps_the_page() -> None:
    text = "a\fBagian pertama. Bagian kedua."
    chunk = chunk_text(text, paged=True)[1]
    left, right = split_in_two(text, chunk)
    assert (left.text, left.page, right.text, right.page) == (
        "Bagian pertama.",
        2,
        "Bagian kedua.",
        2,
    )


def test_a_one_character_chunk_cannot_be_split() -> None:
    [chunk] = chunk_text("x", paged=False)
    with pytest.raises(ValueError, match="cannot be split"):
        split_in_two("x", chunk)
