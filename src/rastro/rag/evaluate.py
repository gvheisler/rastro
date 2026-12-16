"""How often search brings the right article: hit rate, recall and MRR per method."""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from rastro.rag.retriever import TOP_K, Library, Mode


@dataclass(frozen=True)
class Case:
    id: str
    question: str
    expected: tuple[str, ...]


@dataclass(frozen=True)
class Score:
    mode: Mode
    cases: int
    # Share of questions with at least one expected article in the first k passages.
    hit: float
    # Share of all expected articles found in the first k passages.
    recall: float
    # Mean of 1/position of the first expected article; 0 when it is not in the first k.
    mrr: float
    misses: tuple[str, ...]


def load_cases(path: Path) -> list[Case]:
    import yaml  # development only: the app image has no need for it

    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    items = data["perguntas"] if isinstance(data, dict) else data
    return [Case(i["id"], i["pergunta"], tuple(i.get("esperado") or ())) for i in items]


def evaluate(library: Library, cases: Sequence[Case], mode: Mode, k: int = TOP_K) -> Score:
    """Score the questions the corpus can answer; the others have no right article."""
    answerable = [case for case in cases if case.expected]
    hits, found, expected, reciprocal, misses = 0, 0, 0, 0.0, []
    for case in answerable:
        passages, used = library.search_with_mode(case.question, k, mode)
        if used != mode:
            raise RuntimeError(f"{mode} search is not available: run `rastro rag index` first")
        refs = [passage.ref for passage in passages]
        positions = [refs.index(ref) + 1 for ref in case.expected if ref in refs]
        expected += len(case.expected)
        found += len(positions)
        if positions:
            hits += 1
            reciprocal += 1 / min(positions)
        else:
            misses.append(case.id)
    total = max(len(answerable), 1)
    return Score(
        mode,
        len(answerable),
        hits / total,
        found / max(expected, 1),
        reciprocal / total,
        tuple(misses),
    )


def table(scores: Sequence[Score], k: int = TOP_K) -> str:
    lines = [
        f"| Busca | Acerto@{k} | Recall@{k} | MRR | Perguntas |",
        "| --- | --- | --- | --- | --- |",
    ]
    lines += [
        f"| {s.mode} | {s.hit:.0%} | {s.recall:.0%} | {s.mrr:.2f} | {s.cases} |" for s in scores
    ]
    return "\n".join(lines)
