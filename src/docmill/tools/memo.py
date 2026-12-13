"""`memo_to_ppt`·`memo_to_xlsx` 업무 도구 (FR-66).

메모 파일(`.md`·`.txt`)로 보고용 pptx나 표 xlsx를 만든다. AI가 메모를 정리한 구조
(`outline`·`table`)를 받을 수도 있고, 받지 않으면 규칙으로 나눈다. 결과에 들어간 숫자가
원본 메모에 없으면 파일을 만들지 않고 그 숫자와 위치를 돌려준다 (AI가 숫자를 지어내지 못하게).
같은 입력이면 같은 바이트의 파일을 만들고, 원본 메모는 읽기만 한다.
"""

from __future__ import annotations

import csv
import json
import math
import os
import re
import shutil
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from docmill.engines import get_tool
from docmill.engines.base import DirectToolCaller, EngineResult
from docmill.runlog import current_run_id, get_output_dir, new_run_id

MEMO_SUFFIXES = (".md", ".txt")
MAX_SLIDES = 100
MAX_ROWS = 10000
MAX_COLUMNS = 200

# Numbers as written in text: `1,200`, `30`, `-3.5`. A `-` counts as a sign only when it is
# glued to the digits and not preceded by a word character (`2024-05` and `- 5` have no sign).
_NUMBER = re.compile(r"(?:(?<!\w)-)?(?:\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)")
_CELL_NUMBER = re.compile(r"[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?")
_HEADING = re.compile(r"#{1,6}\s+(.*)")
_BULLET = re.compile(r"(?:[-*+]|\d+[.)])\s+(.*)")
_NAME_VALUE = re.compile(r"(?:[-*+]\s+)?([^:：|\t]+?)\s*[:：]\s*(\S.*)")
_PIPE_RULE = re.compile(r"\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)*\|?")

Cell = str | int | float


class MemoError(Exception):
    """메모로 문서를 만드는 단계 하나가 실패했을 때 발생한다. `step`은 실패한 단계 이름이다."""

    def __init__(self, step: str, message: str, extra: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.step = step
        self.message = message
        self.extra = extra or {}


@dataclass(frozen=True)
class Slide:
    """슬라이드 한 장의 제목과 항목."""

    title: str
    items: tuple[str, ...]


# ---------------------------------------------------------------- reading


def read_memo(memo: str) -> tuple[Path, str]:
    """메모 파일을 읽는다. `.md`·`.txt`가 아니거나 없으면 `MemoError`."""
    source = Path(memo)
    if source.suffix.lower() not in MEMO_SUFFIXES or not source.is_file():
        raise MemoError("input", f"읽을 수 있는 .md·.txt 메모 파일이 아니다: {memo}")
    try:
        text = source.read_bytes().decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise MemoError("input", f"메모를 UTF-8로 읽지 못했다: {exc}") from exc
    return source, text.replace("\r\n", "\n").replace("\r", "\n")


# ---------------------------------------------------------------- numbers


def _decimal(text: str) -> Decimal | None:
    try:
        value = Decimal(text.replace(",", ""))
    except InvalidOperation:
        return None
    return value if value.is_finite() else None


def memo_numbers(text: str) -> set[Decimal]:
    """메모에 적힌 숫자 값 모음 (`1,200`과 `1200`은 같은 값)."""
    found = (_decimal(m.group(0)) for m in _NUMBER.finditer(text))
    return {v for v in found if v is not None}


def _cell_numbers(value: Cell) -> list[tuple[str, Decimal]]:
    if isinstance(value, str):
        pairs = ((m.group(0), _decimal(m.group(0))) for m in _NUMBER.finditer(value))
        return [(shown, v) for shown, v in pairs if v is not None]
    shown = str(int(value)) if float(value).is_integer() else repr(value)
    number = _decimal(shown)
    return [(shown, number)] if number is not None else []


def unknown_numbers(known: set[Decimal], placed: list[tuple[str, Cell]]) -> list[dict[str, str]]:
    """결과에 들어갈 (위치, 값) 중 메모에 없는 숫자를 위치와 함께 돌려준다."""
    as_float = {float(k) for k in known}
    missing: list[dict[str, str]] = []
    for location, value in placed:
        for shown, number in _cell_numbers(value):
            # A float cell is the rounded form of the memo's exact decimal: compare as floats.
            found = value in as_float if isinstance(value, float) else number in known
            if not found:
                missing.append({"number": shown, "location": location})
    return missing


def _check_numbers(text: str, placed: list[tuple[str, Cell]]) -> None:
    missing = unknown_numbers(memo_numbers(text), placed)
    if missing:
        listed = ", ".join(f"{m['number']}({m['location']})" for m in missing)
        raise MemoError(
            "verify_numbers",
            f"메모에 없는 숫자가 있어 파일을 만들지 않았다: {listed}",
            {"unknown_numbers": missing},
        )


# ---------------------------------------------------------------- slides


def split_slides(text: str) -> list[Slide]:
    """규칙으로 메모를 슬라이드로 나눈다.

    `#` 제목 줄과 빈 줄이 슬라이드를 나누고, `-`·`*`·`1.` 줄은 항목이 된다. 제목이 없는
    슬라이드의 첫 일반 줄은 제목으로, 그 밖의 일반 줄은 항목으로 둔다.
    """
    slides: list[Slide] = []
    title: str | None = None
    items: list[str] = []

    def close() -> None:
        nonlocal title, items
        if title is not None or items:
            slides.append(Slide(title or "", tuple(items)))
        title, items = None, []

    for raw in text.split("\n"):
        line = raw.strip()
        if not line:
            close()
            continue
        heading = _HEADING.fullmatch(line)
        if heading:
            close()
            title = heading.group(1).strip()
            continue
        bullet = _BULLET.fullmatch(line)
        if bullet:
            items.append(bullet.group(1).strip())
        elif title is None and not items:
            title = line
        else:
            items.append(line)
    close()
    return slides


def _one_line(value: Any, what: str) -> str:
    if not isinstance(value, str):
        raise MemoError("arguments", f"{what}은(는) 문자열이어야 한다: {value!r}")
    return " ".join(value.split())


def parse_outline(outline: list[dict[str, Any]]) -> list[Slide]:
    """`outline`([{title, items}])을 슬라이드 목록으로 바꾼다. 형식이 틀리면 `MemoError`."""
    if not isinstance(outline, list):
        raise MemoError("arguments", "outline은 {title, items} 목록이어야 한다")
    slides: list[Slide] = []
    for no, entry in enumerate(outline, start=1):
        if not isinstance(entry, dict):
            raise MemoError("arguments", f"outline {no}번째 항목이 {{title, items}} 형식이 아니다")
        raw_items = entry.get("items", [])
        if not isinstance(raw_items, list):
            raise MemoError("arguments", f"outline {no}번째 items는 문자열 목록이어야 한다")
        title = _one_line(entry.get("title", ""), f"outline {no}번째 title")
        items = tuple(_one_line(i, f"outline {no}번째 items") for i in raw_items)
        slides.append(Slide(title, tuple(i for i in items if i)))
    return slides


def _slide_texts(slides: list[Slide]) -> list[tuple[str, Cell]]:
    placed: list[tuple[str, Cell]] = []
    for no, slide in enumerate(slides, start=1):
        placed.append((f"슬라이드 {no} 제목", slide.title))
        placed.extend((f"슬라이드 {no} 항목 {i}", t) for i, t in enumerate(slide.items, start=1))
    return placed


# ---------------------------------------------------------------- tables


def to_cell(text: str) -> Cell:
    """숫자로만 된 칸(`1,200`·`-3.5`)은 숫자로, 나머지는 앞뒤 공백을 뗀 글자로 바꾼다."""
    value = text.strip()
    if not _CELL_NUMBER.fullmatch(value):
        return value
    number = Decimal(value.replace(",", ""))
    return int(number) if number == number.to_integral_value() else float(number)


def _pipe_cells(line: str) -> list[str]:
    body = line.strip()
    body = body[1:] if body.startswith("|") else body
    body = body[:-1] if body.endswith("|") else body
    return [c.strip() for c in body.split("|")]


def _blocks(lines: list[str], keep: Callable[[str], bool]) -> list[list[str]]:
    """`keep`이 참인 줄이 이어진 묶음들을 문서 순서로 돌려준다."""
    blocks: list[list[str]] = []
    current: list[str] = []
    for line in lines:
        if keep(line):
            current.append(line)
        else:
            if current:
                blocks.append(current)
            current = []
    if current:
        blocks.append(current)
    return blocks


def _pipe_table(lines: list[str]) -> list[list[Cell]] | None:
    for block in _blocks(lines, lambda s: "|" in s):
        rows = [_pipe_cells(s) for s in block if not _PIPE_RULE.fullmatch(s.strip())]
        if len(rows) >= 2:
            header: list[Cell] = list(rows[0])
            return [header] + [[to_cell(c) for c in r] for r in rows[1:]]
    return None


def _split_table(lines: list[str], split: Callable[[str], list[str]]) -> list[list[Cell]] | None:
    for block in _blocks(lines, lambda s: len(split(s)) >= 2):
        rows = [split(s) for s in block]
        if len(rows) >= 2 and len({len(r) for r in rows}) == 1:
            return [[to_cell(c) for c in r] for r in rows]
    return None


def _tab_cells(line: str) -> list[str]:
    return [c.strip() for c in line.split("\t")] if "\t" in line else []


def _comma_cells(line: str) -> list[str]:
    if "," not in line or not line.strip():
        return []
    return [c.strip() for c in next(csv.reader([line]))]


def _name_value_table(lines: list[str]) -> list[list[Cell]] | None:
    pairs = [_NAME_VALUE.fullmatch(s.strip()) for s in lines]
    for block in _blocks(
        [s if m else "" for s, m in zip(lines, pairs, strict=True)], lambda s: bool(s)
    ):
        rows: list[list[Cell]] = []
        for line in block:
            match = _NAME_VALUE.fullmatch(line.strip())
            if match:
                rows.append([match.group(1).strip(), to_cell(match.group(2))])
        if rows:
            return rows
    return None


def find_table(text: str) -> tuple[str, list[list[Cell]]]:
    """메모 속 표를 찾는다. `|` 표 → 탭 구분 → `이름: 값` → 쉼표 구분 순서로 찾는다."""
    lines = text.split("\n")
    finders: tuple[tuple[str, Callable[[list[str]], list[list[Cell]] | None]], ...] = (
        ("pipe", _pipe_table),
        ("tab", lambda ls: _split_table(ls, _tab_cells)),
        ("name_value", _name_value_table),
        ("comma", lambda ls: _split_table(ls, _comma_cells)),
    )
    for kind, finder in finders:
        rows = finder(lines)
        if rows:
            return kind, rows
    raise MemoError("extract", "메모에서 표(`|` 표, 탭·쉼표 구분 줄, `이름: 값` 줄)를 찾지 못했다")


def _table_cell(value: Any, where: str) -> Cell:
    if isinstance(value, bool) or not isinstance(value, str | int | float):
        raise MemoError("arguments", f"table {where} 값은 글자나 숫자여야 한다: {value!r}")
    if isinstance(value, float) and not math.isfinite(value):
        raise MemoError("arguments", f"table {where} 값이 유한한 숫자가 아니다: {value!r}")
    return to_cell(value) if isinstance(value, str) else value


def parse_table(table: dict[str, Any]) -> list[list[Cell]]:
    """`table`({columns, rows})을 머리글 행 + 데이터 행 목록으로 바꾼다."""
    if not isinstance(table, dict):
        raise MemoError("arguments", "table은 {columns, rows} 형식이어야 한다")
    columns, rows = table.get("columns", []), table.get("rows", [])
    if not isinstance(columns, list) or not isinstance(rows, list):
        raise MemoError("arguments", "table의 columns·rows는 목록이어야 한다")
    if not all(isinstance(c, str) for c in columns):
        raise MemoError("arguments", "table의 columns는 문자열 목록이어야 한다")
    body: list[list[Cell]] = []
    for r, row in enumerate(rows, start=1):
        if not isinstance(row, list):
            raise MemoError("arguments", f"table rows {r}번째 행이 목록이 아니다")
        body.append([_table_cell(v, f"rows {r}행 {c}열") for c, v in enumerate(row, start=1)])
    header: list[Cell] = [c.strip() for c in columns]
    return ([header] if header else []) + body


def column_letter(index: int) -> str:
    """1 → A, 27 → AA."""
    letters = ""
    while index > 0:
        index, rest = divmod(index - 1, 26)
        letters = chr(ord("A") + rest) + letters
    return letters


def _table_texts(rows: list[list[Cell]]) -> list[tuple[str, Cell]]:
    return [
        (f"{column_letter(c)}{r}", value)
        for r, row in enumerate(rows, start=1)
        for c, value in enumerate(row, start=1)
    ]


# ---------------------------------------------------------------- writing


def _engine_json(result: EngineResult, step: str) -> dict[str, Any]:
    if not result.ok:
        raise MemoError(step, result.message)
    try:
        data = json.loads(result.output) if isinstance(result.output, str) else result.output
    except ValueError as exc:
        raise MemoError(step, f"엔진 응답을 해석하지 못했다: {exc}") from exc
    return data if isinstance(data, dict) else {}


def _call(engine: DirectToolCaller, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
    return _engine_json(engine.call_tool(tool, arguments), tool)


def _build_deck(slides: list[Slide], target: Path, workdir: Path) -> None:
    with get_tool(target, workdir) as deck:
        _call(deck, "new_presentation", {"blank": True})
        for slide in slides:
            if slide.items:
                args = {"layout": "titleAndContent", "title": slide.title}
                _call(deck, "add_slide", {**args, "body": "\n".join(slide.items)})
            else:
                _call(deck, "add_slide", {"layout": "title", "title": slide.title})
        _engine_json(deck.save(target), "save_presentation")


def _build_workbook(rows: list[list[Cell]], target: Path, workdir: Path) -> None:
    width = max(len(r) for r in rows)
    padded = [list(r) + [""] * (width - len(r)) for r in rows]
    with get_tool(target, workdir) as grid:
        _call(grid, "new_workbook", {})
        _call(grid, "write_range", {"range": "A1", "values": padded})
        _engine_json(grid.save(target), "save_workbook")


def _publish(built: Path, out_dir: str | None, stem: str, suffix: str) -> Path:
    """산출물을 호출마다 고유한 임시 파일로 복사한 뒤, 기존 파일을 덮어쓰지 않고 게시한다.

    `os.link`는 대상이 이미 있으면 실패하므로, 같은 이름이 있으면 `이름 (2)`처럼
    다음 번호로 다시 시도한다. 성공하든 실패하든 임시 파일은 지운다.
    """
    folder = Path(out_dir) if out_dir else get_output_dir()
    folder.mkdir(parents=True, exist_ok=True)
    fd, partial_name = tempfile.mkstemp(dir=folder, prefix=".memo-", suffix=".part")
    os.close(fd)
    partial = Path(partial_name)
    try:
        shutil.copyfile(built, partial)
        number = 1
        while True:
            name = f"{stem}{suffix}" if number == 1 else f"{stem} ({number}){suffix}"
            final = folder / name
            try:
                os.link(partial, final)
            except FileExistsError:
                number += 1
                continue
            return final
    finally:
        partial.unlink(missing_ok=True)


def _make(build: Callable[[Path, Path], None], out_dir: str | None, stem: str, suffix: str) -> Path:
    with tempfile.TemporaryDirectory(prefix="docmill-memo-") as tmp:
        workdir = Path(tmp).resolve()
        built = workdir / f"memo{suffix}"
        build(built, workdir)
        return _publish(built, out_dir, stem, suffix)


def _ppt(memo: str, outline: list[dict[str, Any]] | None, out_dir: str | None) -> dict[str, Any]:
    source, text = read_memo(memo)
    slides = parse_outline(outline) if outline is not None else split_slides(text)
    if not slides:
        raise MemoError("extract", "메모에서 슬라이드로 만들 내용을 찾지 못했다")
    if len(slides) > MAX_SLIDES:
        raise MemoError("arguments", f"슬라이드는 {MAX_SLIDES}장까지 만들 수 있다: {len(slides)}")
    _check_numbers(text, _slide_texts(slides))
    final = _make(lambda t, w: _build_deck(slides, t, w), out_dir, source.stem, ".pptx")
    return {
        "path": str(final),
        "summary": f"슬라이드 {len(slides)}장 ({'outline' if outline is not None else '규칙'})",
        "slides": [{"title": s.title, "items": list(s.items)} for s in slides],
    }


def _xlsx(memo: str, table: dict[str, Any] | None, out_dir: str | None) -> dict[str, Any]:
    source, text = read_memo(memo)
    kind, rows = ("table", parse_table(table)) if table is not None else find_table(text)
    rows = [r for r in rows if r]
    if not rows:
        raise MemoError("extract", "표에 넣을 행이 없다")
    width = max(len(r) for r in rows)
    if len(rows) > MAX_ROWS or width > MAX_COLUMNS:
        raise MemoError("arguments", f"표는 {MAX_ROWS}행·{MAX_COLUMNS}열까지 만들 수 있다")
    _check_numbers(text, _table_texts(rows))
    final = _make(lambda t, w: _build_workbook(rows, t, w), out_dir, source.stem, ".xlsx")
    return {
        "path": str(final),
        "summary": f"{len(rows)}행 {width}열 표 ({kind})",
        "source": kind,
        "rows": len(rows),
        "columns": width,
    }


def _respond(run: Callable[[], dict[str, Any]]) -> str:
    run_id = current_run_id() or new_run_id()
    try:
        result = {**run(), "run_id": run_id}
    except MemoError as exc:
        result = {"error": exc.message, "step": exc.step, **exc.extra, "run_id": run_id}
    except Exception as exc:  # engine or file failures must not kill the server
        result = {"error": f"{type(exc).__name__}: {exc}", "step": "unexpected", "run_id": run_id}
    return json.dumps(result, ensure_ascii=False)


def memo_to_ppt(
    memo: str, outline: list[dict[str, Any]] | None = None, out_dir: str | None = None
) -> str:
    """메모 파일(.md·.txt)로 보고용 pptx를 만든다.

    outline([{"title": 제목, "items": [항목, ...]}])을 주면 그 순서대로 슬라이드를 만들고,
    주지 않으면 `#` 제목과 빈 줄로 슬라이드를 나누고 `-`·`*`·`1.` 줄을 항목으로 둔다.
    슬라이드에 들어갈 숫자가 원본 메모에 없으면 파일을 만들지 않고 unknown_numbers에
    그 숫자와 위치를 돌려준다. 결과는 out_dir(없으면 기본 출력 폴더)에 `<메모 이름>.pptx`로
    저장하며 원본 메모는 바꾸지 않는다. 결과는 JSON 문자열(path·slides·run_id)이고,
    실패하면 error와 실패한 단계(step)를 담는다.
    """
    return _respond(lambda: _ppt(memo, outline, out_dir))


def memo_to_xlsx(memo: str, table: dict[str, Any] | None = None, out_dir: str | None = None) -> str:
    """메모 파일(.md·.txt) 속 표로 xlsx를 만든다. 숫자 칸은 숫자로 저장한다.

    table({"columns": [열 이름, ...], "rows": [[값, ...], ...]})을 주면 그 표를 쓰고,
    주지 않으면 메모에서 `|` 표, 탭 구분 줄, `이름: 값` 줄, 쉼표 구분 줄 순서로 표를 찾는다.
    표에 들어갈 숫자가 원본 메모에 없으면 파일을 만들지 않고 unknown_numbers에 그 숫자와
    셀 위치를 돌려준다. 결과는 out_dir(없으면 기본 출력 폴더)에 `<메모 이름>.xlsx`로
    저장하며 원본 메모는 바꾸지 않는다. 결과는 JSON 문자열(path·rows·columns·run_id)이고,
    실패하면 error와 실패한 단계(step)를 담는다.
    """
    return _respond(lambda: _xlsx(memo, table, out_dir))
