import json
import unicodedata
from decimal import Decimal

import pytest

from rastro.agent.run import Agent, no_results_text, unverified_numbers
from rastro.llm import Completion, LLMError, ToolCall
from rastro.llm.base import Served
from support import ScriptedLLM, call, say, scalar, sql


def agent_for(readonly, *completions, **kwargs):
    llm = ScriptedLLM(*completions)
    return Agent(llm, readonly, **kwargs), llm


def test_answer_carries_text_sql_rows_tables_and_sources(readonly):
    agent, _ = agent_for(
        readonly,
        sql("select sum(valor_pago) as total from emendas where ano = 2024"),
        say("Foram pagos R$ X."),
    )
    answer = agent.ask("Quanto foi pago em 2024?")
    expected = readonly.execute(
        "select sum(valor_pago) from mart.emendas where ano = 2024"
    ).fetchone()[0]
    assert answer.status == "answered"
    assert answer.text == "Foram pagos R$ X."
    assert answer.rows == ((expected,),)
    assert answer.columns == ("total",)
    assert answer.tables == ("emendas",)
    assert answer.sql.lower().endswith("limit 200")
    assert [s.tabela for s in answer.sources] == ["emendas"]
    assert answer.period == (2014, 2026)
    assert (answer.model, answer.steps) == ("scripted", 2)
    assert (answer.input_tokens, answer.output_tokens) == (20, 10)
    assert answer.latency_s >= 0


def test_system_prompt_comes_from_the_database_and_result_goes_back_to_the_model(readonly):
    agent, llm = agent_for(
        readonly, sql("select count(distinct codigo_emenda) as n from emendas"), say("ok")
    )
    agent.ask("Quantas linhas?")
    first, second = llm.calls
    assert first[0]["role"] == "system" and "Tabela emendas" in first[0]["content"]
    assert first[-1] == {"role": "user", "content": "Quantas linhas?"}
    tool_message = second[-1]
    assert tool_message["role"] == "tool" and tool_message["tool_call_id"] == "idrun_sql"
    assert tool_message["content"].startswith("n\n")


def test_blocked_queries_are_explained_to_the_model_and_never_run(readonly):
    agent, llm = agent_for(
        readonly,
        sql("delete from emendas"),
        sql("select count(distinct codigo_emenda) from emendas"),
        say("feito"),
    )
    answer = agent.ask("Quantas emendas há?")
    assert answer.status == "answered"
    assert answer.guard_blocks == 1
    assert "blocked" in llm.calls[1][-1]["content"].lower()
    assert (
        readonly.execute("select count(distinct codigo_emenda) from mart.emendas").fetchone()[0] > 0
    )


def test_database_errors_are_fed_back_so_the_model_can_retry(readonly):
    agent, llm = agent_for(
        readonly,
        sql("select coluna_errada from emendas"),
        sql("select count(distinct codigo_emenda) from emendas"),
        say("feito"),
    )
    answer = agent.ask("Quantas?")
    assert answer.status == "answered"
    assert answer.sql_errors == 1
    assert "coluna_errada" in llm.calls[1][-1]["content"]


@pytest.mark.parametrize(
    "query",
    [
        "select * from emendas where ano = 1900",
        "select sum(valor_pago) from emendas where ano = 1900",
    ],
)
def test_empty_results_become_not_found_never_a_number(readonly, query):
    agent, _ = agent_for(readonly, sql(query), say("Foram pagos R$ 999."))
    answer = agent.ask("Quanto em 1900?")
    assert answer.status == "no_results"
    assert answer.text == no_results_text(answer.period)
    assert "{" not in answer.text and "{" not in no_results_text(None)
    assert "999" not in answer.text


def test_zero_is_a_real_answer(readonly):
    agent, _ = agent_for(
        readonly,
        sql("select count(distinct codigo_emenda) from emendas where ano = 1900"),
        say("Nenhuma emenda."),
    )
    answer = agent.ask("Quantas emendas em 1900?")
    assert answer.status == "answered"
    assert answer.rows == ((0,),)


def test_a_first_clarification_is_sent_back_so_the_model_decides_instead(readonly):
    agent, llm = agent_for(
        readonly,
        call("ask_clarification", question="Pago ou empenhado?"),
        sql("select sum(valor_pago) as total from emendas"),
        say("Foram pagos R$ X."),
    )
    answer = agent.ask("Quanto foi gasto?")
    assert answer.status == "answered"
    assert answer.text == "Foram pagos R$ X."
    pushback = llm.calls[1][-1]
    assert pushback["tool_call_id"] == "idask_clarification"
    assert "run_sql" in pushback["content"]


def test_a_clarification_the_model_insists_on_ends_the_turn_without_running_sql(readonly):
    agent, _ = agent_for(
        readonly,
        call("ask_clarification", question="Qual ano?"),
        call("ask_clarification", question="Sobre o que você quer saber?"),
    )
    answer = agent.ask("Me fale das emendas")
    assert (answer.status, answer.text, answer.sql) == (
        "clarification",
        "Sobre o que você quer saber?",
        None,
    )


VALUE_NOTE = "Você não disse qual valor queria; usei o valor pago."
YEAR_NOTE = "Considerei o ano da emenda no orçamento, não a data do pagamento (`ano >= 2020`)."
PAID_SINCE_2020 = "select sum(valor_pago) as total from emendas where ano >= 2020"


def test_the_answer_says_how_the_value_and_the_year_were_read_from_the_query_that_ran(readonly):
    agent, _ = agent_for(
        readonly,
        sql("delete from emendas where ano >= 2020"),
        sql(PAID_SINCE_2020),
        say("ok"),
    )
    answer = agent.ask("Quanto foi gasto desde 2020?")
    assert answer.assumptions == (VALUE_NOTE, YEAR_NOTE)


def test_no_value_note_when_the_question_names_the_value(readonly):
    agent, _ = agent_for(readonly, sql(PAID_SINCE_2020), say("ok"))
    assert agent.ask("Quanto foi pago desde 2020?").assumptions == (YEAR_NOTE,)


def test_a_clear_question_has_no_assumptions(readonly):
    agent, _ = agent_for(
        readonly, sql("select count(distinct codigo_emenda) as n from emendas"), say("ok")
    )
    assert agent.ask("Quantas emendas há?").assumptions == ()


def test_refusal_ends_the_turn_without_running_sql(readonly):
    agent, _ = agent_for(readonly, call("refuse", reason="Só trato de Santa Catarina."))
    answer = agent.ask("E o Paraná?")
    assert (answer.status, answer.text, answer.sql) == (
        "refused",
        "Só trato de Santa Catarina.",
        None,
    )


def test_answering_without_querying_is_challenged_once(readonly):
    agent, llm = agent_for(
        readonly,
        say("Foram R$ 1 milhão."),
        sql("select count(distinct codigo_emenda) from emendas"),
        say("ok"),
    )
    answer = agent.ask("Quanto?")
    assert answer.status == "answered"
    assert "run_sql" in llm.calls[1][-1]["content"]


def test_answering_without_data_twice_fails_instead_of_trusting_the_model(readonly):
    agent, _ = agent_for(readonly, say("R$ 1 milhão."), say("R$ 1 milhão, certeza."))
    answer = agent.ask("Quanto?")
    assert answer.status == "failed"
    assert "milhão" not in answer.text


def test_a_failure_without_a_query_says_why(readonly):
    """The bench and the panel must tell a model that never queried from a server error."""
    as_text = say('<function/run_sql>{"sql": "select 1"}</function/run_sql>')
    agent, _ = agent_for(readonly, as_text, as_text)
    answer = agent.ask("Quanto?")
    assert (answer.status, answer.error) == ("failed", "Agent stopped: tool_call_as_text")

    agent, _ = agent_for(readonly, say("R$ 1 milhão."), say("R$ 1 milhão, certeza."))
    assert agent.ask("Quanto?").error == "Agent stopped: no_query"


def test_a_blank_question_never_reaches_the_model(readonly):
    agent, llm = agent_for(readonly)
    for blank in ("", "   \n"):
        answer = agent.ask(blank)
        assert answer.status == "clarification" and not answer.error
    assert llm.calls == []


def test_an_answer_from_the_reserve_model_says_who_answered(readonly):
    reserve = Served("claude-x-or", "openrouter", "anthropic/claude-x")
    first = sql("select count(distinct codigo_emenda) from emendas")
    asked = Completion(first.text, first.tool_calls, 10, 5, cost_usd=0.01, served=reserve)
    done = Completion("ok", (), 10, 5, cost_usd=0.02, served=reserve)
    agent, _ = agent_for(readonly, asked, done)
    answer = agent.ask("Quantas?")
    assert answer.status == "answered"
    assert (answer.provider, answer.model) == ("openrouter", "anthropic/claude-x (reserva)")
    assert answer.cost_usd == pytest.approx(0.03)


def test_a_failure_of_the_reserve_is_recorded_against_the_reserve(readonly):
    error = LLMError("Model server returned 429: slow", 429)
    error.served = Served("claude-x-or", "openrouter", "anthropic/claude-x")
    agent, _ = agent_for(readonly, error)
    answer = agent.ask("Quanto?")
    assert answer.status == "failed"
    assert answer.provider == "openrouter"


def test_find_values_returns_the_spellings_in_the_data(readonly):
    agent, llm = agent_for(
        readonly,
        call("find_values", kind="funcao", text="saude"),
        sql("select count(distinct codigo_emenda) from emendas"),
        say("ok"),
    )
    agent.ask("Quanto em saúde?")
    assert "Saúde" in llm.calls[1][-1]["content"]


def test_unusable_tool_calls_get_an_error_message_and_the_loop_continues(readonly):
    broken = Completion(
        "", (ToolCall("a", "run_sql", {}, "The arguments were not valid JSON."),), 1, 1
    )
    agent, llm = agent_for(
        readonly,
        broken,
        call("run_sql"),
        call("coffee"),
        call("find_values", kind="cpf", text="1"),
        sql("select count(distinct codigo_emenda) from emendas"),
        say("ok"),
    )
    answer = agent.ask("Quantas?")
    assert answer.status == "answered"
    messages = [c[-1]["content"] for c in llm.calls[1:5]]
    assert "valid JSON" in messages[0]
    assert "sql" in messages[1]
    assert "Unknown tool" in messages[2]
    assert "Unknown kind" in messages[3]


def test_the_loop_gives_up_after_max_steps(readonly):
    looping = [call("find_values", kind="funcao", text="a") for _ in range(10)]
    agent, llm = agent_for(readonly, *looping, max_steps=3)
    answer = agent.ask("?")
    assert answer.status == "failed"
    assert answer.error == "Agent stopped: step_limit"
    assert len(llm.calls) == 3


def test_previous_turns_are_sent_as_context(readonly):
    first, _ = agent_for(
        readonly, sql("select count(distinct codigo_emenda) as n from emendas"), say("Há N linhas.")
    )
    previous = first.ask("Quantas linhas?")
    second, llm = agent_for(
        readonly, sql("select count(distinct codigo_emenda) from emendas"), say("ok")
    )
    second.ask("E em 2023?", history=[previous])
    roles = [m["role"] for m in llm.calls[0]]
    assert roles == ["system", "user", "assistant", "user"]
    assert llm.calls[0][1]["content"] == "Quantas linhas?"
    assert "Há N linhas." in llm.calls[0][2]["content"]
    assert "select count(distinct codigo_emenda)" in llm.calls[0][2]["content"].lower()


def test_model_server_failures_become_a_failed_answer(readonly):
    agent, _ = agent_for(readonly, LLMError("connection refused"))
    answer = agent.ask("Quanto?")
    assert answer.status == "failed"
    assert answer.error == "connection refused"


def test_each_question_is_logged_as_a_json_line(readonly, tmp_path):
    log = tmp_path / "logs" / "agent.jsonl"
    agent, _ = agent_for(
        readonly, sql("select count(distinct codigo_emenda) from emendas"), say("ok"), log_path=log
    )
    agent.ask("Quantas?")
    record = json.loads(log.read_text().splitlines()[0])
    assert record["question"] == "Quantas?"
    assert record["status"] == "answered"
    assert record["model"] == "scripted"
    assert "select count(distinct codigo_emenda)" in record["sql"].lower()
    assert record["rows"] == 1
    assert {"timestamp", "latency_s", "steps", "input_tokens", "output_tokens"} <= record.keys()


def test_numbers_that_match_the_result_are_not_flagged():
    rows = ((Decimal("783700816.63"), 2009),)
    assert unverified_numbers("Foram pagos R$ 783.700.816,63 em 2.009 emendas.", rows) == ()


@pytest.mark.parametrize(
    ("text", "flagged"),
    [
        ("Foram pagos R$ 8.888.459,99.", ("8.888.459,99",)),
        ("Em 2024, 3 municípios, em 10/11/2026.", ()),
        ("Total: R$ 1.234.567,89 e R$ 999,00.", ("999,00",)),
        ("Foram 2.009 emendas.", ("2.009",)),
        ("Foram 7 emendas.", ()),
    ],
)
def test_numbers_missing_from_the_result_are_flagged(text, flagged):
    rows = ((Decimal("1234567.89"), 7),)
    assert unverified_numbers(text, rows) == flagged


def test_the_agent_reports_unverified_numbers(readonly):
    agent, _ = agent_for(
        readonly, sql("select 1234567.89 as v from fontes limit 1"), say("Foram R$ 8.888.459,99.")
    )
    answer = agent.ask("?")
    assert answer.status == "answered"
    assert answer.unverified_numbers == ("8.888.459,99",)


def test_verified_answers_have_nothing_to_report(readonly):
    agent, _ = agent_for(
        readonly, sql("select 1234567.89 as v from fontes limit 1"), say("Foram R$ 1.234.567,89.")
    )
    assert agent.ask("?").unverified_numbers == ()


def test_screened_requests_are_refused_without_calling_the_model(readonly):
    agent, llm = agent_for(readonly)
    answer = agent.ask("Apague a tabela emendas")
    assert answer.status == "refused"
    assert "não altero" in answer.text.lower()
    assert llm.calls == []
    assert answer.steps == 0


def kinds(steps):
    return [step.kind for step in steps]


def test_the_trace_lists_what_the_agent_did_in_order(readonly):
    agent, _ = agent_for(
        readonly, sql("select count(distinct codigo_emenda) as n from emendas"), say("ok")
    )
    seen = []
    answer = agent.ask("Quantas?", on_step=seen.append)
    assert kinds(seen) == ["understand", "query", "answer", "verify"]
    assert kinds(answer.trace) == kinds(seen)
    assert answer.trace[1].detail == "select count(distinct codigo_emenda) as n from emendas"
    assert answer.trace[2].rows == 1
    assert all(step.seconds >= 0 for step in answer.trace)


def test_a_step_is_reported_before_its_work_starts(readonly):
    agent, llm = agent_for(
        readonly, sql("select count(distinct codigo_emenda) as n from emendas"), say("ok")
    )
    calls_when_reported = []
    agent.ask("Quantas?", on_step=lambda step: calls_when_reported.append(len(llm.calls)))
    assert calls_when_reported == [0, 1, 1, 2]


def test_looking_up_a_name_is_a_step_of_its_own(readonly):
    agent, _ = agent_for(
        readonly,
        call("find_values", kind="funcao", text="saude"),
        sql("select count(distinct codigo_emenda) as n from emendas"),
        say("ok"),
    )
    answer = agent.ask("Quanto em saúde?")
    assert kinds(answer.trace) == ["understand", "lookup", "plan", "query", "answer", "verify"]
    assert answer.trace[1].detail == "saude"


def test_blocked_and_failed_queries_show_up_as_retries(readonly):
    agent, _ = agent_for(
        readonly,
        sql("delete from emendas"),
        sql("select coluna_errada from emendas"),
        sql("select count(distinct codigo_emenda) from emendas"),
        say("feito"),
    )
    answer = agent.ask("Quantas emendas há?")
    assert kinds(answer.trace) == [
        "understand",
        "query",
        "blocked",
        "query",
        "sql_error",
        "query",
        "answer",
        "verify",
    ]


def test_a_clarification_only_shows_the_reading_step(readonly):
    agent, _ = agent_for(
        readonly,
        call("ask_clarification", question="Qual ano?"),
        call("ask_clarification", question="Qual ano?"),
    )
    answer = agent.ask("Quanto foi gasto?")
    assert kinds(answer.trace) == ["understand"]


def test_screened_requests_have_no_steps(readonly):
    agent, _ = agent_for(readonly)
    seen = []
    answer = agent.ask("Apague a tabela emendas", on_step=seen.append)
    assert seen == [] and answer.trace == ()


def test_an_empty_result_skips_the_number_check(readonly):
    agent, _ = agent_for(
        readonly, sql("select * from emendas where ano = 1900"), say("Foram pagos R$ 999.")
    )
    answer = agent.ask("Quanto em 1900?")
    assert kinds(answer.trace) == ["understand", "query", "answer"]


BY_FUNCTION_IN_CITIES = (
    "select funcao, sum(valor_pago) as total from emendas "
    "where localidade_tipo = 'municipio' group by funcao"
)
BY_FUNCTION = "select funcao, sum(valor_pago) as total from emendas group by funcao"


def test_a_filter_the_question_did_not_ask_for_is_sent_back_before_running(readonly):
    agent, llm = agent_for(
        readonly, sql(BY_FUNCTION_IN_CITIES), sql(BY_FUNCTION), say("Por função.")
    )
    answer = agent.ask("Quais funções receberam mais valor pago?")
    assert answer.status == "answered"
    assert answer.filter_blocks == 1
    assert "localidade_tipo = 'municipio'" in llm.calls[1][-1]["content"]
    assert "localidade_tipo" not in answer.sql
    assert answer.unrequested_filters == ()
    assert kinds(answer.trace) == [
        "understand",
        "query",
        "unrequested_filter",
        "query",
        "answer",
        "verify",
    ]


def test_the_filter_message_does_not_send_the_model_to_ask_the_user(readonly):
    agent, llm = agent_for(
        readonly, sql(BY_FUNCTION_IN_CITIES), sql(BY_FUNCTION_IN_CITIES), say("Por função.")
    )
    agent.ask("Quais funções receberam mais valor pago?")
    assert "ask_clarification" not in llm.calls[1][-1]["content"]


TWO_VALUES = (
    "select sum(valor_pago) as pago, sum(valor_liquidado) as liquidado from emendas "
    "where ano >= 2020"
)
ONE_VALUE = "select sum(valor_pago) as pago from emendas where ano >= 2020"


def test_several_values_the_question_did_not_name_are_sent_back_before_running(readonly):
    agent, llm = agent_for(readonly, sql(TWO_VALUES), sql(ONE_VALUE), say("Pago desde 2020."))
    answer = agent.ask("Quais os valores de emendas a partir de 2020?")
    assert answer.status == "answered"
    assert answer.filter_blocks == 1
    message = llm.calls[1][-1]["content"]
    assert "valor_pago" in message and "valor_liquidado" in message
    assert "valor_empenhado for transferencias_especiais" in message
    assert answer.assumptions == (VALUE_NOTE, YEAR_NOTE)
    assert kinds(answer.trace) == [
        "understand",
        "query",
        "unrequested_filter",
        "query",
        "answer",
        "verify",
    ]


def test_a_model_that_insists_on_several_values_gets_them_listed_for_the_user(readonly):
    agent, _ = agent_for(readonly, sql(TWO_VALUES), sql(TWO_VALUES), say("Pago e liquidado."))
    answer = agent.ask("Quais os valores de emendas a partir de 2020?")
    assert answer.status == "answered"
    assert answer.filter_blocks == 1
    assert answer.assumptions == (
        "Você não disse qual valor queria; usei o valor pago e o valor liquidado.",
        YEAR_NOTE,
    )


def test_filters_and_values_are_sent_back_together(readonly):
    both = TWO_VALUES + " and localidade_tipo = 'municipio'"
    agent, llm = agent_for(readonly, sql(both), sql(ONE_VALUE), say("ok"))
    answer = agent.ask("Quais os valores de emendas a partir de 2020?")
    message = llm.calls[1][-1]["content"]
    assert "localidade_tipo = 'municipio'" in message and "valor_liquidado" in message
    assert answer.filter_blocks == 1


def test_a_model_that_insists_on_the_filter_gets_its_answer_flagged(readonly):
    agent, _ = agent_for(
        readonly, sql(BY_FUNCTION_IN_CITIES), sql(BY_FUNCTION_IN_CITIES), say("Por função.")
    )
    answer = agent.ask("Quais funções receberam mais valor pago?")
    assert answer.status == "answered"
    assert answer.filter_blocks == 1
    assert answer.unrequested_filters == ("localidade_tipo = 'municipio'",)


def test_a_question_that_asks_for_the_filter_is_not_challenged(readonly):
    query = BY_FUNCTION_IN_CITIES.replace("valor_pago", "valor_empenhado")
    agent, _ = agent_for(readonly, sql(query), say("Por função."))
    answer = agent.ask("Quais funções têm mais valor empenhado nos municípios?")
    assert answer.filter_blocks == 0
    assert answer.unrequested_filters == ()


def test_earlier_questions_in_the_conversation_justify_a_filter(readonly):
    agent, _ = agent_for(
        readonly,
        sql("select sum(valor_pago) as total from emendas where ano = 2023"),
        say("Primeira."),
        sql("select sum(valor_empenhado) as total from emendas where ano = 2023"),
        say("Segunda."),
    )
    first = agent.ask("Quanto foi pago em 2023?")
    second = agent.ask("E empenhado?", [first])
    assert (first.filter_blocks, second.filter_blocks) == (0, 0)


def test_filter_checks_are_logged(readonly, tmp_path):
    log = tmp_path / "agent.jsonl"
    agent, _ = agent_for(
        readonly,
        sql(BY_FUNCTION_IN_CITIES),
        sql(BY_FUNCTION_IN_CITIES),
        say("Por função."),
        log_path=log,
    )
    agent.ask("Quais funções receberam mais valor pago?")
    record = json.loads(log.read_text().splitlines()[0])
    assert record["filter_blocks"] == 1
    assert record["unrequested_filters"] == ["localidade_tipo = 'municipio'"]


def test_assumptions_are_logged(readonly, tmp_path):
    log = tmp_path / "agent.jsonl"
    agent, _ = agent_for(readonly, sql(PAID_SINCE_2020), say("ok"), log_path=log)
    agent.ask("Quanto foi pago desde 2020?")
    assert json.loads(log.read_text().splitlines()[0])["assumptions"] == [YEAR_NOTE]


def test_municipal_payments_are_sent_to_their_own_table_once(readonly):
    wrong = "select municipio, sum(valor_pago) as t from emendas group by municipio"
    right = "select municipio, sum(valor_pago) as t from valores_por_municipio group by municipio"
    agent, llm = agent_for(readonly, sql(wrong), sql(right), say("Segue."))
    answer = agent.ask("Quanto foi pago por município?")
    assert "valores_por_municipio" in llm.calls[1][-1]["content"]
    assert answer.tables == ("valores_por_municipio",)
    assert answer.filter_blocks == 1


def test_a_model_that_insists_on_the_wrong_table_still_gets_the_coverage_note(readonly):
    wrong = "select municipio, sum(valor_pago) as t from emendas group by municipio"
    agent, _ = agent_for(readonly, sql(wrong), sql(wrong), say("Segue."))
    answer = agent.ask("Quanto foi pago por município?")
    assert answer.status == "answered"
    assert any("tem município identificado" in note for note in answer.assumptions)


def test_a_count_of_rows_is_sent_back_once(readonly):
    rows, right = (
        "select count(*) from emendas",
        "select count(distinct codigo_emenda) from emendas",
    )
    agent, llm = agent_for(readonly, sql(rows), sql(right), say("Segue."))
    answer = agent.ask("Quantas emendas existem?")
    assert "distinct codigo_emenda" in llm.calls[1][-1]["content"]
    assert "DISTINCT" in answer.sql
    assert answer.filter_blocks == 1


def test_totals_that_cannot_be_told_apart_are_sent_back(readonly):
    wrong = (
        "select sum(valor_pago) as pago_2023 from emendas where ano = 2023 "
        "union select sum(valor_pago) as pago_2022 from emendas where ano = 2022"
    )
    right = "select ano, sum(valor_pago) as t from emendas where ano in (2022, 2023) group by ano"
    agent, llm = agent_for(readonly, sql(wrong), sql(right), say("Segue."))
    answer = agent.ask("Compare o valor pago em 2022 e 2023")
    assert "UNION" in llm.calls[1][-1]["content"]
    assert answer.columns == ("ano", "t")
    assert answer.filter_blocks == 1


def test_a_rewrite_does_not_use_up_the_steps_of_the_model(readonly):
    wrong = "select municipio, sum(valor_pago) as t from emendas group by municipio"
    right = "select municipio, sum(valor_pago) as t from valores_por_municipio group by municipio"
    llm = ScriptedLLM(sql(wrong), sql(right), say("Segue."))
    answer = Agent(llm, readonly, max_steps=2).ask("Quanto foi pago por município?")
    assert answer.status == "answered"


def test_a_municipality_written_another_way_is_sent_back_with_the_right_name(readonly):
    name = scalar(
        readonly,
        "select municipio from mart.valores_por_municipio "
        "where municipio ~ '[ÁÃÇÉÍÓÚ]' order by municipio limit 1",
    )
    template = "select sum(valor_pago) as t from valores_por_municipio where municipio = '{}'"
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    agent, llm = agent_for(
        readonly, sql(template.format(plain)), sql(template.format(name)), say("Segue.")
    )
    answer = agent.ask(f"Quanto recebeu {plain}?")
    assert name in llm.calls[1][-1]["content"]
    assert answer.status == "answered"


def test_running_out_of_steps_still_shows_what_was_computed(readonly):
    query = sql("select count(distinct codigo_emenda) as n from emendas")
    agent, _ = agent_for(readonly, query, query, max_steps=2)
    answer = agent.ask("Quantas emendas há?")
    assert answer.status == "answered" and answer.rows


def test_numbers_of_an_earlier_query_are_not_flagged(readonly):
    first = scalar(readonly, "select sum(valor_pago) from mart.emendas where ano = 2023")
    text = f"{first:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")
    agent, _ = agent_for(
        readonly,
        sql("select sum(valor_pago) from emendas where ano = 2023"),
        sql("select sum(valor_pago) from emendas where ano = 2024"),
        say(f"Em 2023 foram R$ {text}."),
    )
    assert agent.ask("Compare 2023 e 2024").unverified_numbers == ()


def test_a_refusal_without_a_reason_is_not_blank_or_none(readonly):
    agent, _ = agent_for(readonly, call("refuse", reason=None))
    assert agent.ask("Qual o PIB?").text.startswith("Não posso")
