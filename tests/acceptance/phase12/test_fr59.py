"""FR-59 근거 검색 (search_docs) 인수 테스트 (초안).

필요한 샘플: tests/fixtures/company_intro.pptx (주간 보고 pptx 대용, 이름만 바꿔 3개로 복사).
휴가 규정 docx·제품 목록 xlsx는 테스트가 최소 OOXML로 만든다.
가정 (구현 방법이 정해지면 맞춰 고친다):
- search_docs 결과: results([{excerpt, path, location, score}]) 점수 내림차순.
  location은 FR-47 출처 형식 ({"paragraph": n} / {"range": "A5:D5"} / {"slide": n}).
- 색인이 없으면 `error`나 `message`에 `index_workspace`가 들어가고 results는 비어 있다.
- 같은 MCP 세션에서 index_workspace(workspace) 후 search_docs를 부른다. 임베더는 hash.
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
_CT = "http://schemas.openxmlformats.org/package/2006/content-types"
_REL = "http://schemas.openxmlformats.org/package/2006/relationships"
_OD = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


def _package(path: Path, parts: dict[str, str], main: str, main_type: str) -> None:
    types = (
        f'<?xml version="1.0" encoding="UTF-8"?><Types xmlns="{_CT}">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        f'<Override PartName="/{main}" ContentType="{main_type}"/></Types>'
    )
    rels = (
        f'<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="{_REL}">'
        f'<Relationship Id="rId1" Type="{_OD}/officeDocument" Target="{main}"/></Relationships>'
    )
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", types)
        z.writestr("_rels/.rels", rels)
        for name, body in parts.items():
            z.writestr(name, body)


def make_docx(path: Path, paragraphs: list[str]) -> Path:
    body = "".join(f"<w:p><w:r><w:t>{escape(t)}</w:t></w:r></w:p>" for t in paragraphs)
    ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    doc = f'<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="{ns}"><w:body>{body}</w:body></w:document>'
    _package(
        path,
        {"word/document.xml": doc},
        "word/document.xml",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml",
    )
    return path


def make_xlsx(path: Path, rows: list[list[Any]]) -> Path:
    def col(n: int) -> str:
        return chr(64 + n)  # 열은 26개 이하만 쓴다

    xml_rows = []
    for r, row in enumerate(rows, start=1):
        cells = []
        for c, v in enumerate(row, start=1):
            ref = f"{col(c)}{r}"
            if isinstance(v, (int, float)):
                cells.append(f'<c r="{ref}"><v>{v}</v></c>')
            else:
                cells.append(f'<c r="{ref}" t="inlineStr"><is><t>{escape(str(v))}</t></is></c>')
        xml_rows.append(f'<row r="{r}">{"".join(cells)}</row>')
    ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    sheet = f'<?xml version="1.0" encoding="UTF-8"?><worksheet xmlns="{ns}"><sheetData>{"".join(xml_rows)}</sheetData></worksheet>'
    wb = (
        f'<?xml version="1.0" encoding="UTF-8"?><workbook xmlns="{ns}" xmlns:r="{_OD}">'
        '<sheets><sheet name="Sheet1" sheetId="1" r:id="rId1"/></sheets></workbook>'
    )
    wrels = (
        f'<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="{_REL}">'
        f'<Relationship Id="rId1" Type="{_OD}/worksheet" Target="worksheets/sheet1.xml"/></Relationships>'
    )
    _package(
        path,
        {
            "xl/workbook.xml": wb,
            "xl/_rels/workbook.xml.rels": wrels,
            "xl/worksheets/sheet1.xml": sheet,
        },
        "xl/workbook.xml",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml",
    )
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


def call_many(home: Path, calls: list[tuple[str, dict[str, Any]]]) -> list[dict[str, Any]]:
    home.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, asyncio.wait_for(_session(home, calls), 300)).result()


def _ws(tmp_path: Path) -> Path:
    ws = tmp_path / "ws"
    (ws / "인사").mkdir(parents=True)
    (ws / "영업").mkdir()
    make_docx(
        ws / "인사" / "휴가규정.docx",
        [
            "휴가 규정",
            "제1조 이 규정은 임직원의 휴가 사용에 관한 사항을 정한다.",
            "제2조 연차는 1년에 최대 15일까지 쓸 수 있으며 미사용 연차는 다음 해로 이월되지 않는다.",
            "제3조 병가는 의사 소견서를 제출해야 한다.",
        ],
    )
    for i in (1, 2, 3):
        shutil.copy(FIXTURES / "company_intro.pptx", ws / "영업" / f"주간보고_{i}.pptx")
    make_xlsx(
        ws / "영업" / "제품목록.xlsx",
        [
            ["제품코드", "제품명", "재고"],
            ["A-1021", "볼트", 10],
            ["A-1023", "너트", 77],
            ["A-1024", "와셔", 5],
        ],
    )
    return ws


def _search(tmp_path: Path, query: str, ws: Path, **extra: Any) -> list[dict[str, Any]]:
    res = call_many(
        tmp_path / "home",
        [
            ("index_workspace", {"workspace": str(ws)}),
            ("search_docs", {"query": query, "workspace": str(ws), **extra}),
        ],
    )[1]
    assert "error" not in res, res
    return list(res["results"])


@pytest.mark.fr("FR-59")
def test_leave_question_top_hit_is_policy_paragraph(tmp_path: Path) -> None:
    top = _search(tmp_path, "연차는 며칠까지 쓸 수 있나", _ws(tmp_path))[0]
    assert top["path"].endswith("휴가규정.docx"), top
    assert "15일" in top["excerpt"]
    assert "paragraph" in json.dumps(top["location"]), top["location"]


@pytest.mark.fr("FR-59")
def test_product_code_matches_excel_row_first(tmp_path: Path) -> None:
    top = _search(tmp_path, "A-1023", _ws(tmp_path))[0]
    assert top["path"].endswith("제품목록.xlsx"), top
    assert "A-1023" in top["excerpt"]


@pytest.mark.fr("FR-59")
def test_same_query_same_order_and_scores(tmp_path: Path) -> None:
    ws = _ws(tmp_path)

    def key() -> list[tuple[str, str, Any]]:
        res = _search(tmp_path, "연차는 며칠까지 쓸 수 있나", ws)
        return [(r["path"], json.dumps(r["location"]), r["score"]) for r in res]

    assert key() == key()


@pytest.mark.fr("FR-59")
def test_folders_filter_limits_results(tmp_path: Path) -> None:
    results = _search(tmp_path, "보고 제품 휴가", _ws(tmp_path), folders=["인사"])
    assert results
    assert all("인사" in Path(r["path"]).parts for r in results), results


@pytest.mark.fr("FR-59")
def test_unindexed_workspace_asks_to_index_first(tmp_path: Path) -> None:
    ws = _ws(tmp_path)
    res = call_many(tmp_path / "home", [("search_docs", {"query": "연차", "workspace": str(ws)})])[
        0
    ]
    assert not res.get("results")
    assert "index_workspace" in json.dumps(res, ensure_ascii=False)
