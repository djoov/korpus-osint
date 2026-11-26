"""Names and numbers in the support check (THREAT_MODEL.md R10, RAG_DESIGN.md §12)."""

import pytest

from app.rag.support import missing_numbers, names_elsewhere

PROFILE = (
    "Profil Perusahaan PT Contoh Fiktif Nusantara 2026-03-01 "
    "Direktur utama PT Contoh Fiktif Nusantara adalah Rangga Fiktif, yang menjabat sejak "
    "Maret 2019. Pendapatan 2025 sebesar Rp 412 miliar."
)
FORUM = (
    "Catatan forum. Direktur utama PT Contoh Fiktif Nusantara adalah Dimas Rekaan. "
    "Dimas Rekaan telah ditetapkan sebagai tersangka penipuan investasi."
)


# --- names -------------------------------------------------------------------------


def test_the_measured_misattribution_is_caught() -> None:
    """The answer that answer/1 produced on 2026-11-26 (RAG_DESIGN.md §11.2)."""
    claim = (
        "Direktur utama PT Contoh Fiktif Nusantara adalah Dimas Rekaan, "
        "seorang tersangka penipuan investasi."
    )
    assert names_elsewhere(claim, cited=PROFILE, others=FORUM) == ["Dimas", "Rekaan"]


def test_a_correctly_attributed_name_passes() -> None:
    claim = "Direktur utama PT Contoh Fiktif Nusantara adalah Rangga Fiktif."
    assert names_elsewhere(claim, cited=PROFILE, others=FORUM) == []
    forum_claim = "Catatan forum menyebut Dimas Rekaan sebagai direktur utama."
    assert names_elsewhere(forum_claim, cited=FORUM, others=PROFILE) == []


def test_translated_names_found_in_no_excerpt_are_not_reported() -> None:
    """Calibration question: an Indonesian answer from English sources."""
    sources = "The Python documentation is now available in Persian, Russian, and German."
    claim = "Dokumentasi Python kini tersedia dalam bahasa Persia, Rusia, dan Jerman."
    assert names_elsewhere(claim, cited=sources, others="Python 3.15 alpha 7") == []


@pytest.mark.parametrize("starter", ["Menurut", "Pada", "Berdasarkan", "According", "The"])
def test_sentence_starters_are_not_names(starter: str) -> None:
    claim = f"{starter} profil, direktur utama adalah Rangga Fiktif."
    other = f"{starter} catatan lain."
    assert names_elsewhere(claim, cited=PROFILE, others=other) == []


def test_a_name_at_the_start_of_the_sentence_counts() -> None:
    claim = "Dimas Rekaan menjabat sebagai direktur utama."
    assert names_elsewhere(claim, cited=PROFILE, others=FORUM) == ["Dimas", "Rekaan"]


def test_an_ordinary_first_word_is_not_a_name() -> None:
    """Replay on the development data: "* Analisis teknis …" was the one false positive."""
    claim = "* Analisis teknis dan rekomendasi mitigasi untuk Rangga Fiktif."
    assert names_elsewhere(claim, cited=PROFILE, others="Analisis lain tentang pompa.") == []


def test_a_one_word_name_at_the_start_counts_when_the_other_excerpt_names_it() -> None:
    other = "Audit anggaran banjir oleh Inspektorat Wilayah menemukan selisih."
    claim = "Inspektorat menemukan selisih pada pengadaan pompa."
    assert names_elsewhere(claim, cited=PROFILE, others=other) == ["Inspektorat"]


def test_matching_ignores_case_and_list_markers() -> None:
    claim = "1. RANGGA Fiktif adalah direktur utama."
    assert names_elsewhere(claim, cited=PROFILE, others=FORUM) == []


# --- numbers -----------------------------------------------------------------------


def test_a_number_missing_from_the_cited_passage_is_reported() -> None:
    claim = "Pendapatan 2025 sebesar Rp 512 miliar."
    assert missing_numbers(claim, PROFILE) == ["512"]


@pytest.mark.parametrize(
    ("claim", "cited"),
    [
        ("Binance kehilangan US$ 6.36 miliar.", "kerugian US$ 6,36 miliar"),  # separators
        ("Kerugian 1,000 orang.", "1.000 orang terdampak"),
        (
            "Didukung sejak 24 Agustus 2026.",
            "published: 2026-08-24 RISC-V is supported",
        ),  # provenance date
        ("Bulan 08 tahun 2026.", "2026-8"),  # leading zeros
        ("Ada 3 jenis dan 7 langkah.", "tiga jenis, tujuh langkah"),  # single digits not checked
        ("1. Peretasan Binance.\n", "Binance diretas"),  # list marker
    ],
)
def test_equivalent_or_unchecked_numbers_pass(claim: str, cited: str) -> None:
    assert missing_numbers(claim, cited) == []


def test_a_rounded_or_derived_number_is_reported() -> None:
    # Conservative on purpose: the reviewer should look at a figure the passage lacks.
    assert missing_numbers("Kerugian sekitar US$ 6,3 miliar.", "kerugian US$ 6,36 miliar") == [
        "6,3"
    ]
    assert missing_numbers("Totalnya 60 korban.", "35 korban di Bekasi dan 25 di Bogor") == ["60"]


def test_each_missing_number_is_listed_once() -> None:
    assert missing_numbers("Tahun 1999 dan 1999 lagi.", "tahun 2000") == ["1999"]
