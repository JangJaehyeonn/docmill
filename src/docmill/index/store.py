"""청크와 임베딩을 저장하는 색인 저장소 (FR-58).

기본은 `DOCMILL_HOME/index.db` SQLite이며 벡터는 sqlite-vec 형식(float32 리틀 엔디언)으로
저장하고 sqlite-vec 확장을 불러 둔다 (검색 쪽 거리 함수용).
`DOCMILL_DATABASE_URL`이 `postgres://`·`postgresql://` 주소면 PostgreSQL+pgvector를 쓴다
(`docmill[postgres]` 설치 필요). 두 저장소는 같은 표 구조와 같은 순서를 쓴다.
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from docmill.index.embedders import deserialize, serialize
from docmill.runlog import get_home

INDEX_DB = "index.db"
_POSTGRES_PREFIXES = ("postgres://", "postgresql://")
_SQLITE_PREFIX = "sqlite:///"

logger = logging.getLogger(__name__)


class StoreError(Exception):
    """저장소를 열거나 쓰지 못했을 때의 이유를 담는다."""


@dataclass(frozen=True)
class StoredChunk:
    """저장된 청크 하나."""

    id: str
    path: str
    ordinal: int
    location: dict[str, Any]
    file_hash: str
    text: str
    vector: list[float]


@dataclass(frozen=True)
class FileState:
    """색인한 파일의 해시와 그때 쓴 임베더."""

    file_hash: str
    embedder: str


class IndexStore(Protocol):
    """작업 폴더별 파일 상태와 청크를 저장한다. 경로는 작업 폴더 기준 상대 경로다."""

    def files(self, workspace: str) -> dict[str, FileState]:
        """색인된 파일 경로 → 상태."""
        ...

    def replace_file(
        self, workspace: str, path: str, state: FileState, chunks: Sequence[StoredChunk]
    ) -> None:
        """파일 하나의 청크를 통째로 바꾼다."""
        ...

    def remove_file(self, workspace: str, path: str) -> None:
        """파일 하나의 상태와 청크를 지운다."""
        ...

    def chunks(self, workspace: str) -> list[StoredChunk]:
        """작업 폴더의 청크를 경로·순번 순서로 돌려준다."""
        ...

    def close(self) -> None:
        """연결을 닫는다."""
        ...


_TABLES = (
    "CREATE TABLE IF NOT EXISTS index_files ("
    " workspace TEXT NOT NULL, path TEXT NOT NULL, file_hash TEXT NOT NULL,"
    " embedder TEXT NOT NULL, PRIMARY KEY (workspace, path))",
    "CREATE TABLE IF NOT EXISTS index_chunks ("
    " workspace TEXT NOT NULL, path TEXT NOT NULL, ordinal INTEGER NOT NULL,"
    " id TEXT NOT NULL, location TEXT NOT NULL, file_hash TEXT NOT NULL, text TEXT NOT NULL,"
    " embedding {vector} NOT NULL, PRIMARY KEY (workspace, id))",
    "CREATE INDEX IF NOT EXISTS index_chunks_path ON index_chunks (workspace, path, ordinal)",
)
_SELECT_FILES = "SELECT path, file_hash, embedder FROM index_files WHERE workspace = {p}"
_SELECT_CHUNKS = (
    "SELECT id, path, ordinal, location, file_hash, text, {embedding} FROM index_chunks"
    " WHERE workspace = {p} ORDER BY path, ordinal"
)
_DELETE_CHUNKS = "DELETE FROM index_chunks WHERE workspace = {p} AND path = {p}"
_DELETE_FILE = "DELETE FROM index_files WHERE workspace = {p} AND path = {p}"
_INSERT_FILE = (
    "INSERT INTO index_files (workspace, path, file_hash, embedder) VALUES ({p}, {p}, {p}, {p})"
)
_INSERT_CHUNK = (
    "INSERT INTO index_chunks (workspace, path, ordinal, id, location, file_hash, text, embedding)"
    " VALUES ({p}, {p}, {p}, {p}, {p}, {p}, {p}, {vec})"
)


def _location_json(location: dict[str, Any]) -> str:
    return json.dumps(location, ensure_ascii=False, sort_keys=True)


def _chunk_row(workspace: str, chunk: StoredChunk, vector: Any) -> tuple[Any, ...]:
    return (
        workspace,
        chunk.path,
        chunk.ordinal,
        chunk.id,
        _location_json(chunk.location),
        chunk.file_hash,
        chunk.text,
        vector,
    )


def _stored(row: Sequence[Any], vector: list[float]) -> StoredChunk:
    return StoredChunk(
        id=str(row[0]),
        path=str(row[1]),
        ordinal=int(row[2]),
        location=dict(json.loads(str(row[3]))),
        file_hash=str(row[4]),
        text=str(row[5]),
        vector=vector,
    )


def load_sqlite_vec(con: sqlite3.Connection) -> bool:
    """연결에 sqlite-vec 확장을 불러온다. 이 파이썬이 확장을 지원하지 않으면 False."""
    try:
        import sqlite_vec  # type: ignore[import-untyped,unused-ignore]

        con.enable_load_extension(True)
        sqlite_vec.load(con)
        con.enable_load_extension(False)
    except (AttributeError, ImportError, sqlite3.Error) as exc:
        logger.warning("sqlite-vec 확장을 불러오지 못했습니다: %s", exc)
        return False
    return True


class SqliteStore:
    """SQLite(sqlite-vec) 색인 저장소."""

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._con = sqlite3.connect(path)
        self.vec_enabled = load_sqlite_vec(self._con)
        with self._con:
            for sql in _TABLES:
                self._con.execute(sql.format(vector="BLOB"))

    def _q(self, sql: str, **extra: str) -> str:
        return sql.format(p="?", **extra)

    def files(self, workspace: str) -> dict[str, FileState]:
        """색인된 파일 경로 → 상태."""
        rows = self._con.execute(self._q(_SELECT_FILES), (workspace,)).fetchall()
        return {str(r[0]): FileState(str(r[1]), str(r[2])) for r in rows}

    def replace_file(
        self, workspace: str, path: str, state: FileState, chunks: Sequence[StoredChunk]
    ) -> None:
        """파일 하나의 청크를 한 트랜잭션으로 바꾼다."""
        with self._con:
            self._con.execute(self._q(_DELETE_CHUNKS), (workspace, path))
            self._con.execute(self._q(_DELETE_FILE), (workspace, path))
            self._con.execute(
                self._q(_INSERT_FILE), (workspace, path, state.file_hash, state.embedder)
            )
            self._con.executemany(
                self._q(_INSERT_CHUNK, vec="?"),
                [_chunk_row(workspace, c, serialize(c.vector)) for c in chunks],
            )

    def remove_file(self, workspace: str, path: str) -> None:
        """파일 하나의 상태와 청크를 지운다."""
        with self._con:
            self._con.execute(self._q(_DELETE_CHUNKS), (workspace, path))
            self._con.execute(self._q(_DELETE_FILE), (workspace, path))

    def chunks(self, workspace: str) -> list[StoredChunk]:
        """작업 폴더의 청크를 경로·순번 순서로 돌려준다."""
        sql = self._q(_SELECT_CHUNKS, embedding="embedding")
        rows = self._con.execute(sql, (workspace,)).fetchall()
        return [_stored(r, deserialize(bytes(r[6]))) for r in rows]

    def close(self) -> None:
        """연결을 닫는다."""
        self._con.close()


def _pg_vector(vector: Sequence[float]) -> str:
    return "[" + ",".join(repr(float(v)) for v in vector) + "]"


def _parse_pg_vector(text: str) -> list[float]:
    inner = text.strip().strip("[]")
    return [float(v) for v in inner.split(",")] if inner else []


class PostgresStore:
    """PostgreSQL+pgvector 색인 저장소."""

    def __init__(self, url: str) -> None:
        try:
            import psycopg
        except ImportError as exc:
            raise StoreError(
                "PostgreSQL 저장소를 쓰려면 psycopg가 필요합니다 (pip install 'docmill[postgres]')."
            ) from exc
        try:
            self._con = psycopg.connect(url, autocommit=False)
            with self._con.transaction():
                self._con.execute("CREATE EXTENSION IF NOT EXISTS vector")
                for sql in _TABLES:
                    self._con.execute(self._q(sql, vector="vector"))
        except psycopg.Error as exc:
            raise StoreError(f"PostgreSQL에 연결하지 못했습니다: {exc}") from exc

    def _q(self, sql: str, **extra: str) -> Any:
        return sql.format(p="%s", **extra)

    def files(self, workspace: str) -> dict[str, FileState]:
        """색인된 파일 경로 → 상태."""
        with self._con.transaction():
            rows = self._con.execute(self._q(_SELECT_FILES), (workspace,)).fetchall()
        return {str(r[0]): FileState(str(r[1]), str(r[2])) for r in rows}

    def replace_file(
        self, workspace: str, path: str, state: FileState, chunks: Sequence[StoredChunk]
    ) -> None:
        """파일 하나의 청크를 한 트랜잭션으로 바꾼다."""
        with self._con.transaction(), self._con.cursor() as cur:
            cur.execute(self._q(_DELETE_CHUNKS), (workspace, path))
            cur.execute(self._q(_DELETE_FILE), (workspace, path))
            cur.execute(self._q(_INSERT_FILE), (workspace, path, state.file_hash, state.embedder))
            cur.executemany(
                self._q(_INSERT_CHUNK, vec="%s::vector"),
                [_chunk_row(workspace, c, _pg_vector(c.vector)) for c in chunks],
            )

    def remove_file(self, workspace: str, path: str) -> None:
        """파일 하나의 상태와 청크를 지운다."""
        with self._con.transaction():
            self._con.execute(self._q(_DELETE_CHUNKS), (workspace, path))
            self._con.execute(self._q(_DELETE_FILE), (workspace, path))

    def chunks(self, workspace: str) -> list[StoredChunk]:
        """작업 폴더의 청크를 경로·순번 순서로 돌려준다."""
        sql = self._q(_SELECT_CHUNKS, embedding="embedding::text")
        with self._con.transaction():
            rows = self._con.execute(sql, (workspace,)).fetchall()
        return [_stored(r, _parse_pg_vector(str(r[6]))) for r in rows]

    def close(self) -> None:
        """연결을 닫는다."""
        self._con.close()


def open_store(url: str | None = None, home: Path | None = None) -> IndexStore:
    """`DOCMILL_DATABASE_URL`(또는 url)에 맞는 저장소를 연다.

    비어 있으면 `DOCMILL_HOME/index.db`, `sqlite:///<경로>`면 그 SQLite 파일,
    `postgres://`·`postgresql://`면 PostgreSQL+pgvector. 그 밖의 주소는 StoreError.
    """
    value = (url if url is not None else os.environ.get("DOCMILL_DATABASE_URL", "")).strip()
    if not value:
        return SqliteStore(get_home(home) / INDEX_DB)
    if value.startswith(_SQLITE_PREFIX):
        return SqliteStore(Path(value.removeprefix(_SQLITE_PREFIX)))
    if value.startswith(_POSTGRES_PREFIXES):
        return PostgresStore(value)
    raise StoreError("DOCMILL_DATABASE_URL은 postgres:// 또는 sqlite:/// 주소여야 합니다.")


@contextmanager
def store_session(url: str | None = None, home: Path | None = None) -> Iterator[IndexStore]:
    """저장소를 열고 끝나면 닫는다."""
    store = open_store(url, home)
    try:
        yield store
    finally:
        store.close()
