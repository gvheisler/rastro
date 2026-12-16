import csv

import pytest
from typer.testing import CliRunner

from rastro.agent.run import Agent, Answer
from rastro.bench import BenchResult, percentile, ping, read_questions, summarize, summary_table
from rastro.cli import app
from rastro.config import Settings
from rastro.llm import LLMError, ModelCatalog, ModelSpec
from support import ScriptedLLM, call, say, sql

runner = CliRunner()
COUNT = "select count(*) as linhas from emendas"
MODELS = """
[providers.a]
kind = "openai"
base_url = "http://a.test/v1"

[providers.b]
kind = "openai"
base_url = "http://b.test/v1"
api_key_env = "B_API_KEY"

[[models]]
id = "um"
provider = "a"
model = "modelo-um"
price_in = 1.0
price_out = 2.0
public = true

[[models]]
id = "dois"
provider = "a"
model = "modelo-dois"

[[models]]
id = "fechado"
provider = "b"
model = "modelo-fechado"
price_in = 3.0
price_out = 4.0
"""


def settings():
    return Settings(_env_file=None, postgres_password="x", readonly_password="y")


@pytest.fixture
def scripted(tmp_path, monkeypatch):
    """Catalog models answered by scripts instead of servers."""
    path = tmp_path / "models.toml"
    path.write_text(MODELS, encoding="utf-8")
    monkeypatch.setenv("RASTRO_MODELS_FILE", str(path))
    for module in ("rastro.cli", "rastro.agent.run"):
        monkeypatch.setattr(f"{module}.get_settings", settings)
    scripts = {}

    def client(self, spec):
        llm = scripts[spec.id]
        llm.model, llm.spec = spec.model, spec
        return llm

    monkeypatch.setattr(ModelCatalog, "_client", client)
    return scripts


class Kept:
    def __init__(self):
        self.records = []

    def record(self, answer, context):
        self.records.append((answer, context))
        return len(self.records)


@pytest.fixture
def recorder(readonly, scripted, monkeypatch):
    kept = Kept()
    monkeypatch.setattr(
        "rastro.cli.build_agent", lambda model=None: Agent(ScriptedLLM(), readonly, recorder=kept)
    )
    return kept


@pytest.fixture
def questions(tmp_path):
    path = tmp_path / "perguntas.txt"
    path.write_text("# comentário\n\nQuantas linhas?\n  Quantas linhas há?  \n", "utf-8")
    return path


def test_questions_skip_blank_lines_and_comments(questions):
    assert read_questions(questions) == ["Quantas linhas?", "Quantas linhas há?"]


def test_percentile_is_a_measured_value():
    assert percentile([3.0, 1.0, 2.0], 50) == 2.0
    assert percentile([float(n) for n in range(1, 101)], 95) == 95.0
    assert percentile([4.0], 95) == 4.0


def result(model_id, status, cost, **fields):
    return BenchResult(model_id, 1, 1, Answer("q", status, "t", cost_usd=cost, **fields))


def test_summary_counts_statuses_tokens_and_cost_per_model():
    first, second = summarize(
        [
            result("um", "answered", 0.2, latency_s=1.0, input_tokens=100, sql_errors=1),
            result("um", "failed", 0.1, latency_s=3.0, input_tokens=300, guard_blocks=2),
            result("dois", "answered", None),
        ]
    )
    assert first.statuses == {"answered": 1, "failed": 1}
    assert (first.latency_p50, first.latency_p95) == (1.0, 3.0)
    assert first.mean_input_tokens == 200
    assert first.total_cost == pytest.approx(0.3) and first.mean_cost == pytest.approx(0.15)
    assert (first.sql_errors, first.guard_blocks) == (1, 2)
    assert second.total_cost is None and second.mean_cost is None
    assert "?" in summary_table([second])


def bench(*args):
    return runner.invoke(app, ["bench", *map(str, args)])


def test_bench_asks_every_model_records_and_writes_one_row_per_answer(
    scripted, recorder, questions, tmp_path
):
    for name in ("um", "dois"):
        scripted[name] = ScriptedLLM(*[sql(COUNT), say("Há linhas.")] * 4)
    output = tmp_path / "saida.csv"
    done = bench(
        "--questions", questions, "--models", "um, dois", "--runs", 2, "--tag", "t1",
        "--csv", output,
    )  # fmt: skip
    assert done.exit_code == 0, done.output
    assert "[8/8] dois run 2 question 2: answered" in done.output

    with output.open(encoding="utf-8", newline="") as file:
        rows = list(csv.DictReader(file))
    assert [(r["model_id"], r["run"], r["question_number"]) for r in rows[:5]] == [
        ("um", "1", "1"),
        ("um", "1", "2"),
        ("um", "2", "1"),
        ("um", "2", "2"),
        ("dois", "1", "1"),
    ]
    assert rows[0]["tag"] == "t1" and rows[0]["model"] == "modelo-um"
    assert "unrequested_filters" in rows[0] and rows[0]["unrequested_filters"] == ""
    assert float(rows[0]["cost_usd"]) == pytest.approx(2 * (10 + 5 * 2) / 1e6)
    assert rows[4]["cost_usd"] == ""

    assert len(recorder.records) == 8
    assert {(c.source, c.run_tag) for _, c in recorder.records} == {("bench", "t1")}


def test_bench_questions_do_not_share_a_conversation(scripted, recorder, questions):
    llm = scripted["um"] = ScriptedLLM(*[sql(COUNT), say("Há linhas.")] * 2)
    assert bench("--questions", questions, "--models", "um", "--tag", "t").exit_code == 0
    assert [m["content"] for m in llm.calls[2] if m["role"] == "user"] == ["Quantas linhas há?"]


def test_bench_keeps_going_when_a_model_fails(scripted, recorder, questions):
    scripted["um"] = ScriptedLLM(LLMError("down"), sql(COUNT), say("Há linhas."))
    done = bench("--questions", questions, "--models", "um", "--tag", "t")
    assert done.exit_code == 0, done.output
    assert "failed" in done.output and "(down)" in done.output
    assert "[2/2] um run 1 question 2: answered" in done.output


@pytest.mark.parametrize(
    ("models", "message"),
    [("um,nada", "unknown model 'nada'"), ("um,fechado", "falta B_API_KEY"), (",", "No models")],
)
def test_bench_checks_the_models_before_asking_anything(
    scripted, recorder, questions, models, message
):
    scripted["um"] = ScriptedLLM()
    done = bench("--questions", questions, "--models", models, "--tag", "t")
    assert done.exit_code == 1
    assert message in done.output
    assert recorder.records == []


def test_bench_never_overwrites_a_csv(scripted, recorder, questions, tmp_path):
    scripted["um"] = ScriptedLLM()
    output = tmp_path / "saida.csv"
    output.write_text("antes", encoding="utf-8")
    done = bench("--questions", questions, "--models", "um", "--tag", "t", "--csv", output)
    assert done.exit_code == 1
    assert output.read_text(encoding="utf-8") == "antes"


def test_bench_needs_questions(scripted, tmp_path):
    empty = tmp_path / "vazio.txt"
    empty.write_text("# nada\n", encoding="utf-8")
    done = bench("--questions", empty, "--models", "um", "--tag", "t")
    assert done.exit_code == 1
    assert "No questions" in done.output


def test_models_lists_price_access_and_what_is_missing(scripted):
    done = runner.invoke(app, ["models"])
    assert done.exit_code == 0, done.output
    lines = {line.split()[0]: line.split() for line in done.output.splitlines()}
    assert lines["um"][1:] == ["a", "modelo-um", "1", "2", "yes", "ok"]
    assert lines["dois"][3:] == ["?", "?", "no", "ok"]
    assert lines["fechado"][5:] == ["no", "falta", "B_API_KEY"]


def test_models_never_prints_a_key(scripted, monkeypatch):
    monkeypatch.setenv("B_API_KEY", "segredo-123")
    done = runner.invoke(app, ["models"])
    assert "falta" not in done.output and "segredo-123" not in done.output


def test_models_follows_the_guest_list_of_the_environment(scripted, monkeypatch):
    monkeypatch.setenv("RASTRO_USER_MODELS", "fechado")
    done = runner.invoke(app, ["models"])
    guests = [line.split()[0] for line in done.output.splitlines() if " yes " in line]
    assert guests == ["fechado"]


def test_ping_sends_a_tool_and_reports_tokens_and_cost():
    llm = ScriptedLLM(call("ping", text="ok"))
    llm.spec = ModelSpec("um", "a", "m", price_in=1.0, price_out=2.0)
    result = ping(llm)
    assert result.called_tool and result.error is None
    assert result.cost_usd == pytest.approx(20 / 1e6)


def test_models_ping_exits_with_1_when_any_model_fails(scripted):
    scripted["um"] = ScriptedLLM(call("ping", text="ok"))
    scripted["dois"] = ScriptedLLM(LLMError("Model server returned 400: no tools"))
    done = runner.invoke(app, ["models", "--ping"])
    assert done.exit_code == 1
    assert "OK    um" in done.output
    assert "FAIL  dois" in done.output and "no tools" in done.output
    assert "fechado" not in done.output


def test_models_ping_can_test_a_single_model(scripted):
    scripted["um"] = ScriptedLLM(say("ok"))
    done = runner.invoke(app, ["models", "--ping", "--model", "um"])
    assert done.exit_code == 0, done.output
    assert "without calling the tool" in done.output
    closed = runner.invoke(app, ["models", "--ping", "--model", "fechado"])
    assert closed.exit_code == 1 and "falta B_API_KEY" in closed.output


def test_ask_uses_the_model_given(readonly, monkeypatch):
    asked = []

    def build(model):
        asked.append(model)
        return Agent(ScriptedLLM(sql(COUNT), say("Há linhas.")), readonly)

    monkeypatch.setattr("rastro.cli.build_agent", build)
    done = runner.invoke(app, ["ask", "-m", "dois", "Quantas linhas?"])
    assert done.exit_code == 0, done.output
    assert asked == ["dois"]


@pytest.mark.parametrize(
    ("model", "message"), [("nada", "unknown model"), ("fechado", "falta B_API_KEY")]
)
def test_ask_explains_a_model_it_cannot_use(scripted, model, message):
    done = runner.invoke(app, ["ask", "--model", model, "Quantas linhas?"])
    assert done.exit_code == 1
    assert message in done.output
    assert "Traceback" not in done.output and isinstance(done.exception, SystemExit)
