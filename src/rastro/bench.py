"""Measuring models on the author's own questions: what each answer took, never whether it
is right. Every answer also goes through the agent's recorder, tagged with the run."""

import csv
import math
from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any, get_args

from rastro.agent.record import AskContext
from rastro.agent.run import Agent, Answer, Status
from rastro.llm import Completion, LLMClient, LLMError, MeteredLLM

PING_MESSAGES = [{"role": "user", "content": "Call the ping tool with text 'ok'."}]
PING_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "ping",
            "description": "Checks that tool calling works.",
            "parameters": {
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
            },
        },
    }
]

CSV_COLUMNS = (
    "tag",
    "model_id",
    "provider",
    "model",
    "run",
    "question_number",
    "question",
    "status",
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
    "rows",
    "sql",
    "answer",
    "error",
    "record_id",
)


@dataclass(frozen=True)
class Ping:
    latency_s: float
    completion: Completion | None = None
    cost_usd: float | None = None
    error: str | None = None

    @property
    def called_tool(self) -> bool:
        return self.completion is not None and bool(self.completion.tool_calls)


def ping(llm: LLMClient) -> Ping:
    """One small call with a tool, to find out whether the model accepts our requests."""
    metered = MeteredLLM(llm, getattr(llm, "spec", None))
    try:
        completion = metered.complete(PING_MESSAGES, PING_TOOLS)
    except LLMError as error:
        return Ping(metered.calls[-1].latency_s, error=str(error))
    return Ping(metered.calls[-1].latency_s, completion, metered.cost_usd)


@dataclass(frozen=True)
class BenchResult:
    model_id: str
    run: int
    question_number: int
    answer: Answer


@dataclass(frozen=True)
class Summary:
    model_id: str
    answers: int
    statuses: dict[str, int]
    latency_p50: float
    latency_p95: float
    mean_input_tokens: float
    mean_output_tokens: float
    # None when any answer has no known price.
    total_cost: float | None
    sql_errors: int
    guard_blocks: int

    @property
    def mean_cost(self) -> float | None:
        return None if self.total_cost is None else self.total_cost / self.answers


def read_questions(path: Path) -> list[str]:
    """One question per line; blank lines and lines starting with # are ignored."""
    lines = (line.strip() for line in path.read_text(encoding="utf-8-sig").splitlines())
    return [line for line in lines if line and not line.startswith("#")]


def run_bench(
    agent: Agent,
    models: Sequence[tuple[str, LLMClient]],
    questions: Sequence[str],
    *,
    runs: int,
    tag: str,
) -> Iterator[BenchResult]:
    """Ask every question to every model, each one as a fresh conversation."""
    context = AskContext(source="bench", run_tag=tag)
    for model_id, llm in models:
        for run in range(1, runs + 1):
            for number, question in enumerate(questions, start=1):
                answer = agent.ask(question, llm=llm, context=context)
                yield BenchResult(model_id, run, number, answer)


def summarize(results: Sequence[BenchResult]) -> list[Summary]:
    """One summary per model, in the order the models ran."""
    by_model: dict[str, list[Answer]] = {}
    for result in results:
        by_model.setdefault(result.model_id, []).append(result.answer)
    return [_summary(model_id, answers) for model_id, answers in by_model.items()]


def _summary(model_id: str, answers: Sequence[Answer]) -> Summary:
    latencies = [answer.latency_s for answer in answers]
    costs = [answer.cost_usd for answer in answers]
    return Summary(
        model_id=model_id,
        answers=len(answers),
        statuses=dict(Counter(answer.status for answer in answers)),
        latency_p50=percentile(latencies, 50),
        latency_p95=percentile(latencies, 95),
        mean_input_tokens=sum(a.input_tokens for a in answers) / len(answers),
        mean_output_tokens=sum(a.output_tokens for a in answers) / len(answers),
        total_cost=None if None in costs else sum(cost for cost in costs if cost is not None),
        sql_errors=sum(a.sql_errors for a in answers),
        guard_blocks=sum(a.guard_blocks for a in answers),
    )


def percentile(values: Sequence[float], percent: int) -> float:
    """Nearest-rank percentile: always one of the measured values."""
    return sorted(values)[max(math.ceil(len(values) * percent / 100), 1) - 1]


def summary_table(summaries: Sequence[Summary]) -> str:
    statuses = get_args(Status)
    header = ["model", "n", *(f"{status}%" for status in statuses), "p50_s", "p95_s"]
    header += ["tok_in", "tok_out", "cost_usd", "cost/answer", "sql_errors", "guard_blocks"]
    rows = [
        [
            s.model_id,
            str(s.answers),
            *(f"{100 * s.statuses.get(status, 0) / s.answers:.0f}" for status in statuses),
            f"{s.latency_p50:.1f}",
            f"{s.latency_p95:.1f}",
            f"{s.mean_input_tokens:.0f}",
            f"{s.mean_output_tokens:.0f}",
            usd(s.total_cost),
            usd(s.mean_cost),
            str(s.sql_errors),
            str(s.guard_blocks),
        ]
        for s in summaries
    ]
    return align(header, rows)


def usd(value: float | None) -> str:
    return "?" if value is None else f"{value:.6f}"


def align(header: Sequence[str], rows: Sequence[Sequence[str]]) -> str:
    """A plain text table with padded columns."""
    table = [header, *rows]
    widths = [max(len(row[i]) for row in table) for i in range(len(header))]
    return "\n".join(
        "  ".join(cell.ljust(width) for cell, width in zip(row, widths, strict=True)).rstrip()
        for row in table
    )


class CsvReport:
    """One CSV row per answer, written as it arrives so an interrupted run keeps its data."""

    def __init__(self, file: IO[str], tag: str) -> None:
        self._file = file
        self._tag = tag
        self._writer = csv.writer(file)
        self._writer.writerow(CSV_COLUMNS)

    def add(self, result: BenchResult) -> None:
        answer = result.answer
        self._writer.writerow(
            (
                self._tag,
                result.model_id,
                answer.provider,
                answer.model,
                result.run,
                result.question_number,
                answer.question,
                answer.status,
                answer.latency_s,
                answer.steps,
                answer.input_tokens,
                answer.cached_input_tokens,
                answer.output_tokens,
                answer.cost_usd,
                answer.sql_errors,
                answer.guard_blocks,
                answer.filter_blocks,
                " | ".join(answer.unrequested_filters),
                len(answer.rows),
                answer.sql,
                answer.text,
                answer.error,
                answer.record_id,
            )
        )
        self._file.flush()
