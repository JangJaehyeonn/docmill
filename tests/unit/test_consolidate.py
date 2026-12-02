"""consolidate_workbooks 단위 테스트 (FR-53)."""

from __future__ import annotations

import json
from pathlib import Path

from docmill.tools.consolidate import consolidate_workbooks
from tests.acceptance.phase11._support import make_xlsx, read_xlsx

HEAD = ["부서", "월", "매출"]


def test_merge_duplicates_invalid_missing(tmp_path: Path) -> None:
    a = make_xlsx(tmp_path / "a.xlsx", [HEAD, ["영업", "11월", 10]])
    b = make_xlsx(tmp_path / "b.xlsx", [HEAD, ["영업", "11월", "1O"]])
    out = tmp_path / "o" / "m.xlsx"
    res = json.loads(
        consolidate_workbooks(
            [str(a), str(b)], str(out), key=["부서", "월"], expected=["영업", "기획"]
        )
    )
    assert res["rows"] == 2
    assert res["duplicates"] == [{"values": ["영업", "11월"], "files": ["a.xlsx", "b.xlsx"]}]
    assert res["invalid"][0]["cell"] == "C2"
    assert res["missing"] == ["기획"]
    assert read_xlsx(out)[0] == [*HEAD, "출처"]


def test_error_is_reported(tmp_path: Path) -> None:
    res = json.loads(consolidate_workbooks(str(tmp_path / "none"), str(tmp_path / "o.xlsx")))
    assert res["step"] == "sources"


def test_inputs_untouched_and_original_names_kept(tmp_path: Path) -> None:
    (tmp_path / "x").mkdir()
    (tmp_path / "y").mkdir()
    a = make_xlsx(tmp_path / "x" / "dept.xlsx", [HEAD, ["영업", "11월", 10]])
    b = make_xlsx(tmp_path / "y" / "dept.xlsx", [HEAD, ["기획", "11월", "1O"]])
    before = [a.read_bytes(), b.read_bytes()]
    out = tmp_path / "m.xlsx"
    res = json.loads(consolidate_workbooks([str(a), str(b)], str(out)))
    assert [a.read_bytes(), b.read_bytes()] == before
    assert [row[-1] for row in read_xlsx(out)[1:]] == ["dept.xlsx", "dept.xlsx"]
    assert res["invalid"][0]["file"] == "dept.xlsx"
