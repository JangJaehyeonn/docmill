"""Phase 11 인수 테스트 공용 도우미 (xlsx 만들기·읽기, hwpx 읽기, MCP 호출)."""

# ruff: noqa: E501

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import zipfile
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"
SALES = FIXTURES / "sales_q3.xlsx"
_BASE = FIXTURES / "sales_week1.xlsx"  # sharedStrings가 있는 틀
_M = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_HP = "{http://www.hancom.co.kr/hwpml/2011/paragraph}"


def _col(n: int) -> str:
    s = ""
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def make_xlsx(path: Path, rows: list[list[Any]]) -> Path:
    """sales_week1.xlsx의 틀에 rows(첫 행 머리글)를 첫 시트로 넣은 xlsx를 만든다."""
    strings: list[str] = []
    index: dict[str, int] = {}
    xml_rows = []
    for r, row in enumerate(rows, start=1):
        cells = []
        for c, value in enumerate(row, start=1):
            ref = f"{_col(c)}{r}"
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                cells.append(f'<c r="{ref}" t="n"><v>{value}</v></c>')
            else:
                text = str(value)
                if text not in index:
                    index[text] = len(strings)
                    strings.append(text)
                cells.append(f'<c r="{ref}" t="s"><v>{index[text]}</v></c>')
        xml_rows.append(f'<row r="{r}">{"".join(cells)}</row>')
    last = f"{_col(max(len(r) for r in rows))}{len(rows)}"
    sheet = (
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f'<dimension ref="A1:{last}"/><sheetData>{"".join(xml_rows)}</sheetData></worksheet>'
    )
    sst = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" count="{len(strings)}" uniqueCount="{len(strings)}">'
        + "".join(f"<si><t>{escape(s)}</t></si>" for s in strings)
        + "</sst>"
    )
    with zipfile.ZipFile(_BASE) as src, zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as dst:
        for info in src.infolist():
            if info.filename == "xl/worksheets/sheet1.xml":
                dst.writestr(info, sheet)
            elif info.filename == "xl/sharedStrings.xml":
                dst.writestr(info, sst)
            else:
                dst.writestr(info, src.read(info.filename))
    return path


def read_xlsx(path: Path) -> list[list[Any]]:
    """첫 시트를 행 목록으로 읽는다. 숫자는 float, 빈 칸은 None."""
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        shared: list[str] = []
        if "xl/sharedStrings.xml" in names:
            root = ET.fromstring(z.read("xl/sharedStrings.xml"))
            shared = [
                "".join(t.text or "" for t in si.iter(f"{_M}t")) for si in root.iter(f"{_M}si")
            ]
        wb = ET.fromstring(z.read("xl/workbook.xml"))
        rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
        first = wb.find(f"{_M}sheets/{_M}sheet")
        assert first is not None
        rid = first.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id")
        target = next(r.get("Target", "") for r in rels if r.get("Id") == rid)
        sheet_path = target.lstrip("/") if target.startswith("/") else f"xl/{target}"
        sheet = ET.fromstring(z.read(sheet_path))
    grid: dict[int, dict[int, Any]] = {}
    for c in sheet.iter(f"{_M}c"):
        m = re.fullmatch(r"([A-Z]+)(\d+)", c.get("r", ""))
        assert m
        col = 0
        for ch in m.group(1):
            col = col * 26 + ord(ch) - 64
        row = int(m.group(2))
        t = c.get("t")
        v = c.find(f"{_M}v")
        value: Any
        if t == "s" and v is not None:
            value = shared[int(v.text or "0")]
        elif t == "inlineStr":
            value = "".join(x.text or "" for x in c.iter(f"{_M}t"))
        elif t == "str" and v is not None:
            value = v.text or ""
        elif v is not None and v.text is not None:
            try:
                value = float(v.text)
            except ValueError:
                value = v.text
        else:
            value = None
        grid.setdefault(row, {})[col] = value
    if not grid:
        return []
    width = max(max(r) for r in grid.values())
    return [[grid.get(r, {}).get(c) for c in range(1, width + 1)] for r in range(1, max(grid) + 1)]


def hwpx_paragraph_texts(path: Path) -> list[str]:
    """hwpx 본문(Contents/section*.xml) 최상위 문단 글자를 순서대로 읽는다 (표 안 문단 제외)."""
    out: list[str] = []
    with zipfile.ZipFile(path) as z:
        sections = sorted(n for n in z.namelist() if re.fullmatch(r"Contents/section\d+\.xml", n))
        assert sections, f"hwpx 본문 구역이 없다: {z.namelist()}"
        for name in sections:
            root = ET.fromstring(z.read(name))
            for p in root.findall(f"{_HP}p"):
                texts = [
                    t.text or "" for run in p.findall(f"{_HP}run") for t in run.findall(f"{_HP}t")
                ]
                out.append("".join(texts))
    return out


def hwpx_tables(path: Path) -> list[list[list[str]]]:
    """hwpx 본문의 표를 [표][행][칸] 글자로 읽는다."""
    tables: list[list[list[str]]] = []
    with zipfile.ZipFile(path) as z:
        for name in sorted(n for n in z.namelist() if re.fullmatch(r"Contents/section\d+\.xml", n)):
            root = ET.fromstring(z.read(name))
            for tbl in root.iter(f"{_HP}tbl"):
                rows = []
                for tr in tbl.findall(f"{_HP}tr"):
                    rows.append(
                        [
                            "".join(t.text or "" for t in tc.iter(f"{_HP}t"))
                            for tc in tr.findall(f"{_HP}tc")
                        ]
                    )
                tables.append(rows)
    return tables


def num(text: Any) -> float:
    return float(str(text).replace(",", ""))


def _params(home: Path) -> StdioServerParameters:
    return StdioServerParameters(
        command=sys.executable,
        args=["-m", "docmill.cli", "mcp"],
        env={**os.environ, "DOCMILL_HOME": str(home)},
        cwd=str(home),
    )


def _decode(result: Any) -> dict[str, Any]:
    text = "".join(getattr(c, "text", "") for c in result.content)
    return dict(json.loads(text))


async def _session(home: Path, calls: Iterable[tuple[str, dict[str, Any]]]) -> list[dict[str, Any]]:
    out = []
    async with stdio_client(_params(home)) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        for name, args in calls:
            out.append(_decode(await session.call_tool(name, args)))
    return out


def call_many(
    home: Path, calls: list[tuple[str, dict[str, Any]]], timeout: float = 300
) -> list[dict[str, Any]]:
    """한 MCP 세션(서버 프로세스 하나)에서 도구를 차례로 부른다 (레시피 저장용)."""
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, asyncio.wait_for(_session(home, calls), timeout)).result()


def call(home: Path, name: str, args: dict[str, Any]) -> dict[str, Any]:
    return call_many(home, [(name, args)], timeout=120)[0]


def team_totals(
    rows: list[list[Any]], group: str = "부서", value: str = "매출"
) -> dict[str, float]:
    head = rows[0]
    gi, vi = head.index(group), head.index(value)
    totals: dict[str, float] = {}
    for r in rows[1:]:
        totals[r[gi]] = totals.get(r[gi], 0.0) + float(r[vi])
    return totals
