"""Does a cited passage support the sentence that cites it? (RAG_DESIGN.md §12.)

The 4B answering model sometimes attaches a statement to the wrong excerpt (4A live
check). Each sentence of the answer that carries citations is compared with the
excerpts it cites, using the embedding model: BGE-M3 is cross-lingual, so an Indonesian
answer is compared fairly with an English source, where comparing words would fail.
A sentence is supported when its similarity to at least one cited excerpt reaches the
threshold. This is a check for obvious misattribution, not proof: the reviewer still
reads the passage.
"""

import re
from dataclasses import dataclass

_CITATION = re.compile(r"\[\s*(S\d+(?:\s*,\s*S\d+)*)\s*\]")
_NUMBER = re.compile(r"\d+")
# Sentence ends: terminal punctuation followed by whitespace, or a line break.
_SENTENCE_END = re.compile(r"(?<=[.!?…])\s+|\n+")
_WORD = re.compile(r"\w+")
_SPACE_BEFORE_PUNCT = re.compile(r"\s+([.,;:!?…])")
# A piece with no words is only citation markers (e.g. "[S1]" after the full stop) and
# joins a neighbouring sentence. One word is a claim: "Binance [S1]" answers "who?".
MIN_CLAIM_WORDS = 1


@dataclass
class Claim:
    start: int  # offsets into the answer text
    end: int
    text: str  # the sentence without its citation markers
    labels: list[int]  # excerpt numbers cited in it


def claims(answer: str) -> list[Claim]:
    """Sentences with citations. A marker standing alone (e.g. "[S1]" after the full
    stop) is attached to the sentence before it, or after it if there is none."""
    spans: list[tuple[int, int]] = []
    position = 0
    for match in _SENTENCE_END.finditer(answer):
        spans.append((position, match.start()))
        position = match.end()
    spans.append((position, len(answer)))

    sentences: list[Claim] = []
    for start, end in spans:
        piece = answer[start:end]
        if not piece.strip():
            continue
        labels = [int(n) for m in _CITATION.finditer(piece) for n in _NUMBER.findall(m.group(1))]
        text = _SPACE_BEFORE_PUNCT.sub(r"\1", " ".join(_CITATION.sub(" ", piece).split()))
        sentences.append(Claim(start, end, text, list(dict.fromkeys(labels))))

    result: list[Claim] = []
    pending: list[int] = []  # labels from marker-only pieces before any sentence
    for sentence in sentences:
        if len(_WORD.findall(sentence.text)) < MIN_CLAIM_WORDS:
            if sentence.labels and result:
                result[-1].labels.extend(n for n in sentence.labels if n not in result[-1].labels)
                result[-1].end = sentence.end
            else:
                pending.extend(sentence.labels)
            continue
        if pending:
            sentence.labels = list(dict.fromkeys(pending + sentence.labels))
            pending = []
        result.append(sentence)
    return [c for c in result if c.labels]


MAX_PASSAGE_SENTENCES = 15
MIN_SENTENCE_CHARS = 20
# Share of a claim's words found in the cited passages that counts as support. Catches
# short answers (a list of names, a figure) that a sentence vector judges poorly.
LEXICAL_MIN = 0.8


def passage_sentences(passage: str) -> list[str]:
    """The passage itself plus its sentences, for comparing a claim with the closest one.
    A short claim compared with a whole 1,500-character passage scores low even when the
    passage states it (calibration, RAG_DESIGN.md §17)."""
    pieces = [p.strip() for p in _SENTENCE_END.split(passage)]
    sentences = [p for p in pieces if len(p) >= MIN_SENTENCE_CHARS][:MAX_PASSAGE_SENTENCES]
    return [passage, *sentences] if len(sentences) > 1 else [passage]


# Function words carry no claim; counting them would let any passage "cover" a list.
_FUNCTION_WORDS = frozenset(
    "and the for with that this are was were from has have not but its into than then "
    "dan yang atau untuk dengan dari pada ini itu adalah dalam oleh juga akan tidak telah "
    "sebagai karena serta".split()
)


def _content_words(text: str) -> set[str]:
    return {
        word
        for word in (w.lower() for w in _WORD.findall(text))
        if (len(word) >= 3 or word.isdigit()) and word not in _FUNCTION_WORDS
    }


def lexical_coverage(claim: str, passages: str) -> float:
    """Share of the claim's words (3+ letters, or numbers) that occur in the passages."""
    words = _content_words(claim)
    return len(words & _content_words(passages)) / len(words) if words else 0.0


def cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    norm = (sum(x * x for x in a) * sum(y * y for y in b)) ** 0.5
    return dot / norm if norm else 0.0
