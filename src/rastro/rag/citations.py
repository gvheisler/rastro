"""Check that the articles an answer cites are in the passages it was given."""

import re
from collections.abc import Sequence

from rastro.rag.corpus import Passage

_ARTICLE = r"\d+(?:\.\d{3})*(?:\s?[º°]|o\b)?(?:-[A-Z]\b)?"
# "art. 166-A, 70% das transferências": the 70 is not a second article.
_NOT_A_QUANTITY = r"(?!\d+(?:[.,]\d+)*\s*(?:%|por cento|dias|meses|anos|mil))"
_MORE = rf"(?:\s*,\s*|\s+e\s+|\s+a\s+)(?:arts?\.\s*)?{_NOT_A_QUANTITY}{_ARTICLE}"
_CITATION = re.compile(rf"\b(?:arts?\.|artigos?)\s*({_ARTICLE}(?:{_MORE})*)", re.IGNORECASE)


_OF_THE_CONSTITUTION = re.compile(
    r"\bart(?:\.|igo)\s*(\d+(?:-[A-Z]\b)?)(?:(?!\bart)[^.;]){0,80}?\bConstitui", re.IGNORECASE
)


def constitution_references(text: str) -> set[str]:
    """Articles of the Constitution this text is built on: "art. 166-A da Constituição"."""
    return {number.upper() for number in _OF_THE_CONSTITUTION.findall(text)}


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
