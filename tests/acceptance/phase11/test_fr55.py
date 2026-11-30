"""FR-55 한글 보고서 생성 (make_hwpx_report) 인수 테스트.

필요한 샘플: tests/fixtures/sales_q3.xlsx (있음, 5개 부서 × 3개월).
가정: 결과 JSON은 `output`을 담고, 실패하면 `error`·`step`을 담는다.
hwpx 본문은 `Contents/section*.xml`의 `hp:p`/`hp:run`/`hp:t` 문단과 `hp:tbl`/`hp:tr`/`hp:tc` 표로 읽는다.
"""

# ruff: noqa: E501

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Any

import pytest

from ._support import SALES, call, hwpx_paragraph_texts, hwpx_tables, num, read_xlsx, team_totals

_FR = "FR-55"
pytestmark = pytest.mark.skipif(
    _FR not in {x.strip().upper() for x in os.environ.get("DOCMILL_ACTIVE_FRS", "").split(",")},
    reason=f"{_FR}: 아직 구현 전인 요구사항",
)

TITLE = "3분기 매출 보고"
SENTENCE = "부서별 매출을 정리했다."


def _setup(tmp_path: Path) -> tuple[Path, Path, Path]:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    ws = tmp_path / "ws"
    ws.mkdir(exist_ok=True)
    src = ws / "sales.xlsx"
    shutil.copy(SALES, src)
    return home, ws, src


def _make(home: Path, src: Path, out: Path, **extra: Any) -> dict[str, Any]:
    args = {
        "source": str(src),
        "group_by": "부서",
        "value": "매출",
        "title": TITLE,
        "out": str(out),
        "sentences": [SENTENCE],
        **extra,
    }
    return call(home, "make_hwpx_report", args)


@pytest.mark.fr("FR-55")
def test_report_passes_verify_numbers(tmp_path: Path) -> None:
    home, ws, src = _setup(tmp_path)
    out = ws / "report.hwpx"
    res = _make(home, src, out)
    assert "error" not in res, res
    assert Path(res["output"]).resolve() == out.resolve() and out.is_file()
    ver = call(
        home,
        "verify_numbers",
        {"document": str(out), "source": str(src), "group_by": "부서", "value": "매출"},
    )
    assert "error" not in ver, ver
    assert ver["mismatches"] == [], ver
    assert ver["matched"] == 5, ver


@pytest.mark.fr("FR-55")
def test_report_has_title_sentences_summary_and_table(tmp_path: Path) -> None:
    home, ws, src = _setup(tmp_path)
    out = ws / "report.hwpx"
    assert "error" not in _make(home, src, out)
    texts = hwpx_paragraph_texts(out)
    assert TITLE in texts and SENTENCE in texts, texts
    assert texts.index(TITLE) < texts.index(SENTENCE)
    totals = team_totals(read_xlsx(SALES))
    for team, total in totals.items():
        assert f"{team}: {total:,.0f}" in texts, (team, texts)
    source_rows = read_xlsx(SALES)
    table = next((t for t in hwpx_tables(out) if t and t[0] == source_rows[0]), None)
    assert table is not None, hwpx_tables(out)
    assert len(table) == len(source_rows)
    for got, want in zip(table[1:], source_rows[1:], strict=True):
        assert got[:2] == want[:2] and num(got[2]) == want[2], (got, want)


@pytest.mark.fr("FR-55")
def test_template_placeholders_are_filled(tmp_path: Path) -> None:
    home, ws, src = _setup(tmp_path)
    tpl = ws / "template.hwpx"
    made = call(
        home,
        "make_hwpx_report",
        {
            "source": str(src),
            "group_by": "부서",
            "value": "매출",
            "title": "{{제목}}",
            "out": str(tpl),
            "sentences": ["머리말 그대로", "{{본문}}", "{{요약}}", "{{표}}", "맺음말 그대로"],
        },
    )
    assert "error" not in made, made
    out = ws / "filled.hwpx"
    res = _make(home, src, out, template=str(tpl), title="11월 보고", sentences=["본문 문장"])
    assert "error" not in res, res
    texts = hwpx_paragraph_texts(out)
    assert not any("{{" in t for t in texts), texts
    for keep in ("11월 보고", "머리말 그대로", "본문 문장", "맺음말 그대로"):
        assert keep in texts, (keep, texts)
    assert texts.index("머리말 그대로") < texts.index("본문 문장") < texts.index("맺음말 그대로")
    assert "영업1팀: 4,050" in texts
    assert len(hwpx_tables(out)) >= 2, "{{표}} 자리에 표가 들어가고 템플릿의 기존 표는 남는다"


@pytest.mark.fr("FR-55")
def test_summary_numbers_have_provenance(tmp_path: Path) -> None:
    home, ws, src = _setup(tmp_path)
    out = ws / "report.hwpx"
    assert "error" not in _make(home, src, out)
    numbers = json.loads(out.with_name("report.hwpx.provenance.json").read_text(encoding="utf-8"))[
        "numbers"
    ]
    assert len(numbers) >= 5, numbers
    for n in numbers:
        s = n["source"]
        assert Path(s["file"]).name == "sales.xlsx", n
        assert s.get("range") and s.get("aggregation"), n


@pytest.mark.fr("FR-55")
def test_bad_out_or_column_fails_without_file(tmp_path: Path) -> None:
    home, ws, src = _setup(tmp_path)
    bad = _make(home, src, ws / "report.docx")
    assert "error" in bad and bad.get("step"), bad
    assert not (ws / "report.docx").exists()
    missing = call(
        home,
        "make_hwpx_report",
        {
            "source": str(src),
            "group_by": "없는열",
            "value": "매출",
            "title": TITLE,
            "out": str(ws / "r.hwpx"),
        },
    )
    assert "error" in missing and missing.get("step"), missing
    assert not (ws / "r.hwpx").exists()
