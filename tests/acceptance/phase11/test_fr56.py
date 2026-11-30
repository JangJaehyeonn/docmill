"""FR-56 원본 하나로 보고서·발표자료 함께 갱신 인수 테스트.

필요한 샘플: tests/fixtures/sales_q3.xlsx (있음).
가정: `refresh_links(source=<xlsx>, workspace=<폴더>)` 결과는 `documents`(문서마다 `document`·`changes`·`warnings`).
pptx는 excel_to_report_ppt 결과(+provenance)를 작업 폴더로 복사해 쓴다.
"""

# ruff: noqa: E501

from __future__ import annotations

import os
import shutil
import zipfile
from pathlib import Path

import pytest

from ._support import SALES, call, hwpx_paragraph_texts

_FR = "FR-56"
pytestmark = pytest.mark.skipif(
    _FR not in {x.strip().upper() for x in os.environ.get("DOCMILL_ACTIVE_FRS", "").split(",")},
    reason=f"{_FR}: 아직 구현 전인 요구사항",
)


def _bump(src: Path) -> None:
    """영업1팀 첫 값(C2)을 1200 → 1500으로 바꾼다 (합계 4,050 → 4,350)."""
    tmp = src.with_name("tmp.xlsx")
    with zipfile.ZipFile(src) as zin, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == "xl/worksheets/sheet1.xml":
                text = data.decode("utf-8")
                new = text.replace('<c r="C2" t="n"><v>1200</v>', '<c r="C2" t="n"><v>1500</v>', 1)
                assert new != text
                data = new.encode("utf-8")
            zout.writestr(item, data)
    tmp.replace(src)


def _setup(tmp_path: Path) -> tuple[Path, Path, Path, Path, Path]:
    home = tmp_path / "home"
    home.mkdir()
    ws = tmp_path / "ws"
    ws.mkdir()
    src = ws / "sales.xlsx"
    shutil.copy(SALES, src)
    made = call(
        home,
        "excel_to_report_ppt",
        {
            "input": str(src),
            "group_by": "부서",
            "value": "매출",
            "slides": 5,
            "chart": "bar",
            "verify": False,
        },
    )
    built = Path(made["path"])
    pptx = ws / "report.pptx"
    shutil.copy(built, pptx)
    shutil.copy(
        built.with_name(built.name + ".provenance.json"), ws / "report.pptx.provenance.json"
    )
    hwpx = ws / "report.hwpx"
    res = call(
        home,
        "make_hwpx_report",
        {
            "source": str(src),
            "group_by": "부서",
            "value": "매출",
            "title": "보고",
            "out": str(hwpx),
        },
    )
    assert "error" not in res, res
    return home, ws, src, pptx, hwpx


def _verify(home: Path, doc: Path, src: Path) -> None:
    ver = call(
        home,
        "verify_numbers",
        {"document": str(doc), "source": str(src), "group_by": "부서", "value": "매출"},
    )
    assert "error" not in ver and ver["mismatches"] == [], (doc.name, ver)


@pytest.mark.fr("FR-56")
def test_refresh_hwpx_document(tmp_path: Path) -> None:
    home, _, src, _, hwpx = _setup(tmp_path)
    assert "영업1팀: 4,050" in hwpx_paragraph_texts(hwpx)
    _bump(src)
    res = call(home, "refresh_links", {"document": str(hwpx)})
    assert "error" not in res, res
    assert res["changes"], res
    texts = hwpx_paragraph_texts(hwpx)
    assert "영업1팀: 4,350" in texts and "영업1팀: 4,050" not in texts, texts
    _verify(home, hwpx, src)


@pytest.mark.fr("FR-56")
def test_refresh_by_source_updates_all_documents(tmp_path: Path) -> None:
    home, ws, src, pptx, hwpx = _setup(tmp_path)
    _bump(src)
    res = call(home, "refresh_links", {"source": str(src), "workspace": str(ws)})
    assert "error" not in res, res
    docs = {Path(d["document"]).name: d for d in res["documents"]}
    assert set(docs) == {"report.pptx", "report.hwpx"}, docs
    assert all(d["changes"] for d in docs.values()), docs
    _verify(home, pptx, src)
    _verify(home, hwpx, src)


@pytest.mark.fr("FR-56")
def test_unchanged_source_leaves_files_untouched(tmp_path: Path) -> None:
    home, ws, src, pptx, hwpx = _setup(tmp_path)
    before = {p: p.read_bytes() for p in (pptx, hwpx)}
    res = call(home, "refresh_links", {"source": str(src), "workspace": str(ws)})
    assert "error" not in res, res
    assert len(res["documents"]) == 2
    assert all(d["changes"] == [] for d in res["documents"]), res
    assert all(p.read_bytes() == b for p, b in before.items())


@pytest.mark.fr("FR-56")
def test_documents_outside_workspace_are_not_touched(tmp_path: Path) -> None:
    home, ws, src, _, _ = _setup(tmp_path)
    other = tmp_path / "other"
    other.mkdir()
    outside = other / "outside.hwpx"
    res = call(
        home,
        "make_hwpx_report",
        {
            "source": str(src),
            "group_by": "부서",
            "value": "매출",
            "title": "밖",
            "out": str(outside),
        },
    )
    assert "error" not in res, res
    before = outside.read_bytes()
    _bump(src)
    res = call(home, "refresh_links", {"source": str(src), "workspace": str(ws)})
    assert "error" not in res, res
    assert "outside.hwpx" not in {Path(d["document"]).name for d in res["documents"]}
    assert outside.read_bytes() == before
