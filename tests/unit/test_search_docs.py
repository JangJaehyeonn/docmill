import json
from pathlib import Path
from typing import Any

import pytest

from docmill.index.embedders import HashEmbedder
from docmill.index.store import FileState, StoredChunk
from docmill.tools.search import index_workspace
from docmill.tools.search_docs import (
    NEED_INDEX,
    _cosine,
    _excerpt,
    _in_folders,
    bm25_scores,
    is_current,
    rank_chunks,
    rrf_fuse,
    search_docs,
    tokenize,
)
from tests.unit.test_index_workspace import make_docx


@pytest.fixture()
def ws(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("DOCMILL_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("DOCMILL_EMBEDDER", "hash")
    root = tmp_path / "ws"
    (root / "a").mkdir(parents=True)
    make_docx(root / "a" / "x.docx", ["연차는 15일까지 쓸 수 있다.", "병가는 소견서가 필요하다."])
    make_docx(root / "y.docx", ["회식은 금요일에 한다."])
    return root


def _search(ws: Path, query: str, **extra: Any) -> dict[str, Any]:
    return dict(json.loads(search_docs(query, str(ws), **extra)))


def test_unindexed_asks_for_index(ws: Path) -> None:
    res = _search(ws, "연차")
    assert res["results"] == [] and res["message"] == NEED_INDEX


def test_search_and_folders(ws: Path) -> None:
    index_workspace(str(ws))
    first = _search(ws, "연차 15일")
    assert first["results"][0]["path"] == "a/x.docx"
    assert first["results"] == _search(ws, "연차 15일")["results"]
    only = _search(ws, "회식", folders=["a"])
    assert only["results"]
    assert all(r["path"].startswith("a/") for r in only["results"])


def test_stale_after_change(ws: Path) -> None:
    index_workspace(str(ws))
    make_docx(ws / "y.docx", ["바뀐 내용"])
    assert _search(ws, "회식")["message"] == NEED_INDEX
    index_workspace(str(ws))
    (ws / "y.docx").unlink()
    assert _search(ws, "회식")["message"] == NEED_INDEX


def test_unparsable_file_does_not_block_search(ws: Path) -> None:
    (ws / "broken.xlsx").write_bytes(b"not a zip")
    index_workspace(str(ws))
    assert _search(ws, "회식")["results"]
    make_docx(ws / "new.docx", ["새 문서"])
    assert _search(ws, "회식")["message"] == NEED_INDEX


def test_errors(ws: Path, tmp_path: Path) -> None:
    assert _search(tmp_path / "none", "q")["step"] == "workspace"
    assert _search(ws, " ")["step"] == "query"
    assert _search(ws, "q", top_k=0)["step"] == "top_k"


def test_helpers() -> None:
    assert "a-1023" in tokenize("A-1023")
    assert bm25_scores(["a"], []) == []
    assert bm25_scores(["zz"], [["a"]]) == [0.0]
    assert bm25_scores(["a"], [["a"], ["b"]])[0] > 0
    assert _cosine([1.0], [1.0, 2.0]) == -1.0
    assert _cosine([0.0], [1.0]) == 0.0
    fused = rrf_fuse([{0: 1}, {0: 1, 1: 2}])
    assert fused[0] > fused[1]
    assert _in_folders("a/b.docx", []) and _in_folders("a/b.docx", ["a/"])
    assert not _in_folders("ab/c.docx", ["a"])
    long = "가" * 600 + " target " + "나" * 600
    assert "target" in _excerpt(long, ["target"]) and _excerpt("짧다", []) == "짧다"
    assert _excerpt(long, [])[-1] == "…"


def test_rank_chunks_and_is_current_edge_cases(tmp_path: Path) -> None:
    emb = HashEmbedder()
    assert rank_chunks("q", [], emb, 3) == []
    assert not is_current(tmp_path, emb, {})
    chunk = StoredChunk("i", "p", 0, {}, "h", "text", emb.embed(["text"])[0])
    assert rank_chunks("text", [chunk], emb, 3)[0][0] is chunk
    assert not is_current(tmp_path, emb, {"gone.docx": FileState("h", "hash")})
