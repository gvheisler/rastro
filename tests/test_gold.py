from decimal import Decimal
from pathlib import Path

import pytest

from rastro import gold
from rastro.agent.run import Answer
from rastro.config import ROOT
from rastro.gold import GoldQuestion

GOLD_FILE = ROOT / "bench" / "ouro_dev.toml"


def asked(kind="value", sql="select 1", **fields):
    return GoldQuestion("q", "Quanto?", kind, sql=sql, **fields)


def answer(rows, status="answered", text="", **fields):
    return Answer("Quanto?", status, text, rows=tuple(rows), **fields)


def verdict(question, reply, *keys):
    return gold.judge(question, reply, list(keys))


def test_a_value_is_right_when_the_agents_result_holds_the_key():
    key = [(Decimal("63663775.86"),)]
    right = answer([(Decimal("63663775.86"),)], text="Recebeu R$ 63.663.775,86.")
    assert verdict(asked(), right, key).correct
    assert verdict(asked(), right, key).cited is True


def test_the_tolerance_is_one_centavo_and_extra_columns_and_rows_are_fine():
    key = [(Decimal("10.00"),)]
    assert verdict(asked(), answer([(Decimal("10.009"),)]), key).correct
    assert not verdict(asked(), answer([(Decimal("10.02"),)]), key).correct
    extra = answer([("A", Decimal("3")), ("B", Decimal("10.00"), "mais")])
    assert verdict(asked(), extra, key).correct


def test_a_right_number_the_text_never_quotes_is_right_but_not_cited():
    reply = answer([(181, Decimal("177129196.20"))], text="Foram muitos convênios.")
    result = verdict(asked(), reply, [(181, Decimal("177129196.20"))])
    assert result.correct and result.cited is False


def test_every_key_cell_must_sit_in_the_same_row():
    key = [("JOINVILLE", Decimal("5"))]
    assert verdict(asked(), answer([("joinville", 5)]), key).correct  # case and type do not matter
    assert not verdict(asked(), answer([("JOINVILLE", 9), ("BLUMENAU", 5)]), key).correct


def test_text_is_compared_without_case_or_accents():
    key = [("SÃO JOSÉ", Decimal("1"))]
    assert verdict(asked(), answer([("Sao Jose", 1)]), key).correct


def test_a_ranking_must_keep_the_order_and_a_series_may_not():
    key = [("A", 3), ("B", 2), ("C", 1)]
    shuffled = answer([("C", 1), ("A", 3), ("B", 2)])
    assert not verdict(asked("ranking"), shuffled, key).correct
    assert verdict(asked("series"), shuffled, key).correct
    assert verdict(asked("ranking"), answer([("A", 3), ("B", 2), ("C", 1), ("D", 0)]), key).correct


def test_a_series_missing_a_row_is_wrong():
    key = [(2023, 5), (2024, 6)]
    assert not verdict(asked("series"), answer([(2024, 6)]), key).correct


def test_any_alternative_key_will_do():
    diff, both = [(Decimal("70.84"),)], [(Decimal("1065.38"), Decimal("994.54"))]
    reply = answer([(Decimal("1065.38"), Decimal("994.54"))])
    assert verdict(asked(), reply, diff, both).correct


def test_only_answered_questions_count_for_data_and_only_refusals_for_refusals():
    key = [(1,)]
    assert not verdict(asked(), answer([(1,)], status="no_results"), key).correct
    assert not verdict(asked(), answer([], status="failed"), key).correct
    refusal = GoldQuestion("pib", "PIB?", "refusal")
    assert gold.judge(refusal, answer([], status="refused"), []).correct
    assert not gold.judge(refusal, answer([], status="answered"), []).correct
    assert not gold.judge(refusal, answer([], status="clarification"), []).correct


def test_numbers_are_quoted_the_brazilian_way():
    assert gold.brazilian(Decimal("63663775.86")) == "63.663.775,86"
    assert gold.brazilian(181) == "181"
    assert gold.brazilian(Decimal("1000")) == "1.000"
    assert gold.brazilian(Decimal("0.5")) == "0,50"


def test_drift_names_the_amounts_the_reference_no_longer_returns():
    question = asked(expected="2024 = 994535277.13 e 12.50")
    assert gold.drift(question, [[(Decimal("994535277.13"),)]]) == ["12.50"]
    assert gold.drift(asked(expected="PEDRO UCZAI 206"), [[("PEDRO UCZAI", 206)]]) == []


def test_the_gold_file_is_well_formed():
    questions = gold.load_gold(GOLD_FILE)
    assert len(questions) >= 20
    assert {q.kind for q in questions} == set(gold.KINDS)
    assert all(q.question.strip() and q.type for q in questions)
    assert all(bool(q.sql) == (q.kind != "refusal") for q in questions)


def test_a_gold_file_with_a_refusal_that_has_sql_is_refused(tmp_path):
    path = tmp_path / "g.toml"
    path.write_text(
        '[[questions]]\nid = "a"\nquestion = "?"\nkind = "refusal"\nsql = "select 1"\n',
        encoding="utf-8",
    )
    with pytest.raises(gold.GoldError, match="refusal"):
        gold.load_gold(path)


def test_every_reference_sql_runs_on_the_marts(readonly):
    """The SQL of the gold set is valid for the schema (the fixture data may give zero rows)."""
    for question in gold.load_gold(GOLD_FILE):
        if question.kind != "refusal":
            gold.references(readonly, question)


ROWS = [
    {
        "tag": "t", "model_id": model, "provider": provider, "model": "m", "run": "1",
        "question_id": qid, "type": "x", "kind": kind, "status": "answered", "correct": ok,
        "reason": "", "cited": cited, "latency_s": latency, "steps": "2",
        "input_tokens": "1000", "cached_input_tokens": cached, "output_tokens": "100",
        "cost_usd": cost, "sql_errors": "0", "guard_blocks": "0", "filter_blocks": "0",
        "unrequested_filters": "", "sql": "", "answer": "", "error": "",
    }
    for model, provider, qid, kind, ok, cited, latency, cached, cost in [
        ("a", "anthropic", "q1", "value", "1", "1", "2.0", "900", "0.01"),
        ("a", "anthropic", "q2", "value", "0", "0", "4.0", "900", "0.03"),
        ("a", "anthropic", "q3", "refusal", "1", "", "1.0", "0", "0.00"),
        ("b", "openrouter", "q1", "value", "1", "1", "3.0", "0", "0.02"),
    ]
]  # fmt: skip


def test_the_summary_counts_accuracy_cost_cache_and_providers():
    first, second = gold.summarize(ROWS)
    assert (first.model_id, first.n, first.correct) == ("a", 3, 2)
    assert (first.answerable_correct, first.answerable) == (1, 2)
    assert (first.refusals_correct, first.refusals) == (1, 1)
    assert (first.cited, first.cited_of) == (1, 2)
    assert first.cost_per_question == pytest.approx(0.04 / 3)
    assert first.providers == {"anthropic": 3}
    assert first.latency_p50 == 2.0 and first.latency_p95 == 4.0
    assert second.providers == {"openrouter": 1}
    assert first.cache_share == pytest.approx(600 / 1000)


def test_an_unknown_cost_stays_unknown_instead_of_zero():
    rows = [{**ROWS[0], "cost_usd": ""}]
    assert gold.summarize(rows)[0].cost_per_question is None


def test_the_report_lists_models_errors_and_the_caveat():
    text = gold.report_markdown(ROWS, "Teste")
    assert text.startswith("# Teste")
    assert "| a | 3 | 67% | 50% | 100% | 50% | 0 |" in text
    assert "anthropic 3" in text and "openrouter 1" in text
    assert "- **a**: `q2` (1x)" in text
    assert "otimista" in text


def test_csv_rows_have_one_value_per_column():
    reply = answer([(1,)], text="um", provider="anthropic", model="m", latency_s=1.5)
    row = gold.csv_row("t", "a", 1, asked(), reply, gold.Verdict(True, "ok", True))
    assert len(row) == len(gold.COLUMNS)
    assert dict(zip(gold.COLUMNS, row, strict=True))["provider"] == "anthropic"


def test_reading_csv_rows_round_trips(tmp_path: Path):
    path = tmp_path / "g.csv"
    reply = answer([(1,)], text="um")
    import csv

    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(gold.COLUMNS)
        writer.writerow(gold.csv_row("t", "a", 1, asked(), reply, gold.Verdict(True, "ok", False)))
    rows = gold.read_rows([path])
    assert rows[0]["correct"] == "1" and rows[0]["cited"] == "0"
