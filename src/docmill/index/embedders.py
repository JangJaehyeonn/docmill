"""청크 글을 벡터로 바꾸는 임베더 (FR-58).

`DOCMILL_EMBEDDER`로 고른다.

- `ollama:<모델>` (기본 `ollama:bge-m3`): 로컬 Ollama 서버(`DOCMILL_OLLAMA_URL`,
  기본 `http://127.0.0.1:11434`)의 `/api/embed`를 부른다. 문서 글이 밖으로 나가지 않는다.
- `hash`: 테스트용 결정적 임베더. 단어와 글자 두 개 묶음을 해시해 고정 차원에 더한 뒤
  길이를 1로 맞춘다. 같은 글이면 어느 환경에서나 같은 벡터가 나온다.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import struct
import urllib.error
import urllib.request
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

DEFAULT_EMBEDDER = "ollama:bge-m3"
DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"
HASH_DIMENSIONS = 256
OLLAMA_TIMEOUT_SECONDS = 60.0
_WORD = re.compile(r"[\w]+(?:[-.][\w]+)*")


class EmbedderError(Exception):
    """임베더를 고르거나 부르지 못했을 때의 이유를 담는다."""


class Embedder(Protocol):
    """글 목록을 같은 순서의 벡터 목록으로 바꾼다."""

    @property
    def name(self) -> str:
        """저장소에 함께 남기는 임베더 이름 (예: `hash`, `ollama:bge-m3`)."""
        ...

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """글마다 벡터 하나를 돌려준다."""
        ...


def _tokens(text: str) -> list[str]:
    words = [w.lower() for w in _WORD.findall(text)]
    grams = [w[i : i + 2] for w in words for i in range(len(w) - 1)]
    return [f"w:{w}" for w in words] + [f"g:{g}" for g in grams]


@dataclass(frozen=True)
class HashEmbedder:
    """해시로 만드는 결정적 임베더 (테스트용)."""

    dimensions: int = HASH_DIMENSIONS

    @property
    def name(self) -> str:
        """임베더 이름."""
        return "hash"

    def _vector(self, text: str) -> list[float]:
        vec = [0.0] * self.dimensions
        for token in _tokens(text):
            digest = hashlib.sha256(token.encode("utf-8")).digest()
            index = int.from_bytes(digest[:4], "big") % self.dimensions
            vec[index] += 1.0 if digest[4] % 2 == 0 else -1.0
        norm = math.sqrt(sum(v * v for v in vec))
        return [v / norm for v in vec] if norm else vec

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """글마다 해시 벡터를 만든다."""
        return [self._vector(t) for t in texts]


@dataclass(frozen=True)
class OllamaEmbedder:
    """로컬 Ollama 서버로 임베딩한다."""

    model: str
    url: str = DEFAULT_OLLAMA_URL
    timeout: float = OLLAMA_TIMEOUT_SECONDS

    @property
    def name(self) -> str:
        """임베더 이름."""
        return f"ollama:{self.model}"

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Ollama `/api/embed`로 글 목록을 한 번에 임베딩한다."""
        if not texts:
            return []
        endpoint = self.url.rstrip("/") + "/api/embed"
        body = json.dumps({"model": self.model, "input": list(texts)}).encode("utf-8")
        request = urllib.request.Request(
            endpoint, data=body, headers={"Content-Type": "application/json"}, method="POST"
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                data = json.loads(response.read().decode("utf-8"))
        except (urllib.error.URLError, OSError, ValueError) as exc:
            raise EmbedderError(f"Ollama({endpoint})에 연결하지 못했습니다: {exc}") from exc
        return _parse_embeddings(data, len(texts), endpoint)


def _parse_embeddings(data: object, count: int, endpoint: str) -> list[list[float]]:
    vectors = data.get("embeddings") if isinstance(data, dict) else None
    if not isinstance(vectors, list) or len(vectors) != count:
        raise EmbedderError(f"Ollama({endpoint}) 응답에 임베딩 {count}개가 없습니다.")
    out: list[list[float]] = []
    for vec in vectors:
        if not isinstance(vec, list) or not vec:
            raise EmbedderError(f"Ollama({endpoint}) 응답의 임베딩 형식이 맞지 않습니다.")
        out.append([float(v) for v in vec])
    return out


def get_embedder(spec: str | None = None) -> Embedder:
    """`DOCMILL_EMBEDDER`(또는 spec)로 임베더를 고른다. 모르는 값이면 EmbedderError."""
    value = (spec if spec is not None else os.environ.get("DOCMILL_EMBEDDER", "")).strip()
    value = value or DEFAULT_EMBEDDER
    if value == "hash":
        return HashEmbedder()
    if value.startswith("ollama:") and value != "ollama:":
        url = os.environ.get("DOCMILL_OLLAMA_URL", "").strip() or DEFAULT_OLLAMA_URL
        return OllamaEmbedder(model=value.removeprefix("ollama:"), url=url)
    raise EmbedderError(f"알 수 없는 DOCMILL_EMBEDDER 값입니다: {value} (ollama:<모델> 또는 hash)")


def serialize(vector: Sequence[float]) -> bytes:
    """벡터를 float32 리틀 엔디언 바이트로 바꾼다 (sqlite-vec 형식)."""
    return struct.pack(f"<{len(vector)}f", *vector)


def deserialize(blob: bytes) -> list[float]:
    """`serialize`의 반대."""
    return list(struct.unpack(f"<{len(blob) // 4}f", blob))


def vector_hash(vector: Sequence[float]) -> str:
    """벡터를 float32로 직렬화한 바이트의 sha256."""
    return hashlib.sha256(serialize(vector)).hexdigest()
