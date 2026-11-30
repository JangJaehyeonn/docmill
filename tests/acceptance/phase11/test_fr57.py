"""FR-57 월간 실적 보고 레시피 인수 테스트.

필요한 샘플: 없음 (부서 파일·지난달 취합본은 `_support.make_xlsx`로 만든다).
가정: 레시피 파일은 `DOCMILL_HOME/recipes/<이름>.json` (FR-09). run_recipe 결과는 `outputs`(단계별 결과 경로).
"""

# ruff: noqa: E501

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from ._support import call, call_many, make_xlsx

HEAD = ["부서", "월", "매출"]
RECIPE = "월간보고"

_FR = "FR-57"
pytestmark = pytest.mark.skipif(
    _FR not in {x.strip().upper() for x in os.environ.get("DOCMILL_ACTIVE_FRS", "").split(",")},
    reason=f"{_FR}: 아직 구현 전인 요구사항",
)


def _month(folder: Path, month: str, values: dict[str, int]) -> Path:
    folder.mkdir(parents=True)
    teams = list(values)
    make_xlsx(folder / "a_sales.xlsx", [HEAD, *[[t, month, values[t]] for t in teams[:2]]])
    make_xlsx(folder / "b_others.xlsx", [HEAD, *[[t, month, values[t]] for t in teams[2:]]])
    return folder


def _record(tmp_path: Path) -> tuple[Path, Path, list[dict[str, Any]]]:
    home = tmp_path / "home"
    home.mkdir()
    ws = tmp_path / "ws"
    ws.mkdir()
    oct_dir = _month(ws / "oct", "10월", {"영업1팀": 1000, "영업2팀": 900, "마케팅팀": 500})
    sep = make_xlsx(
        ws / "sep_merged.xlsx",
        [HEAD, ["영업1팀", "9월", 800], ["영업2팀", "9월", 900], ["마케팅팀", "9월", 600]],
    )
    merged = ws / "oct_merged.xlsx"
    compare = ws / "oct_compare.xlsx"
    results = call_many(
        home,
        [
            ("consolidate_workbooks", {"sources": str(oct_dir), "out": str(merged)}),
            (
                "compare_periods",
                {
                    "current": str(merged),
                    "previous": str(sep),
                    "group_by": "부서",
                    "value": "매출",
                    "out": str(compare),
                },
            ),
            (
                "make_hwpx_report",
                {
                    "source": str(compare),
                    "group_by": "구분",
                    "value": "당월",
                    "title": "월간 실적",
                    "out": str(ws / "oct_report.hwpx"),
                },
            ),
            (
                "excel_to_report_ppt",
                {
                    "input": str(compare),
                    "group_by": "구분",
                    "value": "당월",
                    "slides": 5,
                    "chart": "bar",
                    "verify": False,
                },
            ),
            ("save_recipe", {"name": RECIPE}),
        ],
    )
    for r in results:
        assert "error" not in r, results
    return home, ws, results


@pytest.mark.fr("FR-57")
def test_saved_recipe_uses_variables_and_step_links(tmp_path: Path) -> None:
    home, _, _ = _record(tmp_path)
    text = (home / "recipes" / f"{RECIPE}.json").read_text(encoding="utf-8")
    for var in ("$input", "$previous", "$step1", "$step2"):
        assert var in text, (var, text)
    assert str(tmp_path) not in text, "절대 경로가 남으면 안 된다"
    steps = json.loads(text)["steps"]
    assert len(steps) == 4, steps


@pytest.mark.fr("FR-57")
def test_run_next_month_produces_verified_outputs(tmp_path: Path) -> None:
    home, ws, _ = _record(tmp_path)
    nov_dir = _month(ws / "nov", "11월", {"영업1팀": 1500, "영업2팀": 700, "마케팅팀": 520})
    out_dir = tmp_path / "delivered"
    res = call(
        home,
        "run_recipe",
        {
            "recipe": RECIPE,
            "input": str(nov_dir),
            "out_dir": str(out_dir),
            "inputs": {"previous": str(ws / "oct_merged.xlsx")},
        },
    )
    assert "error" not in res, res
    outputs = [Path(p) for p in res["outputs"]]
    assert [p.suffix for p in outputs] == [".xlsx", ".xlsx", ".hwpx", ".pptx"], outputs
    for p in outputs:
        assert (out_dir / p.name).is_file(), p.name
    compare = outputs[1]
    for doc in outputs[2:]:
        ver = call(
            home,
            "verify_numbers",
            {"document": str(doc), "source": str(compare), "group_by": "구분", "value": "당월"},
        )
        assert "error" not in ver and ver["mismatches"] == [], (doc.name, ver)
        assert ver["matched"] >= 3, ver


@pytest.mark.fr("FR-57")
def test_missing_previous_variable_is_reported(tmp_path: Path) -> None:
    home, ws, _ = _record(tmp_path)
    nov_dir = _month(ws / "nov", "11월", {"영업1팀": 1500, "영업2팀": 700, "마케팅팀": 520})
    res = call(home, "run_recipe", {"recipe": RECIPE, "input": str(nov_dir)})
    assert "error" in res, res
    assert "previous" in json.dumps(res, ensure_ascii=False)
