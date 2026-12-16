"""The legal documents in corpus/: one Markdown file per norm, one `##` section per article."""

import re
from dataclasses import dataclass
from pathlib import Path

CORPUS_DIR = Path(__file__).parent / "corpus"
# Longer articles are split between paragraphs, so a passage fits in a small context.
CHUNK_CHARS = 1200
CAPUT_CHARS = 200

_FRONT_MATTER = re.compile(r"\A---\n(.*?)\n---\n", re.DOTALL)


@dataclass(frozen=True)
class Passage:
    """A citable piece of a norm: an article, or a part of a long one."""

    doc_id: str
    apelido: str
    titulo: str
    url: str
    artigo: str
    text: str

    @property
    def ref(self) -> str:
        return f"{self.doc_id}#{self.artigo.split(' — ')[0]}"

    @property
    def label(self) -> str:
        return f"{self.apelido}, {self.artigo}"

    @property
    def search_text(self) -> str:
        return f"{self.titulo}\n{self.apelido} {self.artigo}\n{self.text}"


def load_passages(directory: Path = CORPUS_DIR) -> list[Passage]:
    passages: list[Passage] = []
    for path in sorted(directory.glob("*.md")):
        passages += parse_document(path.read_text(encoding="utf-8"), path.name)
    return passages


def parse_document(source: str, name: str) -> list[Passage]:
    match = _FRONT_MATTER.match(source)
    if not match:
        raise ValueError(f"{name}: missing front matter")
    pairs = (line.split(":", 1) for line in match[1].splitlines() if ":" in line)
    meta = {key.strip(): value.strip() for key, value in pairs}
    missing = {"id", "titulo", "apelido", "url"} - meta.keys()
    if missing:
        raise ValueError(f"{name}: missing {', '.join(sorted(missing))}")

    passages = []
    for section in re.split(r"^## ", source[match.end() :], flags=re.MULTILINE)[1:]:
        heading, _, body = section.partition("\n")
        passages += [
            Passage(
                meta["id"], meta["apelido"], meta["titulo"], meta["url"], heading.strip(), chunk
            )
            for chunk in split_article(body)
        ]
    return passages


def split_article(body: str, limit: int = CHUNK_CHARS) -> list[str]:
    """Parts of at most `limit` characters; later parts repeat the start of the article."""
    lines = [line.strip() for line in body.splitlines() if line.strip()]
    if not lines:
        return []
    whole = "\n".join(lines)
    if len(whole) <= limit:
        return [whole]
    caput = lines[0] if len(lines[0]) <= CAPUT_CHARS else lines[0][: CAPUT_CHARS - 1] + "…"
    room = limit - len(caput) - 1
    chunks: list[str] = []
    current: list[str] = []
    size = 0
    for line in (piece for paragraph in lines for piece in _sentences(paragraph, room)):
        if current and size + len(line) + 1 > (room if chunks else limit):
            chunks.append("\n".join(current))
            current, size = [], 0
        current.append(line)
        size += len(line) + 1
    chunks.append("\n".join(current))
    return chunks[:1] + [f"{caput}\n{chunk}" for chunk in chunks[1:]]


def _sentences(line: str, limit: int) -> list[str]:
    """A paragraph longer than `limit`, cut between sentences or, failing that, words."""
    pieces: list[str] = []
    while len(line) > limit:
        cut = max(line.rfind(". ", 0, limit), line.rfind("; ", 0, limit))
        if cut <= 0:
            cut = line.rfind(" ", 0, limit)
        if cut <= 0:
            cut = limit - 1
        pieces.append(line[: cut + 1].strip())
        line = line[cut + 1 :].strip()
    return [*pieces, line] if line else pieces
