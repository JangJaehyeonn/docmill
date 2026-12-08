"""문서 본문을 검색용 청크로 나눈다 (FR-58).

- 엑셀: 시트마다 머리글 다음 행을 `XLSX_ROWS_PER_CHUNK`개씩 묶는다. 위치는 `{sheet, range}`.
- PPT: 슬라이드 하나가 청크 하나다. 위치는 `{slide}` (1부터).
- 워드·한글: 이어지는 문단을 `PARAGRAPHS_PER_CHUNK`개(또는 `CHUNK_CHARS`자)까지 묶는다.
  위치는 `{paragraph, paragraph_end}`이며 FR-47 문장 출처처럼 0부터 센다.
  한글은 첫 문단으로 편집기가 바로 이동할 수 있게 `hwp`(구역·문단·길이)를 덧붙인다.

위치 형식은 FR-47 문장 출처(`sheet`·`range`·`paragraph`·`hwp`)와 같다.
읽기는 표준 라이브러리(zip·XML)와 rhwp 어댑터만 쓰며 같은 파일이면 같은 청크를 같은 순서로 낸다.
"""

from __future__ import annotations

import io
import tempfile
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from docmill.tools.compare import _cell_value, _row_col, _shared_strings, _sheet_parts
from docmill.tools.hwp import HwpError, is_hwp, read_hwp_lines
from docmill.tools.provenance import column_letter, slide_parts
from docmill.tools.tasks import TaskError, hwp_targets, source_paragraphs

SUFFIXES = (".xlsx", ".pptx", ".docx", ".hwp", ".hwpx")
XLSX_ROWS_PER_CHUNK = 10
PARAGRAPHS_PER_CHUNK = 5
CHUNK_CHARS = 800

_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


class ChunkError(Exception):
    """문서를 청크로 나누지 못했을 때의 이유를 담는다."""


@dataclass(frozen=True)
class Chunk:
    """청크 하나: 본문 글과 문서 안 위치."""

    text: str
    location: dict[str, Any]


# ── 엑셀 ────────────────────────────────────────────────────────────────


def _sheet_rows(root: ET.Element, shared: list[str]) -> list[tuple[int, dict[int, str]]]:
    rows: dict[int, dict[int, str]] = {}
    for cell in root.iter(f"{_S}c"):
        row, col = _row_col(cell.get("r", ""))
        value = _cell_value(cell, shared).strip()
        if row > 0 and col > 0 and value:
            rows.setdefault(row, {})[col] = value
    return sorted(rows.items())


def _row_text(cells: dict[int, str], header: dict[int, str]) -> str:
    parts = []
    for col, value in sorted(cells.items()):
        label = header.get(col, "")
        parts.append(f"{label}: {value}" if label and label != value else value)
    return " | ".join(parts)


def _row_chunk(
    sheet: str, group: list[tuple[int, dict[int, str]]], header: dict[int, str]
) -> Chunk:
    cols = [c for _, cells in group for c in cells]
    first, last = group[0][0], group[-1][0]
    rng = f"{column_letter(min(cols))}{first}:{column_letter(max(cols))}{last}"
    lines = [sheet, *(_row_text(cells, header) for _, cells in group)]
    return Chunk("\n".join(lines), {"sheet": sheet, "range": rng})


def xlsx_chunks(data: bytes) -> list[Chunk]:
    """엑셀 시트마다 머리글을 붙인 행 묶음 청크를 만든다."""
    chunks: list[Chunk] = []
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        shared = _shared_strings(archive)
        for sheet, part in _sheet_parts(archive):
            rows = _sheet_rows(ET.fromstring(archive.read(part)), shared)
            if not rows:
                continue
            header = rows[0][1]
            body = rows[1:] or rows[:1]
            for start in range(0, len(body), XLSX_ROWS_PER_CHUNK):
                group = body[start : start + XLSX_ROWS_PER_CHUNK]
                chunks.append(_row_chunk(sheet, group, header))
    return chunks


# ── PPT ─────────────────────────────────────────────────────────────────


def _paragraph_text(para: ET.Element) -> str:
    parts = [
        (e.text or "") if e.tag == f"{_A}t" else " "
        for e in para.iter()
        if e.tag in (f"{_A}t", f"{_A}br", f"{_A}tab")
    ]
    return "".join(parts).strip()


def pptx_chunks(data: bytes) -> list[Chunk]:
    """슬라이드마다 청크 하나를 만든다 (글이 없는 슬라이드는 뺀다)."""
    chunks: list[Chunk] = []
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        for number, part in enumerate(slide_parts(archive), start=1):
            root = ET.fromstring(archive.read(part))
            lines = [t for t in (_paragraph_text(p) for p in root.iter(f"{_A}p")) if t]
            if lines:
                chunks.append(Chunk("\n".join(lines), {"slide": number}))
    return chunks


# ── 워드·한글 ────────────────────────────────────────────────────────────


def paragraph_groups(paragraphs: list[str]) -> list[tuple[int, int]]:
    """글이 있는 이어진 문단을 묶어 (첫 문단, 끝 문단) 순번(0부터) 목록을 만든다.

    빈 문단은 묶음을 끊지 않고 건너뛴다. 묶음은 `PARAGRAPHS_PER_CHUNK`개 또는
    `CHUNK_CHARS`자를 넘기 전에 닫는다.
    """
    groups: list[tuple[int, int]] = []
    start: int | None = None
    count = chars = 0
    last = 0
    for index, text in enumerate(paragraphs):
        size = len(text.strip())
        if not size:
            continue
        if start is not None and (count >= PARAGRAPHS_PER_CHUNK or chars + size > CHUNK_CHARS):
            groups.append((start, last))
            start = None
        if start is None:
            start, count, chars = index, 0, 0
        count, chars, last = count + 1, chars + size, index
    if start is not None:
        groups.append((start, last))
    return groups


def _prose_chunks(
    paragraphs: list[str], targets: list[dict[str, int] | None] | None = None
) -> list[Chunk]:
    chunks: list[Chunk] = []
    for first, last in paragraph_groups(paragraphs):
        lines = [t.strip() for t in paragraphs[first : last + 1] if t.strip()]
        location: dict[str, Any] = {"paragraph": first, "paragraph_end": last}
        target = targets[first] if targets is not None else None
        if target is not None:
            location["hwp"] = target
        chunks.append(Chunk("\n".join(lines), location))
    return chunks


def docx_chunks(path: Path) -> list[Chunk]:
    """워드 문단(표 안 문단 포함, `w:p` 순서)을 묶어 청크를 만든다."""
    try:
        return _prose_chunks(source_paragraphs(path))
    except TaskError as exc:
        raise ChunkError(exc.message) from exc


def hwp_chunks(path: Path) -> list[Chunk]:
    """한글 본문 줄을 묶어 청크를 만든다. 편집기 이동 위치(`hwp`)를 함께 남긴다."""
    try:
        lines = read_hwp_lines(path)
    except HwpError as exc:
        raise ChunkError(str(exc)) from exc
    return _prose_chunks(lines, hwp_targets(path, lines))


def _snapshot_chunks(path: Path, data: bytes, reader: Callable[[Path], list[Chunk]]) -> list[Chunk]:
    """data를 작업별 임시 파일에 고정해 읽는다 (원본 경로를 다시 열지 않는다)."""
    with tempfile.TemporaryDirectory(prefix="docmill-index-") as tmp:
        snapshot = Path(tmp) / f"snapshot{path.suffix.lower()}"
        snapshot.write_bytes(data)
        return reader(snapshot)


def document_chunks(path: Path, data: bytes) -> list[Chunk]:
    """문서 하나를 형식에 맞게 청크로 나눈다. 읽지 못하면 ChunkError.

    data는 path의 내용이다 (해시를 낸 바이트를 그대로 읽어 파일이 바뀌는 사이를 피한다).
    """
    suffix = path.suffix.lower()
    try:
        if suffix == ".xlsx":
            return xlsx_chunks(data)
        if suffix == ".pptx":
            return pptx_chunks(data)
        if suffix == ".docx":
            return _snapshot_chunks(path, data, docx_chunks)
        if is_hwp(path):
            return _snapshot_chunks(path, data, hwp_chunks)
    except (zipfile.BadZipFile, ET.ParseError, KeyError, OSError, ValueError) as exc:
        raise ChunkError(f"문서를 읽지 못했습니다: {exc}") from exc
    raise ChunkError(f"지원하지 않는 형식입니다: {suffix}")
