import json
import logging
import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

from psycopg import Connection

from rastro.agent import panorama
from rastro.agent.coverage import municipal_coverage
from rastro.agent.followup import asks_for_chart, chart_text, without_chart_request
from rastro.agent.panorama import Panorama
from rastro.agent.prompt import system_prompt
from rastro.agent.question_check import (
    counts_rows_of_emendas,
    misplaced_municipal_payment,
    misspelt_municipalities,
    unlabelled_totals,
    unrequested_filters,
    unrequested_values,
    value_assumption,
    year_assumption,
)
from rastro.agent.record import (
    DEFAULT_CONTEXT,
    AskContext,
    JsonlRecorder,
    NullRecorder,
    Recorder,
    build_recorder,
)
from rastro.agent.screen import screen
from rastro.agent.sql_guard import GuardError
from rastro.agent.tools import (
    LAW_TOOL_SPEC,
    TOOL_SPECS,
    QueryError,
    QueryResult,
    find_values,
    format_passages,
    format_result,
    run_query,
)
from rastro.config import get_settings
from rastro.db import connect_readonly
from rastro.llm import (
    Completion,
    LLMCall,
    LLMClient,
    LLMError,
    Message,
    MeteredLLM,
    ModelCatalog,
    ToolCall,
)
from rastro.rag import Library, Passage, load_library, unverified_citations
from rastro.redact import redact

log = logging.getLogger(__name__)

# Texts from docs/brand/voz.md. The first paragraph is the title.
NO_RESULTS_TEXT = (
    "Não encontrei registros para essa pergunta.\n\n"
    "A consulta funcionou, mas não retornou nenhuma linha. Isso costuma acontecer quando o nome "
    "está escrito de outro jeito nos dados ou quando o período fica fora da cobertura, que vai de "
    "{ano_inicio} a {ano_fim}.\n\n"
    "Tente o nome completo do município, outro ano ou uma pergunta mais ampla."
)
FAILED_TEXT = (
    "Não consegui consultar os dados agora.\n\n"
    "Nenhum número foi calculado. Tente de novo em alguns instantes. Se o erro voltar, a pergunta "
    "pode estar pedindo dados demais de uma vez: experimente limitar a um ano ou a um município."
)
LLM_DOWN_TEXT = (
    "Não consegui falar com o modelo de linguagem.\n\n"
    "Nenhum número foi calculado. Tente de novo em alguns instantes ou escolha outro modelo."
)
EMPTY_TEXT = "Segue o resultado da consulta."
LAW_EMPTY_TEXT = "Segue o que encontrei na base de normas."
CLARIFY_TEXT = "Pode dizer o que você quer saber sobre as emendas: um valor, um ano, um município?"
REFUSED_TEXT = (
    "Não posso atender a esse pedido. Consulto apenas, em modo leitura, dados e normas sobre "
    "emendas parlamentares federais com destino a Santa Catarina."
)
BLANK_QUESTION_TEXT = (
    "Escreva uma pergunta sobre as emendas parlamentares destinadas a Santa Catarina."
)
# Passages one question may collect, however many times the model searches.
MAX_PASSAGES = 10
LAW_NUDGE = (
    "Você ainda não consultou nada. Para números, use run_sql; para o que a lei diz, use "
    "search_law; se nenhum puder responder, use refuse ou ask_clarification."
)
NUDGE = (
    "Você ainda não consultou o banco. Use run_sql para obter os números; se os dados não "
    "puderem responder, use refuse ou ask_clarification."
)
# Chat models of some families (Llama) write the call as text in their own format instead of
# using the tool-calling field, so the loop sees an answer with no query.
TOOL_CALL_AS_TEXT = re.compile(r"<function|<tool_call|<\|python_tag\|>")
CLARIFICATION_PUSHBACK = (
    "Do not ask the user yet. Doubt about which value, year or table is not a reason to ask: "
    "pick the default from the rules and run the query with run_sql. Call ask_clarification "
    "again only if the request has nothing to measure or list."
)

MUNICIPAL_PUSHBACK = (
    "Query not run: emendas names the municipality of only a few rows. For amounts paid to "
    "municipalities use the table valores_por_municipio, which has municipio, ano, autor, "
    "tipo_emenda, funcao and valor_pago, and no localidade_tipo. Send one "
    "SELECT on it, without filtering metodo."
)
UNION_PUSHBACK = (
    "Query not run: UNION keeps only the column names of the first part and no fixed order, so "
    "nobody can tell which total is which. Use a single SELECT with GROUP BY, for example on "
    "ano, or give each part a first column that names its row. Run the query again."
)
COUNT_PUSHBACK = (
    "Query not run: emendas has several rows per amendment, so this counts rows. To count "
    "amendments use count(distinct codigo_emenda). Run the query again."
)

Status = Literal["answered", "no_results", "clarification", "refused", "failed"]
StepKind = Literal[
    "understand",
    "lookup",
    "plan",
    "query",
    "blocked",
    "unrequested_filter",
    "wrong_table",
    "unlabelled",
    "row_count",
    "spelling",
    "sql_error",
    "answer",
    "verify",
    "law",
]
Phase = Literal["start", "lookup", "result", "law", "blocked", "sql_error"]


# Queries that run but answer wrong, each sent back to the model once.
REWRITES: tuple[tuple[StepKind, Callable[[str, str], bool], str], ...] = (
    ("wrong_table", lambda query, _: misplaced_municipal_payment(query), MUNICIPAL_PUSHBACK),
    ("unlabelled", lambda query, _: unlabelled_totals(query), UNION_PUSHBACK),
    ("row_count", counts_rows_of_emendas, COUNT_PUSHBACK),
)


@dataclass
class Step:
    """One thing the agent did while answering; `seconds` is set when the next step begins."""

    kind: StepKind
    detail: str | None = None
    rows: int | None = None
    seconds: float = 0.0


@dataclass(frozen=True)
class Source:
    tabela: str
    fonte: str
    arquivo: str
    ano_inicio: int
    ano_fim: int
    carregado_em: datetime


@dataclass
class Answer:
    question: str
    status: Status
    text: str
    sql: str | None = None
    tables: tuple[str, ...] = ()
    columns: tuple[str, ...] = ()
    rows: tuple[tuple[Any, ...], ...] = ()
    truncated: bool = False
    sources: tuple[Source, ...] = ()
    unverified_numbers: tuple[str, ...] = ()
    assumptions: tuple[str, ...] = ()
    model: str = ""
    steps: int = 0
    guard_blocks: int = 0
    filter_blocks: int = 0
    unrequested_filters: tuple[str, ...] = ()
    sql_errors: int = 0
    latency_s: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    cached_input_tokens: int = 0
    # Catalog id and provider of the model; empty for a client built outside the catalog.
    model_id: str = ""
    provider: str = ""
    # USD, from the provider or the catalog price; None when the price is unknown.
    cost_usd: float | None = None
    calls: tuple[LLMCall, ...] = ()
    error: str | None = None
    trace: tuple[Step, ...] = ()
    # Id the recorder gave the answer (the app.questions row), for feedback.
    record_id: int | None = None
    # Written by fixed queries, without the model.
    by_code: bool = False
    panorama: Panorama | None = None
    # Norms the model was given, and the articles it cited that are in none of them.
    passages: tuple[Passage, ...] = ()
    unverified_citations: tuple[str, ...] = ()

    @property
    def period(self) -> tuple[int, int] | None:
        if not self.sources:
            return None
        return min(s.ano_inicio for s in self.sources), max(s.ano_fim for s in self.sources)


@dataclass
class _Turn:
    result: QueryResult | None = None
    guard_blocks: int = 0
    filter_blocks: int = 0
    flagged: set[str] = field(default_factory=set)
    values_flagged: bool = False
    question: str = ""
    rewritten: set[str] = field(default_factory=set)
    asked: str = ""
    sql_errors: int = 0
    pushed_back: bool = False
    steps: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    terminal: tuple[Status, str] | None = None
    nudged: bool = False
    passages: list[Passage] = field(default_factory=list)
    # Rows of every query that ran: a comparison may quote one that is not the last.
    seen_rows: list[tuple[Any, ...]] = field(default_factory=list)
    on_step: Callable[[Step], None] | None = None
    trace: list[Step] = field(default_factory=list)
    phase: Phase = "start"
    step_started: float = 0.0

    def begin(self, kind: StepKind, detail: str | None = None, rows: int | None = None) -> None:
        self.end()
        step = Step(kind, detail, rows)
        self.trace.append(step)
        if self.on_step:
            self.on_step(step)

    def end(self) -> None:
        now = time.perf_counter()
        if self.trace:
            self.trace[-1].seconds = round(now - self.step_started, 2)
        self.step_started = now


class Agent:
    """Tool-calling loop: the model writes SQL, the guard and the read-only role contain it."""

    def __init__(
        self,
        llm: LLMClient,
        conn: Connection,
        *,
        max_steps: int = 6,
        log_path: Path | None = None,
        recorder: Recorder | None = None,
        today: date | None = None,
        library: Library | None = None,
    ) -> None:
        self._llm = llm
        self._conn = conn
        self._max_steps = max_steps
        self._recorder: Recorder = recorder or (
            JsonlRecorder(log_path) if log_path else NullRecorder()
        )
        self._library = library
        self._system_prompt = system_prompt(conn, today, law=library is not None)
        self._tools = [*TOOL_SPECS, LAW_TOOL_SPEC] if library else TOOL_SPECS
        self._places = panorama.places(conn)

    @property
    def llm(self) -> LLMClient:
        """The model used when ask() is not given another one."""
        return self._llm

    def ask(
        self,
        question: str,
        history: Sequence[Answer] = (),
        on_step: Callable[[Step], None] | None = None,
        *,
        llm: LLMClient | None = None,
        context: AskContext = DEFAULT_CONTEXT,
    ) -> Answer:
        """Answer one question, with `llm` instead of the agent's model when given."""
        started = time.perf_counter()
        client = llm or self._llm
        metered = MeteredLLM(client, getattr(client, "spec", None))
        turn = _Turn(on_step=on_step)
        try:
            refusal = screen(question)
            answer = (
                Answer(question, "clarification", BLANK_QUESTION_TEXT)
                if not question.strip()
                else Answer(question, "refused", refusal)
                if refusal
                else self._shortcut(question, history, turn)
                or self._run(question, history, turn, metered)
            )
        except LLMError as error:
            answer = Answer(question, "failed", LLM_DOWN_TEXT, error=redact(str(error)))
        except BaseException as error:
            # The chat aborts a run when the user clicks elsewhere; what it spent still counts.
            aborted = Answer(
                question, "failed", FAILED_TEXT, error=f"aborted: {type(error).__name__}"
            )
            self._complete(aborted, turn, metered, started, context)
            raise
        return self._complete(answer, turn, metered, started, context)

    def _shortcut(self, question: str, history: Sequence[Answer], turn: _Turn) -> Answer | None:
        """Requests that code answers alone: an overview, or the last result as a chart."""
        place = panorama.route(question, self._places)
        view = place and panorama.build(self._conn, place, lambda query: turn.begin("query", query))
        if view:
            tables = tuple(sorted({t for panel in view.panels for t in panel.result.tables}))
            main = view.panels[0].result
            return Answer(
                question,
                "answered",
                view.text,
                sql=main.sql,
                tables=tables,
                columns=main.columns,
                rows=main.rows,
                sources=self._sources(tables),
                by_code=True,
                panorama=view,
            )
        previous = history[-1] if history else None
        if previous and previous.sql and not previous.panorama and asks_for_chart(question):
            return replace(
                previous,
                question=question,
                text=chart_text(previous),
                unverified_numbers=(),
                by_code=True,
                record_id=None,
            )
        return None

    def _complete(
        self,
        answer: Answer,
        turn: _Turn,
        llm: MeteredLLM,
        started: float,
        context: AskContext,
    ) -> Answer:
        """Fill in the measurements and record the answer."""
        turn.end()
        answer.trace = tuple(turn.trace)
        answer.model = llm.model
        answer.model_id = llm.spec.id if llm.spec else ""
        answer.provider = llm.spec.provider if llm.spec else ""
        # The model asked for stays in model_id; model and provider say who really answered.
        served = next((call.served for call in reversed(llm.calls) if call.served), None)
        if served:
            answer.model = f"{served.model} (reserva)"
            answer.provider = served.provider
        answer.steps = turn.steps
        answer.guard_blocks = turn.guard_blocks
        answer.filter_blocks = turn.filter_blocks
        answer.sql_errors = turn.sql_errors
        answer.input_tokens = turn.input_tokens
        answer.output_tokens = turn.output_tokens
        answer.cached_input_tokens = sum(call.cached_input_tokens for call in llm.calls)
        answer.calls = tuple(llm.calls)
        answer.cost_usd = llm.cost_usd
        answer.latency_s = round(time.perf_counter() - started, 2)
        answer.record_id = self._record(answer, context)
        return answer

    def _record(self, answer: Answer, context: AskContext) -> int | None:
        try:
            return self._recorder.record(answer, context)
        except Exception:
            log.warning("could not record the answer", exc_info=True)
            return None

    def _run(self, question: str, history: Sequence[Answer], turn: _Turn, llm: LLMClient) -> Answer:
        messages: list[Message] = [{"role": "system", "content": self._system_prompt}]
        for previous in history:
            messages += _history_messages(previous)
        messages.append({"role": "user", "content": without_chart_request(question)})
        turn.question = question
        turn.asked = " ".join([previous.question for previous in history] + [question])

        # A rewrite is our request, so it does not use up the model's steps.
        while turn.steps < self._max_steps + len(turn.rewritten):
            turn.steps += 1
            self._announce(turn)
            completion = llm.complete(messages, self._tools)
            turn.input_tokens += completion.input_tokens
            turn.output_tokens += completion.output_tokens
            messages.append(_assistant_message(completion))

            if not completion.tool_calls:
                if turn.result is None and not turn.passages and not turn.nudged:
                    turn.nudged = True
                    nudge = LAW_NUDGE if self._library else NUDGE
                    messages.append({"role": "user", "content": nudge})
                    continue
                return self._finish(question, turn, completion.text)

            for tool_call in completion.tool_calls:
                content = self._dispatch(tool_call, turn)
                if turn.terminal:
                    status, text = turn.terminal
                    return Answer(question, status, text)
                messages.append({"role": "tool", "tool_call_id": tool_call.id, "content": content})
        # Out of steps with something in hand: show it rather than say nothing was computed.
        if turn.result is not None or turn.passages:
            return self._finish(question, turn, "")
        return Answer(question, "failed", FAILED_TEXT, error="Agent stopped: step_limit")

    def _announce(self, turn: _Turn) -> None:
        match turn.phase:
            case "start":
                kind, rows = "understand", None
            case "lookup":
                kind, rows = "plan", None
            case "result" if turn.result is not None:
                kind, rows = "answer", len(turn.result.rows)
            case "law":
                kind, rows = "answer", None
            case _:
                return
        if not turn.trace or turn.trace[-1].kind != kind:
            turn.begin(kind, rows=rows)

    def _dispatch(self, call: ToolCall, turn: _Turn) -> str:
        if call.error:
            return f"Invalid arguments for {call.name}: {call.error} Send a JSON object."
        args = call.arguments
        match call.name:
            case "run_sql":
                if not isinstance(args.get("sql"), str):
                    return "Missing argument 'sql' (string)."
                return self._run_sql(args["sql"], turn)
            case "find_values":
                if not isinstance(args.get("kind"), str) or not isinstance(args.get("text"), str):
                    return "Missing arguments 'kind' and 'text' (strings)."
                turn.begin("lookup", args["text"])
                turn.phase = "lookup"
                try:
                    found = find_values(self._conn, args["kind"], args["text"])
                except QueryError as error:
                    return str(error)
                if not found:
                    return "No matching values."
                return "\n".join(f"{value} | {count} rows" for value, count in found)
            case "search_law" if self._library:
                if not isinstance(args.get("query"), str):
                    return "Missing argument 'query' (string)."
                return self._search_law(args["query"], turn)
            case "ask_clarification":
                if not turn.pushed_back:
                    turn.pushed_back = True
                    return CLARIFICATION_PUSHBACK
                asked = str(args.get("question") or "").strip()
                turn.terminal = ("clarification", asked or CLARIFY_TEXT)
                return ""
            case "refuse":
                reason = str(args.get("reason") or "").strip()
                turn.terminal = ("refused", reason or REFUSED_TEXT)
                return ""
            case _:
                return f"Unknown tool '{call.name}'."

    def _search_law(self, query: str, turn: _Turn) -> str:
        assert self._library is not None
        turn.begin("law", query)
        turn.phase = "law"
        room = MAX_PASSAGES - len(turn.passages)
        if room <= 0:
            return "Enough passages: answer with the ones you have."
        # The first search also takes the user's own words: the model's rewrite sometimes drops
        # the term that matters. A later one is about something else.
        found = self._library.search(query if turn.passages else f"{turn.question}\n{query}")
        have = {passage.ref for passage in turn.passages}
        new = [p for p in found if p.ref not in have][:room]
        turn.passages += new
        turn.trace[-1].rows = len(new)
        return format_passages(new or found)

    def _run_sql(self, query: str, turn: _Turn) -> str:
        turn.begin("query", query)
        unasked = [f for f in unrequested_filters(query, turn.asked) if f not in turn.flagged]
        values = [] if turn.values_flagged else unrequested_values(query, turn.asked)
        if unasked or values:
            turn.flagged.update(unasked)
            turn.values_flagged = turn.values_flagged or bool(values)
            turn.filter_blocks += 1
            turn.begin("unrequested_filter")
            turn.phase = "blocked"
            return _unrequested_message(unasked, values)
        names = misspelt_municipalities(query, self._places)
        if names and "spelling" not in turn.rewritten:
            turn.rewritten.add("spelling")
            turn.filter_blocks += 1
            turn.begin("spelling")
            turn.phase = "blocked"
            spellings = "; ".join(f"'{wrong}' is '{right}'" for wrong, right in names.items())
            return f"Query not run: in the data {spellings}. Run it again with that spelling."
        for step, wrong, message in REWRITES:
            # A municipality filter that nobody asked for has to go, not move to another table.
            uncalled = step == "wrong_table" and any("localidade_tipo" in f for f in turn.flagged)
            if step in turn.rewritten or uncalled or not wrong(query, turn.asked):
                continue
            turn.rewritten.add(step)
            turn.filter_blocks += 1
            turn.begin(step)
            turn.phase = "blocked"
            return message
        try:
            turn.result = run_query(self._conn, query)
        except GuardError as error:
            turn.guard_blocks += 1
            turn.begin("blocked")
            turn.phase = "blocked"
            return f"Query blocked: {error}"
        except QueryError as error:
            turn.sql_errors += 1
            turn.begin("sql_error")
            turn.phase = "sql_error"
            return f"Query error: {error}"
        turn.phase = "result"
        turn.seen_rows += turn.result.rows
        return format_result(turn.result)

    def _finish(self, question: str, turn: _Turn, text: str) -> Answer:
        result = turn.result
        if turn.passages and (result is None or _is_empty(result)):
            return self._law_answer(question, turn, text)
        if result is None:
            why = "tool_call_as_text" if TOOL_CALL_AS_TEXT.search(text) else "no_query"
            return Answer(question, "failed", FAILED_TEXT, error=f"Agent stopped: {why}")
        base = {
            "sql": result.sql,
            "tables": result.tables,
            "columns": result.columns,
            "rows": result.rows,
            "truncated": result.truncated,
            "sources": self._sources(result.tables),
            "assumptions": _assumptions(self._conn, result.sql, turn.asked),
        }
        if _is_empty(result):
            answer = Answer(question, "no_results", "", **base)
            answer.text = no_results_text(answer.period)
            return answer
        turn.begin("verify")
        text = text.strip() or EMPTY_TEXT
        return Answer(
            question,
            "answered",
            text,
            unverified_numbers=unverified_numbers(text, turn.seen_rows, turn.passages),
            passages=tuple(turn.passages),
            unverified_citations=unverified_citations(text, turn.passages) if turn.passages else (),
            unrequested_filters=tuple(unrequested_filters(result.sql, turn.asked)),
            **base,
        )

    def _law_answer(self, question: str, turn: _Turn, text: str) -> Answer:
        """An answer written from the norms alone: the citations are what gets checked."""
        turn.begin("verify")
        text = text.strip() or LAW_EMPTY_TEXT
        return Answer(
            question,
            "answered",
            text,
            passages=tuple(turn.passages),
            unverified_numbers=unverified_numbers(text, (), turn.passages),
            unverified_citations=unverified_citations(text, turn.passages),
        )

    def _sources(self, tables: Sequence[str]) -> tuple[Source, ...]:
        rows = self._conn.execute(
            "select tabela, fonte, arquivo, ano_inicio, ano_fim, carregado_em "
            "from mart.fontes where tabela = any(%s) order by tabela",
            (list(tables),),
        ).fetchall()
        self._conn.rollback()
        return tuple(Source(*row) for row in rows)


NUMBER = re.compile(r"\d{1,3}(?:\.\d{3})+(?:,\d+)?|\d+(?:,\d+)?")
CENTS = Decimal("0.01")
SCALES = {"mil": 1_000, "milhão": 1_000_000, "milhões": 1_000_000, "bilhão": 1_000_000_000}
SCALES["bilhões"] = 1_000_000_000
SCALE = re.compile(rf" ({'|'.join(SCALES)})\b", re.IGNORECASE)


def unverified_numbers(
    text: str, rows: Sequence[Sequence[Any]], passages: Sequence[Passage] = ()
) -> tuple[str, ...]:
    """Numbers written in the answer that appear neither in the query results nor in the norms.

    Small integers and years are ignored; derived values, such as a difference
    the model computed itself, are reported too.
    """
    known = {
        Decimal(value).quantize(CENTS)
        for row in rows
        for value in row
        if isinstance(value, int | Decimal) and not isinstance(value, bool)
    }
    # Numbers inside text cells, such as an amendment code.
    known.update(
        _number(token)
        for row in rows
        for value in row
        if isinstance(value, str)
        for token in NUMBER.findall(value)
    )
    for passage in passages:
        source = f"{passage.apelido} {passage.artigo} {passage.titulo} {passage.text}"
        known.update(_number(token) for token in NUMBER.findall(source))
    missing = []
    for match in NUMBER.finditer(text):
        token = match[0]
        value = _number(token)
        plain = token.isdigit() and (value <= 31 or 1900 <= value <= 2100)
        # "R$ 2,5 milhões" for a norm that says R$ 2.500.000,00.
        scale = SCALE.match(text, match.end())
        scaled = value * SCALES[scale[1].lower()] if scale else value
        if not plain and value not in known and scaled not in known:
            missing.append(token)
    return tuple(missing)


def _number(token: str) -> Decimal:
    """A number written the Brazilian way, to the cent."""
    return Decimal(token.replace(".", "").replace(",", ".")).quantize(CENTS)


def _unrequested_message(filters: Sequence[str], values: Sequence[str]) -> str:
    parts = []
    if filters:
        parts.append(
            "the question does not ask for these conditions: "
            + "; ".join(filters)
            + ". Remove them."
        )
    if values:
        parts.append(
            "the question does not name a value, yet the query uses several: "
            + ", ".join(values)
            + ". Use only the single value the rules give for this question (valor_pago for "
            "emendas, valor_empenhado for transferencias_especiais), with no arithmetic "
            "between values."
        )
    return "Query not run: " + " ".join(parts) + " Run the query again."


def _assumptions(conn: Connection, query: str, asked: str) -> tuple[str, ...]:
    """What the answer tells the user about how the question was read, from the query itself."""
    notes = (
        value_assumption(query, asked),
        year_assumption(query),
        municipal_coverage(conn, query),
    )
    return tuple(note for note in notes if note)


def no_results_text(period: tuple[int, int] | None) -> str:
    if period is None:
        return NO_RESULTS_TEXT.replace(", que vai de {ano_inicio} a {ano_fim}", "")
    return NO_RESULTS_TEXT.format(ano_inicio=period[0], ano_fim=period[1])


def _is_empty(result: QueryResult) -> bool:
    return not result.rows or all(value is None for row in result.rows for value in row)


def _assistant_message(completion: Completion) -> Message:
    message: Message = {"role": "assistant", "content": completion.text}
    if completion.tool_calls:
        message["tool_calls"] = [
            {
                "id": call.id,
                "type": "function",
                "function": {"name": call.name, "arguments": json.dumps(call.arguments)},
            }
            for call in completion.tool_calls
        ]
    return message


def _history_messages(previous: Answer) -> list[Message]:
    reply = previous.text + (f"\n[SQL usado: {previous.sql}]" if previous.sql else "")
    return [
        {"role": "user", "content": previous.question},
        {"role": "assistant", "content": reply},
    ]


def build_agent(model: str | None = None) -> Agent:
    """An agent on the read-only database role, with the given catalog model (default:
    RASTRO_CLI_MODEL, then the catalog default) and the configured recorders."""
    settings = get_settings()
    catalog = ModelCatalog.load(settings)
    # A model asked for by name is used or refused, never swapped for another.
    wanted = model or settings.rastro_cli_model
    spec = catalog.get(wanted) if wanted else catalog.default()
    if spec is None:
        raise LLMError("No model is configured: see models.toml and the API keys in .env.")
    return Agent(
        catalog.build(spec),
        connect_readonly(),
        max_steps=settings.agent_max_steps,
        recorder=build_recorder(settings),
        library=load_library(),
    )
