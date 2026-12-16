"""`rastro rag`: index the norms, try a search and measure it."""

from pathlib import Path
from typing import Annotated

import typer

from rastro.config import ROOT
from rastro.rag.dense import EmbeddingError
from rastro.rag.evaluate import evaluate, load_cases, table
from rastro.rag.retriever import TOP_K, Library, Mode, load_library

app = typer.Typer(no_args_is_help=True, help="Search over the norms (RAG).")

CASES = ROOT / "eval" / "retrieval.yaml"


def _library() -> Library:
    library = load_library()
    if library is None:
        typer.echo("The corpus is empty.")
        raise typer.Exit(1)
    return library


@app.command()
def index() -> None:
    """Compute the embeddings of the passages that changed."""
    library = _library()
    try:
        done = library.build_index()
    except EmbeddingError as error:
        typer.echo(str(error))
        raise typer.Exit(1) from error
    typer.echo(f"{done} passages embedded, {len(library.passages)} in the index.")


@app.command()
def search(
    query: str,
    k: Annotated[int, typer.Option(help="How many passages.")] = TOP_K,
    mode: Annotated[str, typer.Option(help="lexical, dense or hybrid.")] = "hybrid",
) -> None:
    """Show the passages a question would give the model."""
    passages, used = _library().search_with_mode(query, k, _mode(mode))
    typer.echo(f"Search: {used}")
    for passage in passages:
        typer.echo(f"\n[{passage.label}]  {passage.url}\n{passage.text[:400]}")


@app.command("eval")
def run_eval(
    cases: Annotated[
        Path, typer.Option(help="Questions and the articles that answer them.")
    ] = CASES,
    k: Annotated[int, typer.Option(help="How many passages count.")] = TOP_K,
) -> None:
    """Compare the three search methods on the retrieval questions."""
    library = _library()
    questions = load_cases(cases)
    scores = []
    for mode in ("lexical", "dense", "hybrid"):
        try:
            scores.append(evaluate(library, questions, _mode(mode), k))
        except RuntimeError as error:
            typer.echo(str(error))
    typer.echo(table(scores, k))
    for score in scores:
        typer.echo(f"{score.mode} missed: {', '.join(score.misses) or 'none'}")


def _mode(value: str) -> Mode:
    if value not in ("lexical", "dense", "hybrid"):
        raise typer.BadParameter("Use lexical, dense or hybrid.")
    return value
