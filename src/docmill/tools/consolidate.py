"""`consolidate_workbooks` 업무 도구 (FR-53).

여러 부서가 보낸 엑셀을 하나로 합친다. 각 파일 첫 시트 1행이 머리글이고, 첫 파일 머리글이
표준 열이다. 규칙 기반이며(AI·엔진 호출 없음) 같은 입력이면 같은 셀 값을 낸다.
결과 첫 시트는 표준 열 + 마지막 `출처` 열(원본 파일 이름)이고, 행은 파일 순서·행 순서다.
숫자 칸마다 원본 파일·셀을 결과 옆 `<결과>.provenance.json`의 `numbers`에 기록한다 (FR-21 형식).
"""

# ruff: noqa: E501

from __future__ import annotations

import json
import math
import re
import shutil
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

from docmill.runlog import current_run_id, new_run_id
from docmill.tools.compare import _S, _cell_value, _col_index, _shared_strings, _sheet_parts
from docmill.tools.provenance import column_letter, dump, provenance_path

SOURCE_COLUMN = "출처"
_ZIP_DATE = (1980, 1, 1, 0, 0, 0)
_REF = re.compile(r"([A-Z]+)(\d+)")


class ConsolidateError(Exception):
    """취합을 할 수 없을 때의 한국어 사유와 실패한 단계."""

    def __init__(self, step: str, message: str) -> None:
        super().__init__(message)
        self.step = step
        self.message = message


@dataclass(frozen=True)
class Cell:
    """원본 셀 하나. `number`는 숫자로 읽히면 그 값이다."""

    ref: str
    text: str
    number: float | None


def _finite(raw: str) -> float | None:
    try:
        value = float(raw)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def _to_number(raw: str, kind: str | None) -> float | None:
    if raw.strip() == "":
        return None
    if kind in (None, "n"):
        return _finite(raw)
    if kind in ("s", "str", "inlineStr"):
        return _finite(raw.strip().replace(",", ""))
    return None


def read_first_sheet(path: Path) -> dict[int, dict[int, Cell]]:
    """첫 시트를 행 번호 → 열 번호 → 셀로 읽는다. 빈 칸은 넣지 않는다."""
    try:
        with zipfile.ZipFile(path) as archive:
            shared = _shared_strings(archive)
            parts = _sheet_parts(archive)
            if not parts:
                raise ConsolidateError("read", f"시트가 없다: {path.name}")
            root = ET.fromstring(archive.read(parts[0][1]))
    except (zipfile.BadZipFile, KeyError, ET.ParseError) as exc:
        raise ConsolidateError("read", f"엑셀 파일을 읽지 못했다: {path.name} ({exc})") from exc
    grid: dict[int, dict[int, Cell]] = {}
    for cell in root.iter(f"{_S}c"):
        match = _REF.fullmatch(cell.get("r", ""))
        text = _cell_value(cell, shared)
        if not match or text == "":
            continue
        row, col = int(match.group(2)), _col_index(match.group(1))
        grid.setdefault(row, {})[col] = Cell(
            cell.get("r", ""), text, _to_number(text, cell.get("t"))
        )
    return grid


def resolve_sources(sources: str | list[str], out: Path) -> list[Path]:
    """xlsx 경로 목록 또는 폴더 하나를 파일 목록(폴더면 이름순, out 제외)으로 바꾼다."""
    if isinstance(sources, str):
        folder = Path(sources)
        if not folder.is_dir():
            raise ConsolidateError("sources", f"폴더가 아니다: {sources}")
        skip = out.resolve()
        files = sorted(
            (
                p
                for p in folder.iterdir()
                if p.is_file()
                and p.suffix.lower() == ".xlsx"
                and not p.name.startswith(("~$", "."))
                and p.resolve() != skip
            ),
            key=lambda p: p.name,
        )
    else:
        files = [Path(s) for s in sources]
    if not files:
        raise ConsolidateError("sources", "취합할 xlsx 파일이 없다.")
    for f in files:
        if f.suffix.lower() != ".xlsx" or not f.is_file():
            raise ConsolidateError("sources", f"읽을 수 있는 .xlsx 파일이 아니다: {f}")
    return files


def _headers(grid: dict[int, dict[int, Cell]]) -> dict[int, str]:
    return {c: cell.text.strip() for c, cell in grid.get(1, {}).items() if cell.text.strip()}


def _numeric_columns(grid: dict[int, dict[int, Cell]], headers: dict[int, str]) -> set[str]:
    """첫 파일에서 값이 있는 칸의 과반이 숫자인 열 이름 (일부 오입력이 있어도 숫자 열로 본다)."""
    found: set[str] = set()
    for col, name in headers.items():
        cells = [row[col] for r, row in grid.items() if r > 1 and col in row]
        if cells and sum(c.number is not None for c in cells) * 2 > len(cells):
            found.add(name)
    return found


def _fmt(value: float) -> str:
    return str(int(value)) if value == int(value) else repr(value)


def _display(cell: Cell | None, numeric: bool = True) -> str:
    """키 비교용 표기. 숫자 열만 숫자로 정규화하고 텍스트 열은 원문을 유지한다."""
    if cell is None:
        return ""
    if numeric and cell.number is not None:
        return _fmt(cell.number)
    return cell.text.strip()


def _sheet_xml(rows: list[list[str | float | None]]) -> str:
    xml_rows = []
    for r, row in enumerate(rows, start=1):
        cells = []
        for c, value in enumerate(row, start=1):
            ref = f"{column_letter(c)}{r}"
            if value is None or value == "":
                continue
            if isinstance(value, float):
                cells.append(f'<c r="{ref}"><v>{_fmt(value)}</v></c>')
            else:
                cells.append(f'<c r="{ref}" t="inlineStr"><is><t>{escape(value)}</t></is></c>')
        xml_rows.append(f'<row r="{r}">{"".join(cells)}</row>')
    return "".join(xml_rows)


def _write_xlsx(path: Path, rows: list[list[str | float | None]], sheet: str = "취합") -> None:
    ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    rel_ns = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    pkg = "http://schemas.openxmlformats.org/package/2006/relationships"
    ct = "application/vnd.openxmlformats-officedocument.spreadsheetml"
    head = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    parts = {
        "[Content_Types].xml": (
            f'{head}<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            f'<Override PartName="/xl/workbook.xml" ContentType="{ct}.sheet.main+xml"/>'
            f'<Override PartName="/xl/worksheets/sheet1.xml" ContentType="{ct}.worksheet+xml"/>'
            "</Types>"
        ),
        "_rels/.rels": (
            f'{head}<Relationships xmlns="{pkg}"><Relationship Id="rId1" '
            f'Type="{rel_ns}/officeDocument" Target="xl/workbook.xml"/></Relationships>'
        ),
        "xl/workbook.xml": (
            f'{head}<workbook xmlns="{ns}" xmlns:r="{rel_ns}"><sheets>'
            f'<sheet name="{escape(sheet)}" sheetId="1" r:id="rId1"/></sheets></workbook>'
        ),
        "xl/_rels/workbook.xml.rels": (
            f'{head}<Relationships xmlns="{pkg}"><Relationship Id="rId1" '
            f'Type="{rel_ns}/worksheet" Target="worksheets/sheet1.xml"/></Relationships>'
        ),
        "xl/worksheets/sheet1.xml": (
            f'{head}<worksheet xmlns="{ns}"><sheetData>{_sheet_xml(rows)}</sheetData></worksheet>'
        ),
    }
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, body in parts.items():
            info = zipfile.ZipInfo(name, date_time=_ZIP_DATE)
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, body)


def _number_entry(cell: Cell, file: str, row: int, col: int) -> dict[str, Any]:
    value = cell.number if cell.number is not None else 0.0
    shown: int | float = int(value) if value == int(value) else value
    return {
        "value": shown,
        "kind": "table",
        "location": {"sheet": "취합", "cell": f"{column_letter(col)}{row}"},
        "source": {"file": file, "cell": cell.ref},
    }


@dataclass
class _State:
    """파일을 돌며 쌓는 취합 상태."""

    standard: list[str]
    numeric: set[str]
    key: list[str]
    body: list[list[str | float | None]]
    numbers: list[dict[str, Any]]
    result: dict[str, Any]
    keyed: dict[tuple[str, ...], list[str]]
    first_key_values: set[str]


def _map_columns(
    state: _State, name: str, headers: dict[int, str], mapping: dict[str, str]
) -> dict[str, int]:
    columns: dict[str, int] = {}
    for col in sorted(headers):
        target = mapping.get(headers[col], headers[col])
        if target in state.standard and target not in columns:
            columns[target] = col
        else:
            state.result["mismatched"].append({"file": name, "column": headers[col]})
    for std in state.standard:
        if std not in columns:
            state.result["mismatched"].append({"file": name, "column": std, "kind": "missing"})
    return columns


def _add_row(state: _State, name: str, cells: dict[str, Cell | None]) -> None:
    line: list[str | float | None] = []
    for out_col, std in enumerate(state.standard, start=1):
        cell = cells.get(std)
        if cell is None:
            line.append(None)
        elif std in state.numeric and cell.number is not None:
            line.append(cell.number)
            state.numbers.append(_number_entry(cell, name, len(state.body) + 2, out_col))
        else:
            line.append(cell.text.strip())
            if std in state.numeric:
                bad = {"file": name, "cell": cell.ref, "value": cell.text.strip()}
                state.result["invalid"].append(bad)
    line.append(name)
    state.body.append(line)
    if state.key:
        values = tuple(_display(cells.get(k), k in state.numeric) for k in state.key)
        state.keyed.setdefault(values, []).append(name)
    first = (state.key or state.standard)[0]
    state.first_key_values.add(_display(cells.get(first), first in state.numeric))


def _stage_input(work: Path, index: int, path: Path) -> Path:
    """입력 파일을 작업 폴더 안 순번 하위 폴더로 복사한다 (원본 이름 유지)."""
    target = work / "in" / str(index) / path.name
    target.parent.mkdir(parents=True)
    shutil.copyfile(path, target)
    return target


def _publish(
    work: Path,
    out_path: Path,
    rows: list[list[str | float | None]],
    numbers: list[dict[str, Any]],
) -> None:
    """산출물을 작업 폴더에서 만든 뒤 지정한 출력 경로로 옮긴다."""
    staged = work / "out" / out_path.name
    staged.parent.mkdir(parents=True)
    _write_xlsx(staged, rows)
    provenance_path(staged).write_bytes(dump(numbers))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(staged, out_path)
    shutil.copyfile(provenance_path(staged), provenance_path(out_path))


def consolidate(
    sources: str | list[str],
    out: str,
    key: list[str] | None = None,
    column_map: dict[str, str] | None = None,
    expected: list[str] | None = None,
) -> dict[str, Any]:
    """파일을 합쳐 out에 쓰고 결과 요약(mismatched·duplicates·invalid·missing)을 돌려준다."""
    out_path = Path(out)
    files = resolve_sources(sources, out_path)
    mapping = column_map or {}
    state = _State([], set(), list(key or []), [], [], {"mismatched": [], "invalid": []}, {}, set())
    with tempfile.TemporaryDirectory(prefix="docmill-consolidate-") as tmp:
        work = Path(tmp)
        for index, path in enumerate(files):
            grid = read_first_sheet(_stage_input(work, index, path))
            headers = _headers(grid)
            if index == 0:
                state.standard = list(dict.fromkeys(headers.values()))
                if not state.standard:
                    raise ConsolidateError("read", f"머리글(1행)이 없다: {path.name}")
                state.numeric = _numeric_columns(grid, headers)
                for k in state.key:
                    if k not in state.standard:
                        raise ConsolidateError("key", f"key 열이 표준 열에 없다: {k}")
            columns = _map_columns(state, path.name, headers, mapping)
            for r in sorted(r for r in grid if r > 1):
                cells = {n: grid[r].get(c) for n, c in columns.items()}
                if any(cells.values()):
                    _add_row(state, path.name, cells)
        _publish(work, out_path, [[*state.standard, SOURCE_COLUMN], *state.body], state.numbers)
    return {
        "output": str(out_path),
        "rows": len(state.body),
        "mismatched": state.result["mismatched"],
        "duplicates": [
            {"values": list(k), "files": v} for k, v in state.keyed.items() if len(v) > 1
        ],
        "invalid": state.result["invalid"],
        "missing": [v for v in dict.fromkeys(expected or []) if v not in state.first_key_values],
    }


def consolidate_workbooks(
    sources: str | list[str],
    out: str,
    key: list[str] | None = None,
    column_map: dict[str, str] | None = None,
    expected: list[str] | None = None,
) -> str:
    """여러 부서가 보낸 엑셀을 하나로 합친다 (규칙 기반, AI 없음).

    sources는 xlsx 경로 목록이거나 폴더 하나(폴더 안 xlsx를 이름순, out 제외)다. 각 파일 첫 시트
    1행을 머리글로 읽고 첫 파일 머리글을 표준 열로 삼으며, column_map({원래 이름: 표준 이름})으로
    이름이 다른 열을 맞춘다. 결과 xlsx 첫 시트는 표준 열 + 마지막 `출처` 열이다.
    key(열 이름 목록)가 같은 행은 duplicates, 숫자 열의 숫자가 아닌 값은 invalid(파일·셀),
    expected(첫 key 열에 있어야 할 값)에 없는 값은 missing, 표준에 없거나 빠진 열은 mismatched로
    돌려준다. 숫자 칸마다 원본 파일·셀을 `<out>.provenance.json`에 기록한다. 실패하면 error와
    step을 담는다.
    """
    run_id = current_run_id() or new_run_id()
    try:
        result = consolidate(sources, out, key, column_map, expected)
    except ConsolidateError as exc:
        result = {"error": exc.message, "step": exc.step}
    except Exception as exc:  # file failures must not kill the server
        result = {"error": f"{type(exc).__name__}: {exc}", "step": "unexpected"}
    result["run_id"] = run_id
    return json.dumps(result, ensure_ascii=False)
