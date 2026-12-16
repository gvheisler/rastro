"""BM25 over Portuguese legal text, with light stemming and a few domain synonyms."""

import math
import re
import unicodedata
from collections import Counter
from collections.abc import Sequence

K1 = 1.5
B = 0.75
MIN_STEM = 3

_STOPWORDS_TEXT = (
    "a ao aos as com como da das de dela dele do dos e ela ele em entre essa esse esta este eu "
    "foi ha isso ja la lhe mais mas me mesmo na nas nem no nos o os ou para pela pelas pelo "
    "pelos por qual quais quando que quem sao se sem ser seu seus sobre sua suas tambem te tem "
    "ter um uma umas uns voce diz pode posso sera seja"
)
STOPWORDS = frozenset(_STOPWORDS_TEXT.split())
# What people say, then what the law says. Only words the norms never use.
SYNONYMS = {
    "pix": "transferencias especiais",
    "impositiva": "execucao obrigatoria",
    "impositivas": "execucao obrigatoria",
    "travada": "impedimento",
    "travadas": "impedimento",
    "barrada": "impedimento",
    "barradas": "impedimento",
    "secreto": "emendas de relator",
}
_SUFFIXES = ("amentos", "imentos", "amento", "imento", "acoes", "acao")
_ENDINGS = ("ados", "adas", "idos", "idas", "ado", "ada", "ido", "ida", "ar", "er", "ir")


def normalize(text: str) -> str:
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return plain.lower()


def stem(word: str) -> str:
    """Enough to match "pagos", "pago" and "pagar"; not a full stemmer."""
    if word[:1].isdigit():
        return word
    for suffix in _SUFFIXES:
        if word.endswith(suffix) and len(word) - len(suffix) >= MIN_STEM:
            return word[: -len(suffix)]
    for plural, singular in (("oes", "ao"), ("ais", "al"), ("eis", "el")):
        if word.endswith(plural) and len(word) > len(plural):
            return word[: -len(plural)] + singular
    for ending in _ENDINGS:
        if word.endswith(ending) and len(word) - len(ending) >= MIN_STEM:
            return word[: -len(ending)]
    if word.endswith("s") and len(word) > 3:
        word = word[:-1]
    if word[-1:] in "aeo" and len(word) > MIN_STEM:
        word = word[:-1]
    return word


def tokenize(text: str) -> list[str]:
    # "166-A" is one token: the article a person asks for by name.
    words = re.findall(r"\d+-[a-z]\b|[a-z0-9]+", normalize(text))
    return [stem(word) for word in words if word not in STOPWORDS]


def expand(query: str) -> str:
    """The query with the legal wording of colloquial terms appended."""
    words = set(re.findall(r"[a-z]+", normalize(query)))
    extra = dict.fromkeys(legal for said, legal in SYNONYMS.items() if said in words)
    return " ".join([query, *extra])


class BM25:
    def __init__(self, documents: Sequence[str]) -> None:
        self._terms = [Counter(tokenize(document)) for document in documents]
        self._lengths = [sum(terms.values()) for terms in self._terms]
        self._average = sum(self._lengths) / max(len(self._lengths), 1) or 1.0
        frequency = Counter(term for terms in self._terms for term in terms)
        total = len(self._terms)
        self._idf = {
            term: math.log(1 + (total - count + 0.5) / (count + 0.5))
            for term, count in frequency.items()
        }

    def rank(self, query: str) -> list[tuple[int, float]]:
        """(document index, score) of the documents sharing a term with the query, best first."""
        terms = set(tokenize(expand(query)))
        scores = []
        for index, document in enumerate(self._terms):
            norm = K1 * (1 - B + B * self._lengths[index] / self._average)
            score = sum(
                self._idf[term] * document[term] * (K1 + 1) / (document[term] + norm)
                for term in terms
                if term in document
            )
            if score > 0:
                scores.append((index, score))
        return sorted(scores, key=lambda item: (-item[1], item[0]))
