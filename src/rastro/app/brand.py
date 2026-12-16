"""The visual identity: tokens and logos from docs/brand, in the visitor's theme."""

import re
from pathlib import Path
from typing import Literal

import streamlit as st

from rastro.config import ROOT

Theme = Literal["light", "dark"]
Kind = Literal["info", "warning", "error"]

NOTICE_ICON: dict[Kind, str] = {
    "info": ":material/info:",
    "warning": ":material/warning:",
    "error": ":material/cancel:",
}

BRAND_DIR = ROOT / "docs" / "brand"
TOKENS = (BRAND_DIR / "tokens" / "tokens.css").read_text(encoding="utf-8")
STYLE = Path(__file__).with_name("style.css").read_text(encoding="utf-8")


def theme() -> Theme | None:
    """The theme picked in the app's menu; None while the browser has not told it."""
    kind = st.context.theme.type
    return kind if kind in ("light", "dark") else None


def logo(pattern: str) -> str:
    """Path of a file in the logos folder; {} stands for the visitor's theme."""
    return str(BRAND_DIR / "logos" / pattern.format(theme() or "light"))


def notice(kind: Kind, text: str) -> None:
    """A message box. The icon goes with the colour, which never carries the meaning alone."""
    box = {"info": st.info, "warning": st.warning, "error": st.error}[kind]
    box(text, icon=NOTICE_ICON[kind])


def page_style(theme: Theme | None) -> str:
    return _tokens(theme) + STYLE


def _tokens(theme: Theme | None) -> str:
    """The tokens with one theme fixed. Streamlit has no way to set data-theme on the page, so
    the selector changes instead. Without a theme they follow the operating system."""
    css = re.sub(r'@import url\("[^"]+"\);\n', "", TOKENS)
    if theme == "dark":
        return css.replace('[data-theme="dark"] {', ":root:root {")
    if theme == "light":
        return css.replace("(prefers-color-scheme: dark)", "not all")
    return css
