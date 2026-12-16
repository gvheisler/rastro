import pytest

from rastro.agent.panorama import Place, build, places, route
from rastro.agent.run import Agent, unverified_numbers
from support import ScriptedLLM, say, scalar, sql

NAMES = ["JOINVILLE", "SÃO JOSÉ", "SÃO JOSÉ DO CEDRO", "ITÁ"]


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("Me dê um panorama de Joinville", "JOINVILLE"),
        ("panorama das emendas em sao jose do cedro", "SÃO JOSÉ DO CEDRO"),
        ("Monte um dashboard de São José", "SÃO JOSÉ"),
        ("Visão geral de Santa Catarina", None),
        ("Faça um resumo geral das emendas", None),
    ],
)
def test_an_overview_request_finds_its_place(question, expected):
    assert route(question, NAMES) == Place(expected)


@pytest.mark.parametrize(
    "question",
    [
        "Panorama da saúde em Joinville",
        "Panorama de Joinville em 2024",
        "Compare o panorama de Joinville e São José",
        "Panorama de Curitiba",
        "Quanto Joinville recebeu?",
    ],
)
def test_anything_the_fixed_queries_would_ignore_goes_to_the_model(question):
    assert route(question, NAMES) is None


def test_every_place_has_an_overview_whose_numbers_come_from_the_queries(readonly):
    names = places(readonly)
    assert names
    for name in [None, *names]:
        view = build(readonly, Place(name), lambda query: None)
        if view is None:
            continue
        rows = [row for panel in view.panels for row in panel.result.rows]
        assert unverified_numbers(view.text, rows) == ()


def test_the_overview_of_a_city_adds_up(readonly):
    name = scalar(
        readonly,
        "select municipio from mart.valores_por_municipio group by municipio "
        "order by sum(valor_pago) desc limit 1",
    )
    view = build(readonly, Place(name), lambda query: None)
    by_year = next(p for p in view.panels if p.title == "Valor pago por ano da emenda")
    expected = scalar(
        readonly,
        "select sum(valor_pago) from mart.valores_por_municipio where municipio = %s",
        (name,),
    )
    assert sum(row[1] for row in by_year.result.rows) == expected
    assert any("tem município identificado" in note for note in view.notes)


def test_an_overview_is_answered_without_calling_the_model(readonly):
    llm = ScriptedLLM()
    answer = Agent(llm, readonly).ask("Me dê um panorama de Santa Catarina")
    assert answer.status == "answered" and answer.by_code
    assert answer.panorama is not None
    assert llm.calls == []


def test_a_chart_of_the_last_result_does_not_query_again(readonly):
    query = "select ano, sum(valor_pago) as total from emendas group by ano order by ano"
    agent = Agent(ScriptedLLM(sql(query), say("Segue.")), readonly)
    first = agent.ask("Quanto foi pago por ano?")
    second = agent.ask("Mostre isso em gráfico", [first])
    assert second.by_code and second.rows == first.rows
    assert "Valor pago por ano" in second.text
    assert (second.input_tokens, second.calls) == (0, ())
