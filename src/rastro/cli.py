import csv
import time
from contextlib import nullcontext
from pathlib import Path
from typing import Annotated

import typer

from rastro import gold as goldlib
from rastro.agent.record import AskContext
from rastro.agent.run import Answer, build_agent
from rastro.agent.tools import format_table
from rastro.auth import hash_password
from rastro.bench import (
    CsvReport,
    align,
    ping,
    read_questions,
    run_bench,
    summarize,
    summary_table,
    usd,
)
from rastro.config import RAW_DIR, get_settings
from rastro.db import apply_sql, connect, connect_readonly
from rastro.ingest.federal import FILES, load_raw
from rastro.ingest.load import SchemaMismatchError
from rastro.ingest.transferegov import (
    TransferegovClient,
    TransferegovError,
    load_raw_transferegov,
)
from rastro.llm import CatalogError, LLMError, ModelCatalog, ModelSpec
from rastro.mart import build_mart
from rastro.quality.checks import run_checks
from rastro.rag import cli as rag_cli
from rastro.store.schema import apply_grants, init_app

MIN_PASSWORD_CHARS = 10

app = typer.Typer(no_args_is_help=True, add_completion=False, help="Rastro data pipeline.")
app.add_typer(rag_cli.app, name="rag")


@app.callback()
def main() -> None:
    """Rastro data pipeline."""


def build_transferegov_client() -> TransferegovClient:
    settings = get_settings()
    return TransferegovClient(
        settings.transferegov_base_url,
        retries=settings.transferegov_retries,
        workers=settings.transferegov_workers,
        timeout=settings.transferegov_timeout_s,
    )


@app.command()
def ingest(
    raw_dir: Annotated[
        Path, typer.Option(help="Directory with the Portal da Transparência CSVs.")
    ] = RAW_DIR,
    skip_transferegov: Annotated[
        bool,
        typer.Option(
            "--skip-transferegov", help="Do not download Transferegov; keep what is already in raw."
        ),
    ] = False,
) -> None:
    """Load the federal CSVs and Transferegov into raw, then rebuild staging and the mart."""
    missing = [name for name in FILES if not (raw_dir / name).exists()]
    if missing:
        typer.echo(
            f"Missing in {raw_dir}: {', '.join(missing)}. "
            "Run: uv run python scripts/download_federal.py",
            err=True,
        )
        raise typer.Exit(1)

    with connect() as conn:
        apply_sql(conn, "01_raw.sql")
        loaded: dict[str, int] = {}
        if not skip_transferegov:
            try:
                loaded |= load_raw_transferegov(conn, build_transferegov_client())
            except (TransferegovError, SchemaMismatchError) as error:
                typer.echo(
                    f"Transferegov: {error}. Try again later, or use --skip-transferegov "
                    "to rebuild with what is already loaded.",
                    err=True,
                )
                raise typer.Exit(1) from error
        loaded |= load_raw(conn, raw_dir)
        apply_sql(conn, "02_staging.sql")
        build_mart(conn)

    for name, rows in loaded.items():
        typer.echo(f"{name}: {rows:,} rows")


@app.command("init-app")
def init_app_command() -> None:
    """Create the app schema (sessions, access log, metrics) and the app role."""
    with connect() as conn:
        init_app(conn)
    if get_settings().app_db_password:
        typer.echo("app schema ready; the app role can write to it.")
    else:
        typer.echo("app schema ready. Set APP_DB_PASSWORD and run again to create the app role.")


@app.command("hash-password")
def hash_password_command() -> None:
    """Hash a password for RASTRO_ADMIN_PASSWORD_HASH or RASTRO_GUEST_PASSWORD_HASH."""
    password = typer.prompt("Senha", hide_input=True, confirmation_prompt="Repita a senha")
    if len(password) < MIN_PASSWORD_CHARS:
        typer.echo(f"Use pelo menos {MIN_PASSWORD_CHARS} caracteres.", err=True)
        raise typer.Exit(1)
    typer.echo(hash_password(password))


@app.command()
def grants() -> None:
    """Recreate the read-only and app roles and their grants (after restoring a dump)."""
    with connect() as conn:
        apply_grants(conn)
    typer.echo("roles and grants updated.")


@app.command()
def check() -> None:
    """Run data quality checks on the mart; exit with 1 if any error check fails."""
    with connect() as conn:
        results = run_checks(conn)

    for result in results:
        status = "FAIL" if result.failed else ("info" if result.check.severity == "info" else "ok")
        typer.echo(
            f"{status:<5} {result.check.name:<34} {result.count:>8,}  {result.check.description}"
        )
    if any(r.failed for r in results):
        raise typer.Exit(1)


@app.command()
def ask(
    question: Annotated[str, typer.Argument(help="Question in Portuguese.")],
    model: Annotated[
        str | None,
        typer.Option("--model", "-m", help="Model id from models.toml (see `rastro models`)."),
    ] = None,
) -> None:
    """Ask the agent a question about amendments to Santa Catarina."""
    try:
        agent = build_agent(model) if model else build_agent()
    except (CatalogError, LLMError) as error:
        raise _fail(f"{error}. Run `rastro models` to see the options.") from error
    answer = agent.ask(question)
    if answer.error:
        typer.echo(f"{answer.text} ({answer.error})", err=True)
        raise typer.Exit(1)
    typer.echo(_render(answer))


def _render(answer: Answer) -> str:
    parts = [answer.text]
    if answer.sql:
        parts.append(f"SQL\n{answer.sql}")
        parts.append("Resultado\n" + format_table(answer.columns, answer.rows, 20))
    if answer.passages:
        parts.append(
            "Normas consultadas\n" + "\n".join(f"- {p.label}: {p.url}" for p in answer.passages)
        )
    if answer.unverified_citations:
        cited = ", ".join(answer.unverified_citations)
        parts.append(f"Atenção: artigos citados que não estão nos trechos: {cited}")
    for source in answer.sources:
        parts.append(
            f"Fonte: {source.fonte}, {source.arquivo}, {source.ano_inicio} a {source.ano_fim}, "
            f"carregado em {source.carregado_em:%d/%m/%Y}"
        )
    return "\n\n".join(parts)


def _fail(message: str) -> typer.Exit:
    typer.echo(message, err=True)
    return typer.Exit(1)


def _load_catalog() -> ModelCatalog:
    try:
        return ModelCatalog.load(get_settings())
    except CatalogError as error:
        raise _fail(str(error)) from error


@app.command()
def models(
    send_ping: Annotated[
        bool,
        typer.Option("--ping", help="Make one small real call to each available model."),
    ] = False,
    model: Annotated[str | None, typer.Option("--model", "-m", help="Only this model id.")] = None,
) -> None:
    """List the models of models.toml: price, who may use them and what is missing."""
    catalog = _load_catalog()
    try:
        specs = [catalog.get(model)] if model else list(catalog)
    except CatalogError as error:
        raise _fail(str(error)) from error
    if not send_ping:
        typer.echo(_models_table(catalog, specs))
        return
    if not model:
        specs = [spec for spec in specs if catalog.missing(spec) is None]
        if not specs:
            raise _fail("No model is available: see models.toml and the API keys in .env.")
    results = [_ping_model(catalog, spec) for spec in specs]
    if not all(results):
        raise typer.Exit(1)


def _models_table(catalog: ModelCatalog, specs: list[ModelSpec]) -> str:
    header = ["id", "provider", "model", "usd_in/1M", "usd_out/1M", "guest", "status"]
    rows = [
        [
            spec.id,
            spec.provider,
            spec.model,
            "?" if spec.price_in is None else f"{spec.price_in:g}",
            "?" if spec.price_out is None else f"{spec.price_out:g}",
            "yes" if spec.listed and catalog.open_to_guests(spec) else "no",
            _status(catalog, spec),
        ]
        for spec in specs
    ]
    return align(header, rows)


def _status(catalog: ModelCatalog, spec: ModelSpec) -> str:
    status = catalog.missing(spec) or "ok"
    if not spec.listed:
        return f"{status} (só reserva)"
    if spec.fallback:
        return f"{status} (reserva: {spec.fallback})"
    return status


def _ping_model(catalog: ModelCatalog, spec: ModelSpec) -> bool:
    try:
        llm = catalog.build(spec)
    except LLMError as error:
        typer.echo(f"FAIL  {spec.id:<20} {error}")
        return False
    result = ping(llm)
    if result.completion is None:
        typer.echo(f"FAIL  {spec.id:<20} {result.latency_s:>6.1f}s  {result.error}")
        return False
    reply = result.completion
    typer.echo(
        f"OK    {spec.id:<20} {result.latency_s:>6.1f}s  "
        f"{reply.input_tokens} in / {reply.output_tokens} out  US$ {usd(result.cost_usd)}"
        + ("" if result.called_tool else "  (answered without calling the tool)")
        + (f"  (reserva: {reply.served.model_id})" if reply.served else "")
    )
    return True


@app.command()
def bench(
    questions: Annotated[
        Path,
        typer.Option(
            exists=True, dir_okay=False, help="Text file, one question per line; # for comments."
        ),
    ],
    model_ids: Annotated[str, typer.Option("--models", help="Model ids separated by commas.")],
    tag: Annotated[str, typer.Option(help="Name stored with every answer of this run.")],
    runs: Annotated[int, typer.Option(min=1, help="Times each question is asked.")] = 1,
    csv_path: Annotated[
        Path | None, typer.Option("--csv", help="New file for one CSV row per answer.")
    ] = None,
) -> None:
    """Ask the same questions to several models and compare time, tokens and cost.

    It does not judge whether the answers are right.
    """
    asked = read_questions(questions)
    if not asked:
        raise _fail(f"No questions in {questions}.")
    names = list(dict.fromkeys(name.strip() for name in model_ids.split(",") if name.strip()))
    if not names:
        raise _fail("No models given.")
    catalog = _load_catalog()
    try:
        llms = [(name, catalog.build(name)) for name in names]
        agent = build_agent(names[0])
        output = csv_path.open("x", encoding="utf-8", newline="") if csv_path else nullcontext()
    except FileExistsError as error:
        raise _fail(f"{csv_path} already exists; choose another name.") from error
    except (CatalogError, LLMError, OSError) as error:
        raise _fail(str(error)) from error

    total = len(names) * runs * len(asked)
    results = []
    with output as file:
        report = CsvReport(file, tag) if file else None
        for result in run_bench(agent, llms, asked, runs=runs, tag=tag):
            results.append(result)
            if report:
                report.add(result)
            answer = result.answer
            typer.echo(
                f"[{len(results)}/{total}] {result.model_id} run {result.run} "
                f"question {result.question_number}: {answer.status} {answer.latency_s:.1f}s"
                + (f" ({answer.error})" if answer.error else ""),
                err=True,
            )
    typer.echo(summary_table(summarize(results)))


GOLD_FILE = Path("bench/ouro_dev.toml")


@app.command()
def gold(
    model_ids: Annotated[str, typer.Option("--models", help="Model ids separated by commas.")],
    tag: Annotated[str, typer.Option(help="Name stored with every answer of this run.")],
    gold_file: Annotated[
        Path, typer.Option("--file", exists=True, dir_okay=False, help="Gold set (TOML).")
    ] = GOLD_FILE,
    runs: Annotated[int, typer.Option(min=1, help="Times each question is asked.")] = 1,
    csv_path: Annotated[
        Path | None, typer.Option("--csv", help="New file for one CSV row per answer.")
    ] = None,
    pause: Annotated[
        float,
        typer.Option(min=0, help="Seconds to wait after each answer (for rate-limited accounts)."),
    ] = 0,
) -> None:
    """Ask the gold set to several models and judge each answer against the reference SQL.

    Prints accuracy, time, tokens, cost and provider per model; `gold-report` turns the CSV
    into a Markdown page.
    """
    try:
        questions = goldlib.load_gold(gold_file)
    except goldlib.GoldError as error:
        raise _fail(str(error)) from error
    names = list(dict.fromkeys(name.strip() for name in model_ids.split(",") if name.strip()))
    if not names:
        raise _fail("No models given.")
    catalog = _load_catalog()
    try:
        llms = [(name, catalog.build(name)) for name in names]
        agent = build_agent(names[0])
        output = csv_path.open("x", encoding="utf-8", newline="") if csv_path else nullcontext()
    except FileExistsError as error:
        raise _fail(f"{csv_path} already exists; choose another name.") from error
    except (CatalogError, LLMError, OSError) as error:
        raise _fail(str(error)) from error

    with connect_readonly() as conn:
        keys = {q.id: goldlib.references(conn, q) for q in questions}
    for q in questions:
        if q.kind != "refusal" and not any(keys[q.id]):
            raise _fail(f"{q.id}: the reference SQL returns no rows.")
        if moved := goldlib.drift(q, keys[q.id]):
            typer.echo(
                f"warning: {q.id}: {', '.join(moved)} no longer in the reference result", err=True
            )

    context = AskContext(source="bench", run_tag=tag)
    rows: list[dict[str, str]] = []
    total = len(names) * runs * len(questions)
    with output as file:
        writer = csv.writer(file) if file else None
        if writer:
            writer.writerow(goldlib.COLUMNS)
        for model_id, llm in llms:
            for run in range(1, runs + 1):
                for q in questions:
                    answer = agent.ask(q.question, llm=llm, context=context)
                    verdict = goldlib.judge(q, answer, keys[q.id])
                    row = goldlib.csv_row(tag, model_id, run, q, answer, verdict)
                    rows.append(dict(zip(goldlib.COLUMNS, map(str, row), strict=True)))
                    if writer and file:
                        writer.writerow(row)
                        file.flush()
                    typer.echo(
                        f"[{len(rows)}/{total}] {model_id} run {run} {q.id}: "
                        f"{'ok' if verdict.correct else 'ERRADO'} ({answer.status}, "
                        f"{answer.latency_s:.1f}s, {answer.provider or '?'})"
                        + (f" {answer.error}" if answer.error else ""),
                        err=True,
                    )
                    time.sleep(pause)
    typer.echo(_gold_table(rows))


def _gold_table(rows: list[dict[str, str]]) -> str:
    summaries = goldlib.summarize(rows)
    tags = {s.tag for s in summaries}
    header = ["model", "n", "acerto", "dados", "recusas", "cita", "falhas", "p50_s", "p95_s"]
    header += ["tok_in", "cache", "tok_out", "cost/q", "provedores"]
    body = [
        [
            goldlib.label(s, tags),
            str(s.n),
            goldlib.percent(s.correct, s.n),
            goldlib.percent(s.answerable_correct, s.answerable),
            goldlib.percent(s.refusals_correct, s.refusals),
            goldlib.percent(s.cited, s.cited_of),
            str(s.failed),
            f"{s.latency_p50:.1f}",
            f"{s.latency_p95:.1f}",
            f"{s.input_tokens:.0f}",
            goldlib.percent(round(s.cached_tokens), round(s.input_tokens)),
            f"{s.output_tokens:.0f}",
            usd(s.cost_per_question),
            goldlib.providers_text(s.providers),
        ]
        for s in summaries
    ]
    return align(header, body)


@app.command("gold-report")
def gold_report(
    csv_paths: Annotated[
        list[Path], typer.Argument(exists=True, dir_okay=False, help="CSVs of `gold`.")
    ],
    markdown: Annotated[
        Path | None, typer.Option("--md", help="New Markdown file; without it, print.")
    ] = None,
    title: Annotated[str, typer.Option(help="Title of the report.")] = "Métricas do agente",
) -> None:
    """Join the CSVs of `gold` runs into one Markdown report: accuracy, time, tokens, cost."""
    rows = goldlib.read_rows(csv_paths)
    if not rows:
        raise _fail("The CSVs have no answers.")
    text = goldlib.report_markdown(rows, title)
    if markdown is None:
        typer.echo(text)
        return
    try:
        with markdown.open("x", encoding="utf-8") as file:
            file.write(text)
    except FileExistsError as error:
        raise _fail(f"{markdown} already exists; choose another name.") from error
