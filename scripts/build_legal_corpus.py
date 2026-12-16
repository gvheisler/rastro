"""Rebuild the legal corpus in src/rastro/rag/corpus/ from official sources.

    uv run python -I scripts/build_legal_corpus.py [--cache DIR] [--accessed YYYY-MM-DD]

Each source is downloaded once into the cache (an existing file is reused, so the
corpus can be audited against the exact bytes it came from). The text is copied
verbatim; the only changes are:

- struck-through (revoked) wording is removed, following the HTML rules a browser
  would apply to <strike>, <s>, <del> and "text-decoration: line-through";
- whitespace is collapsed, one paragraph or item per line;
- a superscript "o"/"a" after a number is written as the ordinal sign.

Some sites turn automated clients away: portaldatransparencia.gov.br sometimes answers
with an empty firewall challenge (HTTP 202). The script does not try to get around it. It
leaves the existing corpus file in place, says which page to save from a browser as
<cache>/<id>.html, and exits with an error.

STF news pages are left out on purpose: the site refuses automated clients.

The run fails when a selected article or entry is not found. It warns when the same
paragraph or item label shows up twice in one article, the usual sign that revoked
wording was not marked as struck in the source.
"""

import argparse
import hashlib
import re
import sys
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import date
from html.parser import HTMLParser
from pathlib import Path

CORPUS_DIR = Path(__file__).resolve().parent.parent / "src" / "rastro" / "rag" / "corpus"
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) legal-corpus-builder"

PLANALTO = "https://www.planalto.gov.br/ccivil_03"
PORTAL = "https://portaldatransparencia.gov.br"
GLOSSARY_URL = (
    "https://www.congressonacional.leg.br/legislacao-e-publicacoes/glossario-orcamentario"
)

# --- HTML to lines ----------------------------------------------------------------

BLOCK_TAGS = {
    *("p", "div", "br", "tr", "li", "ul", "ol", "dt", "dd", "table", "blockquote"),
    *("h1", "h2", "h3", "h4", "h5", "h6"),
}
VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "wbr"}
# Formatting elements a browser reopens in the next paragraph until their end tag.
STRIKE_TAGS = {"strike", "s"}


class TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.stack: list[tuple[str, bool]] = []
        self.strike_depth = 0
        self.sup: list[str] | None = None

    @property
    def hidden(self) -> bool:
        return self.strike_depth > 0 or any(hide for _, hide in self.stack)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in BLOCK_TAGS:
            self.parts.append("\n")
        if tag in VOID_TAGS:
            return
        if tag in STRIKE_TAGS:
            self.strike_depth += 1
            return
        if tag == "sup":
            self.sup = []
        if tag == "p":
            self._close("p")
        style = (dict(attrs).get("style") or "").replace(" ", "").lower()
        hide = tag in ("del", "script", "style") or "line-through" in style
        self.stack.append((tag, hide))

    def handle_endtag(self, tag: str) -> None:
        if tag in BLOCK_TAGS:
            self.parts.append("\n")
        if tag in STRIKE_TAGS:
            self.strike_depth = max(0, self.strike_depth - 1)
            return
        if tag == "sup" and self.sup is not None:
            raw = "".join(self.sup)
            ordinal = {"o": "º", "a": "ª", "os": "ºˢ"}.get(raw.strip())
            previous = "".join(self.parts[-3:]).rstrip()
            is_ordinal = ordinal and previous[-1:].isdigit()
            self.sup = None
            if not self.hidden:
                self.parts.append(ordinal if is_ordinal else raw)
        self._close(tag)

    def _close(self, tag: str) -> None:
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                del self.stack[index:]
                return

    def handle_data(self, data: str) -> None:
        if self.sup is not None:
            self.sup.append(data)
        elif not self.hidden:
            self.parts.append(re.sub(r"[\r\n\t]+", " ", data))


def to_lines(html: str) -> list[str]:
    parser = TextExtractor()
    parser.feed(html)
    parser.close()
    lines = (" ".join(line.split()) for line in "".join(parser.parts).split("\n"))
    return [line for line in lines if line]


# --- Splitting into sections ------------------------------------------------------

Section = tuple[str, list[str]]

ARTICLE = re.compile(r"^Art ?\. ?(\d+) ?(?:º|o\b)? ?(-[A-Z]\b)?")
# A heading of a chapter or section ends the article before it.
DIVISION = re.compile(r"^(LIVRO|PARTE|TÍTULO|CAPÍTULO|SEÇÃO|SUBSEÇÃO|Seção|Subseção)\b( [IVXL]+)?$")
END_OF_ACT = re.compile(r"^(Brasília ?,|TCU, Sala das Sessões)")


def article_label(line: str) -> str | None:
    match = ARTICLE.match(line)
    if not match:
        return None
    number, suffix = int(match[1]), match[2] or ""
    return f"Art. {number}{'º' if number < 10 else ''}{suffix}"


def articles(lines: list[str], wanted: list[str]) -> list[Section]:
    found: dict[str, list[str]] = {}
    current: list[str] | None = None
    for line in lines:
        label = article_label(line)
        if label:
            current = None
            if label in wanted and label not in found:
                current = found[label] = []
        elif DIVISION.match(line) or END_OF_ACT.match(line):
            current = None
        if current is not None:
            current.append(line)
    missing = [label for label in wanted if label not in found]
    if missing:
        raise SystemExit(f"articles not found: {', '.join(missing)}")
    return [(label, found[label]) for label in wanted]


@dataclass
class Span:
    """A run of lines of a page, from a start line up to (not including) an end line."""

    label: str
    start: str
    end: str
    keep_start: bool = False


def spans(lines: list[str], wanted: list[Span]) -> list[Section]:
    sections = []
    for span in wanted:
        first = next((i for i, line in enumerate(lines) if line.startswith(span.start)), None)
        if first is None:
            raise SystemExit(f"start of entry not found: {span.label}")
        last = next(
            (i for i in range(first + 1, len(lines)) if lines[i].startswith(span.end)), None
        )
        if last is None:
            raise SystemExit(f"end of entry not found: {span.label}")
        sections.append((span.label, lines[first if span.keep_start else first + 1 : last]))
    return sections


def glossary(html: str, wanted: list[str]) -> list[Section]:
    entries: dict[str, list[str]] = {}
    pattern = re.compile(
        r'<dt>\s*<a id="(?P<id>[^"]+)"[^>]*>(?P<term>.*?)</a>\s*</dt>\s*<dd>(?P<body>.*?)</dd>',
        re.DOTALL,
    )
    skipped = ("Tradução:", "Conceito", "Ver também:", "Tem partes:", "Parte de:", "Sinônimo:")
    for match in pattern.finditer(html):
        term = " ".join(to_lines(match["term"]))
        body = [line for line in to_lines(match["body"]) if not line.startswith(skipped)]
        entries[match["id"]] = [term, *body]
    missing = [key for key in wanted if key not in entries]
    if missing:
        raise SystemExit(f"glossary terms not found: {', '.join(missing)}")
    return [(entries[key][0], entries[key][1:]) for key in wanted]


# --- Sources ----------------------------------------------------------------------


@dataclass
class Source:
    id: str
    titulo: str
    apelido: str
    tipo: str
    url: str
    recorte: str
    articles: list[str] = field(default_factory=list)
    spans: list[Span] = field(default_factory=list)
    terms: list[str] = field(default_factory=list)

    def sections(self, html: str) -> list[Section]:
        if self.terms:
            return glossary(html, self.terms)
        if self.spans:
            return spans(to_lines(html), self.spans)
        return articles(to_lines(html), self.articles)


def numbers(*items: int | str) -> list[str]:
    return [article_label(f"Art. {item}") for item in items]


def faq_span(question: str, next_question: str) -> Span:
    return Span(question, question, next_question)


def heading_span(heading: str, next_heading: str) -> Span:
    return Span(heading, heading, next_heading)


SOURCES = [
    Source(
        id="cf-1988",
        titulo="Constituição da República Federativa do Brasil de 1988",
        apelido="Constituição Federal",
        tipo="constituição",
        url=f"{PLANALTO}/constituicao/constituicao.htm",
        recorte="arts. 163-A e 165 a 167, transparência, leis orçamentárias, emendas e vedações",
        articles=numbers("163-A", 165, 166, "166-A", 167),
    ),
    Source(
        id="lc-210-2024",
        titulo="Lei Complementar nº 210, de 25 de novembro de 2024",
        apelido="LC 210/2024",
        tipo="lei complementar",
        url=f"{PLANALTO}/leis/lcp/lcp210.htm",
        recorte="arts. 1º a 15, a lei inteira sobre emendas menos a cláusula de vigência",
        articles=numbers(*range(1, 16)),
    ),
    Source(
        id="lc-215-2025",
        titulo="Lei Complementar nº 215, de 21 de março de 2025",
        apelido="LC 215/2025",
        tipo="lei complementar",
        url=f"{PLANALTO}/leis/lcp/lcp215.htm",
        recorte="art. 1º, revalidação de restos a pagar não processados de 2019 a 2022",
        articles=numbers(1),
    ),
    Source(
        id="lei-4320-1964",
        titulo="Lei nº 4.320, de 17 de março de 1964",
        apelido="Lei 4.320/1964",
        tipo="lei",
        url=f"{PLANALTO}/leis/l4320.htm",
        recorte="categorias da despesa, exercício, restos a pagar, empenho, liquidação e pagamento",
        articles=numbers(12, 35, 36, 37, 58, 59, 60, 61, 62, 63, 64, 65),
    ),
    Source(
        id="decreto-93872-1986",
        titulo="Decreto nº 93.872, de 23 de dezembro de 1986",
        apelido="Decreto 93.872/1986",
        tipo="decreto",
        url=f"{PLANALTO}/decreto/d93872.htm",
        recorte="seção de restos a pagar (arts. 67 a 69-A)",
        articles=numbers(67, 68, "68-A", 69, "69-A"),
    ),
    Source(
        id="lc-101-2000",
        titulo="Lei Complementar nº 101, de 4 de maio de 2000 (Lei de Responsabilidade Fiscal)",
        apelido="LRF",
        tipo="lei complementar",
        url=f"{PLANALTO}/leis/lcp/lcp101.htm",
        recorte="RCL, limitação de empenho, transferências voluntárias, mandato e transparência",
        articles=numbers(2, 9, 25, 42, 48, "48-A"),
    ),
    Source(
        id="ldo-2026",
        titulo="Lei nº 15.321, de 31 de dezembro de 2025 (LDO 2026)",
        apelido="LDO 2026",
        tipo="lei de diretrizes orçamentárias",
        url=f"{PLANALTO}/_ato2023-2026/2025/lei/l15321.htm",
        recorte="regime de execução obrigatória, impedimentos, emendas e restos a pagar (art. 181)",
        articles=numbers(75, 76, 77, 78, 80, 81, 82, 83, 84, 85, 86, 87, 89, 181),
    ),
    Source(
        id="ldo-2025",
        titulo="Lei nº 15.080, de 30 de dezembro de 2024 (LDO 2025)",
        apelido="LDO 2025",
        tipo="lei de diretrizes orçamentárias",
        url=f"{PLANALTO}/_ato2023-2026/2024/lei/l15080.htm",
        recorte="só impedimentos (art. 72) e transferências especiais (art. 82) de 2025",
        articles=numbers(72, 82),
    ),
    Source(
        id="decreto-11531-2023",
        titulo="Decreto nº 11.531, de 16 de maio de 2023",
        apelido="Decreto 11.531/2023",
        tipo="decreto",
        url=f"{PLANALTO}/_ato2023-2026/2023/decreto/d11531.htm",
        recorte="objeto, definições de convênio e contrato de repasse e valores mínimos",
        articles=numbers(1, 2, 10),
    ),
    Source(
        id="in-tcu-93-2024",
        titulo="Instrução Normativa TCU nº 93, de 17 de janeiro de 2024",
        apelido="IN TCU 93/2024",
        tipo="instrução normativa",
        url=(
            "https://www.gov.br/transferegov/pt-br/legislacao/instrucoes-normativas/"
            "instrucao-normativa-tcu-no-93-de-17-de-janeiro-de-2024"
        ),
        recorte="arts. 1º a 9º, fiscalização das transferências especiais",
        articles=numbers(*range(1, 10)),
    ),
    Source(
        id="glossario-orcamentario-cn",
        titulo="Glossário de Termos Orçamentários do Congresso Nacional",
        apelido="Glossário do Congresso Nacional",
        tipo="glossário",
        url=GLOSSARY_URL,
        recorte="verbetes sobre emendas, transferências, estágios da despesa e orçamento",
        terms=[
            "emenda_individual",
            "emenda_de_bancada",
            "emenda_de_comissao",
            "emenda_de_relator",
            "transferencia_especial",
            "transferencia_com_finalidade_definida",
            "transferencia_voluntaria_tv",
            "impedimento_de_ordem_tecnica",
            "estagio_da_despesa",
            "empenho",
            "liquidacao",
            "pagamento",
            "restos_a_pagar",
            "execucao_orcamentaria",
            "contingenciamento",
            "credito_orcamentario",
            "receita_corrente_liquida_rcl",
            "lei_orcamentaria_anual_loa",
            "lei_de_diretrizes_orcamentarias_ldo",
            "despesa_de_capital",
            "investimentos",
        ],
    ),
    Source(
        id="portal-faq-emendas",
        titulo="Portal da Transparência, perguntas frequentes sobre emendas parlamentares",
        apelido="Perguntas frequentes do Portal da Transparência",
        tipo="perguntas frequentes",
        url=f"{PORTAL}/perguntas-frequentes/emendas-parlamentares",
        recorte="conceito, tipos, obrigatoriedade, apoiadores e consulta por município",
        spans=[
            faq_span(
                "O que são Emendas Parlamentares?",
                "Quais informações sobre emendas parlamentares estão no Portal?",
            ),
            faq_span(
                "Quais são os tipos de Emenda Parlamentar?",
                "Quais emendas parlamentares são obrigatórias?",
            ),
            faq_span(
                "Quais emendas parlamentares são obrigatórias?",
                "O que é apoiador / solicitante de uma emenda parlamentar?",
            ),
            faq_span(
                "O que é apoiador / solicitante de uma emenda parlamentar?",
                "Como acessar os dados sobre os apoiadores",
            ),
            faq_span(
                "Como consultar as emendas parlamentares que destinaram recursos",
                "portal-web-",
            ),
        ],
    ),
    Source(
        id="portal-entenda-emendas",
        titulo="Portal da Transparência, Entenda a Gestão Pública, Emendas Parlamentares",
        apelido="Entenda a gestão do Portal da Transparência",
        tipo="página explicativa",
        url=f"{PORTAL}/entenda-a-gestao-publica/emendas-parlamentares",
        recorte="só a resposta sobre quais emendas são obrigatórias (individuais e de bancada)",
        spans=[
            Span(
                "Quais emendas são obrigatórias?",
                "4. Quais emendas são obrigatórias?",
                "5. Posso baixar os dados",
            )
        ],
    ),
    Source(
        id="portal-emendas-pix",
        titulo=(
            "Portal da Transparência amplia acesso a dados sobre emendas individuais feitas "
            "por transferências especiais"
        ),
        apelido="Portal da Transparência sobre emendas Pix",
        tipo="notícia oficial",
        url=f"{PORTAL}/transparencia-emendas-pix",
        recorte="explicação do que são as emendas Pix e o que o Portal mostra sobre elas",
        spans=[
            Span(
                "O que são as emendas Pix",
                "O Portal da Transparência do Governo Federal lançou",
                "Acessar a Consulta",
                keep_start=True,
            ),
            Span(
                "Novidades",
                "A principal novidade é a inclusão",
                "Página de detalhamento de emenda",
                keep_start=True,
            ),
        ],
    ),
]


# --- Build ------------------------------------------------------------------------


class Refused(Exception):
    """The site turned the script away instead of serving the page."""


def fetch(source: Source, cache: Path) -> str:
    path = cache / f"{source.id}.html"
    if not path.exists():
        request = urllib.request.Request(source.url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(request, timeout=90) as response:
                status, body = response.status, response.read()
        except urllib.error.HTTPError as error:
            if error.code != 403:
                raise
            raise Refused from error
        if status != 200 or not body:
            raise Refused
        path.write_bytes(body)
    raw = path.read_bytes()
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace")


def repeated_labels(lines: list[str]) -> list[str]:
    """Paragraph and item labels that occur twice where they should be unique."""
    seen: set[str] = set()
    repeated = []
    scope = ""
    for line in lines:
        paragraph = re.match(r"^(§ ?\d+[ºo]?(-[A-Z])?|Parágrafo único)", line)
        item = re.match(r"^([IVXL]+(-[A-Z])?) ?[-–]", line)
        if paragraph:
            scope = paragraph[0]
            key = scope
        elif item:
            key = f"{scope} {item[1]}"
        else:
            continue
        if key in seen:
            repeated.append(key.strip())
        seen.add(key)
    return repeated


def render(source: Source, sections: list[Section], accessed: str) -> str:
    header = [
        "---",
        f"id: {source.id}",
        f"titulo: {source.titulo}",
        f"apelido: {source.apelido}",
        f"tipo: {source.tipo}",
        f"url: {source.url}",
        f"acessado_em: {accessed}",
        f"recorte: {source.recorte}",
        "---",
        "",
    ]
    body = [f"## {label}\n" + "\n".join(lines) + "\n" for label, lines in sections]
    return "\n".join(header) + "\n" + "\n".join(body)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--cache", type=Path, help="directory for the downloaded pages")
    parser.add_argument("--accessed", default=date.today().isoformat())
    parser.add_argument("--out", type=Path, default=CORPUS_DIR)
    args = parser.parse_args()

    cache = args.cache or Path(tempfile.mkdtemp(prefix="legal-corpus-"))
    cache.mkdir(parents=True, exist_ok=True)
    args.out.mkdir(parents=True, exist_ok=True)
    total = 0
    refused = []
    for source in SOURCES:
        try:
            html = fetch(source, cache)
        except Refused:
            refused.append(source)
            continue
        sections = source.sections(html)
        for label, lines in sections:
            if not lines:
                raise SystemExit(f"{source.id}: empty section {label}")
            if "�" in "".join(lines):
                print(f"warning: {source.id} {label}: undecodable bytes", file=sys.stderr)
            # Art. 12 of Law 4.320 restarts its items under several subheadings.
            if repeated := repeated_labels(lines):
                print(f"warning: {source.id} {label}: repeated {repeated}", file=sys.stderr)
        text = render(source, sections, args.accessed)
        (args.out / f"{source.id}.md").write_text(text, encoding="utf-8")
        total += len(text)
        digest = hashlib.sha256((cache / f"{source.id}.html").read_bytes()).hexdigest()
        print(
            f"{source.id:28} {len(sections):3} sections {len(text):7} chars  sha256 {digest[:12]}"
        )
    print(f"{len(SOURCES) - len(refused)} documents, {total} chars, downloads in {cache}")
    if refused:
        pages = "\n".join(f"  {source.url}\n    -> {cache / source.id}.html" for source in refused)
        raise SystemExit(f"refused by the site, save from a browser and run again:\n{pages}")


if __name__ == "__main__":
    main()
