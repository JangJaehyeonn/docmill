"""FR-56 hwpx 새로 고침 단위 테스트."""

from __future__ import annotations

import json
from pathlib import Path

from docmill.tools.hwpx_report import make_hwpx_report
from docmill.tools.refresh import refresh_links
from docmill.tools.refresh_hwpx import _top_paragraphs
from tests.acceptance.phase11._support import make_xlsx

_ROWS = [["부서", "분기", "매출"], ["A", "1", 100], ["A", "2", 50], ["B", "1", 70]]


def _build(tmp: Path) -> tuple[Path, Path]:
    src = make_xlsx(tmp / "s.xlsx", _ROWS)
    out = tmp / "r.hwpx"
    made = json.loads(
        make_hwpx_report(source=str(src), group_by="부서", value="매출", title="t", out=str(out))
    )
    assert "error" not in made, made
    return src, out


def test_top_paragraphs_ignores_nested() -> None:
    xml = '<r><p id="1"><tbl><p>x</p></tbl></p><p/><p id="2"></p></r>'
    spans = [xml[a:b] for a, b in _top_paragraphs(xml)]
    assert spans == ['<p id="1"><tbl><p>x</p></tbl></p>', "<p/>", '<p id="2"></p>']


def test_unchanged_source_keeps_bytes(tmp_path: Path) -> None:
    _, out = _build(tmp_path)
    before = out.read_bytes()
    res = json.loads(refresh_links(document=str(out)))
    assert res["changes"] == [] and out.read_bytes() == before


def test_workspace_requires_xlsx_source(tmp_path: Path) -> None:
    res = json.loads(refresh_links(source=str(tmp_path / "x.txt"), workspace=str(tmp_path)))
    assert res["step"] == "source"


def test_unresolvable_other_source_does_not_hide_document(tmp_path: Path) -> None:
    src, _ = _build(tmp_path)
    sidecars = list(tmp_path.glob("r.hwpx.*"))
    assert sidecars, "출처 파일이 있어야 한다"
    data = json.loads(sidecars[0].read_text(encoding="utf-8"))
    extra = json.loads(json.dumps(data["numbers"][0]))
    extra["source"]["file"] = "../../../nowhere/a.xlsx"
    data["numbers"].append(extra)
    sidecars[0].write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    res = json.loads(refresh_links(source=str(src), workspace=str(tmp_path)))
    assert [Path(d["document"]).name for d in res["documents"]] == ["r.hwpx"], res


def test_source_outside_workspace_is_rejected(tmp_path: Path) -> None:
    src, _ = _build(tmp_path)
    inner = tmp_path / "ws"
    inner.mkdir()
    res = json.loads(refresh_links(source=str(src), workspace=str(inner)))
    assert res["step"] == "source"
