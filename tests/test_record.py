import json

from rastro.agent.record import AskContext, JsonlRecorder, MultiRecorder
from rastro.agent.run import Agent
from rastro.llm import ModelSpec
from support import ScriptedLLM, say, sql

COUNT = "select count(*) from emendas"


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
