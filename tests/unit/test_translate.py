"""영어 문서 번역·정리 도구 단위 테스트 (FR-52)."""

from __future__ import annotations

import json
import shutil
import zipfile
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

import pytest

from docmill.tools.translate import (
    DOCX,
    PPTX,
    XLSX,
    Notes,
    apply_translation,
    extract_segments,
    fragment_text,
    location_label,
    make_translation_notes,
    needs_translation,
    notes_docx,
    replace_text,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_WNS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"

_TYPES = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="xml" ContentType="application/xml"/></Types>'
)


def _docx(path: Path, body: str) -> Path:
    doc = f'<?xml version="1.0"?><w:document xmlns:w="{_WNS}"><w:body>{body}</w:body></w:document>'
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", _TYPES)
        z.writestr("word/document.xml", doc)
    return path


def _xlsx(path: Path) -> Path:
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    rns = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
    rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    book = (
        f'<workbook {ns} {rns}><sheets><sheet name="Data" sheetId="1" r:id="rId1"/>'
        "</sheets></workbook>"
    )
    book_rels = (
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        f'<Relationship Id="rId1" Type="{rel}/worksheet" Target="worksheets/sheet1.xml"/>'
        f'<Relationship Id="rId2" Type="{rel}/sharedStrings" Target="sharedStrings.xml"/>'
        "</Relationships>"
    )
    sheet = (
        f"<worksheet {ns}><sheetData>"
        '<row r="1"><c r="A1" t="s"><v>1</v></c><c r="B1" t="s"><v>0</v></c></row>'
        "</sheetData></worksheet>"
    )
    strings = (
        f'<sst {ns} count="2" uniqueCount="2"><si><t>Revenue total</t></si>'
        "<si><r><rPr><b/></rPr><t>Net </t></r><r><t>income</t></r></si></sst>"
    )
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", _TYPES)
        z.writestr("xl/workbook.xml", book)
        z.writestr("xl/_rels/workbook.xml.rels", book_rels)
        z.writestr("xl/worksheets/sheet1.xml", sheet)
        z.writestr("xl/sharedStrings.xml", strings)
    return path


def _json(raw: str) -> dict[str, Any]:
    return dict(json.loads(raw))


def _texts(docx: Path) -> list[str]:
    with zipfile.ZipFile(docx) as z:
        root = ET.fromstring(z.read("word/document.xml"))
    return ["".join(t.text or "" for t in p.iter(f"{_W}t")) for p in root.iter(f"{_W}p")]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("The results improved.", True),
        ("Q3", True),
        ("2024-11-30 1,234.5", False),
        ("https://example.com/report", False),
        ("mail: team@example.com", True),
        ("team@example.com", False),
        ("이미 한국어 문장 with English", False),
        ("   ", False),
    ],
)
def test_needs_translation(text: str, expected: bool) -> None:
    assert needs_translation(text) is expected


def test_docx_fragment_text_and_replace_keeps_first_run_format() -> None:
    fragment = (
        '<w:p><w:pPr><w:pStyle w:val="Heading1"/><w:tabs><w:tab w:val="left"/></w:tabs></w:pPr>'
        "<w:r><w:rPr><w:b/></w:rPr><w:t>Hello</w:t></w:r>"
        '<w:r><w:tab/><w:t xml:space="preserve"> world &amp; co</w:t></w:r></w:p>'
    )
    assert fragment_text(fragment, DOCX) == "Hello\t world & co"
    out = replace_text(fragment, "안녕 <세계>\n둘째 줄", DOCX)
    assert '<w:pStyle w:val="Heading1"/>' in out and '<w:tab w:val="left"/>' in out
    assert '<w:rPr><w:b/></w:rPr><w:t xml:space="preserve">안녕 &lt;세계&gt;</w:t><w:br/>' in out
    assert "world" not in out
    assert fragment_text(out, DOCX) == "안녕 <세계>\n둘째 줄"


def test_pptx_replace_drops_other_runs() -> None:
    fragment = (
        '<a:p><a:r><a:rPr b="1"/><a:t>One</a:t></a:r><a:br/>'
        "<a:r><a:t>Two</a:t></a:r><a:endParaRPr/></a:p>"
    )
    assert fragment_text(fragment, PPTX) == "One\nTwo"
    out = replace_text(fragment, "하나\n둘", PPTX)
    assert out == '<a:p><a:r><a:rPr b="1"/><a:t>하나 둘</a:t></a:r><a:endParaRPr/></a:p>'


def test_xlsx_rich_string_replace() -> None:
    fragment = "<si><r><rPr><b/></rPr><t>Net </t></r><r><t>income</t></r><rPh><t>x</t></rPh></si>"
    assert fragment_text(fragment, XLSX) == "Net income"
    out = replace_text(fragment, "순이익", XLSX)
    assert out.startswith('<si><r><rPr><b/></rPr><t xml:space="preserve">순이익</t></r>')
    assert "income" not in out and "<rPh><t>x</t></rPh>" in out


def test_extract_and_apply_docx(tmp_path: Path) -> None:
    body = (
        "<w:p><w:r><w:t>Good morning team.</w:t></w:r></w:p><w:p/>"
        "<w:tbl><w:tr><w:tc><w:p><w:r><w:t>Cell text here</w:t></w:r></w:p></w:tc></w:tr></w:tbl>"
        "<w:p><w:r><w:t>2024-01-01</w:t></w:r></w:p>"
    )
    doc = _docx(tmp_path / "a.docx", body)
    first = _json(extract_segments(str(doc)))
    assert first["segments"] == _json(extract_segments(str(doc)))["segments"]
    segs = first["segments"]
    assert [(s["id"], s["text"], s["translate"]) for s in segs] == [
        ("p1", "Good morning team.", True),
        ("p3", "Cell text here", True),
        ("p4", "2024-01-01", False),
    ]
    before = doc.read_bytes()
    out = _json(apply_translation(str(doc), {"p1": "좋은 아침입니다.", "zzz": "?", "p4": " "}))
    assert out["missing"] == ["p3"] and out["unknown"] == ["zzz"] and out["applied"] == 1
    assert doc.read_bytes() == before
    result = Path(out["output"])
    assert result == tmp_path / "a.ko.docx"
    assert _texts(result) == ["좋은 아침입니다.", "", "Cell text here", "2024-01-01"]
    first_bytes = result.read_bytes()
    again = _json(apply_translation(str(doc), {"p1": "좋은 아침입니다.", "zzz": "?", "p4": " "}))
    assert Path(again["output"]).read_bytes() == first_bytes


def test_apply_pptx_warns_only_for_long_boxes(tmp_path: Path) -> None:
    deck = tmp_path / "deck.pptx"
    shutil.copy(FIXTURES / "company_intro.pptx", deck)
    segs = _json(extract_segments(str(deck)))["segments"]
    assert segs and all(s["location"]["slide"] >= 1 for s in segs)
    target = next(s for s in segs if s["location"]["slide"] == 2)
    out = _json(apply_translation(str(deck), {target["id"]: "x" * (3 * len(target["text"]) + 1)}))
    assert [w["location"]["slide"] for w in out["warnings"]] == [2]
    assert (tmp_path / "deck.ko.pptx").is_file()
    after = _json(extract_segments(str(tmp_path / "deck.ko.pptx")))["segments"]
    changed = next(s for s in after if s["id"] == target["id"])
    assert changed["text"].startswith("xxx")


def test_xlsx_segments_locate_first_cell_and_apply(tmp_path: Path) -> None:
    book = _xlsx(tmp_path / "b.xlsx")
    segs = _json(extract_segments(str(book)))["segments"]
    assert segs == [
        {
            "id": "x2",
            "text": "Net income",
            "location": {"sheet": "Data", "cell": "A1"},
            "translate": True,
        },
        {
            "id": "x1",
            "text": "Revenue total",
            "location": {"sheet": "Data", "cell": "B1"},
            "translate": True,
        },
    ]
    out = _json(apply_translation(str(book), {"x1": "매출 합계", "x2": "순이익"}))
    with zipfile.ZipFile(out["output"]) as z:
        strings = z.read("xl/sharedStrings.xml").decode("utf-8")
    assert "매출 합계" in strings and "순이익" in strings and "Revenue" not in strings


def test_apply_refuses_hwp_without_writing(tmp_path: Path) -> None:
    hwp = tmp_path / "x.hwp"
    shutil.copy(FIXTURES / "official_style.hwp", hwp)
    out = _json(apply_translation(str(hwp), {"h1-1": "Notice"}))
    assert "make_translation_notes" in out["error"]
    assert [p.name for p in tmp_path.iterdir()] == ["x.hwp"]


def test_unsupported_input_is_error(tmp_path: Path) -> None:
    bad = tmp_path / "a.pdf"
    bad.write_bytes(b"%PDF")
    assert _json(extract_segments(str(bad)))["step"] == "input"
    broken = tmp_path / "b.docx"
    broken.write_bytes(b"not zip")
    assert _json(extract_segments(str(broken)))["step"] == "read"


def test_notes_docx_and_provenance(tmp_path: Path) -> None:
    doc = _docx(tmp_path / "a.docx", "<w:p><w:r><w:t>Hello there.</w:t></w:r></w:p>")
    out = _json(
        make_translation_notes(
            str(doc),
            {"p1": "안녕하세요."},
            summary=["인사 문서다."],
            glossary=[{"source": "hello", "target": "안녕"}],
        )
    )
    notes = Path(out["output"])
    assert notes == tmp_path / "a.ko.notes.docx"
    texts = _texts(notes)
    for expected in ("핵심 요약", "용어 정리", "원문·번역 대조", "• 인사 문서다.", "hello", "안녕"):
        assert expected in texts
    prov = json.loads(Path(out["provenance"]).read_text(encoding="utf-8"))
    assert prov["sentences"] == [
        {
            "text": "안녕하세요.",
            "location": {"table": "원문·번역 대조", "row": 2},
            "source": {"file": str(doc), "location": {"paragraph": 1}, "paragraph": 0},
        }
    ]


def test_notes_from_hwp_record_editor_target(tmp_path: Path) -> None:
    hwp = tmp_path / "o.hwp"
    shutil.copy(FIXTURES / "official_style.hwp", hwp)
    segs = _json(extract_segments(str(hwp)))["segments"]
    first = segs[0]
    assert first["location"] == {"section": 1, "paragraph": 1}
    out = _json(make_translation_notes(str(hwp), {first["id"]: "Event notice"}))
    prov = json.loads(Path(out["provenance"]).read_text(encoding="utf-8"))
    source = prov["sentences"][0]["source"]
    assert source["hwp"] == {"section": 0, "paragraph": 0, "length": len(first["text"])}


def test_notes_without_any_translation_is_error(tmp_path: Path) -> None:
    doc = _docx(tmp_path / "a.docx", "<w:p><w:r><w:t>Hello there.</w:t></w:r></w:p>")
    out = _json(make_translation_notes(str(doc), {"nope": "x"}))
    assert out["step"] == "input"
    assert not (tmp_path / "a.ko.notes.docx").exists()


def test_notes_docx_is_deterministic() -> None:
    notes = Notes("t", ["s"], [("a", "b")], [("src", "dst", "문단 1")])
    assert notes_docx(notes) == notes_docx(notes)


def test_location_labels() -> None:
    assert location_label({"slide": 2, "shape": 3, "paragraph": 1}) == "슬라이드 2 · 문단 1"
    assert location_label({"section": 1, "paragraph": 4}) == "구역 1 · 문단 4"
    assert location_label({"sheet": "Data", "cell": "B1"}) == "Data!B1"
    assert location_label({"paragraph": 7}) == "문단 7"
