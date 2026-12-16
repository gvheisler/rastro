"""Overviews ("panorama de Joinville"): several fixed queries instead of one written by the model.

The route, the queries and the sentences are code, so a broad question costs no model call and
cannot mix values that do not add up. Anything the route does not fully understand goes to the
model, as any other question.
"""

import re
import unicodedata
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from psycopg import Connection, sql

from rastro.agent.charts import compact, exact, title_case
from rastro.agent.coverage import municipal_coverage
from rastro.agent.tools import QueryResult, run_query

TRIGGER = re.compile(r"\b(panorama|visao geral|raio[ -]?x|dashboard|painel|resumo)\b")
FILLER = frozenset(
    [
        "me",
        "de",
        "da",
        "do",
        "das",
        "dos",
        "um",
        "uma",
        "o",
        "a",
        "os",
        "as",
        "e",
        "em",
        "no",
        "na",
        "para",
        "sobre",
        "por",
        "favor",
        "quero",
        "ver",
        "mostre",
        "faca",
        "gere",
        "traga",
        "monte",
        "geral",
        "completo",
        "emendas",
        "emenda",
        "parlamentares",
        "federais",
        "recursos",
        "dados",
        "municipio",
        "cidade",
        "estado",
    ]
)
STATE = re.compile(r"\b(santa catarina|sc)\b")
PLACES = """
select municipio from mart.valores_por_municipio
union select municipio from mart.transferencias_especiais where municipio is not null
"""


@dataclass(frozen=True)
class Place:
    """A municipality as written in the data, or the whole state when `municipio` is None."""

    municipio: str | None

    @property
    def label(self) -> str:
        return title_case(self.municipio) if self.municipio else "Santa Catarina"


@dataclass(frozen=True)
class Figure:
    label: str
    value: str
    help: str


@dataclass(frozen=True)
class Panel:
    title: str
    result: QueryResult
    kind: Literal["chart", "figures"] = "chart"
    wide: bool = True


@dataclass(frozen=True)
class Panorama:
    place: Place
    text: str
    figures: tuple[Figure, ...]
    panels: tuple[Panel, ...]
    notes: tuple[str, ...]


def plain(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.lower())
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def places(conn: Connection) -> list[str]:
    try:
        return [name for (name,) in conn.execute(PLACES).fetchall()]
    finally:
        conn.rollback()


def route(question: str, municipalities: Sequence[str]) -> Place | None:
    """The place of an overview request; None when the question asks for anything else.

    Every word has to be accounted for: "panorama da saúde em Joinville em 2024" has a subject
    and a year that the fixed queries would ignore, so it is left to the model.
    """
    text = " ".join(re.sub(r"[^\w\s'-]", " ", plain(question)).split())
    if not TRIGGER.search(text):
        return None
    text = TRIGGER.sub(" ", text, count=1)
    found = None
    # Longest name first: São José do Cedro before São José.
    for name in sorted(municipalities, key=len, reverse=True):
        pattern = rf"(?<!\w){re.escape(plain(name))}(?!\w)"
        if re.search(pattern, text):
            found, text = name, re.sub(pattern, " ", text)
            break
    text = STATE.sub(" ", text)
    if any(word not in FILLER for word in text.split()):
        return None
    return Place(found)


# {place} is a quoted literal taken from the data, never the text the user wrote.
CITY_TOTALS = """
select count(distinct codigo_emenda) as emendas, sum(valor_pago) as pago,
  min(ano) as primeiro_ano, max(ano) as ultimo_ano
from valores_por_municipio where municipio = {place}"""
CITY_BY_YEAR = """
select ano, sum(valor_pago) as pago
from valores_por_municipio where municipio = {place} group by ano order by ano"""
CITY_BY_FUNCTION = """
select funcao, sum(valor_pago) as pago from valores_por_municipio where municipio = {place}
group by funcao having sum(valor_pago) > 0 order by pago desc limit 6"""
CITY_SPECIAL_TOTALS = """
select count(*) as planos, count(*) filter (where impedido) as impedidos,
  sum(valor_empenhado) as empenhado
from transferencias_especiais where municipio = {place}"""
CITY_SPECIAL_BY_YEAR = """
select ano_emenda, sum(valor_empenhado) as empenhado
from transferencias_especiais where municipio = {place} group by ano_emenda order by ano_emenda"""

STATE_TOTALS = """
select count(distinct codigo_emenda) as emendas, sum(valor_pago) as pago,
  sum(valor_empenhado) as empenhado, min(ano) as primeiro_ano, max(ano) as ultimo_ano
from emendas"""
STATE_BY_YEAR = """
select ano, sum(valor_pago) as pago, sum(valor_empenhado) as empenhado
from emendas group by ano order by ano"""
STATE_BY_TYPE = """
select ano, tipo_emenda, sum(valor_pago) as pago
from emendas group by ano, tipo_emenda order by ano, tipo_emenda"""
STATE_TOP_CITIES = """
select municipio, sum(valor_pago) as pago
from valores_por_municipio group by municipio order by pago desc limit 10"""

OVERLAP = (
    "As transferências especiais também são emendas: parte do valor pago e do empenhado é o "
    "mesmo dinheiro. Não some os dois."
)
SPECIAL_FUNCTION = "Na função, “Encargos especiais” são, quase sempre, transferências especiais."


def build(conn: Connection, place: Place, begin: Callable[[str], None]) -> Panorama | None:
    """Run the fixed queries, through the same guard and read-only role as the model's."""

    def run(template: str) -> QueryResult:
        query = sql.SQL(template.strip()).format(place=sql.Literal(place.municipio))
        text = query.as_string(conn)
        begin(text)
        return run_query(conn, text)

    if place.municipio is None:
        return _state(conn, place, run)
    return _city(conn, place, run)


def _city(conn: Connection, place: Place, run: Callable[[str], QueryResult]) -> Panorama | None:
    figures, panels, sentences, notes = [], [], [], []
    totals = run(CITY_TOTALS)
    amendments, paid, first, last = totals.rows[0]
    if paid:
        figures.append(_figure("Valor pago", paid, "Emendas, Portal da Transparência"))
        period = f"em {first}" if first == last else f"de {first} a {last}"
        sentences.append(
            f"{place.label} aparece com {exact(paid, 'brl')} pagos em emendas {period}, em "
            f"{_count(amendments, 'emenda', 'emendas')} com código."
        )
        panels += [
            Panel("Totais das emendas", totals, "figures"),
            Panel("Valor pago por ano da emenda", run(CITY_BY_YEAR)),
            Panel("Valor pago, 6 maiores funções", run(CITY_BY_FUNCTION), wide=False),
        ]
        notes += [municipal_coverage(conn, totals.sql), SPECIAL_FUNCTION]

    special = run(CITY_SPECIAL_TOTALS)
    plans, blocked, committed = special.rows[0]
    if plans:
        figures.append(
            _figure("Transf. especiais, empenhado", committed, "Empenhado, Transferegov")
        )
        sentences.append(
            f"No Transferegov, as transferências especiais têm "
            f"{_count(plans, 'plano de ação', 'planos de ação')} "
            f"({_count(blocked, 'impedido', 'impedidos')}) e {exact(committed, 'brl')} empenhados."
        )
        panels += [
            Panel("Totais das transferências especiais", special, "figures"),
            Panel("Transf. especiais empenhadas por ano", run(CITY_SPECIAL_BY_YEAR), wide=False),
        ]
    if paid and plans:
        notes.insert(0, OVERLAP)
    return _panorama(place, sentences, figures, panels, notes)


def _state(conn: Connection, place: Place, run: Callable[[str], QueryResult]) -> Panorama | None:
    totals = run(STATE_TOTALS)
    amendments, paid, committed, first, last = totals.rows[0]
    if not committed:
        return None
    cities = run(STATE_TOP_CITIES)
    figures = [
        _figure("Valor pago", paid, "Emendas, Portal da Transparência"),
        _figure("Valor empenhado", committed, "Emendas, Portal da Transparência"),
    ]
    sentences = [
        f"As emendas com destino a Santa Catarina somam {exact(paid, 'brl')} pagos e "
        f"{exact(committed, 'brl')} empenhados (reservados no orçamento) de {first} a {last}, em "
        f"{_count(amendments, 'emenda', 'emendas')} com código."
    ]
    panels = [
        Panel("Totais das emendas", totals, "figures"),
        Panel("Valor pago e empenhado por ano da emenda", run(STATE_BY_YEAR)),
        Panel("Valor pago por ano e tipo de emenda", run(STATE_BY_TYPE)),
        Panel("Os 10 municípios com mais valor pago identificado", cities),
    ]
    return _panorama(place, sentences, figures, panels, [municipal_coverage(conn, cities.sql)])


def _panorama(
    place: Place,
    sentences: list[str],
    figures: list[Figure],
    panels: list[Panel],
    notes: Sequence[str | None],
) -> Panorama | None:
    if not panels:
        return None
    kept = tuple(note for note in notes if note)
    return Panorama(place, " ".join(sentences), tuple(figures), tuple(panels), kept)


def _count(number: int, one: str, many: str) -> str:
    return f"{exact(number, 'count')} {one if number == 1 else many}"


def _figure(label: str, value: Any, help: str) -> Figure:
    value = value or 0
    return Figure(label, compact(float(value), "brl"), f"{exact(value, 'brl')}. {help}.")
