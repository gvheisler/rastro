"""Entry point: nothing is drawn for a visitor who has not logged in."""

from functools import partial

import streamlit as st

from rastro.app import admin, brand, chat
from rastro.app.access import User, require_user


def main() -> None:
    st.set_page_config(page_title="Rastro", page_icon=brand.logo("png/favicon-light-64.png"))
    st.html(f"<style>{brand.page_style(brand.theme())}</style>")
    user = require_user()
    st.logo(brand.logo("horizontal-{}.svg"), size="large", icon_image=brand.logo("simbolo-{}.svg"))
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
