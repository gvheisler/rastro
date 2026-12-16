"""Which chart, if any, fits a query result. Decided by code from the SQL that ran and the rows.

The model never picks, names or describes a chart: titles, units and notes come from the
query, so they cannot contradict it. Nothing here draws; see rastro.app.chart_view.
"""

import re
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

Kind = Literal["line", "columns", "bars", "stacked"]
Unit = Literal["brl", "count", "number"]

MAX_SERIES = 5
MAX_BARS = 15
MAX_GROUPED_BARS = 8
MIN_LINE_POINTS = 4
OTHERS = "Outros"

YEAR_COLUMNS = {"ano", "ano_emenda", "ano_pagamento", "ano_emissao"}
DATE_COLUMNS = {"competencia", "data_publicacao", "data_emissao"}
ID_COLUMNS = {
    "codigo_emenda",
    "numero_emenda",
    "numero_convenio",
    "numero_empenho",
    "id_plano_acao",
    "codigo_municipio_ibge",
    "codigo_favorecido",
}
MONEY = {
    "valor_pago": "Valor pago",
    "valor_pago_no_ano": "Valor pago no ano da emenda",
    "valor_empenhado": "Valor empenhado",
    "valor_liquidado": "Valor liquidado",
    "valor_planejado": "Valor planejado",
    "valor_custeio": "Valor de custeio",
    "valor_investimento": "Valor de investimento",
    "valor_em_minuta": "Valor em minuta",
    "valor_convenio": "Valor dos convênios",
    "valor_recebido": "Valor recebido",
    "valor": "Valor dos empenhos",
    "valor_restos_a_pagar_inscritos": "Restos a pagar inscritos",
    "valor_restos_a_pagar_cancelados": "Restos a pagar cancelados",
    "valor_restos_a_pagar_pagos": "Restos a pagar pagos",
}
DIMENSIONS = {
    "municipio": "município",
    "municipio_favorecido": "município do favorecido",
    "autor": "autor da emenda",
    "funcao": "função",
    "subfuncao": "subfunção",
    "programa": "programa",
    "tipo_emenda": "tipo de emenda",
    "situacao": "situação",
    "beneficiario": "beneficiário",
    "nome_favorecido": "favorecido",
    "natureza_juridica": "natureza jurídica",
    "uf_favorecido": "UF do favorecido",
    "localidade_tipo": "tipo de localidade",
    "convenente": "convenente",
    "executor": "executor",
}
TYPE_LABELS = {
    "Emenda Individual - Transferências com Finalidade Definida": "Individual, finalidade definida",
    "Emenda Individual - Transferências Especiais": "Individual, transferência especial",
    "Emenda de Bancada": "Bancada",
    "Emenda de Comissão": "Comissão",
    "Emenda de Relator": "Relator",
}
# The colour follows the entity: these keep their place in the palette in every chart.
FIXED_SLOTS = {
    "Individual, finalidade definida": 0,
    "Bancada": 1,
    "Individual, transferência especial": 2,
    "Relator": 3,
    "Comissão": 4,
    "Valor pago": 0,
    "Valor empenhado": 1,
    "Valor liquidado": 2,
}
OTHERS_SLOT = 5
# Aliases come without accents.
ACCENTS = {
    "convenios": "convênios",
    "diferenca": "diferença",
    "media": "média",
    "municipios": "municípios",
    "numero": "número",
    "transferencias": "transferências",
    "execucao": "execução",
}
SMALL_WORDS = {"de", "da", "do", "das", "dos", "e"}


@dataclass(frozen=True)
class Point:
    x: str
    series: str
    value: float
    exact: str
    partial: bool = False


@dataclass(frozen=True)
class ChartSpec:
    kind: Kind
    title: str
    x_label: str
    unit: Unit
    points: tuple[Point, ...]
    # Every position of the x axis (bars: the categories), in order, missing ones included.
    x_order: tuple[str, ...]
    # Series name and its slot in the categorical palette.
    series: tuple[tuple[str, int], ...]
    notes: tuple[str, ...] = ()
    # Alternative text, written from the rows.
    description: str = ""


@dataclass(frozen=True)
class NoChart:
    reason: str


@dataclass(frozen=True)
class _Measure:
    index: int
    label: str
    unit: Unit
    additive: bool


@dataclass
class _Dimension:
    index: int
    name: str
    role: Literal["year", "month", "category", "id"]


@dataclass
class _Shape:
    measures: list[_Measure] = field(default_factory=list)
    dimensions: list[_Dimension] = field(default_factory=list)


def infer_chart(
    columns: Sequence[str],
    rows: Sequence[Sequence[Any]],
    sql: str,
    *,
    truncated: bool = False,
    partial_year: int | None = None,
    fixed_colors: bool = False,
) -> ChartSpec | NoChart:
    """The chart for a result, or why there is none. `partial_year`: the year still running
    when the data was loaded. `fixed_colors`: in a page with several charts a value keeps its
    colour even when it is the only series."""
    if truncated:
        return NoChart("o resultado foi cortado em 200 linhas e o gráfico ficaria incompleto")
    if len(rows) < 2:
        return NoChart("o resultado tem uma linha só")
    rows = [tuple(_plain_date(value) for value in row) for row in rows]
    select = _select(sql)
    if select is None or len(select.expressions) != len(columns):
        return NoChart("não reconheci a estrutura da consulta")
    if not select.args.get("group"):
        return NoChart("o resultado é uma lista de registros, sem valores agrupados")

    shape = _shape(select, columns, rows)
    if not shape.measures:
        return NoChart("o resultado não tem valor para comparar")
    dims = [d for d in shape.dimensions if len({row[d.index] for row in rows}) > 1]
    if not dims:
        return NoChart("o resultado não tem o que comparar")
    if len(dims) > 2 or any(d.role == "id" for d in dims):
        return NoChart("o resultado tem colunas demais para um gráfico; a tabela mostra melhor")
    if len({tuple(row[d.index] for d in dims) for row in rows}) < len(rows):
        return NoChart("há linhas repetidas para o mesmo item e o gráfico confundiria")

    times = [d for d in dims if d.role in ("year", "month")]
    categories = [d for d in dims if d.role == "category"]
    if any(not row[d.index] for d in times for row in rows):
        return NoChart("há linhas sem data")
    measures = _chosen_measures(select, shape.measures)
    if not any(row[m.index] for m in measures for row in rows):
        return NoChart("todos os valores são zero")

    filters, other_filters = _filters(select)
    notes = ["A consulta tem outros filtros; veja o SQL."] if other_filters else []
    if any(m not in measures for m in shape.measures):
        notes.append("As outras colunas estão na tabela.")
    context = _Context(select, rows, measures, filters, notes, partial_year, fixed_colors)

    if len(times) == 1 and not categories:
        return _over_time(context, times[0])
    if len(times) == 1 and len(categories) == 1:
        return _stacked(context, times[0], categories[0])
    if len(categories) == 1:
        return _bars(context, categories[0])
    return NoChart("o resultado cruza duas categorias; a tabela mostra melhor")


@dataclass
class _Context:
    select: exp.Select
    rows: Sequence[Sequence[Any]]
    measures: list[_Measure]
    filters: list[str]
    notes: list[str]
    partial_year: int | None
    fixed_colors: bool

    def title(self, dimension: str, label: str | None = None) -> str:
        label = label or " e ".join(
            m.label if i == 0 else m.label[0].lower() + m.label[1:]
            for i, m in enumerate(self.measures)
        )
        return ", ".join([f"{label} por {dimension}", *self.filters])


def _over_time(c: _Context, time: _Dimension) -> ChartSpec | NoChart:
    present = sorted({row[time.index] for row in c.rows})
    order = _calendar(present, time.role)
    partial = {t for t in order if c.partial_year and _year(t) == c.partial_year}
    gaps = len(present) < len(order)
    unit = c.measures[0].unit
    points = [
        Point(
            _time_label(row[time.index], time.role),
            m.label,
            float(row[m.index]),
            exact(row[m.index], unit),
            row[time.index] in partial,
        )
        for m in c.measures
        for row in sorted(c.rows, key=lambda r: r[time.index])
        if row[m.index] is not None
    ]
    notes = list(c.notes)
    word = "Anos" if time.role == "year" else "Meses"
    if _limited(c):
        notes.insert(0, f"A consulta traz só {len(c.rows)} {word.lower()}; os outros não aparecem.")
    elif gaps:
        notes.append(f"{word} sem barra não têm registro no resultado.")
    # A line across a missing year would show a value that does not exist.
    kind: Kind = "line" if len(present) >= MIN_LINE_POINTS and not gaps else "columns"
    label = "ano" if time.role == "year" else "mês"
    return _spec(c, kind, c.title(label), label, points, order, time.role, notes, bool(partial))


def _stacked(c: _Context, time: _Dimension, category: _Dimension) -> ChartSpec | NoChart:
    measure = c.measures[0]
    c.measures = [measure]
    values = [row[measure.index] for row in c.rows if row[measure.index] is not None]
    if not measure.additive or any(v < 0 for v in values):
        return NoChart("esses valores não podem ser empilhados")
    present = sorted({row[time.index] for row in c.rows})
    order = _calendar(present, time.role)
    totals: dict[str, Decimal] = defaultdict(Decimal)
    for row in c.rows:
        totals[_category(row[category.index], category.name)] += Decimal(row[measure.index] or 0)
    ranked = sorted((n for n in totals if totals[n]), key=lambda n: (-totals[n], n))
    kept = ranked if len(ranked) <= MAX_SERIES else ranked[:MAX_SERIES]
    cells: dict[tuple[Any, str], Decimal] = defaultdict(Decimal)
    for row in c.rows:
        name = _category(row[category.index], category.name)
        if totals[name]:
            cells[row[time.index], name if name in kept else OTHERS] += Decimal(
                row[measure.index] or 0
            )
    points = [
        Point(
            _time_label(when, time.role),
            name,
            float(value),
            exact(value, measure.unit),
            _year(when) == c.partial_year,
        )
        for (when, name), value in sorted(cells.items())
    ]
    notes = list(c.notes)
    if len(ranked) > len(kept):
        notes.append(f"{OTHERS} soma {len(ranked) - len(kept)} categorias; a tabela traz todas.")
    label = "ano" if time.role == "year" else "mês"
    title = c.title(f"{label} e {DIMENSIONS.get(category.name, category.name)}")
    partial = any(p.partial for p in points)
    kind: Kind = "stacked"
    if len(kept) <= 3 and _is_filtered(c.select, category.name):
        # Named places or authors are compared side by side, not added up.
        steady = len(points) == len(order) * len(kept) and len(order) >= MIN_LINE_POINTS
        kind = "line" if steady else "columns"
    return _spec(c, kind, title, label, points, order, time.role, notes, partial)


def _bars(c: _Context, category: _Dimension) -> ChartSpec | NoChart:
    rows = [row for row in c.rows if row[c.measures[0].index] is not None]
    if len(c.measures) > 1 and len(rows) > MAX_GROUPED_BARS:
        c.measures = c.measures[:1]
        c.notes.append("As outras colunas estão na tabela.")
    lead = c.measures[0]
    notes = list(dict.fromkeys(c.notes))
    direction = _ordered_by(c.select, lead.index)
    if direction is None:
        rows = sorted(rows, key=lambda r: -r[lead.index])
    if direction and _limited(c):
        word = "maiores" if direction == "desc" else "menores"
        by = lead.label[0].lower() + lead.label[1:]
        notes.insert(0, f"Os {len(c.rows)} {word} por {by}.")
    if len(rows) > MAX_BARS:
        notes.append(f"O gráfico mostra {MAX_BARS} de {len(rows)} linhas; a tabela traz todas.")
        rows = rows[:MAX_BARS]
    names = [_category(row[category.index], category.name) for row in rows]
    points = [
        Point(name, m.label, float(row[m.index]), exact(row[m.index], m.unit))
        for m in c.measures
        for name, row in zip(names, rows, strict=True)
        if row[m.index] is not None
    ]
    word = DIMENSIONS.get(category.name, category.name.replace("_", " "))
    return _spec(c, "bars", c.title(word), word, points, names, "category", notes, False)


def _spec(
    c: _Context,
    kind: Kind,
    title: str,
    x_label: str,
    points: list[Point],
    order: Sequence[Any],
    role: str,
    notes: list[str],
    partial: bool,
) -> ChartSpec | NoChart:
    x_order = tuple(x if role == "category" else _time_label(x, role) for x in order)
    names = list(dict.fromkeys(p.series for p in points))
    series = _slots(names, c.fixed_colors)
    if partial:
        notes = [*notes, f"* {c.partial_year} em andamento: os valores ainda vão mudar."]
    top = max(points, key=lambda p: p.value)
    description = (
        f"{title}. {len(x_order)} itens, de {x_order[0]} a {x_order[-1]}. "
        f"Maior valor: {top.x}, {top.exact}. A tabela abaixo traz todos os valores."
    )
    return ChartSpec(
        kind,
        title,
        x_label,
        c.measures[0].unit,
        tuple(points),
        x_order,
        series,
        tuple(dict.fromkeys(notes)),
        description,
    )


def _slots(names: list[str], fixed: bool) -> tuple[tuple[str, int], ...]:
    """A palette slot per series: fixed for known entities, then the first free ones."""
    taken = {FIXED_SLOTS[n] for n in names if n in FIXED_SLOTS}
    free = iter(i for i in range(MAX_SERIES) if i not in taken)
    if len(names) == 1 and not fixed:
        return ((names[0], 0),)
    slots = {
        n: OTHERS_SLOT if n == OTHERS else FIXED_SLOTS[n] if n in FIXED_SLOTS else next(free)
        for n in names
    }
    return tuple(sorted(slots.items(), key=lambda item: item[1]))


# --- Reading the query ---------------------------------------------------------------------


def _select(sql: str) -> exp.Select | None:
    try:
        root = sqlglot.parse_one(sql, read="postgres")
    except SqlglotError:
        return None
    return root if isinstance(root, exp.Select) else None


def _shape(select: exp.Select, columns: Sequence[str], rows: Sequence[Sequence[Any]]) -> _Shape:
    shape = _Shape()
    for i, projection in enumerate(select.expressions):
        expression = projection.unalias()
        sources = {col.name.lower() for col in expression.find_all(exp.Column)}
        sample = next((row[i] for row in rows if row[i] is not None), None)
        numeric = isinstance(sample, int | Decimal | float) and not isinstance(sample, bool)
        name = next(iter(sources)) if len(sources) == 1 else columns[i]
        if expression.find(exp.AggFunc) and numeric:
            shape.measures.append(_measure(i, columns[i], expression, sources))
        elif sources & YEAR_COLUMNS or (expression.find(exp.Extract) and numeric):
            shape.dimensions.append(_Dimension(i, name, "year"))
        elif isinstance(sample, date):
            shape.dimensions.append(_Dimension(i, name, "month"))
        elif name in ID_COLUMNS or numeric:
            shape.dimensions.append(_Dimension(i, name, "id"))
        else:
            shape.dimensions.append(_Dimension(i, name, "category"))
    return shape


def _measure(index: int, alias: str, expression: exp.Expression, sources: set[str]) -> _Measure:
    plain = expression
    while isinstance(plain, exp.Coalesce | exp.Round | exp.Paren):
        plain = plain.this
    words = [ACCENTS.get(word, word) for word in alias.lower().split("_")]
    label = " ".join(words).capitalize()
    if isinstance(plain, exp.Count):
        return _Measure(index, label, "count", not plain.find(exp.Distinct))
    if isinstance(plain, exp.Sum) and isinstance(plain.this, exp.Column):
        name = plain.this.name.lower()
        return _Measure(index, MONEY.get(name, label), "brl" if name in MONEY else "number", True)
    if sources and sources <= MONEY.keys() and not expression.find(exp.Div):
        return _Measure(index, label, "brl", False)
    return _Measure(index, label, "number", False)


def _chosen_measures(select: exp.Select, measures: list[_Measure]) -> list[_Measure]:
    """The measure the query orders by, or the first in reais, with the others of its unit."""
    ordered = [m for m in measures if _ordered_by(select, m.index)]
    money = [m for m in measures if m.unit == "brl"]
    lead = (ordered or money or measures)[0]
    if lead.unit != "brl":
        return [lead]
    rest = [m for m in money if m is not lead]
    return [lead, *rest][:3]


def _limited(c: _Context) -> bool:
    """Whether the query's own LIMIT was reached, so there may be more than what is shown."""
    limit = c.select.args.get("limit")
    return limit is not None and len(c.rows) >= int(limit.expression.name)


def _is_filtered(select: exp.Select, column: str) -> bool:
    """Whether the query picks some values of a column, so they are not parts of a whole."""
    where = select.args.get("where")
    return where is not None and any(
        col.name.lower() == column for col in where.find_all(exp.Column)
    )


def _ordered_by(select: exp.Select, index: int) -> Literal["asc", "desc"] | None:
    """The direction, when the first ORDER BY key is this projection."""
    order = select.args.get("order")
    if order is None:
        return None
    key = order.expressions[0]
    projection = select.expressions[index]
    same = (
        (isinstance(key.this, exp.Column) and key.this.name == projection.alias_or_name)
        or key.this == projection.unalias()
        or (isinstance(key.this, exp.Literal) and key.this.name == str(index + 1))
    )
    return ("desc" if key.args.get("desc") else "asc") if same else None


def _filters(select: exp.Select) -> tuple[list[str], bool]:
    """The simple conditions in words, and whether there are others."""
    where = select.args.get("where")
    found: list[str] = []
    others = bool(select.args.get("having")) or len(list(select.find_all(exp.Select))) > 1
    for node in _conjuncts(where.this) if where else []:
        column = node.this.name.lower() if isinstance(node.this, exp.Column) else ""
        literal = node.args.get("expression")
        value = literal.name if isinstance(literal, exp.Literal) else None
        if column == "localidade_tipo" or _is_not_null(node):
            continue
        if column in DIMENSIONS and isinstance(node, exp.In) and not node.args.get("query"):
            continue  # The chosen names are the series or the bars.
        if column in YEAR_COLUMNS and value and isinstance(node, exp.EQ):
            found.append(value)
        elif column in YEAR_COLUMNS and value and isinstance(node, exp.GTE):
            found.append(f"desde {value}")
        elif column in YEAR_COLUMNS and _is_literal_list(node):
            found.append(" e ".join(item.name for item in node.expressions))
        elif column in YEAR_COLUMNS and isinstance(node, exp.Between):
            found.append(f"{node.args['low'].name} a {node.args['high'].name}")
        elif column in DIMENSIONS and value and isinstance(node, exp.EQ):
            found.append(_category(value, column))
        else:
            others = True
    return found, others


def _is_not_null(node: exp.Expression) -> bool:
    """`x IS NOT NULL`, which only drops empty rows and changes no number worth a note."""
    if isinstance(node, exp.Not):
        return isinstance(node.this, exp.Is) and isinstance(node.this.expression, exp.Null)
    return (
        isinstance(node, exp.Is)
        and bool(node.args.get("negate"))
        and isinstance(node.expression, exp.Null)
    )


def _is_literal_list(node: exp.Expression) -> bool:
    return (
        isinstance(node, exp.In)
        and not node.args.get("query")
        and bool(node.expressions)
        and all(isinstance(item, exp.Literal) for item in node.expressions)
    )


def _conjuncts(node: exp.Expression) -> list[exp.Expression]:
    if isinstance(node, exp.And):
        return _conjuncts(node.this) + _conjuncts(node.expression)
    return _conjuncts(node.this) if isinstance(node, exp.Paren) else [node]


# --- Words and numbers ---------------------------------------------------------------------


def exact(value: Any, unit: Unit) -> str:
    places = 2 if unit == "brl" else 0 if unit == "count" else 2
    text = f"{value:,.{places}f}".replace(",", "\0").replace(".", ",").replace("\0", ".")
    return f"R$\u00a0{text}" if unit == "brl" else text


def compact(value: float, unit: Unit) -> str:
    """Two or three digits for labels: R$ 819 mi, R$ 1,1 bi. The exact value is in the table."""
    units = ((1e9, " bi"), (1e6, " mi"), (1e3, " mil"))
    limit, suffix = next(((n, word) for n, word in units if abs(value) >= n), (1, ""))
    number = value / limit
    text = f"{number:.1f}" if suffix and abs(number) < 100 else f"{number:.0f}"
    text = re.sub(r"\.0$", "", text).replace(".", ",") + suffix
    return f"R$\u00a0{text}" if unit == "brl" else text


def _category(value: Any, column: str) -> str:
    if value is None:
        return "Não informado"
    if isinstance(value, bool):
        return "Sim" if value else "Não"
    text = str(value)
    if column == "tipo_emenda":
        return TYPE_LABELS.get(text, text)
    return title_case(text) if text.isupper() and len(text) > 2 else text


def title_case(text: str) -> str:
    words = text.lower().split()
    return " ".join(
        w if w in SMALL_WORDS and i else re.sub(r"(^|['’(-])(\w)", _upper, w)
        for i, w in enumerate(words)
    )


def _upper(match: re.Match[str]) -> str:
    return match[1] + match[2].upper()


def _calendar(present: list[Any], role: str) -> list[Any]:
    """Every year or month between the first and the last, so that gaps are visible."""
    if role == "year":
        return list(range(int(present[0]), int(present[-1]) + 1))
    if any(d.day != 1 for d in present):
        return present
    months, current = [], present[0]
    while current <= present[-1]:
        months.append(current)
        current = date(current.year + current.month // 12, current.month % 12 + 1, 1)
    return months


def _plain_date(value: Any) -> Any:
    """date_trunc gives timestamps and to_char gives text such as 2024-03: both are months."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, str) and re.fullmatch(r"(19|20)\d\d-(0[1-9]|1[0-2])", value):
        return date(int(value[:4]), int(value[5:]), 1)
    return value


def _time_label(value: Any, role: str) -> str:
    return str(int(value)) if role == "year" else f"{value:%m/%Y}"


def _year(value: Any) -> int:
    return value.year if isinstance(value, date) else int(value)
