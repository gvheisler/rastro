from datetime import date
from decimal import Decimal

import pytest

from rastro.agent.charts import ChartSpec, NoChart, compact, infer_chart
from rastro.agent.followup import asks_for_chart, without_chart_request

BY_YEAR = "select ano, sum(valor_pago) as total from emendas group by ano order by ano"
RANKING = (
    "select municipio, sum(valor_pago) as total from valores_por_municipio where ano = 2024 "
    "group by municipio order by total desc limit 3"
)
BY_TYPE = "select ano, tipo_emenda, sum(valor_pago) as total from emendas group by ano, tipo_emenda"


def years(*values, first=2020):
    return [(first + i, Decimal(v)) for i, v in enumerate(values)]


def chart(sql, rows, **options):
    columns = ("a", "b", "c")[: len(rows[0])]
    return infer_chart(columns, rows, sql, **options)


def test_a_complete_yearly_series_is_a_line():
    spec = chart(BY_YEAR, years(10, 20, 30, 25))
    assert isinstance(spec, ChartSpec)
    assert (spec.kind, spec.title, spec.unit) == ("line", "Valor pago por ano", "brl")
    assert spec.x_order == ("2020", "2021", "2022", "2023")
    assert spec.points[0].exact == "R$ 10,00"


def test_a_missing_year_is_never_bridged_by_a_line():
    rows = [(2019, Decimal(1)), (2020, Decimal(2)), (2021, Decimal(3)), (2023, Decimal(4))]
    spec = chart(BY_YEAR, rows)
    assert spec.kind == "columns"
    assert "2022" in spec.x_order
    assert any("não têm registro" in note for note in spec.notes)


def test_the_year_still_running_is_marked():
    spec = chart(BY_YEAR, years(10, 20, 30, 25), partial_year=2023)
    assert [p.x for p in spec.points if p.partial] == ["2023"]
    assert any("2023 em andamento" in note for note in spec.notes)


def test_a_ranking_is_bars_in_the_order_of_the_query():
    rows = [("SÃO JOSÉ", Decimal(9)), ("JOINVILLE", Decimal(5)), ("ITÁ", Decimal(1))]
    spec = chart(RANKING, rows)
    assert spec.kind == "bars"
    assert spec.x_order == ("São José", "Joinville", "Itá")
    assert spec.title == "Valor pago por município, 2024"
    assert spec.notes[0] == "Os 3 maiores por valor pago."


def test_bars_name_what_they_compare_not_just_item():
    rows = [("SÃO JOSÉ", Decimal(9)), ("JOINVILLE", Decimal(5)), ("ITÁ", Decimal(1))]
    assert chart(RANKING, rows).x_label == "município"
    by_function = "select funcao, sum(valor_pago) as total from emendas group by funcao"
    assert chart(by_function, [("Saúde", Decimal(9)), ("Educação", Decimal(5))]).x_label == "função"


def test_not_null_is_not_reported_as_another_filter():
    sql = (
        "select municipio, sum(valor_pago) as total from valores_por_municipio "
        "where ano = 2024 and municipio is not null group by municipio order by total desc limit 3"
    )
    rows = [("SÃO JOSÉ", Decimal(9)), ("JOINVILLE", Decimal(5)), ("ITÁ", Decimal(1))]
    assert not any("outros filtros" in note for note in chart(sql, rows).notes)
    assert any("outros filtros" in n for n in chart(sql.replace("not null", "null"), rows).notes)


def test_a_list_of_years_is_not_reported_as_other_filters():
    sql = (
        "select ano, tipo_emenda, sum(valor_pago) as total from emendas "
        "where municipio = 'JOINVILLE' and ano in (2023, 2024) group by ano, tipo_emenda"
    )
    rows = [(y, f"Tipo {i}", Decimal(10 - i)) for y in (2023, 2024) for i in range(3)]
    spec = chart(sql, rows)
    assert isinstance(spec, ChartSpec)
    assert not any("outros filtros" in note for note in spec.notes)
    assert "2023 e 2024" in spec.title


def test_year_and_type_are_stacked_with_the_rest_grouped():
    rows = [(y, f"Tipo {i}", Decimal(10 - i)) for y in (2022, 2023) for i in range(7)]
    spec = chart(BY_TYPE, rows)
    assert spec.kind == "stacked"
    assert [name for name, _ in spec.series][-1] == "Outros"
    assert len(spec.series) == 6
    assert sum(p.value for p in spec.points) == sum(float(r[2]) for r in rows)


def test_months_come_from_dates():
    sql = "select competencia, sum(valor_recebido) from pagamentos_favorecidos group by competencia"
    spec = chart(sql, [(date(2024, m, 1), Decimal(m)) for m in (1, 2, 3, 4)])
    assert spec.x_order == ("01/2024", "02/2024", "03/2024", "04/2024")


@pytest.mark.parametrize(
    ("sql", "rows", "options"),
    [
        (BY_YEAR, years(1), {}),
        (BY_YEAR, years(1, 2, 3), {"truncated": True}),
        (BY_YEAR, years(0, 0, 0), {}),
        ("select municipio, objeto from convenios", [("A", "x"), ("B", "y")], {}),
        ("with t as (select 1) select * from t", years(1, 2), {}),
        (
            "select codigo_emenda, sum(valor_pago) from emendas group by codigo_emenda",
            [("202300010001", Decimal(1)), ("202300010002", Decimal(2))],
            {},
        ),
        ("select ano, sum(valor_pago from", years(1, 2), {}),
    ],
)
def test_results_that_a_chart_would_not_help_have_a_reason(sql, rows, options):
    result = chart(sql, rows, **options)
    assert isinstance(result, NoChart) and result.reason


def test_labels_are_short_and_brazilian():
    assert compact(819_337_047.52, "brl") == "R$ 819 mi"
    assert compact(1_131_465_154, "brl") == "R$ 1,1 bi"
    assert compact(12, "count") == "12"


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("Mostre isso em gráfico", True),
        ("faz um gráfico", True),
        ("Faça um gráfico do valor pago por ano", False),
        ("Quanto foi pago em 2024?", False),
    ],
)
def test_only_a_chart_of_the_last_result_is_a_follow_up(question, expected):
    assert asks_for_chart(question) is expected


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("Faça um gráfico do valor pago por ano", "Mostre o valor pago por ano"),
        (
            "Mostre um gráfico de pizza com a proporção de cada tipo no valor pago",
            "Mostre a proporção de cada tipo no valor pago",
        ),
        ("Quero ver um gráfico de barras dos autores em 2024", "Mostre os autores em 2024"),
        ("Quanto foi pago por ano, em um gráfico de linhas?", "Quanto foi pago por ano?"),
        ("Quanto foi pago em 2024?", "Quanto foi pago em 2024?"),
    ],
)
def test_the_model_gets_the_question_without_the_chart(question, expected):
    assert without_chart_request(question) == expected
