"""Hides credentials in text that is about to be stored, logged or shown."""

import re

HIDDEN = "[oculto]"

# Characters providers put in place of the middle of a key ("sk-proj-****abcd").
_MASK = "*•…."

_KEY = re.compile(
    rf"""(?<![\w-])(?:
        sk-(?:ant|or|proj|svcacct|admin)-[\w{_MASK}-]+
      | sk-[\w-]*[{_MASK}]{{2,}}[\w{_MASK}-]*
      | sk-[\w-]{{8,}}
      | xai-[\w-]{{16,}}
      | (?:gsk|hf)_\w{{16,}}
      | AIza[\w-]{{20,}}
    )""",
    re.VERBOSE,
)
_BEARER = re.compile(r"""\b(bearer)\s+[^\s"',;]+""", re.IGNORECASE)
# password=x, "api_key": "x", PGPASSWORD='a b'
_LABELLED = re.compile(
    r"""((?:password|passwd|pwd|api[_-]?key|access[_-]?token|client[_-]?secret)["']?\s*[=:]\s*)
        (?:'(?:[^'\\]|\\.)*' | "(?:[^"\\]|\\.)*" | \S+)""",
    re.IGNORECASE | re.VERBOSE,
)
_URL_PASSWORD = re.compile(r"(://[^\s:/@]*:)[^\s/]+(?=@)")


def redact(text: str | None) -> str | None:
    """Replace API keys, bearer tokens and connection passwords with "[oculto]"."""
    if not text:
        return text
    text = _URL_PASSWORD.sub(rf"\g<1>{HIDDEN}", text)
    text = _LABELLED.sub(rf"\g<1>{HIDDEN}", text)
    text = _BEARER.sub(rf"\g<1> {HIDDEN}", text)
    return _KEY.sub(HIDDEN, text)
