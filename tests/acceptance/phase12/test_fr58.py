"""FR-58 작업 폴더 문서 색인 (index_workspace) 인수 테스트 (초안).

필요한 샘플: tests/fixtures/ 의 sales_q3.xlsx, company_intro.pptx, meeting_1111.docx (있음).
가정 (구현 방법이 정해지면 맞춰 고친다):
- 결과 JSON: files(int)·chunks(int)·reindexed(색인한 파일 경로 목록)·skipped([{path, reason}])
  ·items([{id, path, location, hash, vector_hash}]) (청크 목록. 벡터 자체는 AI에 넘기지 않고
  `vector_hash`(벡터를 정해진 방식으로 직렬화한 sha256)만 돌려준다).
- 임베더는 DOCMILL_EMBEDDER=hash (아래 호출 도우미가 넣는다).
"""

# ruff: noqa: E501

from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"


def make_docx(path: Path, paragraphs: list[str]) -> Path:
    """문단만 있는 최소 docx를 만든다."""
    body = "".join(f"<w:p><w:r><w:t>{escape(t)}</w:t></w:r></w:p>" for t in paragraphs)
    ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    doc = f'<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="{ns}"><w:body>{body}</w:body></w:document>'
    types = (
        '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>'
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>'
    )
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", types)
        z.writestr("_rels/.rels", rels)
        z.writestr("word/document.xml", doc)
    return path


async def _session(home: Path, calls: list[tuple[str, dict[str, Any]]]) -> list[dict[str, Any]]:
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "docmill.cli", "mcp"],
        env={**os.environ, "DOCMILL_HOME": str(home), "DOCMILL_EMBEDDER": "hash"},
        cwd=str(home),
    )
    out = []
    async with stdio_client(params) as (r, w), ClientSession(r, w) as s:
        await s.initialize()
        for name, args in calls:
            res = await s.call_tool(name, args)
            out.append(dict(json.loads("".join(getattr(c, "text", "") for c in res.content))))
    return out


def call(home: Path, name: str, args: dict[str, Any]) -> dict[str, Any]:
    home.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(
            asyncio.run, asyncio.wait_for(_session(home, [(name, args)]), 300)
        ).result()[0]


def _ws(tmp_path: Path) -> Path:
    ws = tmp_path / "ws"
    ws.mkdir()
    for n in ("sales_q3.xlsx", "company_intro.pptx", "meeting_1111.docx"):
        shutil.copy(FIXTURES / n, ws / n)
    return ws


def _index(home: Path, ws: Path) -> dict[str, Any]:
    res = call(home, "index_workspace", {"workspace": str(ws)})
    assert "error" not in res, res
    return res


def _names(paths: list[Any]) -> set[str]:
    return {Path(p["path"] if isinstance(p, dict) else p).name for p in paths}


@pytest.mark.fr("FR-58")
def test_index_three_files_with_path_and_location(tmp_path: Path) -> None:
    res = _index(tmp_path / "home", _ws(tmp_path))
    assert res["files"] == 3
    assert res["chunks"] > 0
    assert res["items"], "청크 목록이 있어야 한다"
    for item in res["items"]:
        assert item["path"], item
        assert item["location"], item


@pytest.mark.fr("FR-58")
def test_second_run_reindexes_nothing(tmp_path: Path) -> None:
    home, ws = tmp_path / "home", _ws(tmp_path)
    _index(home, ws)
    assert not _index(home, ws)["reindexed"]


@pytest.mark.fr("FR-58")
def test_only_changed_file_is_reindexed(tmp_path: Path) -> None:
    home, ws = tmp_path / "home", _ws(tmp_path)
    _index(home, ws)
    make_docx(ws / "meeting_1111.docx", ["바뀐 회의록 첫 문단", "바뀐 둘째 문단"])
    res = _index(home, ws)
    assert _names(res["reindexed"]) == {"meeting_1111.docx"}


@pytest.mark.fr("FR-58")
def test_hash_embedder_is_deterministic(tmp_path: Path) -> None:
    ws = _ws(tmp_path)
    first = _index(tmp_path / "home1", ws)
    second = _index(tmp_path / "home2", ws)

    def key(r: dict[str, Any]) -> list[tuple[str, str]]:
        return sorted((i["id"], str(i["vector_hash"])) for i in r["items"])

    assert key(first) == key(second)
    assert all("vector" not in i for i in first["items"]), "벡터 자체를 결과에 싣지 않는다"


@pytest.mark.fr("FR-58")
def test_symlink_outside_workspace_is_skipped_with_reason(tmp_path: Path) -> None:
    ws = _ws(tmp_path)
    outside = make_docx(tmp_path / "outside.docx", ["밖에 있는 비밀 문단"])
    (ws / "link.docx").symlink_to(outside)
    res = _index(tmp_path / "home", ws)
    skipped = {Path(s["path"]).name: s for s in res["skipped"]}
    assert "link.docx" in skipped and skipped["link.docx"]["reason"], res["skipped"]
    assert "outside.docx" not in {Path(i["path"]).name for i in res["items"]}
    assert res["files"] == 3
