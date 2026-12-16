import logging
import re
import unicodedata
from collections.abc import Sequence
from difflib import get_close_matches

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

logging.getLogger("sqlglot").setLevel(logging.ERROR)

COMPARISONS = (exp.EQ, exp.NEQ, exp.GT, exp.GTE, exp.LT, exp.LTE, exp.In, exp.Between)
COMPARISONS += (exp.Like, exp.ILike, exp.Is)
YEAR_COLUMNS = frozenset({"ano", "ano_emenda", "ano_pagamento", "ano_emissao"})
MUNICIPALITY_COLUMNS = frozenset({"municipio", "codigo_municipio_ibge"})
FIRST_YEAR, LAST_YEAR = 1990, 2100
RELATIVE_YEAR = re.compile(
    r"este ano|neste ano|ano atual|ano corrente|ano passado|ultimo ano|ultimos|recente|"
    r"atualmente|hoje|atual|retrasad|pandemia|legislatura|mandato"
)
# "depois de 2020" is ano >= 2021, and "de 2021 a 2024" may be written year by year.
NEIGHBOUR_YEAR = re.compile(r"\b(depois|apos|antes|posterior|anterior)")
# "de 2021 a 2024" and "entre 2021 e 2024"; "em 2021 e 2024" names two years only.
YEAR_RANGE = re.compile(
    r"\b(?:((?:19|20)\d\d)\s*(?:a|ate|-)\s*|entre ((?:19|20)\d\d) e )((?:19|20)\d\d)\b"
)
VALUE_LABELS = {
    "valor_pago": "o valor pago",
    "valor_empenhado": "o valor empenhado",
    "valor_liquidado": "o valor liquidado",
    "valor_planejado": "o valor planejado",
    "valor_pago_no_ano": "o valor pago no próprio ano da emenda",
    "valor_restos_a_pagar_inscritos": "os restos a pagar inscritos",
    "valor_restos_a_pagar_cancelados": "os restos a pagar cancelados",
    "valor_restos_a_pagar_pagos": "os restos a pagar pagos",
}
VALUE_WORDS = re.compile(r"pag|empenh|liquid|planej|previst|resto")
EMENDA_YEAR_COLUMNS = frozenset({"ano", "ano_emenda"})
MENTIONS = {
    "localidade_tipo": re.compile(r"municip|cidade|prefeitura|estad|multipl|localidade"),
    "tipo_emenda": re.compile(
        r"individua|bancada|comiss|relator|especia|pix|finalidade|tipo|secreto|rp ?[6-9]|coletiv"
    ),
    "impedido": re.compile(r"impedi|bloquead"),
    "metodo": re.compile(r"metodo|public|recebedor"),
}
HOW_MANY = re.compile(r"\b(quantas|n[úu]mero de|quantidade de|total de)\s+emendas", re.IGNORECASE)


def unrequested_filters(query: str, asked: str) -> list[str]:
    """Conditions on year, location type, amendment type or the impeded flag that the
    question never mentions. `asked` is the current question plus the earlier ones."""
    root = _parse(query)
    if root is None:
        return []

    text = _plain(asked)
    names_a_place = bool(_column_names(root) & MUNICIPALITY_COLUMNS)
    found: list[str] = []
    for node in _conditions(root):
        column = _filtered_column(node)
        if column is None or _is_asked(column, node, text, names_a_place):
            continue
        sql = node.sql(dialect="postgres")
        if sql not in found:
            found.append(sql)
    return found


def unrequested_values(query: str, asked: str) -> list[str]:
    """Value columns the query uses together, when the question never named a value."""
    used = _unnamed_values(query, asked)
    return used if len(used) > 1 else []


def misplaced_municipal_payment(query: str) -> bool:
    """Whether the query adds up what municipalities were paid from `emendas`, where few rows
    name one, instead of `valores_por_municipio`."""
    root = _parse(query)
    if root is None:
        return False
    tables = {table.name.lower() for table in root.find_all(exp.Table)}
    columns = _column_names(root)
    if "emendas" not in tables or "valores_por_municipio" in tables or "valor_pago" not in columns:
        return False
    return bool(columns & MUNICIPALITY_COLUMNS) or any(
        _filtered_column(node) == "localidade_tipo"
        and any(literal.name == "municipio" for literal in node.find_all(exp.Literal))
        for node in _conditions(root)
    )


def unlabelled_totals(query: str) -> bool:
    """Whether a UNION stacks totals with nothing to tell the rows apart: only the first part
    names the columns and the order is arbitrary, so a comparison can come out inverted."""
    root = _parse(query)
    if root is None:
        return False
    parts = [part for union in root.find_all(exp.Union) for part in (union.left, union.right)]
    return any(
        isinstance(part, exp.Select)
        and bool(part.expressions)
        and all(column.find(exp.AggFunc) for column in part.expressions)
        for part in parts
    )


def counts_rows_of_emendas(query: str, question: str) -> bool:
    """Whether a question on how many amendments counts rows of `emendas`, which has several
    per amendment."""
    root = _parse(query)
    if root is None or not HOW_MANY.search(question):
        return False
    for select in root.find_all(exp.Select):
        source = select.args.get("from_") or select.args.get("from")
        if source is None or source.this.name.lower() != "emendas":
            continue
        for count in (c for column in select.expressions for c in column.find_all(exp.Count)):
            counted = count.this
            if isinstance(counted, exp.Star) or (
                isinstance(counted, exp.Column) and counted.name.lower() == "codigo_emenda"
            ):
                return True
    return False


def misspelt_municipalities(query: str, names: Sequence[str]) -> dict[str, str]:
    """Municipalities compared by a spelling the data does not have, with the one it has."""
    root = _parse(query)
    if root is None:
        return {}
    known = {_plain(name): name for name in names}
    found = {}
    for node in root.find_all(exp.EQ, exp.In):
        if not any(column.name.lower() == "municipio" for column in node.find_all(exp.Column)):
            continue
        for written in (literal.name for literal in node.find_all(exp.Literal)):
            close = get_close_matches(_plain(written), known, n=1, cutoff=0.9)
            if close and known[close[0]] != written:
                found[written] = known[close[0]]
    return found


def value_assumption(query: str, asked: str) -> str | None:
    """The sentence that says which value the query used, when the question never named one."""
    used = _unnamed_values(query, asked)
    if not used:
        return None
    labels = [VALUE_LABELS[name] for name in used]
    names = labels[0] if len(labels) == 1 else f"{', '.join(labels[:-1])} e {labels[-1]}"
    return f"Você não disse qual valor queria; usei {names}."


def year_assumption(query: str) -> str | None:
    """Says that a paid value filtered by year follows the year of the emenda, not the payment."""
    root = _parse(query)
    if root is None or "valor_pago" not in _column_names(root):
        return None
    for node in _conditions(root):
        operands = (node.this, node.args.get("expression"))
        if any(
            isinstance(operand, exp.Column) and operand.name.lower() in EMENDA_YEAR_COLUMNS
            for operand in operands
        ):
            return (
                "Considerei o ano da emenda no orçamento, não a data do pagamento "
                f"(`{node.sql(dialect='postgres')}`)."
            )
    return None


def _unnamed_values(query: str, asked: str) -> list[str]:
    root = None if _names_a_value(asked) else _parse(query)
    if root is None:
        return []
    columns = _column_names(root)
    return [name for name in VALUE_LABELS if name in columns]


def _parse(query: str) -> exp.Expression | None:
    try:
        return sqlglot.parse_one(query, read="postgres")
    except SqlglotError:
        return None


def _column_names(root: exp.Expression) -> set[str]:
    return {column.name.lower() for column in root.find_all(exp.Column)}


def _names_a_value(text: str) -> bool:
    return VALUE_WORDS.search(_plain(text)) is not None


def _conditions(root: exp.Expression) -> list[exp.Expression]:
    conditions = list(root.find_all(*COMPARISONS))
    for where in root.find_all(exp.Where):
        conditions += [c for c in _conjuncts(where.this) if _is_bare_flag(c)]
    return conditions


def _conjuncts(node: exp.Expression) -> list[exp.Expression]:
    if isinstance(node, exp.And):
        return _conjuncts(node.this) + _conjuncts(node.expression)
    if isinstance(node, exp.Paren):
        return _conjuncts(node.this)
    return [node]


def _is_bare_flag(node: exp.Expression) -> bool:
    flag = node.this if isinstance(node, exp.Not) else node
    return isinstance(flag, exp.Column) and flag.name.lower() == "impedido"


def _filtered_column(node: exp.Expression) -> str | None:
    if _is_bare_flag(node):
        return "impedido"
    for operand in (node.this, node.args.get("expression")):
        if isinstance(operand, exp.Extract) and operand.this.name.lower() == "year":
            return "year"
        if isinstance(operand, exp.Column):
            name = operand.name.lower()
            if name in YEAR_COLUMNS:
                return "year"
            if name in MENTIONS:
                return name
    return None


def _is_asked(column: str, node: exp.Expression, text: str, names_a_place: bool) -> bool:
    if column == "year":
        years = _literal_years(node)
        return (
            not years
            or RELATIVE_YEAR.search(text) is not None
            or years <= _asked_years(years, text)
        )
    if column == "localidade_tipo" and names_a_place:
        return True
    return MENTIONS[column].search(text) is not None


def _asked_years(used: set[int], text: str) -> set[int]:
    """The years among `used` that the question names or clearly implies."""
    asked = {year for year in used if str(year) in text}
    if NEIGHBOUR_YEAR.search(text):
        asked |= {year for year in used if str(year - 1) in text or str(year + 1) in text}
    for match in YEAR_RANGE.finditer(text):
        first, last = int(match[1] or match[2]), int(match[3])
        asked |= {year for year in used if first <= year <= last}
    return asked


def _literal_years(node: exp.Expression) -> set[int]:
    return {
        int(literal.name)
        for literal in node.find_all(exp.Literal)
        if literal.is_int and FIRST_YEAR <= int(literal.name) <= LAST_YEAR
    }


def _plain(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.lower())
    return "".join(char for char in decomposed if not unicodedata.combining(char))
