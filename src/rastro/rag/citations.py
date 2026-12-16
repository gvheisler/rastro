"""Check that the articles an answer cites are in the passages it was given."""

import re
from collections.abc import Sequence

from rastro.rag.corpus import Passage

_ARTICLE = r"\d+(?:\.\d{3})*(?:\s?[º°]|o\b)?(?:-[A-Z]\b)?"
_CITATION = re.compile(
    rf"\b(?:arts?\.|artigos?)\s*({_ARTICLE}(?:(?:\s*,\s*|\s+e\s+|\s+a\s+)(?:arts?\.\s*)?{_ARTICLE})*)",
    re.IGNORECASE,
)


def cited_articles(text: str) -> list[str]:
    """Article numbers written after "art." or "artigo", as "166-A" or "58"."""
    found: dict[str, None] = {}
    for match in _CITATION.finditer(text):
        for number in re.findall(_ARTICLE, match[1]):
            found[re.sub(r"[\s.º°o]", "", number).upper()] = None
    return list(found)


def unverified_citations(text: str, passages: Sequence[Passage]) -> tuple[str, ...]:
    """Cited articles that are neither one of the passages nor mentioned inside one."""
    known = set()
    for passage in passages:
        known.update(cited_articles(passage.artigo))
        known.update(cited_articles(passage.text))
    return tuple(number for number in cited_articles(text) if number not in known)
