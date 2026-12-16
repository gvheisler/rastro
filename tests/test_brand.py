"""The app follows docs/brand, the source of truth for colours and logos."""

import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).parents[1]
BRAND = ROOT / "docs" / "brand"


def toml(path: Path) -> dict:
    return tomllib.loads(path.read_text(encoding="utf-8"))


def test_the_streamlit_theme_is_the_one_in_the_brand_folder():
    # A file that does not parse is ignored whole, [client] and [server] included.
    config = toml(ROOT / ".streamlit" / "config.toml")
    assert config["theme"] == toml(BRAND / "streamlit" / "config.toml")["theme"]
    assert config["client"]["showErrorDetails"] == "none"


def test_every_colour_of_the_theme_is_a_token():
    tokens = (BRAND / "tokens" / "tokens.css").read_text(encoding="utf-8").lower()
    theme = (ROOT / ".streamlit" / "config.toml").read_text(encoding="utf-8").lower()
    used = set(re.findall(r"#[0-9a-f]{6}\b", theme))
    assert used and used <= set(re.findall(r"#[0-9a-f]{6}\b", tokens))
