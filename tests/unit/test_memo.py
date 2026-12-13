import json
import re
import zipfile
from decimal import Decimal
from pathlib import Path

import pytest

from docmill.tools.memo import (
    MemoError,
    Slide,
    find_table,
    memo_numbers,
    memo_to_ppt,
    memo_to_xlsx,
    parse_outline,
    parse_table,
    split_slides,
    to_cell,
    unknown_numbers,
)

PPT_MEMO = "# 3분기 회고\n- 매출 1,200 달성\n\n# 다음 계획\n- 신규 고객 30곳\n"


def _memo(tmp_path: Path, text: str, name: str = "메모.md") -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def _slide_texts(pptx: Path) -> list[str]:
    with zipfile.ZipFile(pptx) as z:
        names = sorted(
            (n for n in z.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
            key=lambda n: int(re.findall(r"\d+", n)[0]),
        )
        return [" ".join(re.findall(r"<a:t>([^<]*)</a:t>", z.read(n).decode())) for n in names]


def test_split_slides_by_heading_and_blank_line() -> None:
    assert split_slides(PPT_MEMO) == [
        Slide("3분기 회고", ("매출 1,200 달성",)),
        Slide("다음 계획", ("신규 고객 30곳",)),
    ]


def test_split_slides_bullet_kinds_and_plain_lines() -> None:
    text = "회의 메모\n* 하나\n1. 둘\n2) 셋\n그냥 줄\n\n\n- 넷\n"
    assert split_slides(text) == [
        Slide("회의 메모", ("하나", "둘", "셋", "그냥 줄")),
        Slide("", ("넷",)),
    ]


def test_split_slides_heading_without_blank_line_starts_new_slide() -> None:
    assert split_slides("# 가\n- 1\n## 나\n") == [Slide("가", ("1",)), Slide("나", ())]


def test_parse_outline_keeps_order_and_rejects_bad_shape() -> None:
    outline = [{"title": "B", "items": ["y"]}, {"title": "A", "items": []}]
    assert parse_outline(outline) == [Slide("B", ("y",)), Slide("A", ())]
    with pytest.raises(MemoError):
        parse_outline([{"title": "A", "items": "x"}])
    with pytest.raises(MemoError):
        parse_outline(["A"])  # type: ignore[list-item]


def test_memo_numbers_treat_commas_as_same_value() -> None:
    assert memo_numbers("매출 1,200, 비용 3.50") == {Decimal(1200), Decimal("3.5")}


def test_unknown_numbers_report_value_and_location() -> None:
    known = memo_numbers("매출 1,200")
    placed = [("슬라이드 1 항목 1", "매출 1200"), ("B2", 9999), ("B3", "9,999 원")]
    assert unknown_numbers(known, placed) == [
        {"number": "9999", "location": "B2"},
        {"number": "9,999", "location": "B3"},
    ]


def test_to_cell_converts_only_whole_numbers() -> None:
    assert to_cell(" 1,200 ") == 1200
    assert to_cell("-3.5") == -3.5
    assert to_cell("30곳") == "30곳"
    assert to_cell("2024-01-01") == "2024-01-01"


def test_find_table_name_value_lines() -> None:
    kind, rows = find_table("사과: 10\n배: 20\n")
    assert kind == "name_value" and rows == [["사과", 10], ["배", 20]]


def test_find_table_pipe_keeps_header_text() -> None:
    kind, rows = find_table("정리\n\n| 연도 | 매출 |\n|:---|---:|\n| 2024 | 1,200 |\n")
    assert kind == "pipe" and rows == [["연도", "매출"], [2024, 1200]]


def test_find_table_tab_and_comma() -> None:
    assert find_table("a\tb\n1\t2\n") == ("tab", [["a", "b"], [1, 2]])
    assert find_table("이름,점수\n가,3\n") == ("comma", [["이름", "점수"], ["가", 3]])


def test_find_table_without_table_fails() -> None:
    with pytest.raises(MemoError):
        find_table("그냥 글\n")


def test_parse_table_validates_values() -> None:
    assert parse_table({"columns": ["a"], "rows": [["1"], [2.5]]}) == [["a"], [1], [2.5]]
    with pytest.raises(MemoError):
        parse_table({"columns": ["a"], "rows": [[True]]})
    with pytest.raises(MemoError):
        parse_table({"columns": ["a"], "rows": [[float("nan")]]})


def test_memo_to_ppt_builds_slides_and_is_reproducible(tmp_path: Path) -> None:
    memo = _memo(tmp_path, PPT_MEMO)
    before = memo.read_bytes()
    a = json.loads(memo_to_ppt(str(memo), out_dir=str(tmp_path / "a")))
    b = json.loads(memo_to_ppt(str(memo), out_dir=str(tmp_path / "b")))
    assert Path(a["path"]).name == "메모.pptx"
    assert Path(a["path"]).read_bytes() == Path(b["path"]).read_bytes()
    assert memo.read_bytes() == before
    slides = _slide_texts(Path(a["path"]))
    assert len(slides) == 2 and "매출 1,200 달성" in slides[0]


def test_memo_to_ppt_does_not_overwrite_existing_result(tmp_path: Path) -> None:
    memo = _memo(tmp_path, PPT_MEMO)
    first = json.loads(memo_to_ppt(str(memo), out_dir=str(tmp_path)))
    second = json.loads(memo_to_ppt(str(memo), out_dir=str(tmp_path)))
    assert Path(first["path"]).name == "메모.pptx"
    assert Path(second["path"]).name == "메모 (2).pptx"


def test_memo_to_ppt_rejects_invented_number(tmp_path: Path) -> None:
    memo = _memo(tmp_path, PPT_MEMO)
    outline = [{"title": "회고", "items": ["매출 9,999 달성"]}]
    out = json.loads(memo_to_ppt(str(memo), outline=outline, out_dir=str(tmp_path / "o")))
    assert out["step"] == "verify_numbers"
    assert out["unknown_numbers"] == [{"number": "9,999", "location": "슬라이드 1 항목 1"}]
    assert not (tmp_path / "o").exists() or not list((tmp_path / "o").iterdir())


def test_memo_to_ppt_rejects_non_memo_file(tmp_path: Path) -> None:
    other = tmp_path / "a.docx"
    other.write_bytes(b"x")
    out = json.loads(memo_to_ppt(str(other)))
    assert out["step"] == "input" and "run_id" in out


def test_memo_to_xlsx_writes_numbers(tmp_path: Path) -> None:
    memo = _memo(tmp_path, "영업: 120\n개발: 80\n", "표.txt")
    out = json.loads(memo_to_xlsx(str(memo), out_dir=str(tmp_path / "o")))
    assert out["rows"] == 2 and out["columns"] == 2 and out["source"] == "name_value"
    with zipfile.ZipFile(out["path"]) as z:
        sheet = z.read("xl/worksheets/sheet1.xml").decode()
    assert re.search(r'<c r="B1"[^>]*><v>120</v>', sheet)
    assert 't="s"' not in re.search(r'<c r="B1"[^>]*>', sheet).group(0)  # type: ignore[union-attr]


def test_memo_to_xlsx_rejects_invented_number_in_table(tmp_path: Path) -> None:
    memo = _memo(tmp_path, "영업: 120\n")
    table = {"columns": ["부서", "매출"], "rows": [["영업", 120], ["개발", 777]]}
    out = json.loads(memo_to_xlsx(str(memo), table=table, out_dir=str(tmp_path / "o")))
    assert out["unknown_numbers"] == [{"number": "777", "location": "B3"}]
    assert not list(tmp_path.rglob("*.xlsx"))


def test_sign_must_match_memo() -> None:
    known = memo_numbers("이익: 5\n- 항목 7\n2024-05")
    assert known == {Decimal(5), Decimal(7), Decimal(2024)}
    assert unknown_numbers(known, [("a", "이익 -5")]) == [{"number": "-5", "location": "a"}]
    assert unknown_numbers(known, [("a", -5)]) == [{"number": "-5", "location": "a"}]
    assert unknown_numbers(memo_numbers("손실 -5"), [("a", -5), ("b", "손실 -5")]) == []


def test_long_decimal_in_memo_is_accepted(tmp_path: Path) -> None:
    memo = _memo(tmp_path, "항목 | 값\n--- | ---\n비율 | 0.12345678901234567\n")
    result = json.loads(memo_to_xlsx(str(memo), out_dir=str(tmp_path / "out")))
    assert "error" not in result


def test_pipe_table_without_leading_pipe() -> None:
    kind, rows = find_table("부서 | 매출\n--- | ---\n영업 | 120\n")
    assert kind == "pipe"
    assert rows == [["부서", "매출"], ["영업", 120]]


def test_publish_never_overwrites_and_leaves_no_partial(tmp_path: Path) -> None:
    out = tmp_path / "out"
    memo = _memo(tmp_path, PPT_MEMO)
    first = json.loads(memo_to_ppt(str(memo), out_dir=str(out)))["path"]
    second = json.loads(memo_to_ppt(str(memo), out_dir=str(out)))["path"]
    assert first != second
    assert sorted(p.name for p in out.iterdir()) == ["메모 (2).pptx", "메모.pptx"]
