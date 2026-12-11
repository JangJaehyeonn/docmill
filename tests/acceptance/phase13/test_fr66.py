"""FR-66 메모로 PPT·엑셀 만들기 (memo_to_ppt, memo_to_xlsx) 인수 테스트 (초안).

필요한 샘플: 없음 (메모는 테스트가 만든다).
가정(구현 방법이 정해지면 맞춰 고친다):
- 도구 인자: memo_to_ppt(`memo`: 메모 경로, `outline`: [{"title", "items": [...]}] 선택, `out_dir` 선택),
  memo_to_xlsx(`memo`, `table`: {"columns": [...], "rows": [[...]]} 선택, `out_dir` 선택).
- 결과는 JSON 텍스트이며 성공 시 `path`·`run_id`, 실패 시 `error`와 없는 숫자·위치 정보.
- 슬라이드 글은 `ppt/slides/slide*.xml`의 `<a:t>`, 엑셀 값은 sheet1.xml과 sharedStrings로 읽는다.
- 같은 입력이면 같은 결과: 두 번 부른 결과를 서로 다른 out_dir에 저장해 바이트를 비교한다.
- studio: 에이전트가 `mcp__docmill__memo_to_ppt` 도구 결과 `{"path": pptx}`를 내면 새 탭으로 열린다.
"""

# ruff: noqa: E501

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import re
import sys
import textwrap
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

# draft 폴더에는 conftest가 없으므로 인수 테스트의 studio 픽스처를 가져온다.
_spec = importlib.util.spec_from_file_location(
    "_acceptance_conftest", Path(__file__).resolve().parents[2] / "acceptance" / "conftest.py"
)
assert _spec is not None and _spec.loader is not None
_conftest = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_conftest)
start_studio = _conftest.start_studio
page = _conftest.page

NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
PPT_MEMO = "# 3분기 회고\n- 매출 1,200 달성\n\n# 다음 계획\n- 신규 고객 30곳\n"


async def _call(home: Path, name: str, args: dict[str, Any]) -> dict[str, Any]:
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "docmill.cli", "mcp"],
        env={**os.environ, "DOCMILL_HOME": str(home)},
        cwd=str(home),
    )
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        result = await session.call_tool(name, args)
    text = "".join(getattr(c, "text", "") for c in result.content)
    return dict(json.loads(text))


def _tool(home: Path, name: str, **args: Any) -> dict[str, Any]:
    return asyncio.run(asyncio.wait_for(_call(home, name, args), 90))


def _memo(folder: Path, text: str, name: str = "메모.md") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text(text, encoding="utf-8")
    return path


def _slides(pptx: Path) -> list[str]:
    """슬라이드 번호 순으로 슬라이드마다 글자 전체를 돌려준다."""
    with zipfile.ZipFile(pptx) as z:
        names = sorted(
            (n for n in z.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
            key=lambda n: int(re.findall(r"\d+", n)[0]),
        )
        return [
            " ".join(re.findall(r"<a:t>([^<]*)</a:t>", z.read(n).decode("utf-8"))) for n in names
        ]


def _sheet(xlsx: Path) -> list[list[tuple[str, str]]]:
    """행마다 (셀 종류, 값) 목록을 돌려준다. 종류: 'num' | 'str'."""
    with zipfile.ZipFile(xlsx) as z:
        strings: list[str] = []
        if "xl/sharedStrings.xml" in z.namelist():
            root = ET.fromstring(z.read("xl/sharedStrings.xml"))
            strings = ["".join(t.text or "" for t in si.iter(f"{{{NS['m']}}}t")) for si in root]
        sheet = ET.fromstring(z.read("xl/worksheets/sheet1.xml"))
    rows: list[list[tuple[str, str]]] = []
    for row in sheet.iter(f"{{{NS['m']}}}row"):
        cells: list[tuple[str, str]] = []
        for c in row.findall("m:c", NS):
            inline = c.find("m:is", NS)
            v = c.find("m:v", NS)
            if inline is not None:
                cells.append(("str", "".join(x.text or "" for x in inline.iter(f"{{{NS['m']}}}t"))))
            elif v is not None and v.text is not None:
                if c.get("t") == "s":
                    cells.append(("str", strings[int(v.text)]))
                else:
                    cells.append(("num", v.text))
        rows.append(cells)
    return rows


@pytest.mark.fr("FR-66")
def test_memo_to_ppt_splits_slides_by_heading(tmp_path: Path) -> None:
    out = _tool(tmp_path, "memo_to_ppt", memo=str(_memo(tmp_path / "in", PPT_MEMO)))
    path = Path(out["path"])
    assert path.suffix == ".pptx" and path.exists()
    slides = _slides(path)
    assert len(slides) == 2
    assert "3분기 회고" in slides[0] and "매출 1,200 달성" in slides[0]
    assert "다음 계획" in slides[1] and "신규 고객 30곳" in slides[1]


@pytest.mark.fr("FR-66")
def test_outline_order_is_used(tmp_path: Path) -> None:
    outline = [
        {"title": "다음 계획", "items": ["신규 고객 30곳"]},
        {"title": "3분기 회고", "items": ["매출 1,200 달성"]},
    ]
    memo = _memo(tmp_path / "in", PPT_MEMO)
    out = _tool(tmp_path, "memo_to_ppt", memo=str(memo), outline=outline)
    slides = _slides(Path(out["path"]))
    assert len(slides) == 2
    assert "다음 계획" in slides[0] and "신규 고객 30곳" in slides[0]
    assert "3분기 회고" in slides[1] and "매출 1,200 달성" in slides[1]


@pytest.mark.fr("FR-66")
def test_outline_with_invented_number_creates_no_file_and_reports_number(tmp_path: Path) -> None:
    outline = [{"title": "3분기 회고", "items": ["매출 9,999 달성"]}]
    memo = _memo(tmp_path / "in", PPT_MEMO)
    out = _tool(
        tmp_path,
        "memo_to_ppt",
        memo=str(memo),
        outline=outline,
        out_dir=str(tmp_path / "out"),
    )
    assert "error" in out or "path" not in out
    text = json.dumps(out, ensure_ascii=False)
    assert "9,999" in text or "9999" in text
    assert not list(tmp_path.rglob("*.pptx"))


@pytest.mark.fr("FR-66")
def test_name_value_lines_become_two_column_numeric_table(tmp_path: Path) -> None:
    memo = _memo(tmp_path / "in", "사과: 10\n배: 20\n감: 30\n귤: 40\n포도: 50\n")
    out = _tool(tmp_path, "memo_to_xlsx", memo=str(memo))
    rows = _sheet(Path(out["path"]))
    assert len(rows) == 5 and all(len(r) == 2 for r in rows)
    assert [r[0][1] for r in rows] == ["사과", "배", "감", "귤", "포도"]
    assert all(r[1][0] == "num" for r in rows)
    assert [float(r[1][1]) for r in rows] == [10, 20, 30, 40, 50]


@pytest.mark.fr("FR-66")
def test_pipe_table_keeps_header_first_and_rows_as_is(tmp_path: Path) -> None:
    memo = _memo(
        tmp_path / "in",
        "회의 정리\n\n| 부서 | 매출 |\n| --- | --- |\n| 영업 | 120 |\n| 개발 | 80 |\n",
    )
    out = _tool(tmp_path, "memo_to_xlsx", memo=str(memo))
    rows = _sheet(Path(out["path"]))
    assert len(rows) == 3
    assert [c[1] for c in rows[0]] == ["부서", "매출"]
    assert [c[1] for c in rows[1]] == ["영업", "120"]
    assert [c[1] for c in rows[2]] == ["개발", "80"]
    assert rows[1][1][0] == "num"


@pytest.mark.fr("FR-66")
def test_xlsx_table_argument_with_invented_number_is_rejected(tmp_path: Path) -> None:
    memo = _memo(tmp_path / "in", "영업: 120\n개발: 80\n")
    table = {"columns": ["부서", "매출"], "rows": [["영업", 120], ["개발", 777]]}
    out = _tool(tmp_path, "memo_to_xlsx", memo=str(memo), table=table, out_dir=str(tmp_path / "o"))
    assert "777" in json.dumps(out, ensure_ascii=False)
    assert not list(tmp_path.rglob("*.xlsx"))


@pytest.mark.fr("FR-66")
@pytest.mark.parametrize("tool", ["memo_to_ppt", "memo_to_xlsx"])
def test_same_input_gives_identical_bytes_and_memo_is_unchanged(tmp_path: Path, tool: str) -> None:
    text = PPT_MEMO if tool == "memo_to_ppt" else "영업: 120\n개발: 80\n"
    memo = _memo(tmp_path / "in", text)
    before = memo.read_bytes()
    a = _tool(tmp_path, tool, memo=str(memo), out_dir=str(tmp_path / "a"))
    b = _tool(tmp_path, tool, memo=str(memo), out_dir=str(tmp_path / "b"))
    assert Path(a["path"]).read_bytes() == Path(b["path"]).read_bytes()
    assert memo.read_bytes() == before


_FAKE = textwrap.dedent(
    """
    import json, sys
    def _read_stdin(timeout=2.0):
        import os, select
        fd = sys.stdin.fileno()
        chunks = []
        while select.select([fd], [], [], timeout)[0]:
            b = os.read(fd, 65536)
            if not b:
                break
            chunks.append(b)
        return b"".join(chunks).decode("utf-8", "replace")
    cfg = json.load(open(sys.argv[1], encoding="utf-8"))
    _read_stdin()
    def emit(o):
        print(json.dumps(o, ensure_ascii=False), flush=True)
    emit({"type": "system", "subtype": "init"})
    emit({"type": "assistant", "message": {"role": "assistant", "content": [
        {"type": "tool_use", "id": "t0", "name": "mcp__docmill__memo_to_ppt", "input": {"memo": cfg["memo"]}}]}})
    emit({"type": "user", "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "t0",
         "content": [{"type": "text", "text": json.dumps({"path": cfg["pptx"]}, ensure_ascii=False)}]}]}})
    emit({"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "만들었어요"}]}})
    emit({"type": "result", "subtype": "success", "result": "만들었어요"})
    """
)


@pytest.mark.fr("FR-66")
def test_studio_opens_memo_to_ppt_result_in_new_tab(
    start_studio: Callable[..., str], page: Any, tmp_path: Path
) -> None:
    ws = tmp_path / "ws"
    memo = _memo(ws, PPT_MEMO, "회고.md")
    # 실제 도구로 결과 pptx를 미리 만들어 두고, 가짜 에이전트는 그 경로를 도구 결과로 돌려준다.
    made = _tool(tmp_path, "memo_to_ppt", memo=str(memo), out_dir=str(ws))
    script = tmp_path / "fake.py"
    script.write_text(_FAKE, encoding="utf-8")
    conf = tmp_path / "cfg.json"
    conf.write_text(json.dumps({"memo": str(memo), "pptx": made["path"]}), encoding="utf-8")
    env = {"DOCMILL_STUDIO_AGENT_CMD": f'"{sys.executable}" "{script}" "{conf}"'}
    page.goto(start_studio(workspace=ws, env=env))
    page.get_by_role("listitem").filter(has_text="회고.md").first.click()
    page.get_by_role("tab", name="회고.md").wait_for()
    page.get_by_label("메시지").fill("PPT로 만들어 줘")
    page.get_by_role("button", name="보내기", exact=True).click()
    page.get_by_role("tab", name=Path(made["path"]).name).wait_for(timeout=60_000)
