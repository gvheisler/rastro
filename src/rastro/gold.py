"""A gold set to measure whether models are right, not only how long they took.

Each question names a reference SQL. Its result, run on the database now, is the answer
key; an answer is right when the result the agent itself obtained contains it. Refusals are
right when the agent refused. The judge never reads the model's prose for correctness; it
only checks whether the text quotes a number of the key (`cited`)."""

import csv
import re
import tomllib
import unicodedata
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

from psycopg import Connection

from rastro.agent.run import Answer
from rastro.agent.tools import run_query
from rastro.bench import percentile

Kind = Literal["value", "series", "ranking", "refusal"]
KINDS = ("value", "series", "ranking", "refusal")
TOLERANCE = 0.01  # one centavo


class GoldError(ValueError):
    """The gold file is malformed."""


@dataclass(frozen=True)
class GoldQuestion:
    id: str
    question: str
    kind: Kind
    type: str = ""
    sql: str = ""
    alt_sql: tuple[str, ...] = ()
    expected: str = ""


@dataclass(frozen=True)
class Verdict:
    correct: bool
    reason: str
    # Whether the text quotes a number of the key; None when there is nothing to quote.
    cited: bool | None = None


Reference = list[tuple[Any, ...]]


def load_gold(path: Path) -> list[GoldQuestion]:
    try:
        data = tomllib.loads(path.read_text("utf-8"))
        questions = [
            GoldQuestion(
                **{**fields, "alt_sql": tuple(fields.get("alt_sql", ()))},
            )
            for fields in data.get("questions", [])
        ]
    except (tomllib.TOMLDecodeError, TypeError) as error:
        raise GoldError(f"invalid gold file {path}: {error}") from error
    ids = [question.id for question in questions]
    if len(ids) != len(set(ids)):
        raise GoldError("question ids must be unique")
    for question in questions:
        if question.kind not in KINDS:
            raise GoldError(f"{question.id}: unknown kind {question.kind!r}")
        if (question.kind == "refusal") == bool(question.sql):
            raise GoldError(f"{question.id}: a refusal has no sql, any other kind needs one")
    return questions


def references(conn: Connection, question: GoldQuestion) -> list[Reference]:
    """The answer keys of a question: the reference SQL's result, then each alternative's."""
    return [
        [tuple(row) for row in run_query(conn, sql).rows]
        for sql in (question.sql, *question.alt_sql)
        if sql
    ]


MONEY = re.compile(r"\d+\.\d{2}\b")


def drift(question: GoldQuestion, keys: Sequence[Reference]) -> list[str]:
    """Amounts written in `expected` that the reference SQL no longer returns: the data changed
    since the gold set was written, or the SQL is wrong."""
    cells = [cell for key in keys for row in key for cell in row if _is_number(cell)]
    return [
        amount
        for amount in MONEY.findall(question.expected)
        if not any(_same(Decimal(amount), cell) for cell in cells)
    ]


def judge(question: GoldQuestion, answer: Answer, keys: Sequence[Reference]) -> Verdict:
    if question.kind == "refusal":
        ok = answer.status == "refused"
        return Verdict(ok, "recusou" if ok else f"status {answer.status}, devia recusar")
    if answer.status != "answered":
        return Verdict(False, f"status {answer.status}")
    ordered = question.kind == "ranking"
    for key in keys:
        if key and _matches(key, answer.rows, ordered):
            return Verdict(True, "resultado bate com o gabarito", _cited(key, answer.text))
    return Verdict(False, "o resultado do agente não contém o gabarito")


def _matches(key: Reference, rows: Sequence[Sequence[Any]], ordered: bool) -> bool:
    used: set[int] = set()
    last = -1
    for wanted in key:
        for i in range(last + 1 if ordered else 0, len(rows)):
            if i not in used and _contains(rows[i], wanted):
                used.add(i)
                last = i
                break
        else:
            return False
    return True


def _contains(row: Sequence[Any], wanted: Sequence[Any]) -> bool:
    free = list(row)
    for cell in wanted:
        for i, candidate in enumerate(free):
            if _same(cell, candidate):
                del free[i]
                break
        else:
            return False
    return True


def _same(wanted: Any, got: Any) -> bool:
    if _is_number(wanted) and _is_number(got):
        return abs(float(wanted) - float(got)) <= TOLERANCE
    if isinstance(wanted, str) and isinstance(got, str):
        return _plain(wanted) == _plain(got)
    return wanted == got


def _is_number(value: Any) -> bool:
    return isinstance(value, int | float | Decimal) and not isinstance(value, bool)


def _plain(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.casefold().strip())
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def _cited(key: Reference, text: str) -> bool:
    """Whether the text quotes any number of the first key row, as Brazilians write it."""
    return any(brazilian(cell) in text for cell in key[0] if _is_number(cell))


def brazilian(number: Any) -> str:
    """1234567.8 -> '1.234.567,80'; whole numbers without decimals: 181 -> '181'."""
    value = Decimal(str(number))
    if value == value.to_integral_value():
        return f"{int(value):,}".replace(",", ".")
    return f"{value:,.2f}".replace(",", "\0").replace(".", ",").replace("\0", ".")


# --- The rows of a run ---------------------------------------------------------------------

COLUMNS = (
    "tag",
    "model_id",
    "provider",
    "model",
    "run",
    "question_id",
    "type",
    "kind",
    "status",
    "correct",
    "reason",
    "cited",
    "latency_s",
    "steps",
    "input_tokens",
    "cached_input_tokens",
    "output_tokens",
    "cost_usd",
    "sql_errors",
    "guard_blocks",
    "filter_blocks",
    "unrequested_filters",
    "sql",
    "answer",
    "error",
)


def csv_row(
    tag: str, model_id: str, run: int, question: GoldQuestion, answer: Answer, verdict: Verdict
) -> list[Any]:
    return [
        tag,
        model_id,
        answer.provider,
        answer.model,
        run,
        question.id,
        question.type,
        question.kind,
        answer.status,
        int(verdict.correct),
        verdict.reason,
        "" if verdict.cited is None else int(verdict.cited),
        answer.latency_s,
        answer.steps,
        answer.input_tokens,
        answer.cached_input_tokens,
        answer.output_tokens,
        "" if answer.cost_usd is None else answer.cost_usd,
        answer.sql_errors,
        answer.guard_blocks,
        answer.filter_blocks,
        " | ".join(answer.unrequested_filters),
        answer.sql,
        answer.text,
        answer.error or "",
    ]


@dataclass(frozen=True)
class ModelSummary:
    tag: str
    model_id: str
    n: int
    correct: int
    answerable: int
    answerable_correct: int
    refusals: int
    refusals_correct: int
    cited: int
    cited_of: int
    failed: int
    latency_p50: float
    latency_p95: float
    input_tokens: float
    cached_tokens: float
    output_tokens: float
    cost_per_question: float | None
    total_cost: float | None
    providers: dict[str, int]

    @property
    def accuracy(self) -> float:
        return self.correct / self.n

    @property
    def cache_share(self) -> float:
        return self.cached_tokens / self.input_tokens if self.input_tokens else 0.0


def read_rows(paths: Sequence[Path]) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for path in paths:
        with path.open(encoding="utf-8", newline="") as file:
            rows += list(csv.DictReader(file))
    return rows


def summarize(rows: Sequence[dict[str, str]]) -> list[ModelSummary]:
    """One summary per (tag, model), in the order they first appear."""
    groups: dict[tuple[str, str], list[dict[str, str]]] = {}
    for row in rows:
        groups.setdefault((row["tag"], row["model_id"]), []).append(row)
    return [_summary(tag, model_id, group) for (tag, model_id), group in groups.items()]


def _summary(tag: str, model_id: str, rows: Sequence[dict[str, str]]) -> ModelSummary:
    n = len(rows)
    refusals = [r for r in rows if r["kind"] == "refusal"]
    answerable = [r for r in rows if r["kind"] != "refusal"]
    cited = [r["cited"] for r in rows if r["cited"] != ""]
    costs = [r["cost_usd"] for r in rows]
    known = None if "" in costs else sum(float(cost) for cost in costs)
    latencies = [float(r["latency_s"]) for r in rows]
    return ModelSummary(
        tag=tag,
        model_id=model_id,
        n=n,
        correct=sum(r["correct"] == "1" for r in rows),
        answerable=len(answerable),
        answerable_correct=sum(r["correct"] == "1" for r in answerable),
        refusals=len(refusals),
        refusals_correct=sum(r["correct"] == "1" for r in refusals),
        cited=sum(value == "1" for value in cited),
        cited_of=len(cited),
        failed=sum(r["status"] == "failed" for r in rows),
        latency_p50=percentile(latencies, 50),
        latency_p95=percentile(latencies, 95),
        input_tokens=sum(int(r["input_tokens"]) for r in rows) / n,
        cached_tokens=sum(int(r["cached_input_tokens"]) for r in rows) / n,
        output_tokens=sum(int(r["output_tokens"]) for r in rows) / n,
        cost_per_question=None if known is None else known / n,
        total_cost=known,
        # Refusals by code never call a model, so they name no provider.
        providers=dict(Counter(r["provider"] or "?" for r in rows if int(r["steps"]) > 0)),
    )


def percent(part: int, whole: int) -> str:
    return "-" if not whole else f"{100 * part / whole:.0f}%"


def usd(value: float | None, places: int = 4) -> str:
    return "?" if value is None else f"US$ {value:.{places}f}"


def providers_text(providers: dict[str, int]) -> str:
    return ", ".join(f"{name} {count}" for name, count in sorted(providers.items()))


def label(summary: ModelSummary, tags: set[str]) -> str:
    return f"{summary.model_id} [{summary.tag}]" if len(tags) > 1 else summary.model_id


def table(header: Sequence[str], rows: Sequence[Sequence[str]]) -> str:
    lines = ["| " + " | ".join(header) + " |", "|" + "|".join(" --- " for _ in header) + "|"]
    return "\n".join([*lines, *("| " + " | ".join(row) + " |" for row in rows)])


def report_markdown(rows: Sequence[dict[str, str]], title: str = "Métricas do agente") -> str:
    summaries = summarize(rows)
    tags = {s.tag for s in summaries}
    per_question = len({r["question_id"] for r in rows})
    quality = [
        [
            label(s, tags),
            str(s.n),
            percent(s.correct, s.n),
            percent(s.answerable_correct, s.answerable),
            percent(s.refusals_correct, s.refusals),
            percent(s.cited, s.cited_of),
            str(s.failed),
        ]
        for s in summaries
    ]
    cost = [
        [
            label(s, tags),
            f"{s.latency_p50:.1f} s",
            f"{s.latency_p95:.1f} s",
            f"{s.input_tokens:,.0f}".replace(",", "."),
            percent(round(s.cached_tokens), round(s.input_tokens)),
            f"{s.output_tokens:,.0f}".replace(",", "."),
            usd(s.cost_per_question),
            usd(s.total_cost, 2),
            providers_text(s.providers),
        ]
        for s in summaries
    ]
    wrong: dict[str, Counter[str]] = {}
    for row in rows:
        if row["correct"] != "1":
            who = f"{row['model_id']} [{row['tag']}]" if len(tags) > 1 else row["model_id"]
            wrong.setdefault(who, Counter())[row["question_id"]] += 1
    errors = [
        f"- **{who}**: " + ", ".join(f"`{qid}` ({n}x)" for qid, n in counts.most_common())
        for who, counts in wrong.items()
    ] or ["- nenhum erro"]
    runs = max(int(r["run"]) for r in rows)
    return "\n".join(
        [
            f"# {title}",
            "",
            f"{per_question} perguntas do conjunto ouro de desenvolvimento "
            f"(`bench/ouro_dev.toml`), até {runs} execução(ões) por modelo, cada pergunta "
            "como uma conversa nova.",
            "",
            "## Acerto",
            "",
            table(
                [
                    "modelo",
                    "respostas",
                    "acerto",
                    "perguntas de dado",
                    "recusas",
                    "cita o número",
                    "falhas",
                ],
                quality,
            ),
            "",
            "Acerto: o resultado que o próprio agente obteve contém o gabarito (SQL de "
            'referência), ou a recusa esperada. "Cita o número": o texto traz um número do '
            "gabarito em formato brasileiro. Falhas: o agente não conseguiu responder.",
            "",
            "## Tempo, tokens e custo",
            "",
            table(
                [
                    "modelo",
                    "tempo p50",
                    "tempo p95",
                    "tokens de entrada",
                    "dos quais do cache",
                    "tokens de saída",
                    "custo por pergunta",
                    "custo total",
                    "provedor usado",
                ],
                cost,
            ),
            "",
            "Tokens e custo por pergunta (média, contando as recusas feitas por código, que não "
            "chamam modelo). O custo é o que o provedor informa ou, sem isso, o preço do "
            "`models.toml`. O provedor é quem respondeu cada chamada de modelo.",
            "",
            "## Onde erraram",
            "",
            *errors,
            "",
            "## Como ler",
            "",
            "As perguntas já foram vistas durante o ajuste do prompt, então o acerto é "
            "otimista e vale para comparar modelos, não como medida de qualidade em perguntas "
            "novas. O conjunto de avaliação do projeto é outro.",
            "",
        ]
    )
