"""FR-54 기간 비교 분석 (compare_periods) 인수 테스트.

필요한 샘플: 없음. 결과 JSON `rows` 항목 키: group·previous·current·change·change_pct.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

from ._support import call, make_xlsx, read_xlsx

HEAD = ["부서", "월", "매출"]

_FR = "FR-54"
pytestmark = pytest.mark.skipif(
    _FR not in {x.strip().upper() for x in os.environ.get("DOCMILL_ACTIVE_FRS", "").split(",")},
    reason=f"{_FR}: 아직 구현 전인 요구사항",
)

EXPECTED = [
    # group, previous, current, change, change_pct
    ("영업1팀", 1000.0, 1500.0, 500.0, 50.0),
    ("영업2팀", 3000.0, 2000.0, -1000.0, -33.3),
    ("마케팅팀", 500.0, 500.0, 0.0, 0.0),
    ("신규팀", 0.0, 100.0, 100.0, None),
    ("지원팀", 200.0, 0.0, -200.0, -100.0),
]


def _run(tmp_path: Path, name: str = "compare.xlsx") -> tuple[dict[str, Any], Path]:
    ws = tmp_path / "ws"
    ws.mkdir(exist_ok=True)
    cur = make_xlsx(
        ws / "nov.xlsx",
        [
            HEAD,
            ["영업1팀", "11월", 1200],
            ["영업2팀", "11월", 2000],
            ["영업1팀", "11월", 300],
            ["마케팅팀", "11월", 500],
            ["신규팀", "11월", 100],
        ],
    )
    prev = make_xlsx(
        ws / "oct.xlsx",
        [
            HEAD,
            ["영업1팀", "10월", 1000],
            ["영업2팀", "10월", 3000],
            ["마케팅팀", "10월", 500],
            ["지원팀", "10월", 200],
        ],
    )
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    out = ws / name
    res = call(
        home,
        "compare_periods",
        {
            "current": str(cur),
            "previous": str(prev),
            "group_by": "부서",
            "value": "매출",
            "out": str(out),
            "threshold": 30,
        },
    )
    assert "error" not in res, res
    return res, out


def _norm(v: Any) -> Any:
    return None if v is None or v == "" else round(float(v), 1)


@pytest.mark.fr("FR-54")
def test_rows_and_sheet_values(tmp_path: Path) -> None:
    res, out = _run(tmp_path)
    got = [
        (
            r["group"],
            _norm(r["previous"]),
            _norm(r["current"]),
            _norm(r["change"]),
            _norm(r["change_pct"]),
        )
        for r in res["rows"]
    ]
    assert got == EXPECTED, got
    rows = read_xlsx(out)
    assert rows[0] == ["구분", "전월", "당월", "증감", "증감률"], rows[0]
    sheet = [
        (r[0], _norm(r[1]), _norm(r[2]), _norm(r[3]), _norm(r[4] if len(r) > 4 else None))
        for r in rows[1:]
    ]
    assert sheet == EXPECTED, sheet


@pytest.mark.fr("FR-54")
def test_new_dropped_and_outliers(tmp_path: Path) -> None:
    res, _ = _run(tmp_path)
    assert res["new"] == ["신규팀"]
    assert res["dropped"] == ["지원팀"]
    outliers = [o if isinstance(o, str) else o["group"] for o in res["outliers"]]
    assert outliers == ["영업1팀", "영업2팀", "지원팀"], outliers


@pytest.mark.fr("FR-54")
def test_same_input_same_result(tmp_path: Path) -> None:
    first, out1 = _run(tmp_path, "a.xlsx")
    second, out2 = _run(tmp_path, "b.xlsx")
    assert first["rows"] == second["rows"]
    assert read_xlsx(out1) == read_xlsx(out2)
