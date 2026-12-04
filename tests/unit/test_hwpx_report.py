"""make_hwpx_report 단위 테스트 (FR-55)."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path
from typing import Any

from docmill.tools.hwpx_report import _total_text, make_hwpx_report
from tests.acceptance.phase11._support import hwpx_paragraph_texts, hwpx_tables, make_xlsx

ROWS = [["부서", "매출"], ["가", 1000], ["나", 2500.5], ["가", 500]]


def _make(tmp_path: Path, **extra: Any) -> tuple[dict[str, Any], Path]:
    src = make_xlsx(tmp_path / "s.xlsx", ROWS)
    args: dict[str, Any] = {
        "source": str(src),
        "group_by": "부서",
        "value": "매출",
        "title": "제목",
        "out": str(tmp_path / "o" / "r.hwpx"),
        **extra,
    }
    return json.loads(make_hwpx_report(**args)), Path(args["out"])


def test_order_title_sentences_summary_table(tmp_path: Path) -> None:
    res, out = _make(tmp_path, sentences=["문장 하나", "문장 둘"])
    assert "error" not in res, res
    texts = hwpx_paragraph_texts(out)
    assert texts[:3] == ["제목", "문장 하나", "문장 둘"]
    assert texts[3:5] == ["가: 1,500", "나: 2,500.5"]
    assert hwpx_tables(out)[0][0] == ["부서", "매출"]


def test_same_input_gives_same_bytes(tmp_path: Path) -> None:
    _, first = _make(tmp_path)
    data = first.read_bytes()
    _, second = _make(tmp_path)
    assert second.read_bytes() == data


def test_provenance_location_is_paragraph_number(tmp_path: Path) -> None:
    _, out = _make(tmp_path, sentences=["a"])
    numbers = json.loads(out.with_name("r.hwpx.provenance.json").read_text("utf-8"))["numbers"]
    summary = [n for n in numbers if n["kind"] == "summary"]
    assert [n["location"]["paragraph"] for n in summary] == [3, 4]
    assert {n["location"]["paragraph"] for n in numbers if n["kind"] == "table"} == {5}
    assert numbers[0]["source"]["aggregation"] == "sumif"
    assert numbers[0]["source"]["criteria"] == "가"


def test_template_replaces_only_exact_placeholders(tmp_path: Path) -> None:
    body = ["앞", "{{본문}}", "{{요약}}", "{{표}}", "{{본문}} 뒤"]
    _, tpl = _make(tmp_path, title="{{제목}}", sentences=body)
    out = tmp_path / "filled.hwpx"
    res, _ = _make(tmp_path, template=str(tpl), out=str(out), sentences=["새 문장"])
    assert "error" not in res, res
    texts = hwpx_paragraph_texts(out)
    assert "{{본문}} 뒤" in texts and "앞" in texts and "새 문장" in texts
    assert "{{제목}}" not in texts
    with zipfile.ZipFile(out) as z:
        assert z.namelist()[0] == "mimetype"


def test_empty_sentences_removes_body_placeholder(tmp_path: Path) -> None:
    _, tpl = _make(tmp_path, title="{{제목}}", sentences=["{{본문}}", "끝"])
    out = tmp_path / "f.hwpx"
    _make(tmp_path, template=str(tpl), out=str(out))
    assert hwpx_paragraph_texts(out)[:2] == ["제목", "끝"]


def test_failures_create_no_file(tmp_path: Path) -> None:
    res, _ = _make(tmp_path, out=str(tmp_path / "x.docx"))
    assert res["step"] == "out" and not (tmp_path / "x.docx").exists()
    res, out = _make(tmp_path, group_by="없음")
    assert res["step"] == "columns" and not out.exists()
    res, out = _make(tmp_path, template=str(tmp_path / "none.hwpx"))
    assert res["step"] == "template" and not out.exists()


def test_template_ids_do_not_collide(tmp_path: Path) -> None:
    _, tpl = _make(tmp_path, title="보존", sentences=["{{요약}}"])
    out = tmp_path / "filled.hwpx"
    res, _ = _make(tmp_path, template=str(tpl), out=str(out))
    assert "error" not in res, res
    numbers = json.loads(out.with_name("filled.hwpx.provenance.json").read_text("utf-8"))["numbers"]
    assert len(numbers) == 2
    assert [n["location"]["paragraph"] for n in numbers] == [2, 3]


def test_whitespace_padded_placeholder_is_kept(tmp_path: Path) -> None:
    _, tpl = _make(tmp_path, title=" {{제목}} ")
    out = tmp_path / "filled.hwpx"
    _make(tmp_path, template=str(tpl), out=str(out), title="새 제목")
    assert " {{제목}} " in hwpx_paragraph_texts(out)


def test_section_settings_survive_placeholder_removal(tmp_path: Path) -> None:
    _, tpl = _make(tmp_path, title="{{제목}}", sentences=[])
    for sentences, name in (([], "a"), (["x"], "b")):
        out = tmp_path / f"{name}.hwpx"
        res, _ = _make(tmp_path, template=str(tpl), out=str(out), sentences=sentences)
        assert "error" not in res, res
        with zipfile.ZipFile(out) as z:
            assert b"secPr" in z.read("Contents/section0.xml")


def test_failed_publish_restores_provenance(tmp_path: Path, monkeypatch: Any) -> None:
    import docmill.tools.hwpx_report as mod

    _, out = _make(tmp_path)
    prov = out.with_name("r.hwpx.provenance.json")
    before = prov.read_bytes()
    real = mod._publish

    def flaky(src: Path, dst: Path) -> None:
        if dst == out:
            raise OSError("disk full")
        real(src, dst)

    monkeypatch.setattr(mod, "_publish", flaky)
    _make(tmp_path, title="다른", sentences=["추가 문장"])
    assert prov.read_bytes() == before


def test_template_header_cells_use_template_border_fill(tmp_path: Path) -> None:
    _, tpl = _make(tmp_path, title="{{제목}}", sentences=["{{표}}"])
    data = {}
    with zipfile.ZipFile(tpl) as z:
        for info in z.infolist():
            data[info.filename] = z.read(info.filename)
    data["Contents/header.xml"] = data["Contents/header.xml"].replace(b'id="2"', b'id="7"')
    custom = tmp_path / "custom.hwpx"
    with zipfile.ZipFile(custom, "w") as z:
        for name, blob in data.items():
            z.writestr(name, blob)
    out = tmp_path / "filled.hwpx"
    res, _ = _make(tmp_path, template=str(custom), out=str(out))
    assert "error" not in res, res
    with zipfile.ZipFile(tpl) as z:
        kept = z.read("Contents/section0.xml").count(b'borderFillIDRef="2"')
    with zipfile.ZipFile(out) as z:
        # 템플릿에 원래 있던 칸만 2를 참조하고, 새로 넣은 머리글 칸은 쓰지 않는다
        assert z.read("Contents/section0.xml").count(b'borderFillIDRef="2"') <= kept


def test_fractional_total_keeps_full_precision(tmp_path: Path) -> None:
    src = make_xlsx(tmp_path / "f.xlsx", [["부서", "매출"], ["가", 1.234], ["가", 1]])
    out = tmp_path / "f.hwpx"
    res = json.loads(
        make_hwpx_report(source=str(src), group_by="부서", value="매출", title="t", out=str(out))
    )
    assert "error" not in res, res
    assert "가: 2.234" in hwpx_paragraph_texts(out)


def test_tiny_total_is_written_without_exponent(tmp_path: Path) -> None:
    src = make_xlsx(tmp_path / "t.xlsx", [["부서", "매출"], ["가", 0.00005]])
    out = tmp_path / "t.hwpx"
    res = json.loads(
        make_hwpx_report(source=str(src), group_by="부서", value="매출", title="t", out=str(out))
    )
    assert "error" not in res, res
    assert "가: 0.00005" in hwpx_paragraph_texts(out)
    numbers = json.loads(out.with_name("t.hwpx.provenance.json").read_text("utf-8"))["numbers"]
    assert numbers[0]["value"] == 0.00005
    assert numbers[0]["source"]["digits"] == 5


def test_float_residue_is_rounded_to_source_places(tmp_path: Path) -> None:
    src = make_xlsx(tmp_path / "r.xlsx", [["부서", "매출"], ["가", 0.1], ["가", 0.2]])
    out = tmp_path / "r.hwpx"
    res = json.loads(
        make_hwpx_report(source=str(src), group_by="부서", value="매출", title="t", out=str(out))
    )
    assert "error" not in res, res
    texts = hwpx_paragraph_texts(out)
    assert "가: 0.3" in texts
    assert not any("0.30000000000000004" in t for t in texts)
    numbers = json.loads(out.with_name("r.hwpx.provenance.json").read_text("utf-8"))["numbers"]
    assert numbers[0]["value"] == 0.3
    assert numbers[0]["source"]["digits"] == 1


def test_total_text_has_no_negative_zero() -> None:
    assert _total_text(0.3 + -0.1 + -0.2, 1) == "0"
    assert _total_text(-0.0, 0) == "0"
    assert _total_text(-0.4, 1) == "-0.4"


def test_total_text_huge_total_with_many_places() -> None:
    assert _total_text(1234567.5, 25) == "1,234,567.5000000000000000000000000"
