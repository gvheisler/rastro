import json

import pytest

from rastro.agent.record import AskContext, JsonlRecorder, MultiRecorder
from rastro.agent.run import Agent, Answer
from rastro.llm import ModelSpec
from support import ScriptedLLM, say, sql

COUNT = "select count(distinct codigo_emenda) from emendas"


def test_texts_are_left_out_without_consent(readonly, tmp_path):
    path = tmp_path / "agent.jsonl"
    agent = Agent(ScriptedLLM(sql(COUNT), say("ok")), readonly, recorder=JsonlRecorder(path))
    agent.ask("Quantas emendas existem?", context=AskContext(source="ui", consent=False))
    line = json.loads(path.read_text(encoding="utf-8"))
    assert line["question"] is None and line["sql"] is None
    assert line["status"] == "answered" and line["source"] == "ui"


def test_one_question_can_use_another_model(readonly):
    agent = Agent(ScriptedLLM(), readonly)
    other = ScriptedLLM(sql(COUNT), say("ok"))
    other.model = "outro"
    other.spec = ModelSpec("outro-id", "prov", "outro", price_in=1.0, price_out=1.0)
    answer = agent.ask("Quantas emendas existem?", llm=other)
    assert (answer.model, answer.model_id, answer.provider) == ("outro", "outro-id", "prov")
    assert len(answer.calls) == 2 and answer.cost_usd is not None


class Broken:
    def record(self, answer, context):
        raise RuntimeError("disk full")


class Numbered:
    def record(self, answer, context):
        return 7


def test_a_broken_recorder_never_breaks_the_answer(readonly):
    llm = ScriptedLLM(sql(COUNT), say("ok"), sql(COUNT), say("ok"))
    assert Agent(llm, readonly, recorder=Broken()).ask("Quantas emendas?").status == "answered"
    answer = Agent(llm, readonly, recorder=MultiRecorder([Broken(), Numbered()])).ask("Quantas?")
    assert answer.record_id == 7


class Kept:
    def __init__(self):
        self.answers = []

    def record(self, answer, context):
        self.answers.append(answer)
        return len(self.answers)


def test_an_aborted_run_is_still_recorded_with_what_it_spent(readonly):
    class Abort(BaseException):
        pass

    def on_step(step):
        if step.kind == "query":
            raise Abort

    kept = Kept()
    agent = Agent(ScriptedLLM(sql(COUNT), say("ok")), readonly, recorder=kept)
    with pytest.raises(Abort):
        agent.ask("Quantas emendas existem?", on_step=on_step)
    assert kept.answers[0].status == "failed"
    assert kept.answers[0].error == "aborted: Abort"
    assert len(kept.answers[0].calls) == 1


def test_the_file_log_keeps_no_trace_of_the_text_without_consent(tmp_path):
    path = tmp_path / "agent.jsonl"
    answer = Answer(
        "Segredo do Fulano?",
        "failed",
        "texto",
        unrequested_filters=("autor = 'FULANO'",),
        assumptions=("Fulano",),
        error="Model server returned 400: Segredo do Fulano?",
    )
    JsonlRecorder(path).record(answer, AskContext(consent=False))
    written = path.read_text(encoding="utf-8")
    assert "fulano" not in written.lower()
    assert "Model server returned 400" in written
