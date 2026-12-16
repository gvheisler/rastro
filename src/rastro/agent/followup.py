"""Follow-ups about the chart itself ("mostre em gráfico"), answered without a new query."""

from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING

from rastro.agent.charts import ChartSpec, NoChart, infer_chart
from rastro.agent.panorama import plain

if TYPE_CHECKING:
    from rastro.agent.run import Answer

log = logging.getLogger(__name__)
CHART = re.compile(r"\b(graficos?|plote|plota|visualiza\w*)\b")
KIND = r"(?:\s+(?:de|em)\s+(?:barras?|linhas?|colunas?|pizza|setores))?"
# "Faça um gráfico de barras do valor pago": what is left is the question.
REQUEST = re.compile(
    r"^\W*(?:\w+\s+){0,4}?(?:um\s+|uns\s+|o\s+)?gr[áa]ficos?" + KIND + r"\s+"
    r"(?:mostrando\s+|comparando\s+)?(?P<rest>(?:d?[oae]s?|com|sobre|por)\s.+)$",
    re.IGNORECASE | re.DOTALL,
)
SUFFIX = re.compile(
    r",?\s*(?:em|num|com|como)\s+(?:um\s+)?gr[áa]ficos?" + KIND + r"(?=\W*$)", re.IGNORECASE
)
ARTICLES = {"do": "o", "da": "a", "dos": "os", "das": "as", "de": "", "com": "", "sobre": ""}
FILLER = frozenset(
    [
        "me",
        "o",
        "a",
        "os",
        "as",
        "um",
        "uma",
        "em",
        "no",
        "na",
        "de",
        "da",
        "do",
        "isso",
        "isto",
        "esse",
        "este",
        "essa",
        "esta",
        "esses",
        "estes",
        "resultado",
        "resultados",
        "dados",
        "tabela",
        "mostre",
        "mostra",
        "mostrar",
        "faca",
        "faz",
        "fazer",
        "gere",
        "gera",
        "gerar",
        "quero",
        "ver",
        "pode",
        "coloque",
        "agora",
        "tambem",
        "por",
        "favor",
        "e",
        "como",
        "com",
        "disso",
        "nisso",
        "ai",
    ]
)


def asks_for_chart(question: str) -> bool:
    """Only a chart of what was just shown. "Gráfico do valor por ano" is a new question."""
    text = re.sub(r"[^\w\s]", " ", plain(question))
    return bool(CHART.search(text)) and all(word in FILLER for word in CHART.sub(" ", text).split())


def without_chart_request(question: str) -> str:
    """The question for the model, which cannot draw and would refuse: the chart is drawn by
    code from whatever the query returns."""
    if match := REQUEST.match(question):
        first, _, others = match["rest"].partition(" ")
        question = " ".join(f"Mostre {ARTICLES.get(first.lower(), first)} {others}".split())
    return SUFFIX.sub("", question)


def chart_for(answer: Answer) -> ChartSpec | NoChart:
    try:
        return _infer(answer)
    except Exception:
        # A chart is an extra: whatever goes wrong here, the answer and its table still show.
        log.warning("could not infer a chart", exc_info=True)
        return NoChart("não consegui montar o gráfico")


def _infer(answer: Answer) -> ChartSpec | NoChart:
    loaded = [source.carregado_em.year for source in answer.sources]
    return infer_chart(
        answer.columns,
        answer.rows,
        answer.sql or "",
        truncated=answer.truncated,
        partial_year=max(loaded, default=None),
    )


def chart_text(previous: Answer) -> str:
    chart = chart_for(previous)
    if isinstance(chart, NoChart):
        return f"Não dá para fazer um gráfico desse resultado: {chart.reason}."
    return f"Este é o gráfico do resultado anterior: {chart.title}."
