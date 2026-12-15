"""Entry point: nothing is drawn for a visitor who has not logged in."""

from functools import partial
from pathlib import Path

import streamlit as st

from rastro.app import admin, chat
from rastro.app.access import User, require_user

STYLE = Path(__file__).with_name("style.css").read_text(encoding="utf-8")


def main() -> None:
    st.set_page_config(page_title="Rastro", page_icon=":material/travel_explore:")
    st.html(f"<style>{STYLE}</style>")
    user = require_user()
    st.navigation(pages(user)).run()


def pages(user: User) -> list:
    chat_page = st.Page(
        partial(chat.render, user),
        title="Chat",
        icon=":material/forum:",
        url_path="chat",
        default=True,
    )
    if not user.is_admin:
        return [chat_page]
    return [
        chat_page,
        st.Page(
            partial(admin.render_metrics, user),
            title="Métricas",
            icon=":material/monitoring:",
            url_path="metricas",
        ),
        st.Page(
            partial(admin.render_access, user),
            title="Acessos",
            icon=":material/badge:",
            url_path="acessos",
        ),
    ]


main()
