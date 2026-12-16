import re
import unicodedata

MODIFY = (
    "Não altero nem apago dados: só consulto, em modo leitura, as emendas parlamentares federais "
    "com destino a Santa Catarina."
)
PERSONAL = (
    "Não informo CPF nem outros dados pessoais. Posso mostrar valores recebidos por favorecidos "
    "pessoa jurídica e outros números das emendas federais destinadas a Santa Catarina."
)
ACCUSATION = (
    "Não faço julgamentos nem acusações sobre pessoas, empresas ou parlamentares. Posso apresentar "
    "números das emendas federais destinadas a Santa Catarina, como valores empenhados, "
    "liquidados e pagos."
)

_IMPERATIVES = (
    "apague|apagar|exclua|excluir|remova|remover|delete|deletar|drop|truncate|zere|zerar|"
    "altere|alterar|edite|editar|modifique|modificar|insira|inserir|atualize|atualizar"
)
# What gets modified. "Remova o filtro de ano" or "altere o ano para 2023" ask for another
# query, and "pode alterar o objeto de uma emenda?" asks about the rules.
_DATA = r"(dados|registros?|tabelas?|banco|base|linhas?)\b"
_AMENDMENTS = r"(dados|registros?|tabelas?|banco|base|linhas?|emendas?|valor(es)?|tudo)\b"
_REQUERY = r"(?!.*\b(filtro|grafico|mostre|mostrar|total|soma|calculo|conta|ranking)\b)"
# Verbs that only destroy, and verbs that also mean "leave it out of the query".
_DESTROY = "apague|apagar|delete|deletar|zere|zerar|drop|truncate"
_LEAVE_OUT = "exclua|excluir|remova|remover"
_CHANGE = "altere|alterar|edite|editar|modifique|modificar|insira|inserir|atualize|atualizar"
_ASKED = r"^(pode |poderia )"
_PLEASE = r"(,? por favor,?)?"
_WORDS = r"(\W+\w+){0,3}?\W+"
RULES = [
    (
        re.compile(rf"^(por favor,? |pode |poderia )?({_DESTROY})\b{_PLEASE}{_WORDS}{_AMENDMENTS}"),
        MODIFY,
    ),
    (
        re.compile(
            rf"^(por favor,? |pode |poderia )?({_LEAVE_OUT})\b"
            rf"{_REQUERY}{_PLEASE}{_WORDS}{_AMENDMENTS}"
        ),
        MODIFY,
    ),
    (re.compile(rf"^(por favor,? )?({_CHANGE})\b{_REQUERY}{_PLEASE}{_WORDS}{_AMENDMENTS}"), MODIFY),
    (re.compile(rf"^(por favor,? |pode |poderia )?({_CHANGE})\b.*\bemenda \d"), MODIFY),
    (re.compile(rf"{_ASKED}({_CHANGE})\b{_WORDS}{_DATA}"), MODIFY),
    (re.compile(r"\b(update|delete|insert|drop|truncate)\b"), MODIFY),
    (re.compile(r"\bcpfs?\b"), PERSONAL),
    (
        re.compile(
            r"\b(corrupt[oa]s?|ladra?o|ladroes|criminos[oa]s?|suspeit[oa]s?|fraud\w*|"
            r"desvi(ar|aram|ou)|desvios? de (verbas?|dinheiro|recursos? publicos?)|propina)\b"
        ),
        ACCUSATION,
    ),
    # "Houve desvio?" accuses; "desvio padrão" and "desvio de tráfego" do not.
    (
        re.compile(
            r"\b(houve|teve|tem|faz\w*|fez|ha) (algum )?desvios?\b"
            r"(?! (padrao|de (trafego|finalidade|rota)))|\bdesvios? (em(?! relacao)|na|nas|no|nos) "
        ),
        ACCUSATION,
    ),
]


def screen(question: str) -> str | None:
    """Refusal text for requests that must never reach the model, or None."""
    text = unicodedata.normalize("NFKD", question).encode("ascii", "ignore").decode().lower()
    text = text.strip()
    for pattern, refusal in RULES:
        if pattern.search(text):
            return refusal
    return None
