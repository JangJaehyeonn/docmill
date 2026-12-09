"""작업 폴더 문서 색인 `index_workspace` 업무 도구 (FR-58).

작업 폴더의 xlsx·pptx·docx·hwp·hwpx 본문을 청크로 나눠(`docmill.index.chunks`) 임베딩과 함께
색인 저장소(`docmill.index.store`)에 저장한다. 파일 해시와 임베더가 그대로인 파일은 다시
색인하지 않는다. 작업 폴더 밖을 가리키는 링크는 읽지 않고 `skipped`에 이유와 함께 남긴다.

결과의 청크 ID는 (작업 폴더 기준 경로, 위치, 본문)으로 정해져 같은 입력이면 같다.
벡터 자체는 결과에 싣지 않고 `vector_hash`(float32 직렬화의 sha256)만 돌려준다.
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from docmill.index.chunks import SUFFIXES, Chunk, ChunkError, document_chunks
from docmill.index.embedders import Embedder, EmbedderError, get_embedder, vector_hash
from docmill.index.store import FileState, IndexStore, StoredChunk, StoreError, store_session
from docmill.runlog import current_run_id, new_run_id

OUTSIDE_LINK = "작업 폴더 밖을 가리키는 링크라서 읽지 않았습니다."
LINKED_FOLDER = "링크 폴더는 따라가지 않습니다."


class IndexingError(Exception):
    """색인 단계 하나가 실패했을 때 발생한다. `step`은 실패한 단계 이름이다."""

    def __init__(self, step: str, message: str) -> None:
        super().__init__(message)
        self.step = step
        self.message = message


@dataclass
class Scan:
    """작업 폴더를 훑은 결과: 색인할 파일(상대 경로 → 실제 경로)과 건너뛴 항목."""

    files: dict[str, Path] = field(default_factory=dict)
    skipped: list[dict[str, str]] = field(default_factory=list)


def _inside(path: Path, root: Path) -> bool:
    return path == root or path.is_relative_to(root)


def _wanted(name: str) -> bool:
    lower = name.lower()
    return lower.endswith(SUFFIXES) and not name.startswith((".", "~$"))


def scan_workspace(root: Path) -> Scan:
    """작업 폴더의 색인 대상 문서를 경로 순서로 찾는다. root는 resolve된 폴더다.

    숨김 폴더(`.docmill` 등)는 보지 않는다. 링크는 대상이 작업 폴더 안일 때만 읽고,
    밖을 가리키면 `skipped`에 남긴다. 폴더 링크는 따라가지 않는다.
    """
    scan = Scan()
    for current, dirs, names in os.walk(root, followlinks=False):
        folder = Path(current)
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        for name in list(dirs):
            if (folder / name).is_symlink():
                dirs.remove(name)
                rel = (folder / name).relative_to(root).as_posix()
                scan.skipped.append({"path": rel, "reason": LINKED_FOLDER})
        for name in sorted(n for n in names if _wanted(n)):
            path = folder / name
            rel = path.relative_to(root).as_posix()
            target = path.resolve()
            if path.is_symlink() and not _inside(target, root):
                scan.skipped.append({"path": rel, "reason": OUTSIDE_LINK})
            elif target.is_file():
                scan.files[rel] = target
    scan.skipped.sort(key=lambda s: s["path"])
    return scan


def chunk_id(path: str, location: dict[str, Any], text: str) -> str:
    """청크 ID: 상대 경로·위치·본문의 sha256 앞 32자."""
    key = json.dumps([path, location, text], ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:32]


def _embed(embedder: Embedder, chunks: list[Chunk]) -> list[list[float]]:
    try:
        vectors = embedder.embed([c.text for c in chunks])
    except EmbedderError as exc:
        raise IndexingError("embed", str(exc)) from exc
    if len(vectors) != len(chunks):
        raise IndexingError("embed", "임베더가 돌려준 벡터 수가 청크 수와 다릅니다.")
    return vectors


def _stored_chunks(
    rel: str, file_hash: str, chunks: list[Chunk], vectors: list[list[float]]
) -> list[StoredChunk]:
    return [
        StoredChunk(
            id=chunk_id(rel, c.location, c.text),
            path=rel,
            ordinal=n,
            location=c.location,
            file_hash=file_hash,
            text=c.text,
            vector=v,
        )
        for n, (c, v) in enumerate(zip(chunks, vectors, strict=True))
    ]


@dataclass
class Outcome:
    """한 번 색인한 결과 목록."""

    reindexed: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    skipped: list[dict[str, str]] = field(default_factory=list)


def _read_snapshot(root: Path, path: Path) -> bytes:
    """작업 폴더 안의 실제 파일 바이트를 한 번 읽는다 (발견 뒤 링크로 바뀐 경로는 거절).

    마지막 요소가 링크면 열지 않고(O_NOFOLLOW), 연 핸들과 읽은 뒤 다시 푼 경로가
    같은 파일이며 작업 폴더 안인지 확인한다.
    """
    real = path.resolve()
    if not _inside(real, root):
        raise OSError(OUTSIDE_LINK)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(real, flags)
    with os.fdopen(fd, "rb") as handle:
        opened = os.fstat(handle.fileno())
        data = handle.read()
    again = path.resolve()
    if not _inside(again, root) or not os.path.samestat(opened, again.stat()):
        raise OSError(OUTSIDE_LINK)
    return data


def _index_file(
    store: IndexStore,
    workspace: str,
    rel: str,
    path: Path,
    data: bytes,
    embedder: Embedder,
) -> None:
    file_hash = hashlib.sha256(data).hexdigest()
    chunks = document_chunks(path, data)
    vectors = _embed(embedder, chunks)
    store.replace_file(
        workspace,
        rel,
        FileState(file_hash, embedder.name),
        _stored_chunks(rel, file_hash, chunks, vectors),
    )


def sync_index(store: IndexStore, root: Path, embedder: Embedder) -> Outcome:
    """작업 폴더와 저장소를 맞춘다: 바뀐 파일만 다시 색인하고 사라진 파일은 지운다."""
    workspace = str(root)
    scan = scan_workspace(root)
    outcome = Outcome(skipped=list(scan.skipped))
    previous = store.files(workspace)
    kept: set[str] = set()
    for rel, path in scan.files.items():
        try:
            data = _read_snapshot(root, path)
            state = FileState(hashlib.sha256(data).hexdigest(), embedder.name)
            if previous.get(rel) == state:
                kept.add(rel)
                continue
            _index_file(store, workspace, rel, path, data, embedder)
        except (ChunkError, OSError) as exc:
            outcome.skipped.append({"path": rel, "reason": str(exc)})
            continue
        kept.add(rel)
        outcome.reindexed.append(rel)
    for rel in sorted(set(previous) - kept):
        store.remove_file(workspace, rel)
        if rel not in scan.files:
            outcome.removed.append(rel)
    outcome.skipped.sort(key=lambda s: s["path"])
    return outcome


def _item(chunk: StoredChunk) -> dict[str, Any]:
    return {
        "id": chunk.id,
        "path": chunk.path,
        "location": chunk.location,
        "hash": chunk.file_hash,
        "vector_hash": vector_hash(chunk.vector),
    }


def build_index(workspace: Path) -> dict[str, Any]:
    """작업 폴더를 색인하고 결과(파일·청크 수, 다시 색인한 파일, 건너뛴 파일, 청크)를 만든다."""
    if not workspace.is_dir():
        raise IndexingError("workspace", f"작업 폴더를 찾을 수 없습니다: {workspace}")
    root = workspace.resolve()
    try:
        embedder = get_embedder()
    except EmbedderError as exc:
        raise IndexingError("embedder", str(exc)) from exc
    try:
        with store_session() as store:
            outcome = sync_index(store, root, embedder)
            chunks = store.chunks(str(root))
            files = len(store.files(str(root)))
    except StoreError as exc:
        raise IndexingError("store", str(exc)) from exc
    return {
        "files": files,
        "chunks": len(chunks),
        "reindexed": outcome.reindexed,
        "removed": outcome.removed,
        "skipped": outcome.skipped,
        "embedder": embedder.name,
        "items": [_item(c) for c in chunks],
        "summary": (
            f"문서 {files}개·청크 {len(chunks)}개 색인 "
            f"(새로 색인 {len(outcome.reindexed)}개, 건너뜀 {len(outcome.skipped)}개)"
        ),
    }


def index_workspace(workspace: str) -> str:
    """작업 폴더의 xlsx·pptx·docx·hwp·hwpx 본문을 청크로 나눠 임베딩과 함께 색인한다.

    청크는 엑셀 행 묶음(위치: sheet·range), PPT 슬라이드(slide), 워드·한글 문단 묶음
    (paragraph·paragraph_end, 0부터)이다. 파일 해시가 그대로면 다시 색인하지 않는다.
    결과 JSON: files(색인된 문서 수)·chunks(청크 수)·reindexed(이번에 색인한 파일)·
    removed(사라져 지운 파일)·skipped(읽지 않은 파일과 이유)·items(청크 id·path·location·
    hash·vector_hash). 작업 폴더 밖을 가리키는 링크는 읽지 않는다.
    실패하면 error와 실패한 단계(step)를 담는다.
    """
    run_id = current_run_id() or new_run_id()
    try:
        result = build_index(Path(workspace))
    except IndexingError as exc:
        result = {"error": exc.message, "step": exc.step}
    except Exception as exc:  # indexing failures must not kill the server
        result = {"error": f"{type(exc).__name__}: {exc}", "step": "unexpected"}
    result["run_id"] = run_id
    return json.dumps(result, ensure_ascii=False)


def __getattr__(name: str) -> Any:
    """`search_docs`를 이 모듈에서도 부를 수 있게 한다 (순환 import를 피하려 늦게 불러온다)."""
    if name == "search_docs":
        from docmill.tools.search_docs import search_docs

        return search_docs
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
