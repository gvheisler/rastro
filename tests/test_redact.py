import pytest

from rastro.redact import redact


@pytest.mark.parametrize(
    "secret",
    [
        "sk-abcdefghijklmnop1234",
        "sk-ant-api03-AbC_def-123",
        "sk-or-v1-0123456789abcdef",
        "sk-proj-****abcd",
        "sk-proj-abcd…wxyz",
        "sk-12...wxyz",
        "sk-****wxyz",
        "gsk_abcdefghij0123456789",
        "AIzaSyA0123456789abcdefghijk",
    ],
)
def test_keys_are_hidden(secret):
    assert redact(f"Incorrect API key provided: {secret}") == (
        "Incorrect API key provided: [oculto]"
    )
    assert secret not in redact(f'{{"key": "{secret}"}}')


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Authorization: Bearer xxx", "Authorization: Bearer [oculto]"),
        ("{'authorization': 'bearer a.b.c'}", "{'authorization': 'bearer [oculto]'}"),
        ("host=db password=s3gr&do! user=x", "host=db password=[oculto] user=x"),
        ("host=db password='a b\\'c' user=x", "host=db password=[oculto] user=x"),
        ("PGPASSWORD=abc psql", "PGPASSWORD=[oculto] psql"),
        ('{"api_key": "abc"}', '{"api_key": [oculto]}'),
        ("postgresql://u:p@ss@db:5432/x", "postgresql://u:[oculto]@db:5432/x"),
    ],
)
def test_labelled_secrets_are_hidden(text, expected):
    assert redact(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "Quanto foi pago em emendas para Florianópolis em 2024?",
        "select sum(valor_pago) from emendas where autor = 'FULANO' and ano = 2024",
        "O risk-assessment-2024-completo e a task-force-especial usam sk-learn.",
        "Could not reach the model server at http://localhost:11434/v1: refused",
        "Claude API returned 400: max_tokens: 300 is too large",
        "",
    ],
)
def test_normal_text_is_left_alone(text):
    assert redact(text) == text


def test_none_stays_none_and_redacting_twice_changes_nothing():
    assert redact(None) is None
    once = redact("password=abc Bearer xyz sk-ant-abc postgresql://u:p@h/x")
    assert redact(once) == once
