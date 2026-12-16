"""How much of the money a question by municipality can see, computed from the mart."""

import sqlglot
from psycopg import Connection, sql
from sqlglot import exp
from sqlglot.errors import SqlglotError

YEAR_CONDITIONS = (exp.EQ, exp.GT, exp.GTE, exp.LT, exp.LTE, exp.In, exp.Between)
YEAR_NODES = (exp.Column, exp.Identifier, exp.Literal)
AMOUNTS = {"valor_empenhado": "empenhado", "valor_liquidado": "liquidado"}
PAYEE_SOURCE = (
    "O município é o que o Portal informa ou o da prefeitura ou órgão municipal que recebeu o "
    "dinheiro"
)
PORTAL_SOURCE = "O município é o que o Portal informa"


def municipal_coverage(conn: Connection, query: str) -> str | None:
    """The sentence that says which share of the state's money has a known municipality, for a
    query that looks at municipalities; None for any other query."""
    try:
        root = sqlglot.parse_one(query, read="postgres")
    except SqlglotError:
        return None
    tables = {table.name.lower() for table in root.find_all(exp.Table)}
    columns = {column.name.lower() for column in root.find_all(exp.Column)}
    if "valores_por_municipio" in tables:
        table, amount = "valores_por_municipio", "valor_pago"
    elif "emendas" in tables and "municipio" in columns:
        table = "emendas"
        amount = next((name for name in AMOUNTS if name in columns), "valor_pago")
    else:
        return None

    years = _year_conditions(root)
    share = _share(conn, table, amount, years)
    if share is None:
        return None
    period = f"`{' AND '.join(years)}`" if years else "todos os anos"
    source = PAYEE_SOURCE if table == "valores_por_municipio" else PORTAL_SOURCE
    return (
        f"Só {share:.1f}%".replace(".", ",")
        + f" do valor {AMOUNTS.get(amount, 'pago')} em Santa Catarina ({period}) tem município "
        f"identificado; o valor real de cada um pode ser maior. {source}; isso não prova onde "
        "ele foi gasto."
    )


def _share(conn: Connection, table: str, amount: str, years: tuple[str, ...]) -> float | None:
    where = sql.SQL(" and ".join(("true", *years)))
    value = sql.Identifier(amount)
    row = conn.execute(
        sql.SQL(
            "select (select sum({value}) from mart.{table} where {where} "
            "and municipio is not null), (select sum({value}) from mart.emendas where {where})"
        ).format(value=value, table=sql.Identifier(table), where=where)
    ).fetchone()
    conn.rollback()
    located, total = row
    return float(100 * (located or 0) / total) if total else None


def _year_conditions(root: exp.Expression) -> tuple[str, ...]:
    """Conditions on the amendment year that hold for the whole query, without table aliases."""
    found = {
        tuple(sorted(_plain_year(node) for node in _conjuncts(where.this) if _is_year(node)))
        for where in root.find_all(exp.Where)
    }
    return found.pop() if len(found) == 1 else ()


def _conjuncts(node: exp.Expression) -> list[exp.Expression]:
    if isinstance(node, exp.And):
        return _conjuncts(node.this) + _conjuncts(node.expression)
    if isinstance(node, exp.Paren):
        return _conjuncts(node.this)
    return [node]


def _is_year(node: exp.Expression) -> bool:
    """A comparison of `ano` with whole numbers and nothing else, so it is safe to reuse."""
    return (
        isinstance(node, YEAR_CONDITIONS)
        and isinstance(node.this, exp.Column)
        and node.this.name.lower() == "ano"
        and all(part is node or isinstance(part, YEAR_NODES) for part in node.walk())
        and all(literal.is_int for literal in node.find_all(exp.Literal))
        and len(list(node.find_all(exp.Column))) == 1
    )


def _plain_year(node: exp.Expression) -> str:
    plain = node.copy()
    plain.this.replace(exp.column("ano"))
    return plain.sql(dialect="postgres")
