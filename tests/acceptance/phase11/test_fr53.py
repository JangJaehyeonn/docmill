"""FR-53 부서 파일 취합 (consolidate_workbooks) 인수 테스트.

필요한 샘플: 없음 (부서 파일은 `_support.make_xlsx`로 만든다).
가정: 결과 JSON은 `output`·`rows`(결과 행 수)·`mismatched`·`duplicates`·`invalid`·`missing`을 담는다.
- `mismatched` 항목: `file`(파일 이름 또는 경로)·`column`.
- `duplicates` 항목: `values`(key 열 값 목록)·`files`(파일 이름 또는 경로 목록).
- `invalid` 항목: `file`·`cell`(예: `C2`). provenance는 `<결과>.provenance.json`의 `numbers`.
"""

# ruff: noqa: E501

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from ._support import call, make_xlsx, read_xlsx

HEAD = ["부서", "월", "매출"]

_FR = "FR-53"
pytestmark = pytest.mark.skipif(
    _FR not in {x.strip().upper() for x in os.environ.get("DOCMILL_ACTIVE_FRS", "").split(",")},
    reason=f"{_FR}: 아직 구현 전인 요구사항",
)


def _dept_files(folder: Path) -> list[Path]:
    folder.mkdir(parents=True, exist_ok=True)
    return [
        make_xlsx(
            folder / "a_sales.xlsx", [HEAD, ["영업1팀", "11월", 1200], ["영업2팀", "11월", 980]]
        ),
        make_xlsx(
            folder / "b_marketing.xlsx", [[*HEAD, "비고"], ["마케팅팀", "11월", 450, "신규"]]
        ),
        make_xlsx(folder / "c_support.xlsx", [["부서명", "월", "금액"], ["지원팀", "11월", 150]]),
    ]


def _home(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    return home


def _name(x: Any) -> str:
    return Path(str(x)).name


def _run(tmp_path: Path, sources: Any, **extra: Any) -> tuple[dict[str, Any], list[list[Any]]]:
    out = tmp_path / "out" / "merged.xlsx"
    out.parent.mkdir(exist_ok=True)
    res = call(
        _home(tmp_path), "consolidate_workbooks", {"sources": sources, "out": str(out), **extra}
    )
    assert "error" not in res, res
    assert Path(res["output"]).resolve() == out.resolve()
    return res, read_xlsx(out)


MAP = {"부서명": "부서", "금액": "매출"}


@pytest.mark.fr("FR-53")
def test_merges_files_in_order_with_source_column(tmp_path: Path) -> None:
    files = _dept_files(tmp_path / "in")
    res, rows = _run(tmp_path, [str(f) for f in files], column_map=MAP)
    assert rows[0] == [*HEAD, "출처"], rows[0]
    body = [[r[0], r[1], float(r[2]), r[3]] for r in rows[1:]]
    assert body == [
        ["영업1팀", "11월", 1200.0, "a_sales.xlsx"],
        ["영업2팀", "11월", 980.0, "a_sales.xlsx"],
        ["마케팅팀", "11월", 450.0, "b_marketing.xlsx"],
        ["지원팀", "11월", 150.0, "c_support.xlsx"],
    ], body
    assert res["rows"] == 4


@pytest.mark.fr("FR-53")
def test_folder_input_reads_xlsx_by_name(tmp_path: Path) -> None:
    folder = tmp_path / "in"
    files = _dept_files(folder)
    _, by_folder = _run(tmp_path, str(folder), column_map=MAP)
    _, by_list = _run(tmp_path, [str(f) for f in files], column_map=MAP)
    assert by_folder == by_list
    assert [r[3] for r in by_folder[1:]] == [
        "a_sales.xlsx",
        "a_sales.xlsx",
        "b_marketing.xlsx",
        "c_support.xlsx",
    ]


@pytest.mark.fr("FR-53")
def test_column_map_and_mismatched_columns(tmp_path: Path) -> None:
    files = _dept_files(tmp_path / "in")
    res, rows = _run(tmp_path, [str(f) for f in files], column_map=MAP)
    assert rows[4][:2] == ["지원팀", "11월"] and float(rows[4][2]) == 150.0
    found = {(_name(m["file"]), m["column"]) for m in res["mismatched"]}
    assert ("b_marketing.xlsx", "비고") in found, found
    assert not any(f == "c_support.xlsx" for f, _ in found), (
        "column_map으로 맞춘 파일은 보고하지 않는다"
    )
    # column_map이 없으면 이름이 다른 열을 보고한다
    res2, _ = _run(tmp_path, [str(f) for f in files])
    found2 = {(_name(m["file"]), m["column"]) for m in res2["mismatched"]}
    assert ("c_support.xlsx", "부서명") in found2 and ("c_support.xlsx", "금액") in found2, found2


@pytest.mark.fr("FR-53")
def test_reports_duplicates_invalid_and_missing(tmp_path: Path) -> None:
    folder = tmp_path / "in"
    files = _dept_files(folder)
    files.append(make_xlsx(folder / "d_dup.xlsx", [HEAD, ["영업1팀", "11월", 1300]]))
    files.append(make_xlsx(folder / "e_bad.xlsx", [HEAD, ["개발팀", "11월", "12O0"]]))
    res, _ = _run(
        tmp_path,
        [str(f) for f in files],
        column_map=MAP,
        key=["부서", "월"],
        expected=["영업1팀", "영업2팀", "마케팅팀", "지원팀", "개발팀", "기획팀"],
    )
    dups = [(list(d["values"]), sorted(_name(f) for f in d["files"])) for d in res["duplicates"]]
    assert dups == [(["영업1팀", "11월"], ["a_sales.xlsx", "d_dup.xlsx"])], dups
    bad = {(_name(i["file"]), i["cell"]) for i in res["invalid"]}
    assert bad == {("e_bad.xlsx", "C2")}, bad
    assert res["missing"] == ["기획팀"], res["missing"]


@pytest.mark.fr("FR-53")
def test_numbers_have_cell_provenance(tmp_path: Path) -> None:
    files = _dept_files(tmp_path / "in")
    res, _ = _run(tmp_path, [str(f) for f in files], column_map=MAP)
    prov = Path(res["output"]).with_name("merged.xlsx.provenance.json")
    numbers = json.loads(prov.read_text(encoding="utf-8"))["numbers"]
    assert len(numbers) == 4, numbers
    seen = {
        (_name(n["source"]["file"]), n["source"].get("cell") or n["source"].get("range"))
        for n in numbers
    }
    assert ("c_support.xlsx", "C2") in seen and ("a_sales.xlsx", "C3") in seen, seen
