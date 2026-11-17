"""Splitting an answer into cited sentences (app/rag/support.py)."""

from app.rag.support import claims, cosine, lexical_coverage, passage_sentences


def test_each_sentence_with_citations_is_a_claim() -> None:
    answer = "Audit menemukan selisih [S1]. Pemerintah berjanji klarifikasi [S2, S3]. Tanpa sitasi."
    found = claims(answer)
    assert [(c.text, c.labels) for c in found] == [
        ("Audit menemukan selisih.", [1]),
        ("Pemerintah berjanji klarifikasi.", [2, 3]),
    ]
    assert answer[found[0].start : found[0].end] == "Audit menemukan selisih [S1]."


def test_a_marker_alone_joins_the_sentence_before_or_after_it() -> None:
    after = claims("Audit menemukan selisih anggaran. [S1]\nKalimat lain tanpa sitasi.")
    assert [(c.text, c.labels) for c in after] == [("Audit menemukan selisih anggaran.", [1])]
    before = claims("[S5] A single reported path may be sent without attributes.")
    assert [(c.text, c.labels) for c in before] == [
        ("A single reported path may be sent without attributes.", [5])
    ]


def test_line_breaks_and_lists_separate_claims() -> None:
    found = claims("- Selisih Rp 3 miliar ditemukan [S1]\n- Tiga kecamatan terdampak banjir [S2]")
    assert [c.labels for c in found] == [[1], [2]]


def test_cosine() -> None:
    assert cosine([1.0, 0.0], [1.0, 0.0]) == 1.0
    assert cosine([1.0, 0.0], [0.0, 1.0]) == 0.0
    assert cosine([0.0, 0.0], [1.0, 0.0]) == 0.0


def test_passages_are_compared_sentence_by_sentence() -> None:
    passage = (
        "Of the request methods defined by this specification, the GET, HEAD, OPTIONS, and "
        "TRACE methods are defined to be safe. Request methods are considered safe if their "
        "defined semantics are essentially read-only."
    )
    pieces = passage_sentences(passage)
    assert pieces[0] == passage  # the whole passage stays a candidate
    assert pieces[1].startswith("Of the request methods") and len(pieces) == 3
    assert passage_sentences("One short sentence only.") == ["One short sentence only."]


def test_lexical_coverage_counts_words_and_numbers() -> None:
    passage = "Audit menemukan selisih Rp 3 miliar di tiga kecamatan pada 2025."
    assert lexical_coverage("Selisih 3 miliar, tiga kecamatan", passage) == 1.0
    assert lexical_coverage("HTTP cache rules", passage) == 0.0
    assert lexical_coverage("", passage) == 0.0
    # A list spread over several cited passages is covered by their union.
    union = "now available in Persian. now available in Russian. now available in German."
    assert lexical_coverage("Persian, Russian, and German", union) == 1.0


def test_a_one_word_answer_is_a_claim() -> None:
    """Live: "Binance [S1]" answered "who lost US$ 6.36 billion?" and was hidden because
    claims needed three words."""
    assert [(c.text, c.labels) for c in claims("Binance [S1]")] == [("Binance", [1])]
    assert [(c.text, c.labels) for c in claims("[S2]")] == []
