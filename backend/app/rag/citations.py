"""Checking the citations in a generated answer (RAG_DESIGN.md §12).

The model is asked to cite as `[S<n>]`. Accepted forms: `[S1]`, `[S1, S3]`, `[S1,3]`,
`[S1][S3]` (the last is two brackets). gpt-oss (Groq, ADR-0007) writes lenticular or
full-width brackets, sometimes with a `†` location suffix: `【S2】`, `［S2］`, `【S2†L3】`;
they are accepted and rewritten as `[S2]`. A number that was given to the model is a valid
citation. Any other number is removed from the text and counted: the model referred to
an excerpt it was never shown, which would read as a fabricated source.
"""

import re
from dataclasses import dataclass

from app.rag.prompt import INSUFFICIENT

# A bracket whose content starts with S<n> and continues with comma-separated numbers.
_BRACKET = re.compile(
    r"\s?[\[【［]\s*(S\s*\d+(?:\s*[,;]\s*S?\s*\d+)*)\s*(?:†[^\]】］]*)?[\]】］]", re.IGNORECASE
)
_NUMBER = re.compile(r"\d+")


@dataclass(frozen=True)
class CheckedAnswer:
    text: str  # with invalid citations removed
    cited: frozenset[int]  # valid excerpt numbers, 1-based
    dropped: int  # citations of numbers the model was not given
    declined: bool  # the model said the excerpts do not answer


def check_citations(raw: str, given: int) -> CheckedAnswer:
    """Validate `[S<n>]` citations against excerpts 1..given."""
    cited: set[int] = set()
    dropped = 0

    def rewrite(match: re.Match[str]) -> str:
        nonlocal dropped
        numbers = [int(n) for n in _NUMBER.findall(match.group(1))]
        valid = [n for n in dict.fromkeys(numbers) if 1 <= n <= given]
        dropped += len(numbers) - len([n for n in numbers if 1 <= n <= given])
        cited.update(valid)
        if not valid:
            return ""
        leading = " " if match.group(0)[0].isspace() else ""
        return leading + "[" + ", ".join(f"S{n}" for n in valid) + "]"

    text = _BRACKET.sub(rewrite, raw).strip()
    declined = INSUFFICIENT in raw.upper().replace(" ", "_") and not cited
    return CheckedAnswer(text=text, cited=frozenset(cited), dropped=dropped, declined=declined)
