"""`make_hwpx_report` 업무 도구 (FR-55).

엑셀 표로 한글 보고서(hwpx, OWPML)를 만든다. hwp 바이너리는 저장 제약이 있어 hwpx로 쓴다.
문서 순서는 제목 → 문장들 → group_by별 합계 요약 줄 → 표이며, template(hwpx)을 주면
`{{제목}}`·`{{본문}}`·`{{요약}}`·`{{표}}` 문단만 바꾸고 나머지는 그대로 둔다.
결과는 입력만으로 정해진다(시각·난수 없음).
"""

from __future__ import annotations

import json
import re
import tempfile
import threading
import zipfile
from decimal import Decimal, localcontext
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from docmill.runlog import current_run_id, new_run_id
from docmill.tools.provenance import SheetTable, Sources, column_letter, dump, provenance_path
from docmill.tools.report import (
    Group,
    ReportError,
    _publish,
    _to_number,
    aggregate,
    read_table,
)

NS = {
    "ha": "http://www.hancom.co.kr/hwpml/2011/app",
    "hp": "http://www.hancom.co.kr/hwpml/2011/paragraph",
    "hs": "http://www.hancom.co.kr/hwpml/2011/section",
    "hc": "http://www.hancom.co.kr/hwpml/2011/core",
    "hh": "http://www.hancom.co.kr/hwpml/2011/head",
    "opf": "http://www.idpf.org/2007/opf/",
}
for _prefix, _uri in NS.items():
    ET.register_namespace(_prefix, _uri)

_HP = f"{{{NS['hp']}}}"
_HS = f"{{{NS['hs']}}}"
_HH = f"{{{NS['hh']}}}"
_SECTION = re.compile(r"Contents/section\d+\.xml")
_DECL = '<?xml version="1.0" encoding="UTF-8" standalone="yes" ?>'
_NS_ATTRS = " ".join(f'xmlns:{p}="{u}"' for p, u in NS.items())
# kind -> text a template paragraph must have exactly to be replaced
PLACEHOLDERS = {"title": "{{제목}}", "body": "{{본문}}", "summary": "{{요약}}", "table": "{{표}}"}
_PAGE_W, _PAGE_H, _MARGIN = 59528, 84186, 8504
_TABLE_W = _PAGE_W - 2 * _MARGIN
_CELL_H = 1800
_ZERO_DATE = (1980, 1, 1, 0, 0, 0)

_MIMETYPE = "application/hwp+zip"
_CONTAINER = (
    f'{_DECL}<ocf:container xmlns:ocf="urn:oasis:names:tc:opendocument:xmlns:container" '
    'xmlns:hpf="http://www.hancom.co.kr/schema/2011/hpf"><ocf:rootfiles>'
    '<ocf:rootfile full-path="Contents/content.hpf" media-type="application/hwpml-package+xml"/>'
    "</ocf:rootfiles></ocf:container>"
)
_VERSION = (
    f'{_DECL}<hv:HCFVersion xmlns:hv="http://www.hancom.co.kr/hwpml/2011/version" '
    'targetApplication="WORDPROCESSOR" major="5" minor="0" micro="5" buildNumber="0" '
    'os="1" xmlVersion="1.4" application="docmill" appVersion="1"/>'
)
_CONTENT_HPF = (
    f'{_DECL}<opf:package {_NS_ATTRS} version="" unique-identifier="" id="">'
    "<opf:metadata><opf:title/><opf:language>ko</opf:language></opf:metadata>"
    '<opf:manifest><opf:item id="header" href="Contents/header.xml" media-type="application/xml"/>'
    '<opf:item id="section0" href="Contents/section0.xml" media-type="application/xml"/>'
    "</opf:manifest><opf:spine>"
    '<opf:itemref idref="header" linear="yes"/><opf:itemref idref="section0" linear="yes"/>'
    "</opf:spine></opf:package>"
)
_RATIOS = 'hangul="{0}" latin="{0}" hanja="{0}" japanese="{0}" other="{0}" symbol="{0}" user="{0}"'
_SLASH = (
    '<hh:slash type="NONE" Crooked="0" isCounter="0"/>'
    '<hh:backSlash type="NONE" Crooked="0" isCounter="0"/>'
)
_BORDERS = "".join(
    f'<hh:{n} type="SOLID" width="0.12 mm" color="#000000"/>'
    for n in ("leftBorder", "rightBorder", "topBorder", "bottomBorder")
)
_DIAGONAL = '<hh:diagonal type="SOLID" width="0.1 mm" color="#000000"/>'
_BORDER_FILL = 'threeD="0" shadow="0" centerLine="NONE" breakCellSeparateLine="0"'


def _header_xml() -> str:
    """글꼴·글자·문단 모양·표 테두리가 하나씩 있는 최소 header.xml."""
    font = '<hh:font id="0" face="함초롬바탕" type="TTF" isEmbedded="0"/>'
    langs = "".join(
        f'<hh:fontface lang="{lang}" fontCnt="1">{font}</hh:fontface>'
        for lang in ("HANGUL", "LATIN", "HANJA", "JAPANESE", "OTHER", "SYMBOL", "USER")
    )
    zero, full = _RATIOS.format(0), _RATIOS.format(100)
    margin = "".join(
        f'<hc:{n} value="0" unit="HWPUNIT"/>' for n in ("intent", "left", "right", "prev", "next")
    )
    shade = '<hc:fillBrush><hc:winBrush faceColor="#E8E8E8" hatchColor="#999999" alpha="0"/>'
    return (
        f'{_DECL}<hh:head {_NS_ATTRS} version="1.4" secCnt="1">'
        '<hh:beginNum page="1" footnote="1" endnote="1" pic="1" tbl="1" equation="1"/>'
        f'<hh:refList><hh:fontfaces itemCnt="7">{langs}</hh:fontfaces>'
        '<hh:borderFills itemCnt="2">'
        f'<hh:borderFill id="1" {_BORDER_FILL}>{_SLASH}{_BORDERS}{_DIAGONAL}</hh:borderFill>'
        f'<hh:borderFill id="2" {_BORDER_FILL}>{_SLASH}{_BORDERS}{_DIAGONAL}'
        f"{shade}</hc:fillBrush></hh:borderFill></hh:borderFills>"
        '<hh:charProperties itemCnt="1"><hh:charPr id="0" height="1000" textColor="#000000" '
        'shadeColor="none" useFontSpace="0" useKerning="0" symMark="NONE" borderFillIDRef="1">'
        f"<hh:fontRef {zero}/><hh:ratio {full}/><hh:spacing {zero}/><hh:relSz {full}/>"
        f"<hh:offset {zero}/></hh:charPr></hh:charProperties>"
        '<hh:tabProperties itemCnt="1"><hh:tabPr id="0" autoTabLeft="0" autoTabRight="0"/>'
        "</hh:tabProperties>"
        '<hh:paraProperties itemCnt="1"><hh:paraPr id="0" tabPrIDRef="0" condense="0" '
        'fontLineHeight="0" snapToGrid="1" suppressLineNumbers="0" checked="0">'
        '<hh:align horizontal="JUSTIFY" vertical="BASELINE"/>'
        '<hh:heading type="NONE" idRef="0" level="0"/>'
        '<hh:breakSetting breakLatinWord="KEEP_WORD" breakNonLatinWord="KEEP_WORD" '
        'widowOrphan="0" keepWithNext="0" keepLines="0" pageBreakBefore="0" lineWrap="BREAK"/>'
        '<hh:autoSpacing eAsianEng="0" eAsianNum="0"/>'
        f"<hh:margin>{margin}</hh:margin>"
        '<hh:lineSpacing type="PERCENT" value="160" unit="HWPUNIT"/>'
        '<hh:border borderFillIDRef="1" offsetLeft="0" offsetRight="0" offsetTop="0" '
        'offsetBottom="0" connect="0" ignoreMargin="0"/></hh:paraPr></hh:paraProperties>'
        '<hh:styles itemCnt="1"><hh:style id="0" type="PARA" name="바탕글" engName="Normal" '
        'paraPrIDRef="0" charPrIDRef="0" nextStyleIDRef="0" langID="1042" lockForm="0"/>'
        "</hh:styles></hh:refList></hh:head>"
    )


class _Style:
    """문단·글자·표 테두리 서식 참조. 템플릿 자리 표시 문단의 서식을 그대로 물려받는다."""

    def __init__(
        self,
        para: str = "0",
        style: str = "0",
        char: str = "0",
        fill: str = "1",
        head_fill: str = "2",
    ) -> None:
        self.para, self.style, self.char, self.fill = para, style, char, fill
        self.head_fill = head_fill


def _sub(parent: ET.Element, name: str, /, **attrs: str) -> ET.Element:
    return ET.SubElement(parent, f"{_HP}{name}", attrs)


def _paragraph(text: str, style: _Style, pid: int) -> ET.Element:
    p = ET.Element(
        f"{_HP}p",
        {
            "id": str(pid),
            "paraPrIDRef": style.para,
            "styleIDRef": style.style,
            "pageBreak": "0",
            "columnBreak": "0",
            "merged": "0",
        },
    )
    run = _sub(p, "run", charPrIDRef=style.char)
    _sub(run, "t").text = text
    return p


def _total_text(total: float, places: int) -> str:
    """합계를 문서에 쓸 글자로. 원본 값의 최대 소수 자릿수(places)에 맞춰 반올림한다."""
    if total == int(total):
        return f"{abs(total) if total == 0 else total:,.0f}"
    # float sums can carry binary residue (0.1 + 0.2); round to the source precision.
    # Decimal "f" avoids exponent form for tiny totals.
    exact = Decimal(repr(total))
    with localcontext() as ctx:
        # quantize needs integer digits + places of precision; keep the default 28 as a floor.
        ctx.prec = max(ctx.prec, max(exact.adjusted() + 1, 1) + places)
        rounded = exact.quantize(Decimal(1).scaleb(-places))
    if rounded == rounded.to_integral_value():
        return "0" if rounded == 0 else f"{rounded:,.0f}"
    return format(rounded, ",f")


def _places(values: list[list[Any]], group_by: str, value: str) -> dict[str, int]:
    """group_by 값별로 합산에 들어간 원본 값들의 최대 소수 자릿수."""
    header = [str(c).strip() if c is not None else "" for c in values[0]]
    g_idx, v_idx = header.index(group_by), header.index(value)
    places: dict[str, int] = {}
    for row_no, row in enumerate(values[1:], start=2):
        cells = list(row) + [None] * (len(header) - len(row))
        key = cells[g_idx]
        number = _to_number(cells[v_idx], row_no, value)
        if key is None or not str(key).strip() or number is None:
            continue
        exponent = Decimal(repr(number)).as_tuple().exponent
        digits = -exponent if isinstance(exponent, int) and exponent < 0 else 0
        name = str(key).strip()
        places[name] = max(places.get(name, 0), digits)
    return places


def _cell_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value == int(value):
        return str(int(value))
    return str(value)


def _table_head(rows: int, cols: int, col_w: int, style: _Style, pid: int) -> ET.Element:
    tbl = ET.Element(
        f"{_HP}tbl",
        {
            "id": str(pid),
            "zOrder": "0",
            "numberingType": "TABLE",
            "textWrap": "TOP_AND_BOTTOM",
            "textFlow": "BOTH_SIDES",
            "lock": "0",
            "dropcapstyle": "None",
            "pageBreak": "CELL",
            "repeatHeader": "1",
            "rowCnt": str(rows),
            "colCnt": str(cols),
            "cellSpacing": "0",
            "borderFillIDRef": style.fill,
            "noAdjust": "0",
        },
    )
    _sub(
        tbl,
        "sz",
        width=str(col_w * cols),
        widthRelTo="ABSOLUTE",
        height=str(_CELL_H * rows),
        heightRelTo="ABSOLUTE",
        protect="0",
    )
    _sub(
        tbl,
        "pos",
        treatAsChar="1",
        affectLSpacing="0",
        flowWithText="1",
        allowOverlap="0",
        holdAnchorAndSO="0",
        vertRelTo="PARA",
        horzRelTo="PARA",
        vertAlign="TOP",
        horzAlign="LEFT",
        vertOffset="0",
        horzOffset="0",
    )
    _sub(tbl, "outMargin", left="0", right="0", top="0", bottom="0")
    _sub(tbl, "inMargin", left="510", right="510", top="141", bottom="141")
    return tbl


def _table_cell(tr: ET.Element, text: str, pos: tuple[int, int], col_w: int, st: _Style) -> int:
    """칸 하나를 만들고 칸 안 문단이 쓴 id 개수(1)를 돌려준다."""
    row, col = pos
    tc = _sub(
        tr,
        "tc",
        name="",
        header="1" if row == 0 else "0",
        hasMargin="0",
        protect="0",
        editable="0",
        dirty="0",
        borderFillIDRef=st.head_fill if row == 0 else st.fill,
    )
    sub = _sub(
        tc,
        "subList",
        id="",
        textDirection="HORIZONTAL",
        lineWrap="BREAK",
        vertAlign="CENTER",
        linkListIDRef="0",
        linkListNextIDRef="0",
        textWidth="0",
        textHeight="0",
        hasTextRef="0",
        hasNumRef="0",
    )
    sub.append(_paragraph(text, st, 0))
    _sub(tc, "cellAddr", colAddr=str(col), rowAddr=str(row))
    _sub(tc, "cellSpan", colSpan="1", rowSpan="1")
    _sub(tc, "cellSz", width=str(col_w), height=str(_CELL_H))
    _sub(tc, "cellMargin", left="510", right="510", top="141", bottom="141")
    return 1


def _table(rows: list[list[Any]], style: _Style, pid: int) -> ET.Element:
    """표 하나를 담은 문단을 만든다."""
    cols = max((len(r) for r in rows), default=1) or 1
    col_w = _TABLE_W // cols
    holder = _paragraph("", style, pid)
    run = holder.find(f"{_HP}run")
    assert run is not None
    for t in run.findall(f"{_HP}t"):
        run.remove(t)
    tbl = _table_head(len(rows), cols, col_w, style, pid + 1)
    run.append(tbl)
    for r, row in enumerate(rows):
        tr = _sub(tbl, "tr")
        for c in range(cols):
            text = _cell_text(row[c]) if c < len(row) else ""
            _table_cell(tr, text, (r, c), col_w, style)
    return holder


def _sec_pr() -> ET.Element:
    """새 문서 첫 문단에 넣는 쪽 설정(A4 세로)."""
    sec = _sub(
        ET.Element("x"),
        "secPr",
        id="",
        textDirection="HORIZONTAL",
        spaceColumns="1134",
        tabStop="8000",
        tabStopVal="4000",
        tabStopUnit="HWPUNIT",
        outlineShapeIDRef="0",
        memoShapeIDRef="0",
        textVerticalWidthHead="0",
        masterPageCnt="0",
    )
    _sub(sec, "startNum", pageStartsOn="BOTH", page="0", pic="0", tbl="0", equation="0")
    page = _sub(
        sec,
        "pagePr",
        landscape="WIDELY",
        width=str(_PAGE_W),
        height=str(_PAGE_H),
        gutterType="LEFT_ONLY",
    )
    _sub(
        page,
        "margin",
        header="4252",
        footer="4252",
        gutter="0",
        left=str(_MARGIN),
        right=str(_MARGIN),
        top="5668",
        bottom="4252",
    )
    return sec


Content = dict[str, list[tuple[str, Any]]]


def _content(
    table: SheetTable, groups: list[Group], args: dict[str, Any], totals: dict[str, str]
) -> Content:
    """자리 표시별로 들어갈 내용. `p`는 문단 글자, `t`는 표 행 목록이다."""
    return {
        "title": [("p", args["title"])],
        "body": [("p", s) for s in args["sentences"]],
        "summary": [("p", f"{g.name}: {totals[g.name]}") for g in groups],
        "table": [("t", table.values)],
    }


class _Builder:
    """생성한 문단에 고유 id를 붙이고, 요약 줄 문단이 어느 그룹의 것인지 기억한다."""

    def __init__(self, groups: list[Group]) -> None:
        self.next_id = 1000000
        self.groups = groups
        self.summary: dict[int, Group] = {}
        self.tables: set[int] = set()  # ids of the paragraphs holding a generated table

    def take_id(self) -> int:
        """아직 쓰지 않은 문단 id 하나를 배정한다."""
        pid = self.next_id
        self.next_id += 1
        return pid

    def reserve(self, root: ET.Element) -> None:
        """템플릿에 이미 있는 id보다 큰 값부터 새 id를 배정하도록 한다."""
        for elem in root.iter():
            raw = elem.get("id", "")
            if raw.isdigit():
                self.next_id = max(self.next_id, int(raw) + 1)

    def make(self, kind: str, items: list[tuple[str, Any]], style: _Style) -> list[ET.Element]:
        """kind 자리에 들어갈 문단 요소들을 만든다."""
        made: list[ET.Element] = []
        for index, (shape, content) in enumerate(items):
            pid = self.next_id
            if shape == "t":
                elem = _table(content, style, pid)
                self.next_id += 2
                self.tables.add(pid)
            else:
                elem = _paragraph(content, style, pid)
                self.next_id += 1
            if kind == "summary":
                self.summary[pid] = self.groups[index]
            made.append(elem)
        return made


def _paragraph_text(p: ET.Element) -> str:
    return "".join(t.text or "" for run in p.findall(f"{_HP}run") for t in run.findall(f"{_HP}t"))


def _style_of(p: ET.Element, fill: str) -> _Style:
    run = p.find(f"{_HP}run")
    char = run.get("charPrIDRef", "0") if run is not None else "0"
    return _Style(p.get("paraPrIDRef", "0"), p.get("styleIDRef", "0"), char, fill, fill)


def _fill_section(root: ET.Element, content: Content, builder: _Builder, fill: str) -> None:
    """구역의 최상위 자리 표시 문단을 생성한 내용으로 바꾼다. 다른 문단은 건드리지 않는다."""
    by_text = {v: k for k, v in PLACEHOLDERS.items()}
    for child in list(root):
        kind = by_text.get(_paragraph_text(child)) if child.tag == f"{_HP}p" else None
        if kind is None:
            continue
        index = list(root).index(child)
        root.remove(child)
        style = _style_of(child, fill)
        made = builder.make(kind, content[kind], style)
        for offset, elem in enumerate(made):
            root.insert(index + offset, elem)
        _keep_section_settings(root, child, index, made, builder, style)


def _keep_section_settings(
    root: ET.Element,
    removed: ET.Element,
    index: int,
    made: list[ET.Element],
    builder: _Builder,
    style: _Style,
) -> None:
    """지운 자리 표시 문단의 구역 설정(secPr)을 대신 들어간 문단으로 옮긴다."""
    moved = [e for run in removed.findall(f"{_HP}run") for e in run if e.tag == f"{_HP}secPr"]
    if not moved:
        return
    target = made[0] if made else None
    if target is None:
        following = root[index] if index < len(root) else None
        if following is not None and following.tag == f"{_HP}p":
            target = following
        else:
            target = _paragraph("", style, builder.take_id())
            root.insert(index, target)
    run = target.find(f"{_HP}run")
    if run is None:
        return
    for offset, elem in enumerate(moved):
        run.insert(offset, elem)


def _template_fill(template: Path) -> str:
    """템플릿 header.xml의 첫 테두리 서식 id (없으면 "1")."""
    with zipfile.ZipFile(template) as z:
        if "Contents/header.xml" not in z.namelist():
            return "1"
        head = ET.fromstring(z.read("Contents/header.xml"))
    first = head.find(f".//{_HH}borderFill")
    return first.get("id", "1") if first is not None else "1"


def _serialize(root: ET.Element) -> bytes:
    body: bytes = ET.tostring(root, encoding="utf-8")
    return (_DECL + "\n").encode() + body


def _write_zip(out: Path, parts: list[tuple[str, bytes]]) -> None:
    """mimetype은 압축하지 않고 첫 항목으로, 시각은 고정해서 쓴다."""
    with zipfile.ZipFile(out, "w") as z:
        for name, data in parts:
            kind = zipfile.ZIP_STORED if name == "mimetype" else zipfile.ZIP_DEFLATED
            z.writestr(zipfile.ZipInfo(name, _ZERO_DATE), data, kind)


def _from_template(template: Path, content: Content, builder: _Builder, out: Path) -> list[str]:
    """템플릿을 복사하며 구역 파일의 자리 표시 문단만 바꿔 out에 쓰고 구역 이름 목록을 돌려준다."""
    fill = _template_fill(template)
    sections: list[str] = []
    parts: list[tuple[str, bytes]] = []
    with zipfile.ZipFile(template) as src:
        for info in src.infolist():
            if _SECTION.fullmatch(info.filename):
                builder.reserve(ET.fromstring(src.read(info.filename)))
        for info in src.infolist():
            data = src.read(info.filename)
            if _SECTION.fullmatch(info.filename):
                root = ET.fromstring(data)
                _fill_section(root, content, builder, fill)
                data = _serialize(root)
                sections.append(info.filename)
            parts.append((info.filename, data))
    _write_zip(out, parts)
    return sections


def _new_document(content: Content, builder: _Builder, out: Path) -> list[str]:
    root = ET.Element(f"{_HS}sec")
    for kind in ("title", "body", "summary", "table"):
        root.extend(builder.make(kind, content[kind], _Style()))
    first = root.find(f"{_HP}p/{_HP}run")
    if first is not None:
        first.insert(0, _sec_pr())
    _write_zip(
        out,
        [
            ("mimetype", _MIMETYPE.encode()),
            ("version.xml", _VERSION.encode()),
            ("META-INF/container.xml", _CONTAINER.encode()),
            ("Contents/content.hpf", _CONTENT_HPF.encode()),
            ("Contents/header.xml", _header_xml().encode()),
            ("Contents/section0.xml", _serialize(root)),
        ],
    )
    return ["Contents/section0.xml"]


def _table_entries(table: SheetTable, section: int, paragraph: int) -> list[dict[str, Any]]:
    """표의 숫자 칸마다 문서 위치(구역·문단·행·열)와 원본 셀 한 칸의 출처를 만든다."""
    entries: list[dict[str, Any]] = []
    for r, row in enumerate(table.values):
        for c, value in enumerate(row):
            if r == 0 or isinstance(value, bool) or not isinstance(value, int | float):
                continue
            address = f"{column_letter(table.first_col + c)}{table.first_row + r}"
            entries.append(
                {
                    "value": value,
                    "kind": "table",
                    "location": {"section": section, "paragraph": paragraph, "row": r, "col": c},
                    "source": {
                        "file": table.file,
                        "sheet": table.sheet,
                        "aggregation": "cell",
                        "range": address,
                    },
                }
            )
    return entries


def _numbers(
    out: Path,
    sections: list[str],
    builder: _Builder,
    sources: Sources,
    totals: dict[str, str],
    table: SheetTable,
) -> list[dict[str, Any]]:
    """저장한 hwpx에서 요약 줄 문단 번호를 찾아 출처 항목을 문서 순서대로 만든다."""
    entries: list[dict[str, Any]] = []
    with zipfile.ZipFile(out) as z:
        for number, name in enumerate(sorted(sections), start=1):
            root = ET.fromstring(z.read(name))
            for paragraph, p in enumerate(root.findall(f"{_HP}p"), start=1):
                pid = int(p.get("id", "-1"))
                if pid in builder.tables:
                    entries.extend(_table_entries(table, number, paragraph))
                group = builder.summary.get(pid)
                if group is None:
                    continue
                text = totals[group.name]
                digits = len(text.partition(".")[2])
                shown = float(text.replace(",", ""))
                entries.append(
                    {
                        "value": int(shown) if digits == 0 else shown,
                        "kind": "summary",
                        "location": {"section": number, "paragraph": paragraph},
                        "source": sources.group_total(group.name, digits),
                    }
                )
    return entries


def _validate(args: dict[str, Any]) -> None:
    if Path(args["out"]).suffix.lower() != ".hwpx":
        raise ReportError("out", f"out은 .hwpx 파일이어야 한다: {args['out']}")
    source = Path(args["source"])
    if source.suffix.lower() != ".xlsx" or not source.is_file():
        raise ReportError("source", f"읽을 수 있는 .xlsx 파일이 아니다: {args['source']}")
    tpl = args["template"]
    if tpl is not None and (Path(tpl).suffix.lower() != ".hwpx" or not Path(tpl).is_file()):
        raise ReportError("template", f"읽을 수 있는 .hwpx 파일이 아니다: {tpl}")
    sentences = args["sentences"]
    if not isinstance(sentences, list) or not all(isinstance(s, str) for s in sentences):
        raise ReportError("arguments", "sentences는 문자열 목록이어야 한다")


_LOCKS: dict[Path, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()


def _lock_for(out: Path) -> threading.Lock:
    """같은 출력 경로에는 같은 잠금을 돌려준다(프로세스 안에서만 유효)."""
    key = out.resolve()
    with _LOCKS_GUARD:
        return _LOCKS.setdefault(key, threading.Lock())


def _publish_both(prov: Path, built: Path, out: Path) -> None:
    """출처를 먼저, 문서를 마지막에 게시한다. 문서 게시가 실패하면 출처를 되돌린다."""
    with _lock_for(out):
        _publish_locked(prov, built, out)


def _publish_locked(prov: Path, built: Path, out: Path) -> None:
    target = provenance_path(out)
    old = target.read_bytes() if target.is_file() else None
    _publish(prov, target)
    try:
        _publish(built, out)
    except BaseException:
        if old is None:
            target.unlink(missing_ok=True)
        else:
            target.write_bytes(old)
        raise


def _generate(args: dict[str, Any], run_id: str) -> dict[str, Any]:
    _validate(args)
    out = Path(args["out"])
    with tempfile.TemporaryDirectory(prefix="docmill-hwpx-") as tmp:
        workdir = Path(tmp).resolve()
        table = read_table(Path(args["source"]), workdir)
        groups = aggregate(table.values, args["group_by"], args["value"])
        places = _places(table.values, args["group_by"], args["value"])
        totals = {g.name: _total_text(g.total, places.get(g.name, 0)) for g in groups}
        content = _content(table, groups, args, totals)
        builder = _Builder(groups)
        built = workdir / "report.hwpx"
        try:
            if args["template"]:
                sections = _from_template(Path(args["template"]), content, builder, built)
            else:
                sections = _new_document(content, builder, built)
            sources = Sources(table, args["group_by"], args["value"])
            numbers = _numbers(built, sections, builder, sources, totals, table)
        except (zipfile.BadZipFile, ET.ParseError, KeyError) as exc:
            raise ReportError("build", f"hwpx를 만들지 못했다: {exc}") from exc
        prov = provenance_path(built)
        prov.write_bytes(dump(numbers))
        out.parent.mkdir(parents=True, exist_ok=True)
        _publish_both(prov, built, out)
    return {
        "output": str(out),
        "provenance": str(provenance_path(out)),
        "summary": f"{args['group_by']} {len(groups)}개 요약과 표 {len(table.values)}행을 담았다",
        "groups": [{"name": g.name, "total": g.total} for g in groups],
        "run_id": run_id,
    }


def make_hwpx_report(
    source: str,
    group_by: str,
    value: str,
    title: str,
    out: str,
    sentences: list[str] | None = None,
    template: str | None = None,
) -> str:
    """엑셀 표로 한글 보고서(hwpx)를 만든다.

    문서 순서는 제목, sentences 문단들, group_by별 value 합계 요약 줄(`<구분>: <합계>`),
    source 첫 시트 전체 표(머리글 포함)다. template(hwpx)을 주면 글자가 정확히 `{{제목}}`·
    `{{본문}}`·`{{요약}}`·`{{표}}`인 문단만 각각 제목·문장들·요약 줄·표로 바꾸고 나머지는
    그대로 둔다. 요약 줄 숫자의 원본 범위·집계 방식은 `<out>.provenance.json`의 numbers에
    기록한다. out은 .hwpx여야 한다. 결과는 JSON 문자열이며 output(만든 파일)을 담고,
    실패하면 파일을 만들지 않고 error와 실패한 단계(step)를 담는다.
    """
    run_id = current_run_id() or new_run_id()
    args = {
        "source": source,
        "group_by": group_by,
        "value": value,
        "title": title,
        "out": out,
        "sentences": sentences if sentences is not None else [],
        "template": template,
    }
    try:
        result = _generate(args, run_id)
    except ReportError as exc:
        result = {"error": exc.message, "step": exc.step, "run_id": run_id}
    except Exception as exc:  # engine or file failures must not kill the server
        result = {"error": f"{type(exc).__name__}: {exc}", "step": "unexpected", "run_id": run_id}
    return json.dumps(result, ensure_ascii=False)
