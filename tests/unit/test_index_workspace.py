import json
import shutil
import sqlite3
import zipfile
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

import pytest

from docmill.index import chunks as chunks_module
from docmill.index.chunks import ChunkError, document_chunks, paragraph_groups
from docmill.index.embedders import (
    EmbedderError,
    HashEmbedder,
    OllamaEmbedder,
    _parse_embeddings,
    deserialize,
    get_embedder,
    serialize,
    vector_hash,
)
from docmill.index.store import PostgresStore, SqliteStore, StoreError, load_sqlite_vec, open_store
from docmill.tools.search import OUTSIDE_LINK, chunk_id, index_workspace, scan_workspace

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def make_docx(path: Path, paragraphs: list[str]) -> Path:
    body = "".join(f"<w:p><w:r><w:t>{escape(t)}</w:t></w:r></w:p>" for t in paragraphs)
    doc = f'<?xml version="1.0"?><w:document xmlns:w="{_W}"><w:body>{body}</w:body></w:document>'
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc)
    return path


@pytest.fixture()
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("DOCMILL_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("DOCMILL_EMBEDDER", "hash")
    monkeypatch.delenv("DOCMILL_DATABASE_URL", raising=False)
    ws = tmp_path / "ws"
    ws.mkdir()
    for name in ("sales_q3.xlsx", "company_intro.pptx", "meeting_1111.docx"):
        shutil.copy(FIXTURES / name, ws / name)
    return ws


def run(ws: Path) -> dict[str, Any]:
    result: dict[str, Any] = json.loads(index_workspace(str(ws)))
    assert "error" not in result, result
    return result


# ── 청크 ────────────────────────────────────────────────────────────────


def test_xlsx_chunks_are_row_groups_with_sheet_and_range() -> None:
    data = (FIXTURES / "sales_q3.xlsx").read_bytes()
    found = document_chunks(FIXTURES / "sales_q3.xlsx", data)
    assert found
    for chunk in found:
        assert chunk.location["sheet"]
        assert ":" in chunk.location["range"]
    assert found == document_chunks(FIXTURES / "sales_q3.xlsx", data)


def test_xlsx_rows_split_by_chunk_size(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(chunks_module, "XLSX_ROWS_PER_CHUNK", 2)
    data = (FIXTURES / "sales_q3.xlsx").read_bytes()
    found = document_chunks(FIXTURES / "sales_q3.xlsx", data)
    assert len(found) > 1
    first = found[0]
    # header labels are repeated into each row group
    assert ": " in first.text


def test_pptx_chunk_per_slide() -> None:
    path = FIXTURES / "company_intro.pptx"
    found = document_chunks(path, path.read_bytes())
    slides = [c.location["slide"] for c in found]
    assert slides == sorted(set(slides))
    assert slides[0] >= 1


def test_docx_paragraph_groups_have_numbers(tmp_path: Path) -> None:
    path = make_docx(tmp_path / "a.docx", ["첫 문단", "", "둘째", "셋째"])
    found = document_chunks(path, path.read_bytes())
    assert found[0].location == {"paragraph": 0, "paragraph_end": 3}
    assert found[0].text == "첫 문단\n둘째\n셋째"


def test_paragraph_groups_respect_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(chunks_module, "PARAGRAPHS_PER_CHUNK", 2)
    assert paragraph_groups(["a", "b", "", "c", "d", "e"]) == [(0, 1), (3, 4), (5, 5)]
    monkeypatch.setattr(chunks_module, "CHUNK_CHARS", 3)
    assert paragraph_groups(["ab", "cd"]) == [(0, 0), (1, 1)]
    assert paragraph_groups(["", " "]) == []


def test_broken_file_raises_chunk_error(tmp_path: Path) -> None:
    path = tmp_path / "bad.pptx"
    path.write_bytes(b"not a zip")
    with pytest.raises(ChunkError):
        document_chunks(path, path.read_bytes())


def test_hwp_chunks_carry_editor_target(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(chunks_module, "read_hwp_lines", lambda p: ["제목", "본문"])
    monkeypatch.setattr(
        chunks_module,
        "hwp_targets",
        lambda p, lines: [{"section": 0, "paragraph": 0, "length": 2}, None],
    )
    path = tmp_path / "a.hwp"
    path.write_bytes(b"x")
    (chunk,) = document_chunks(path, b"x")
    assert chunk.location == {
        "paragraph": 0,
        "paragraph_end": 1,
        "hwp": {"section": 0, "paragraph": 0, "length": 2},
    }


# ── 임베더 ──────────────────────────────────────────────────────────────


def test_hash_embedder_is_deterministic_and_normalized() -> None:
    a, b, empty = HashEmbedder().embed(["연차 15일", "연차 15일", ""])
    assert a == b
    assert abs(sum(v * v for v in a) - 1.0) < 1e-9
    assert not any(empty)


def test_get_embedder_choices(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DOCMILL_EMBEDDER", raising=False)
    monkeypatch.delenv("DOCMILL_OLLAMA_URL", raising=False)
    default = get_embedder()
    assert isinstance(default, OllamaEmbedder)
    assert default.name == "ollama:bge-m3"
    assert default.url == "http://127.0.0.1:11434"
    assert get_embedder("hash").name == "hash"
    with pytest.raises(EmbedderError):
        get_embedder("openai:x")


def test_ollama_unreachable_reports_address() -> None:
    embedder = OllamaEmbedder("bge-m3", url="http://127.0.0.1:9", timeout=2)
    with pytest.raises(EmbedderError, match=r"127\.0\.0\.1:9"):
        embedder.embed(["글"])


def test_parse_embeddings_checks_shape() -> None:
    assert _parse_embeddings({"embeddings": [[1, 2]]}, 1, "u") == [[1.0, 2.0]]
    with pytest.raises(EmbedderError):
        _parse_embeddings({"embeddings": []}, 1, "u")
    with pytest.raises(EmbedderError):
        _parse_embeddings({"embeddings": [[]]}, 1, "u")


def test_serialize_roundtrip_and_hash() -> None:
    vec = [0.5, -0.25, 1.0]
    assert deserialize(serialize(vec)) == vec
    assert vector_hash(vec) == vector_hash([0.5, -0.25, 1.0])


# ── 저장소 ──────────────────────────────────────────────────────────────


def test_open_store_selects_by_url(tmp_path: Path) -> None:
    store = open_store("", home=tmp_path)
    assert isinstance(store, SqliteStore)
    store.close()
    assert (tmp_path / "index.db").is_file()
    other = open_store(f"sqlite:///{tmp_path / 'x.db'}")
    other.close()
    assert (tmp_path / "x.db").is_file()
    with pytest.raises(StoreError):
        open_store("mysql://localhost/db")


def test_postgres_url_uses_postgres_store(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str] = []

    def fake_init(self: PostgresStore, url: str) -> None:
        seen.append(url)

    monkeypatch.setattr(PostgresStore, "__init__", fake_init)
    assert isinstance(open_store("postgresql://u@h/db"), PostgresStore)
    assert isinstance(open_store("postgres://u@h/db"), PostgresStore)
    assert seen == ["postgresql://u@h/db", "postgres://u@h/db"]


def test_sqlite_vec_extension_loads() -> None:
    con = sqlite3.connect(":memory:")
    assert load_sqlite_vec(con)
    (version,) = con.execute("select vec_version()").fetchone()
    assert version


# ── 도구 ────────────────────────────────────────────────────────────────


def test_index_three_files(env: Path) -> None:
    res = run(env)
    assert res["files"] == 3
    assert res["chunks"] == len(res["items"]) > 0
    assert sorted(res["reindexed"]) == [
        "company_intro.pptx",
        "meeting_1111.docx",
        "sales_q3.xlsx",
    ]
    for item in res["items"]:
        assert item["path"] and item["location"] and item["hash"] and item["vector_hash"]
        assert "vector" not in item


def test_second_run_reindexes_nothing(env: Path) -> None:
    first = run(env)
    second = run(env)
    assert second["reindexed"] == []
    assert second["items"] == first["items"]


def test_only_changed_file_is_reindexed_and_removed_files_dropped(env: Path) -> None:
    run(env)
    make_docx(env / "meeting_1111.docx", ["바뀐 문단"])
    (env / "company_intro.pptx").unlink()
    res = run(env)
    assert res["reindexed"] == ["meeting_1111.docx"]
    assert res["removed"] == ["company_intro.pptx"]
    assert res["files"] == 2
    assert {i["path"] for i in res["items"]} == {"meeting_1111.docx", "sales_q3.xlsx"}


def test_embedder_change_reindexes(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    run(env)

    class Other(HashEmbedder):
        @property
        def name(self) -> str:
            return "other"

    monkeypatch.setattr("docmill.tools.search.get_embedder", lambda: Other())
    assert len(run(env)["reindexed"]) == 3


def test_fresh_indexes_give_same_ids_and_vectors(
    env: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = run(env)
    monkeypatch.setenv("DOCMILL_HOME", str(tmp_path / "home2"))
    second = run(env)
    assert first["items"] == second["items"]


def test_outside_symlink_is_skipped(env: Path, tmp_path: Path) -> None:
    outside = make_docx(tmp_path / "outside.docx", ["비밀"])
    (env / "link.docx").symlink_to(outside)
    (env / "inner.docx").symlink_to(env / "meeting_1111.docx")
    (env / "folder").symlink_to(tmp_path, target_is_directory=True)
    res = run(env)
    skipped = {s["path"]: s["reason"] for s in res["skipped"]}
    assert skipped["link.docx"] == OUTSIDE_LINK
    assert "folder" in skipped
    assert "link.docx" not in {i["path"] for i in res["items"]}
    assert res["files"] == 4  # inner.docx points inside the workspace


def test_scan_ignores_hidden_and_lock_files(env: Path) -> None:
    (env / ".docmill").mkdir()
    make_docx(env / ".docmill" / "trash.docx", ["x"])
    make_docx(env / "~$lock.docx", ["x"])
    (env / "notes.txt").write_text("x", encoding="utf-8")
    sub = env / "sub"
    sub.mkdir()
    make_docx(sub / "b.docx", ["하위"])
    scan = scan_workspace(env.resolve())
    assert list(scan.files) == [
        "company_intro.pptx",
        "meeting_1111.docx",
        "sales_q3.xlsx",
        "sub/b.docx",
    ]


def test_unreadable_file_is_skipped_with_reason(env: Path) -> None:
    (env / "broken.xlsx").write_bytes(b"not a zip")
    res = run(env)
    assert [s["path"] for s in res["skipped"]] == ["broken.xlsx"]
    assert res["skipped"][0]["reason"]
    assert res["files"] == 3


def test_missing_workspace_returns_error(tmp_path: Path) -> None:
    res = json.loads(index_workspace(str(tmp_path / "nope")))
    assert res["step"] == "workspace"
    assert res["run_id"]


def test_unknown_embedder_returns_error(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DOCMILL_EMBEDDER", "nope")
    res = json.loads(index_workspace(str(env)))
    assert res["step"] == "embedder"


def test_embed_failure_returns_error(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DOCMILL_EMBEDDER", "ollama:bge-m3")
    monkeypatch.setenv("DOCMILL_OLLAMA_URL", "http://127.0.0.1:9")
    res = json.loads(index_workspace(str(env)))
    assert res["step"] == "embed"
    assert "127.0.0.1:9" in res["error"]


def test_chunk_id_depends_on_path_location_text() -> None:
    base = chunk_id("a.docx", {"paragraph": 0}, "x")
    assert base == chunk_id("a.docx", {"paragraph": 0}, "x")
    assert base != chunk_id("b.docx", {"paragraph": 0}, "x")
    assert base != chunk_id("a.docx", {"paragraph": 1}, "x")
    assert base != chunk_id("a.docx", {"paragraph": 0}, "y")


def test_pgvector_text_roundtrip() -> None:
    from docmill.index.store import _parse_pg_vector, _pg_vector

    assert _pg_vector([1.0, -0.5]) == "[1.0,-0.5]"
    assert _parse_pg_vector("[1,-0.5]") == [1.0, -0.5]
    assert _parse_pg_vector("[]") == []
