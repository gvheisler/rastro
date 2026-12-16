"""The app follows docs/brand, the source of truth for colours and logos."""

import re
import tomllib
from pathlib import Path

import pytest

from rastro.app import brand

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


def test_the_stylesheet_has_no_colour_of_its_own():
    style = (ROOT / "src" / "rastro" / "app" / "style.css").read_text(encoding="utf-8")
    assert not re.findall(r"#[0-9a-fA-F]{3,8}\b|rgba?\(|hsla?\(|color-mix", style)
    defined = set(re.findall(r"^\s*(--[\w-]+):", brand.TOKENS + style, re.M))
    assert set(re.findall(r"var\((--[\w-]+)", style)) <= defined


@pytest.mark.parametrize("theme", ["light", "dark", None])
def test_the_page_style_starts_with_the_tokens(theme):
    css = brand.page_style(theme)
    assert css.index("--bg-canvas") < css.index("stMainBlockContainer")
    # The theme in config.toml already loads the same fonts.
    assert "@import" not in css


def test_the_theme_picked_in_the_app_wins_over_the_system_one():
    dark, light, unknown = (brand.page_style(t) for t in ("dark", "light", None))
    assert ":root:root {\n  --bg-canvas: var(--papel-950);" in dark
    assert "@media (prefers-color-scheme" not in light
    assert "@media (prefers-color-scheme: dark)" in unknown


@pytest.mark.parametrize("theme", ["light", "dark", None])
@pytest.mark.parametrize(
    "pattern", ["horizontal-{}.svg", "simbolo-{}.svg", "png/avatar-{}-128.png"]
)
def test_the_logos_follow_the_theme(monkeypatch, theme, pattern):
    monkeypatch.setattr(brand, "theme", lambda: theme)
    path = Path(brand.logo(pattern))
    assert path.is_file()
    assert (theme or "light") in path.name
