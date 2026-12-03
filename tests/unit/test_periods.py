"""compare_periods 단위 테스트 (FR-54)."""

from __future__ import annotations

import json
from pathlib import Path

from docmill.tools.periods import _pct, compare_periods
from tests.acceptance.phase11._support import make_xlsx, read_xlsx

HEAD = ["부서", "매출"]


def test_pct_rounds_half_up_and_blank_on_zero() -> None:
    assert _pct(1.0, 8.0) == 12.5
    assert _pct(-1000.0, 3000.0) == -33.3
    assert _pct(5.0, 0.0) is None


def test_compare_order_and_provenance(tmp_path: Path) -> None:
    cur = make_xlsx(tmp_path / "c.xlsx", [HEAD, ["가", 10], [" 나 ", 5], ["가", 5]])
    prev = make_xlsx(tmp_path / "p.xlsx", [HEAD, ["다", 4], ["나", 5]])
    out = tmp_path / "o" / "r.xlsx"
    res = json.loads(compare_periods(str(cur), str(prev), "부서", "매출", str(out), 30))
    assert [r["group"] for r in res["rows"]] == ["가", "나", "다"]
    assert res["new"] == ["가"]
    assert res["dropped"] == ["다"]
    assert [o["group"] for o in res["outliers"]] == ["다"]
    assert read_xlsx(out)[0] == ["구분", "전월", "당월", "증감", "증감률"]
    numbers = json.loads(out.with_name("r.xlsx.provenance.json").read_text("utf-8"))["numbers"]
    assert numbers[1]["location"]["cell"] == "C2"
    assert numbers[1]["source"]["criteria"] == "가"


def test_missing_column_reports_error(tmp_path: Path) -> None:
    cur = make_xlsx(tmp_path / "c.xlsx", [HEAD, ["가", 1]])
    res = json.loads(compare_periods(str(cur), str(cur), "없음", "매출", str(tmp_path / "o.xlsx")))
    assert res["step"] == "read"


def test_pct_keeps_decimal_precision() -> None:
    from decimal import Decimal

    assert _pct(Decimal("259.9") - Decimal("200"), Decimal("200")) == 30.0
