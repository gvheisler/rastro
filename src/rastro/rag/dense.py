"""Embeddings from a local Ollama server, with the corpus vectors kept in one JSON file."""

import base64
import hashlib
import json
import math
import struct
from collections.abc import Sequence
from pathlib import Path
from typing import Protocol

import httpx

BATCH = 16


class EmbeddingError(RuntimeError):
    pass


class Embedder(Protocol):
    model: str

    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


class OllamaEmbedder:
    """Runs on the CPU (num_gpu 0), so it never pushes the chat model out of the GPU."""

    def __init__(
        self,
        base_url: str,
        model: str,
        *,
        timeout: float = 60,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.model = model
        self._url = base_url.rstrip("/").removesuffix("/v1") + "/api/embed"
        self._http = httpx.Client(timeout=timeout, transport=transport)

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        body = {"model": self.model, "input": list(texts), "options": {"num_gpu": 0}}
        try:
            response = self._http.post(self._url, json=body)
            response.raise_for_status()
            vectors = response.json()["embeddings"]
        except (httpx.HTTPError, ValueError, KeyError) as error:
            raise EmbeddingError(f"Embedding server failed: {type(error).__name__}") from error
        if len(vectors) != len(texts):
            raise EmbeddingError("Embedding server returned the wrong number of vectors")
        return [normalized(vector) for vector in vectors]


def normalized(vector: Sequence[float]) -> list[float]:
    length = math.sqrt(sum(value * value for value in vector)) or 1.0
    return [value / length for value in vector]


def similarity(one: Sequence[float], other: Sequence[float]) -> float:
    return sum(a * b for a, b in zip(one, other, strict=True))


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def save_vectors(path: Path, model: str, vectors: dict[str, list[float]]) -> None:
    packed = {
        key: base64.b64encode(struct.pack(f"<{len(vector)}e", *vector)).decode()
        for key, vector in sorted(vectors.items())
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"model": model, "vectors": packed}, indent=0) + "\n")


def load_vectors(path: Path, model: str) -> dict[str, list[float]]:
    """Vectors by text digest; empty when the file is missing or from another model."""
    if not path.is_file():
        return {}
    data = json.loads(path.read_text())
    if data.get("model") != model:
        return {}
    vectors = {}
    for key, packed in data["vectors"].items():
        raw = base64.b64decode(packed)
        vectors[key] = list(struct.unpack(f"<{len(raw) // 2}e", raw))
    return vectors
