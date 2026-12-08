"""근거 검색 `search_docs` 업무 도구 (FR-59).

`index_workspace`가 만든 색인에서 키워드 검색(BM25)과 벡터 검색(코사인)을 함께 돌리고
RRF(Reciprocal Rank Fusion)로 순위를 합쳐 상위 청크를 돌려준다.
결과 순서는 (점수 내림차순, 파일 경로, 위치 순번)으로 정해져 같은 입력이면 같다.
색인이 없거나 작업 폴더와 어긋나 있으면 검색하지 않고 `index_workspace`를 먼저 부르라고 안내한다.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from docmill.index.chunks import ChunkError, document_chunks
from docmill.index.embedders import Embedder, EmbedderError, get_embedder
from docmill.index.store import FileState, StoredChunk, StoreError, store_session
from docmill.runlog import current_run_id, new_run_id
from docmill.tools.search import _read_snapshot, scan_workspace

RRF_K = 60
BM25_K1 = 1.5
BM25_B = 0.75
EXCERPT_CHARS = 400
SCORE_DIGITS = 6
NEED_INDEX = "색인이 없거나 오래되었습니다. index_workspace를 먼저 호출해 작업 폴더를 색인하세요."
_WORD = re.compile(r"[\w]+(?:[-.][\w]+)*")


class SearchError(Exception):
    """검색 단계 하나가 실패했을 때 발생한다. `step`은 실패한 단계 이름이다."""

    def __init__(self, step: str, message: str) -> None:
        super().__init__(message)
        self.step = step
        self.message = message


def tokenize(text: str) -> list[str]:
    """단어와 글자 두 개 묶음으로 나눈다 (한국어 조사 변화와 'A-1023' 같은 코드를 함께 다룬다)."""
    words = [w.lower() for w in _WORD.findall(text)]
    grams = [w[i : i + 2] for w in words for i in range(len(w) - 1)]
    return words + grams


def bm25_scores(query: Sequence[str], docs: Sequence[Sequence[str]]) -> list[float]:
    """문서(토큰 목록)마다 질문에 대한 BM25 점수를 계산한다."""
    if not docs:
        return []
    avg = sum(len(d) for d in docs) / len(docs) or 1.0
    freqs = [Counter(d) for d in docs]
    scores = [0.0] * len(docs)
    for term in sorted(set(query)):
        df = sum(1 for f in freqs if term in f)
        if not df:
            continue
        idf = math.log(1 + (len(docs) - df + 0.5) / (df + 0.5))
        for n, f in enumerate(freqs):
            tf = f.get(term, 0)
            if tf:
                norm = tf + BM25_K1 * (1 - BM25_B + BM25_B * len(docs[n]) / avg)
                scores[n] += idf * tf * (BM25_K1 + 1) / norm
    return scores


def _cosine(a: Sequence[float], b: Sequence[float]) -> float:
    if len(a) != len(b):
        return -1.0
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def _ranks(
    scores: Sequence[float], chunks: Sequence[StoredChunk], *, positive: bool
) -> dict[int, int]:
    """점수 순위(1부터). 동점은 경로·순번 순서. positive면 0점 이하는 순위에서 뺀다."""
    order = sorted(
        (n for n, s in enumerate(scores) if s > 0 or not positive),
        key=lambda n: (-scores[n], chunks[n].path, chunks[n].ordinal),
    )
    return {n: rank for rank, n in enumerate(order, start=1)}


def rrf_fuse(rank_lists: Sequence[dict[int, int]]) -> dict[int, float]:
    """순위 목록들을 RRF로 합친다: 점수 = Σ 1 / (k + 순위)."""
    fused: dict[int, float] = {}
    for ranks in rank_lists:
        for n, rank in ranks.items():
            fused[n] = fused.get(n, 0.0) + 1.0 / (RRF_K + rank)
    return fused


def _in_folders(path: str, folders: Sequence[str]) -> bool:
    if not folders:
        return True
    for folder in folders:
        prefix = folder.replace("\\", "/").strip("/")
        if not prefix or path == prefix or path.startswith(prefix + "/"):
            return True
    return False


def _excerpt(text: str, query_tokens: Sequence[str]) -> str:
    """본문 발췌: 길면 질문 단어가 처음 나오는 곳 둘레를 자른다."""
    if len(text) <= EXCERPT_CHARS:
        return text
    lower = text.lower()
    found = [lower.find(t) for t in query_tokens if len(t) > 2]
    hits = [h for h in found if h >= 0]
    start = max(0, min(hits) - EXCERPT_CHARS // 4) if hits else 0
    end = min(len(text), start + EXCERPT_CHARS)
    return ("…" if start else "") + text[start:end] + ("…" if end < len(text) else "")


def _parsable(path: Path, data: bytes) -> bool:
    """색인 대상이 될 수 있는 파일인가 (파싱 실패 파일은 index_workspace가 건너뛴다)."""
    try:
        document_chunks(path, data)
    except ChunkError:
        return False
    return True


def is_current(root: Path, embedder: Embedder, indexed: dict[str, FileState]) -> bool:
    """색인한 파일 목록·해시·임베더가 작업 폴더의 현재 문서와 같은지 확인한다."""
    if not indexed:
        return False
    scan = scan_workspace(root)
    for rel, path in scan.files.items():
        try:
            data = _read_snapshot(root, path)
        except OSError:
            # index_workspace also skips unreadable files, so they stay unindexed
            if rel in indexed:
                return False
            continue
        digest = hashlib.sha256(data).hexdigest()
        if indexed.get(rel) == FileState(digest, embedder.name):
            continue
        # an unindexed file that fails to parse was skipped by index_workspace
        if rel in indexed or _parsable(path, data):
            return False
    return set(indexed) <= set(scan.files)


def rank_chunks(
    query: str, chunks: list[StoredChunk], embedder: Embedder, top_k: int
) -> list[tuple[StoredChunk, float]]:
    """청크를 BM25와 벡터 순위의 RRF로 정렬해 상위 top_k개를 돌려준다."""
    if not chunks:
        return []
    try:
        query_vector = embedder.embed([query])[0]
    except (EmbedderError, IndexError) as exc:
        raise SearchError("embed", str(exc)) from exc
    keyword = bm25_scores(tokenize(query), [tokenize(c.text) for c in chunks])
    vector = [_cosine(query_vector, c.vector) for c in chunks]
    fused = rrf_fuse(
        [_ranks(keyword, chunks, positive=True), _ranks(vector, chunks, positive=False)]
    )
    scored = {n: round(s, SCORE_DIGITS) for n, s in fused.items()}
    order = sorted(scored, key=lambda n: (-scored[n], chunks[n].path, chunks[n].ordinal))
    return [(chunks[n], scored[n]) for n in order[:top_k]]


def run_search(query: str, workspace: Path, top_k: int, folders: Sequence[str]) -> dict[str, Any]:
    """색인을 확인하고 검색 결과를 만든다."""
    if not workspace.is_dir():
        raise SearchError("workspace", f"작업 폴더를 찾을 수 없습니다: {workspace}")
    if not query.strip():
        raise SearchError("query", "검색어가 비어 있습니다.")
    if top_k < 1:
        raise SearchError("top_k", "top_k는 1 이상이어야 합니다.")
    root = workspace.resolve()
    try:
        embedder = get_embedder()
        with store_session() as store:
            if not is_current(root, embedder, store.files(str(root))):
                return {"results": [], "message": NEED_INDEX, "needs_index": True}
            chunks = [c for c in store.chunks(str(root)) if _in_folders(c.path, folders)]
    except EmbedderError as exc:
        raise SearchError("embedder", str(exc)) from exc
    except StoreError as exc:
        raise SearchError("store", str(exc)) from exc
    tokens = tokenize(query)
    results = [
        {
            "excerpt": _excerpt(c.text, tokens),
            "path": c.path,
            "location": c.location,
            "score": score,
            "chunk_id": c.id,
        }
        for c, score in rank_chunks(query, chunks, embedder, top_k)
    ]
    return {"results": results, "embedder": embedder.name, "summary": f"{len(results)}건 찾음"}


def search_docs(
    query: str, workspace: str, top_k: int = 5, folders: list[str] | None = None
) -> str:
    """색인된 작업 폴더에서 질문과 관련된 문서 조각을 찾는다 (키워드 BM25 + 벡터, RRF로 합침).

    결과 JSON: results([{excerpt(본문 발췌), path(작업 폴더 기준 파일 경로), location(위치:
    paragraph·range·slide 등 문장 출처와 같은 형식), score, chunk_id}]) 점수 내림차순.
    folders를 주면 그 하위 폴더 안에서만 찾는다. 색인이 없거나 오래되었으면 results가 비고
    message에 index_workspace를 먼저 부르라는 안내가 담긴다. 실패하면 error와 step을 담는다.
    """
    run_id = current_run_id() or new_run_id()
    try:
        result = run_search(query, Path(workspace), top_k, folders or [])
    except SearchError as exc:
        result = {"results": [], "error": exc.message, "step": exc.step}
    except Exception as exc:  # search failures must not kill the server
        result = {"results": [], "error": f"{type(exc).__name__}: {exc}", "step": "unexpected"}
    result["run_id"] = run_id
    return json.dumps(result, ensure_ascii=False)
