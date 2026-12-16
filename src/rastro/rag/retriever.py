"""Search the corpus by words (BM25), by meaning (embeddings) or both (rank fusion)."""

import logging
from collections import Counter
from collections.abc import Sequence
from dataclasses import replace
from functools import lru_cache
from pathlib import Path
from typing import Literal

from rastro.config import OLLAMA_BASE_URL, get_settings
from rastro.rag.citations import cited_articles, constitution_references
from rastro.rag.corpus import CORPUS_DIR, Passage, load_passages
from rastro.rag.dense import (
    BATCH,
    Embedder,
    EmbeddingError,
    OllamaEmbedder,
    digest,
    load_vectors,
    save_vectors,
    similarity,
)
from rastro.rag.lexical import BM25, expand

log = logging.getLogger(__name__)

Mode = Literal["lexical", "dense", "hybrid"]
VECTORS_FILE = Path(__file__).parent / "vectors.json"
TOP_K = 6
# Reciprocal rank fusion: how much each list contributes, and from how deep.
RRF_K = 60
CANDIDATES = 20
CONSTITUTION = "cf-1988"
# Characters one search may add by sending more of the articles that were cut in parts.
EXTRA_CHARS = 2500
# How many passages must cite an article of the Constitution for it to be brought in.
MIN_REFERENCES = 2


class Library:
    def __init__(
        self,
        passages: Sequence[Passage],
        embedder: Embedder | None = None,
        vectors_file: Path = VECTORS_FILE,
        mode: Mode = "dense",
    ) -> None:
        self.passages = list(passages)
        self.mode = mode
        self._embedder = embedder
        self._vectors_file = vectors_file
        self._bm25 = BM25([p.search_text for p in self.passages])
        stored = load_vectors(vectors_file, embedder.model) if embedder else {}
        self._vectors = [stored.get(digest(p.search_text)) for p in self.passages]

    @property
    def indexed(self) -> bool:
        """Whether every passage has a vector, so search by meaning covers the whole corpus."""
        return bool(self._vectors) and all(vector is not None for vector in self._vectors)

    def build_index(self) -> int:
        """Embed the passages that changed since the last run; return how many."""
        if self._embedder is None:
            raise EmbeddingError("No embedding model is configured")
        missing = [i for i, vector in enumerate(self._vectors) if vector is None]
        for start in range(0, len(missing), BATCH):
            batch = missing[start : start + BATCH]
            vectors = self._embedder.embed([self.passages[i].search_text for i in batch])
            for index, vector in zip(batch, vectors, strict=True):
                self._vectors[index] = vector
        save_vectors(
            self._vectors_file,
            self._embedder.model,
            {
                digest(p.search_text): v
                for p, v in zip(self.passages, self._vectors, strict=True)
                if v is not None
            },
        )
        return len(missing)

    def search(self, query: str, k: int = TOP_K, mode: Mode | None = None) -> list[Passage]:
        return self.search_with_mode(query, k, mode)[0]

    def search_with_mode(
        self, query: str, k: int = TOP_K, mode: Mode | None = None
    ) -> tuple[list[Passage], Mode]:
        """The best passages and the method really used: without the embedding server or the
        index, search falls back to words only."""
        wanted = mode or self.mode
        by_words = [index for index, _ in self._bm25.rank(query)]
        by_meaning = self._rank_by_meaning(query) if wanted != "lexical" else None
        if by_meaning is None:
            order, used = by_words, "lexical"
        elif wanted == "dense":
            order, used = by_meaning, "dense"
        else:
            order, used = fuse(by_words[:CANDIDATES], by_meaning[:CANDIDATES]), "hybrid"
        order = self._named_first(query, order)
        found = self._follow_references(self._best_per_article(order, k), order)
        return self._widen(found), used

    def _named_first(self, query: str, order: list[int]) -> list[int]:
        """ "O que diz o art. 166-A?" must not lose that article to a similar one."""
        named = set(cited_articles(query))
        if not named:
            return order
        matches = [
            index
            for index, passage in enumerate(self.passages)
            if named & set(cited_articles(passage.artigo))
        ]
        position = {index: place for place, index in enumerate(order)}
        matches.sort(key=lambda index: position.get(index, len(order)))
        return [*matches, *(index for index in order if index not in matches)]

    def _follow_references(self, found: list[Passage], order: list[int]) -> list[Passage]:
        """Norms built on an article of the Constitution say so: when enough of the passages
        cite one that was not found, it takes the last place."""
        counts = Counter(
            number for passage in found for number in constitution_references(passage.text)
        )
        have = {passage.ref for passage in found}
        for number, times in counts.most_common():
            if times < MIN_REFERENCES:
                break
            position = {index: place for place, index in enumerate(order)}
            matches = [
                index
                for index, passage in enumerate(self.passages)
                if passage.doc_id == CONSTITUTION and number in cited_articles(passage.artigo)
            ]
            if not matches:
                continue
            best = self.passages[min(matches, key=lambda i: position.get(i, len(order)))]
            if best.ref not in have:
                return [*found[:-1], best]
        return found

    def _widen(self, found: list[Passage]) -> list[Passage]:
        """The answer is often next to the part that matched: send the whole article, or the
        part before it too, while the budget lasts. The Constitution first, the source the
        other norms rest on, then the best passages."""
        budget = EXTRA_CHARS
        widened = list(found)
        for place in sorted(range(len(found)), key=lambda i: found[i].doc_id != CONSTITUTION):
            passage = found[place]
            chosen = self.passages.index(passage)
            whole = [i for i, other in enumerate(self.passages) if other.ref == passage.ref]
            before = [i for i in (chosen - 1, chosen) if i in whole]
            for parts in (whole, before):
                text = self._join(parts)
                extra = len(text) - len(passage.text)
                if len(parts) > 1 and extra <= budget:
                    budget -= extra
                    widened[place] = replace(passage, text=text)
                    break
        return widened

    def _join(self, parts: Sequence[int]) -> str:
        """Consecutive parts of an article, without the opening line each one repeats."""
        first, *rest = [self.passages[i].text for i in parts]
        return "\n".join([first, *(text.partition("\n")[2] for text in rest)])

    def _best_per_article(self, order: Sequence[int], k: int) -> list[Passage]:
        """Parts of one long article would otherwise take every place."""
        seen: set[str] = set()
        best: list[Passage] = []
        for index in order:
            passage = self.passages[index]
            if passage.ref not in seen:
                seen.add(passage.ref)
                best.append(passage)
            if len(best) == k:
                break
        return best

    def _rank_by_meaning(self, query: str) -> list[int] | None:
        if self._embedder is None or not self.indexed:
            return None
        try:
            [wanted] = self._embedder.embed([expand(query)])
        except EmbeddingError as error:
            log.warning("searching by words only: %s", error)
            return None
        scores = [similarity(wanted, vector) for vector in self._vectors if vector is not None]
        return sorted(range(len(scores)), key=lambda i: (-scores[i], i))


def fuse(*rankings: Sequence[int]) -> list[int]:
    scores: dict[int, float] = {}
    for ranking in rankings:
        for position, index in enumerate(ranking, start=1):
            scores[index] = scores.get(index, 0.0) + 1 / (RRF_K + position)
    return sorted(scores, key=lambda index: (-scores[index], index))


@lru_cache
def load_library(directory: Path = CORPUS_DIR) -> Library | None:
    """The shared library, or None when there is no corpus: the agent then works without it."""
    passages = load_passages(directory)
    if not passages:
        return None
    settings = get_settings()
    url = settings.rag_embedding_url or settings.secret("OLLAMA_BASE_URL") or OLLAMA_BASE_URL
    model = settings.rag_embedding_model
    embedder = OllamaEmbedder(url, model, timeout=15) if model else None
    return Library(passages, embedder, mode=settings.rag_mode)
