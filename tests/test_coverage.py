import pytest

from rastro.agent.coverage import municipal_coverage
from rastro.agent.run import Agent
from support import ScriptedLLM, say, scalar, sql

RANKING = (
    "select municipio, sum(valor_pago) as total from valores_por_municipio "
    "where ano = 2023 group by municipio order by total desc"
)


def share(conn, table, value, where):
    located = scalar(conn, f"select sum({value}) from mart.{table} where {where}")
    total = scalar(conn, f"select sum({value}) from mart.emendas where {where.split(' and ')[0]}")
    return f"{100 * located / total:.1f}%".replace(".", ",")


def test_a_ranking_says_how_much_of_the_paid_amount_has_a_municipality(readonly):
    note = municipal_coverage(readonly, RANKING)
    assert share(readonly, "valores_por_municipio", "valor_pago", "ano = 2023") in note
    assert "ano = 2023" in note
    assert "recebeu" in note


def test_the_share_covers_every_year_when_the_query_has_no_year(readonly):
    query = "select sum(valor_pago) from valores_por_municipio v where v.municipio = 'JOINVILLE'"
    note = municipal_coverage(readonly, query)
    assert share(readonly, "valores_por_municipio", "valor_pago", "true") in note


def test_the_year_condition_may_carry_a_table_alias(readonly):
    query = "select v.municipio from valores_por_municipio v where v.ano >= 2023"
    assert "ano >= 2023" in municipal_coverage(readonly, query)


def test_committed_amounts_by_municipality_use_what_the_portal_publishes(readonly):
    query = (
        "select municipio, sum(valor_empenhado) from emendas "
        "where ano = 2023 and localidade_tipo = 'municipio' group by municipio"
    )
    note = municipal_coverage(readonly, query)
    expected = share(readonly, "emendas", "valor_empenhado", "ano = 2023 and municipio is not null")
    assert expected in note
    assert "empenhado" in note


@pytest.mark.parametrize(
    "query",
    [
        "select ano, sum(valor_pago) from emendas group by ano",
        "select municipio, sum(valor_empenhado) from transferencias_especiais group by municipio",
        "select municipio, sum(valor_convenio) from convenios group by municipio",
        "select sum(valor_pago from",
    ],
)
def test_other_queries_get_no_note(readonly, query):
    assert municipal_coverage(readonly, query) is None


def test_conflicting_year_conditions_fall_back_to_every_year(readonly):
    query = (
        "select municipio from valores_por_municipio where ano = 2022 "
        "union all select municipio from valores_por_municipio where ano = 2023"
    )
    note = municipal_coverage(readonly, query)
    assert share(readonly, "valores_por_municipio", "valor_pago", "true") in note


def test_the_answer_carries_the_note(readonly):
    llm = ScriptedLLM(sql(RANKING), say("Segue o ranking."))
    answer = Agent(llm, readonly).ask("Quais municípios receberam mais em 2023?")
    assert any("tem município identificado" in note for note in answer.assumptions)
