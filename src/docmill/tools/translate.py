"""영어 문서 번역·정리 업무 도구 (FR-52).

번역 자체는 채팅의 AI가 한다. 이 모듈은 세 가지를 한다.

- `extract_segments`: 문서에서 옮길 글(조각)을 문서 순서대로 위치와 함께 뽑는다.
  조각 id는 문서 안 위치로 정해지므로 같은 파일이면 같은 결과다.
- `apply_translation`: 번역문을 원래 자리에 넣어 서식이 그대로인 `<이름>.ko.<확장자>`를 만든다.
  XML을 다시 쓰지 않고 글자 요소만 바이트 단위로 바꿔 끼운다(`ooxml.py`). 원본은 바꾸지 않는다.
- `make_translation_notes`: '핵심 요약'·'용어 정리'·'원문·번역 대조' 절이 있는 정리본
  `<이름>.ko.notes.docx`를 만들고, 대조표 행마다 원문 위치를 provenance `sentences`(FR-47)에 남긴다.

대상은 docx(본문)·pptx(슬라이드)·xlsx(공유 문자열)·hwp·hwpx(본문 문단)이다. 한글은 엔진이
원래 서식 그대로 저장하지 못하므로 번역본은 만들지 않고 정리본만 만든다.
"""

from __future__ import annotations

import html
import io
import json
import os
import re
import tempfile
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

from docmill.runlog import current_run_id, new_run_id
from docmill.tools.hwp import HwpError, is_hwp, read_hwp_paragraphs
from docmill.tools.ooxml import (
    OoxmlError,
    Package,
    Span,
    element_spans,
    ordered_targets,
    rels,
)
from docmill.tools.provenance import dump, provenance_path

SUPPORTED = (".docx", ".pptx", ".xlsx", ".hwp", ".hwpx")
OVERFLOW_RATIO = 2
NOTES_HEADERS = ("원문", "번역", "위치")
_HWP_TARGET_MAX = 4000  # rhwp focusTarget의 length 상한 (FR-47과 같다)
_FIXED_TIME = (1980, 1, 1, 0, 0, 0)

_P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
_S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
_URL = re.compile(r"(?:https?://|www\.)\S+|[\w.+-]+@[\w-]+(?:\.[\w-]+)+", re.I)
_HANGUL = re.compile(r"[ㄱ-ㆎ가-힣]")
_LATIN = re.compile(r"[A-Za-z]")
_QNAME = re.compile(r"<([\w.-]+:)?\w+")
_SHAPE_ID = re.compile(r"""<(?:[\w.-]+:)?cNvPr\b[^>]*?\bid\s*=\s*(?:"(\d+)"|'(\d+)')""")
_BREAK_KIND = re.compile(r"""\btype\s*=\s*["'](?:page|column)["']""")
# Text inside drawings/text boxes belongs to nested paragraphs; keep it out of the outer paragraph.
_DOCX_SKIP = frozenset({"drawing", "pict", "AlternateContent", "object", "txbxContent"})


class TranslateError(Exception):
    """작업 단계 하나가 실패했을 때 발생한다. `step`은 실패한 단계 이름이다."""

    def __init__(self, step: str, message: str) -> None:
        super().__init__(message)
        self.step = step
        self.message = message


@dataclass(frozen=True)
class Segment:
    """옮길 글 조각 하나. `span`은 패키지 파트 안 문단(또는 공유 문자열) 요소의 위치다."""

    id: str
    text: str
    location: dict[str, Any]
    source: dict[str, Any] = field(default_factory=dict)
    part: str = ""
    span: Span | None = None
    group: tuple[int, int] | None = None  # pptx (slide, shape) for overflow warnings

    @property
    def translate(self) -> bool:
        """옮길 필요가 있는 글인지 (`needs_translation`)."""
        return needs_translation(self.text)

    def public(self) -> dict[str, Any]:
        """도구 결과에 담을 모양."""
        return {
            "id": self.id,
            "text": self.text,
            "location": self.location,
            "translate": self.translate,
        }


def needs_translation(text: str) -> bool:
    """옮길 글인지 판단한다.

    한국어가 있으면 이미 옮긴 글로 보고, URL·메일 주소를 뺀 나머지에 로마자가 없으면
    (숫자·날짜·기호뿐) 옮기지 않는다.
    """
    body = _URL.sub(" ", text)
    if not text.strip() or _HANGUL.search(body):
        return False
    return bool(_LATIN.search(body))


# ---------------------------------------------------------------------------
# OOXML text units


@dataclass(frozen=True)
class Flavor:
    """형식별 글자 요소 규칙: 문단 안 글자 단위, 줄바꿈·탭 표기, 공백 보존 속성."""

    unit: Callable[[str, tuple[str, ...]], bool]
    preserve: bool
    encode: Callable[[str, str], str]


def _docx_unit(name: str, path: tuple[str, ...]) -> bool:
    if not path or path[-1] != "r" or _DOCX_SKIP.intersection(path):
        return False
    return name in ("t", "tab", "br", "cr")


def _pptx_unit(name: str, path: tuple[str, ...]) -> bool:
    return path == ("p",) and name in ("r", "fld", "br")


def _xlsx_unit(name: str, path: tuple[str, ...]) -> bool:
    return path == ("si",) and name in ("t", "r")


def _docx_encode(text: str, prefix: str) -> str:
    parts = re.split(r"(\t|\n)", text)
    out: list[str] = []
    for part in parts:
        if part == "\t":
            out.append(f'</{prefix}t><{prefix}tab/><{prefix}t xml:space="preserve">')
        elif part == "\n":
            out.append(f'</{prefix}t><{prefix}br/><{prefix}t xml:space="preserve">')
        else:
            out.append(escape(part))
    return "".join(out)


def _plain_encode(text: str, prefix: str) -> str:
    return escape(text)


def _pptx_encode(text: str, prefix: str) -> str:
    # a:br sits between runs, not inside one; a translated line break becomes a space.
    return escape(text.replace("\r\n", " ").replace("\n", " "))


DOCX = Flavor(_docx_unit, True, _docx_encode)
PPTX = Flavor(_pptx_unit, False, _pptx_encode)
XLSX = Flavor(_xlsx_unit, True, _plain_encode)


def _inner(fragment: str) -> str:
    """요소 조각의 안쪽 글자(엔티티를 푼 값). 빈 요소면 빈 문자열."""
    if fragment.endswith("/>") and fragment.count("<") == 1:
        return ""
    start = fragment.index(">") + 1
    end = fragment.rindex("</")
    return html.unescape(fragment[start:end])


def _t_spans(fragment: str) -> list[Span]:
    return element_spans(fragment, lambda name, path: name == "t")


def _unit_text(fragment: str, unit: Span) -> str:
    piece = fragment[unit.start : unit.end]
    if unit.name == "tab":
        return "\t"
    if unit.name in ("br", "cr"):
        return "\n"
    if unit.name == "t":
        return _inner(piece)
    return "".join(_inner(piece[s.start : s.end]) for s in _t_spans(piece))


def _units(fragment: str, flavor: Flavor) -> list[Span]:
    """글자 단위 요소. 강제 페이지·단 나누기는 구조 경계라 뺀다."""
    return [
        u
        for u in element_spans(fragment, flavor.unit)
        if not (u.name == "br" and _BREAK_KIND.search(fragment[u.start : u.end]))
    ]


def fragment_text(fragment: str, flavor: Flavor) -> str:
    """문단(또는 공유 문자열) 조각의 글자."""
    return "".join(_unit_text(fragment, u) for u in _units(fragment, flavor))


def _new_t(old_t: str, text: str, flavor: Flavor) -> str:
    match = _QNAME.match(old_t)
    prefix = (match.group(1) or "") if match else ""
    attr = ' xml:space="preserve"' if flavor.preserve else ""
    return f"<{prefix}t{attr}>{flavor.encode(text, prefix)}</{prefix}t>"


def replace_text(fragment: str, text: str, flavor: Flavor) -> str:
    """문단 조각의 글자를 `text`로 바꾼다.

    첫 글자 요소(그 런의 서식·문단 속성은 그대로)에 번역문을 모두 넣고, 나머지 글자 요소는 지운다.
    글자 요소가 없으면 조각을 그대로 돌려준다.
    """
    units = _units(fragment, flavor)
    first = next((u for u in units if u.name == "t" or _t_spans(fragment[u.start : u.end])), None)
    if first is None:
        return fragment
    out = fragment
    for unit in reversed(units):
        piece = out[unit.start : unit.end]
        if unit is first:
            spans = [Span(0, len(piece), "t", ())] if unit.name == "t" else _t_spans(piece)
            head = spans[0]
            replaced = _new_t(piece[head.start : head.end], text, flavor)
            for extra in reversed(spans[1:]):
                piece = piece[: extra.start] + piece[extra.end :]
            piece = piece[: head.start] + replaced + piece[head.end :]
        else:
            piece = ""
        out = out[: unit.start] + piece + out[unit.end :]
    return out


# ---------------------------------------------------------------------------
# Segment extraction per format


def _decode(parts: dict[str, bytes], name: str) -> str:
    try:
        return parts[name].decode("utf-8")
    except KeyError as exc:
        raise TranslateError("read", f"문서에 {name}가 없다") from exc
    except UnicodeDecodeError as exc:
        raise TranslateError("read", f"{name}를 읽지 못했다: {exc}") from exc


def _docx_segments(parts: dict[str, bytes]) -> list[Segment]:
    name = "word/document.xml"
    text = _decode(parts, name)
    segments: list[Segment] = []
    spans = element_spans(text, lambda n, path: n == "p")
    for index, span in enumerate(spans):
        content = fragment_text(text[span.start : span.end], DOCX)
        if not content.strip():
            continue
        number = index + 1
        segments.append(
            Segment(
                id=f"p{number}",
                text=content,
                location={"paragraph": number},
                source={"paragraph": index},
                part=name,
                span=span,
            )
        )
    return segments


def _shape_spans(text: str) -> list[tuple[Span, int]]:
    containers = element_spans(text, lambda n, path: n in ("sp", "graphicFrame", "cxnSp"))
    out: list[tuple[Span, int]] = []
    for index, span in enumerate(containers):
        found = _SHAPE_ID.search(text, span.start, span.end)
        # no readable id: a distinct negative key keeps boxes apart (location shows 0)
        out.append((span, int(found.group(1) or found.group(2)) if found else -(index + 1)))
    return out


def _pptx_segments(parts: dict[str, bytes]) -> list[Segment]:
    slides = ordered_targets(parts, "ppt/presentation.xml", f"{_P}sldId")
    segments: list[Segment] = []
    for slide_no, part in enumerate(slides, start=1):
        text = _decode(parts, part)
        shapes = _shape_spans(text)
        paragraphs = element_spans(text, lambda n, path: n == "p" and path[-1:] == ("txBody",))
        for para_no, span in enumerate(paragraphs, start=1):
            content = fragment_text(text[span.start : span.end], PPTX)
            if not content.strip():
                continue
            shape = next((sid for s, sid in shapes if s.start <= span.start < s.end), 0)
            location = {"slide": slide_no, "shape": max(shape, 0), "paragraph": para_no}
            segments.append(
                Segment(
                    id=f"s{slide_no}-p{para_no}",
                    text=content,
                    location=location,
                    source={"location": location},
                    part=part,
                    span=span,
                    group=(slide_no, shape),
                )
            )
    return segments


def _xlsx_first_cells(parts: dict[str, bytes]) -> dict[int, tuple[str, str]]:
    """공유 문자열 번호마다 처음 쓰인 (시트 이름, 셀 주소). 시트 순서·셀 순서대로 찾는다."""
    book = "xl/workbook.xml"
    if book not in parts:
        return {}
    links = rels(parts, book)
    root = ET.fromstring(parts[book])
    first: dict[int, tuple[str, str]] = {}
    for sheet in root.iter(f"{_S}sheet"):
        target = links.get(sheet.get(f"{_R}id", ""), "")
        if target not in parts:
            continue
        for cell in ET.fromstring(parts[target]).iter(f"{_S}c"):
            value = cell.find(f"{_S}v")
            if cell.get("t") != "s" or value is None or not (value.text or "").isdigit():
                continue
            first.setdefault(int(value.text or "0"), (sheet.get("name", ""), cell.get("r", "")))
    return first


def _shared_strings_part(parts: dict[str, bytes]) -> str | None:
    for target in rels(parts, "xl/workbook.xml").values():
        if target.endswith("sharedStrings.xml") and target in parts:
            return target
    return "xl/sharedStrings.xml" if "xl/sharedStrings.xml" in parts else None


def _xlsx_segments(parts: dict[str, bytes]) -> list[Segment]:
    name = _shared_strings_part(parts)
    if name is None:
        return []
    text = _decode(parts, name)
    cells = _xlsx_first_cells(parts)
    segments: list[Segment] = []
    for index, span in enumerate(element_spans(text, lambda n, path: n == "si")):
        content = fragment_text(text[span.start : span.end], XLSX)
        if not content.strip():
            continue
        sheet, cell = cells.get(index, ("", ""))
        location: dict[str, Any] = (
            {"sheet": sheet, "cell": cell} if cell else {"shared_string": index + 1}
        )
        source: dict[str, Any] = {"sheet": sheet, "range": cell} if cell else {}
        segments.append(
            Segment(
                id=f"x{index + 1}",
                text=content,
                location=location,
                source=source,
                part=name,
                span=span,
            )
        )
    rank = {number: order for order, number in enumerate(cells)}
    # document order = first cell that uses the string; unused strings keep table order after them
    segments.sort(key=lambda s: rank.get(int(s.id[1:]) - 1, len(rank)))
    return segments


def _hwp_segments(path: Path) -> list[Segment]:
    try:
        paragraphs = read_hwp_paragraphs(path)
    except HwpError as exc:
        raise TranslateError("read", str(exc)) from exc
    segments: list[Segment] = []
    for index, para in enumerate(paragraphs):
        content = str(para.get("text", ""))
        if not content.strip():
            continue
        section, number = int(para["section"]), int(para["paragraph"])
        target = {
            "section": section - 1,
            "paragraph": number - 1,
            "length": min(len(content), _HWP_TARGET_MAX),
        }
        segments.append(
            Segment(
                id=f"h{section}-{number}",
                text=content,
                location={"section": section, "paragraph": number},
                source={"paragraph": index, "hwp": target},
            )
        )
    return segments


_OOXML_READERS: dict[str, Callable[[dict[str, bytes]], list[Segment]]] = {
    ".docx": _docx_segments,
    ".pptx": _pptx_segments,
    ".xlsx": _xlsx_segments,
}
_FLAVORS = {".docx": DOCX, ".pptx": PPTX, ".xlsx": XLSX}


def _check_input(document: str) -> Path:
    path = Path(document)
    if path.suffix.lower() not in SUPPORTED or not path.is_file():
        kinds = "·".join(s.lstrip(".") for s in SUPPORTED)
        raise TranslateError("input", f"읽을 수 있는 {kinds} 파일이 아니다: {document}")
    return path


def _read_package(path: Path) -> Package:
    try:
        return Package.read(path.read_bytes())
    except (zipfile.BadZipFile, OSError) as exc:
        raise TranslateError("read", f"문서를 열지 못했다: {exc}") from exc


def read_segments(path: Path) -> list[Segment]:
    """문서의 조각을 문서 순서대로 읽는다. 읽지 못하면 TranslateError."""
    if is_hwp(path):
        return _hwp_segments(path)
    package = _read_package(path)
    try:
        return _OOXML_READERS[path.suffix.lower()](package.parts)
    except (OoxmlError, ET.ParseError) as exc:
        raise TranslateError("read", f"문서 구조를 해석하지 못했다: {exc}") from exc


# ---------------------------------------------------------------------------
# Translation bookkeeping


@dataclass(frozen=True)
class Matched:
    """번역문과 조각의 짝맞춤 결과."""

    texts: dict[str, str]
    missing: list[str]
    unknown: list[str]


def match_translations(segments: list[Segment], translations: dict[str, str]) -> Matched:
    """번역문을 조각에 맞춘다.

    빈 번역문은 없는 것으로 본다. `missing`은 옮길 조각 중 번역이 없는 id(문서 순서),
    `unknown`은 문서에 없는 id(이름 순서)다.
    """
    known = {s.id for s in segments}
    texts = {
        key: value
        for key, value in translations.items()
        if key in known and isinstance(value, str) and value.strip()
    }
    missing = [s.id for s in segments if s.translate and s.id not in texts]
    unknown = sorted(key for key in translations if key not in known)
    return Matched(texts, missing, unknown)


def output_path(source: Path, suffix: str) -> Path:
    """원본과 같은 폴더의 `<이름><suffix>` 경로."""
    return source.with_name(f"{source.stem}{suffix}")


def _publish(data: bytes, final: Path) -> None:
    """임시 파일에 쓴 뒤 원자적으로 교체한다. 실패하면 임시 파일을 지운다."""
    handle, name = tempfile.mkstemp(prefix=f".{final.name}.", suffix=".part", dir=final.parent)
    partial = Path(name)
    try:
        with os.fdopen(handle, "wb") as out:
            out.write(data)
        os.replace(partial, final)
    except BaseException:
        partial.unlink(missing_ok=True)
        raise


def _publish_pair(data: bytes, final: Path, provenance: bytes) -> None:
    """정리본과 출처 파일을 한 쌍으로 게시한다. 정리본 게시가 실패하면 기존 출처를 되돌린다."""
    side = provenance_path(final)
    old = side.read_bytes() if side.is_file() else None
    _publish(provenance, side)
    try:
        _publish(data, final)
    except BaseException:
        if old is None:
            side.unlink(missing_ok=True)
        else:
            _publish(old, side)
        raise


def translated_parts(
    package: Package, segments: list[Segment], texts: dict[str, str], flavor: Flavor
) -> dict[str, bytes]:
    """번역문을 넣은 파트 목록. 바뀐 파트만 새로 만들고 나머지는 원본 바이트 그대로다."""
    parts = dict(package.parts)
    by_part: dict[str, list[Segment]] = {}
    for seg in segments:
        if seg.id in texts and seg.span is not None:
            by_part.setdefault(seg.part, []).append(seg)
    for name, items in by_part.items():
        text = parts[name].decode("utf-8")
        for seg in sorted(items, key=lambda s: s.span.start if s.span else 0, reverse=True):
            assert seg.span is not None
            fragment = text[seg.span.start : seg.span.end]
            replaced = replace_text(fragment, texts[seg.id], flavor)
            text = text[: seg.span.start] + replaced + text[seg.span.end :]
        parts[name] = text.encode("utf-8")
    return parts


def overflow_warnings(segments: list[Segment], texts: dict[str, str]) -> list[dict[str, Any]]:
    """pptx 텍스트 상자마다 번역문이 원문보다 2배 넘게 길어졌으면 경고한다 (문서 순서)."""
    totals: dict[tuple[int, int], list[int]] = {}
    for seg in segments:
        if seg.group is None:
            continue
        before, after = totals.setdefault(seg.group, [0, 0])
        totals[seg.group] = [before + len(seg.text), after + len(texts.get(seg.id, seg.text))]
    warnings: list[dict[str, Any]] = []
    for (slide, shape), (before, after) in totals.items():
        if before == 0 or after <= OVERFLOW_RATIO * before:
            continue
        warnings.append(
            {
                "location": {"slide": slide, "shape": max(shape, 0)},
                "message": (
                    f"슬라이드 {slide}의 텍스트 상자 글이 원문({before}자)보다 "
                    f"{OVERFLOW_RATIO}배 넘게 길어져({after}자) 상자를 넘칠 수 있다"
                ),
            }
        )
    return warnings


# ---------------------------------------------------------------------------
# Notes document (docx built from scratch, fixed timestamps → same input, same bytes)

_WNS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_CONTENT_TYPES = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" '
    'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/>'
    '<Override PartName="/word/document.xml" ContentType="application/'
    'vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
    '<Override PartName="/word/styles.xml" ContentType="application/'
    'vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
    "</Types>"
)
_PACKAGE_RELS = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
    'relationships/officeDocument" Target="word/document.xml"/></Relationships>'
)
_DOCUMENT_RELS = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
    'relationships/styles" Target="styles.xml"/></Relationships>'
)


def _style(style_id: str, name: str, size: int, bold: bool) -> str:
    weight = "<w:b/>" if bold else ""
    return (
        f'<w:style w:type="paragraph" w:styleId="{style_id}"><w:name w:val="{name}"/>'
        '<w:basedOn w:val="Normal"/><w:pPr><w:keepNext/><w:spacing w:before="240" w:after="120"/>'
        f'</w:pPr><w:rPr>{weight}<w:sz w:val="{size}"/></w:rPr></w:style>'
    )


_STYLES = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    f'<w:styles xmlns:w="{_WNS}">'
    '<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/>'
    '<w:rPr><w:rFonts w:ascii="Malgun Gothic" w:eastAsia="Malgun Gothic" '
    'w:hAnsi="Malgun Gothic"/><w:sz w:val="20"/></w:rPr></w:style>'
    + _style("Title", "Title", 36, True)
    + _style("Heading1", "heading 1", 28, True)
    + '<w:style w:type="table" w:styleId="TableGrid"><w:name w:val="Table Grid"/><w:tblPr>'
    '<w:tblBorders><w:top w:val="single" w:sz="4"/><w:left w:val="single" w:sz="4"/>'
    '<w:bottom w:val="single" w:sz="4"/><w:right w:val="single" w:sz="4"/>'
    '<w:insideH w:val="single" w:sz="4"/><w:insideV w:val="single" w:sz="4"/>'
    "</w:tblBorders></w:tblPr></w:style></w:styles>"
)


def _runs(text: str, bold: bool = False) -> str:
    props = "<w:rPr><w:b/></w:rPr>" if bold else ""
    lines = text.split("\n")
    body = "<w:br/>".join(f'<w:t xml:space="preserve">{escape(line)}</w:t>' for line in lines)
    return f"<w:r>{props}{body}</w:r>"


def _para(text: str, style: str | None = None, bold: bool = False) -> str:
    props = f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>' if style else ""
    return f"<w:p>{props}{_runs(text, bold)}</w:p>"


def _table(header: tuple[str, ...], rows: list[tuple[str, ...]]) -> str:
    grid = "".join("<w:gridCol/>" for _ in header)

    def row(cells: tuple[str, ...], bold: bool) -> str:
        tcs = "".join(
            f'<w:tc><w:tcPr><w:tcW w:w="0" w:type="auto"/></w:tcPr>{_para(c, bold=bold)}</w:tc>'
            for c in cells
        )
        head = "<w:trPr><w:tblHeader/></w:trPr>" if bold else ""
        return f"<w:tr>{head}{tcs}</w:tr>"

    body = row(header, True) + "".join(row(r, False) for r in rows)
    return (
        '<w:tbl><w:tblPr><w:tblStyle w:val="TableGrid"/><w:tblW w:w="5000" w:type="pct"/>'
        f"</w:tblPr><w:tblGrid>{grid}</w:tblGrid>{body}</w:tbl>"
    )


def location_label(location: dict[str, Any]) -> str:
    """조각 위치를 사람이 읽는 문구로 만든다."""
    if "slide" in location:
        return f"슬라이드 {location['slide']} · 문단 {location.get('paragraph', '')}".rstrip()
    if "section" in location:
        return f"구역 {location['section']} · 문단 {location['paragraph']}"
    if location.get("cell"):
        return f"{location.get('sheet', '')}!{location['cell']}"
    if "shared_string" in location:
        return f"공유 문자열 {location['shared_string']}"
    return f"문단 {location.get('paragraph', '')}"


@dataclass(frozen=True)
class Notes:
    """정리본에 넣을 내용."""

    title: str
    summary: list[str]
    glossary: list[tuple[str, str]]
    rows: list[tuple[str, str, str]]


def notes_document_xml(notes: Notes) -> str:
    """정리본 `word/document.xml` 문자열."""
    body = [_para(notes.title, "Title"), _para("핵심 요약", "Heading1")]
    body += [_para(f"• {line}") for line in notes.summary] or [_para("(요약 없음)")]
    body.append(_para("용어 정리", "Heading1"))
    body.append(
        _table(("원어", "번역어"), list(notes.glossary))
        if notes.glossary
        else _para("(정리한 용어 없음)")
    )
    body.append(_para("원문·번역 대조", "Heading1"))
    body.append(_table(NOTES_HEADERS, list(notes.rows)))
    body.append("<w:p/>")  # a table must not be the last body element
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document xmlns:w="{_WNS}"><w:body>{"".join(body)}'
        '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
        '<w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440"/>'
        "</w:sectPr></w:body></w:document>"
    )


def notes_docx(notes: Notes) -> bytes:
    """정리본 docx 바이트. 항목 날짜를 고정해 같은 내용이면 같은 바이트다."""
    entries = (
        ("[Content_Types].xml", _CONTENT_TYPES),
        ("_rels/.rels", _PACKAGE_RELS),
        ("word/document.xml", notes_document_xml(notes)),
        ("word/_rels/document.xml.rels", _DOCUMENT_RELS),
        ("word/styles.xml", _STYLES),
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, content in entries:
            info = zipfile.ZipInfo(name, date_time=_FIXED_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, content.encode("utf-8"))
    return buffer.getvalue()


def notes_sentences(
    source: Path, segments: list[Segment], texts: dict[str, str]
) -> list[dict[str, Any]]:
    """대조표 행마다 문장 출처(FR-47) 항목. 1행은 머리글이라 항목은 2행부터다."""
    sentences: list[dict[str, Any]] = []
    rows = [s for s in segments if s.id in texts]
    for row, seg in enumerate(rows, start=2):
        origin = {"file": str(source), "location": seg.location, **seg.source}
        sentences.append(
            {
                "text": texts[seg.id],
                "location": {"table": "원문·번역 대조", "row": row},
                "source": origin,
            }
        )
    return sentences


def _clean_glossary(glossary: list[dict[str, str]] | None) -> list[tuple[str, str]]:
    terms: list[tuple[str, str]] = []
    for item in glossary or []:
        if not isinstance(item, dict):
            raise TranslateError("input", "glossary 항목은 {source, target} 객체여야 한다")
        src, dst = str(item.get("source", "")).strip(), str(item.get("target", "")).strip()
        if src or dst:
            terms.append((src, dst))
    return terms


# ---------------------------------------------------------------------------
# Tools


def _run(work: Callable[[str], dict[str, Any]]) -> str:
    run_id = current_run_id() or new_run_id()
    try:
        result = {**work(run_id), "run_id": run_id}
    except TranslateError as exc:
        result = {"error": exc.message, "step": exc.step, "run_id": run_id}
    except Exception as exc:  # file failures must not kill the server
        result = {"error": f"{type(exc).__name__}: {exc}", "step": "unexpected", "run_id": run_id}
    return json.dumps(result, ensure_ascii=False)


def extract_segments(document: str) -> str:
    """문서에서 옮길 글(조각)을 문서 순서대로 위치와 함께 뽑는다 (번역은 AI가 한다).

    document는 docx·pptx·xlsx·hwp·hwpx 파일 경로이다. 결과 JSON의 segments 항목은
    id(조각 id, 같은 파일이면 같다)·text(원문)·location·translate(옮길 글인지)다.
    location은 docx `paragraph`, pptx `slide`·`shape`·`paragraph`, xlsx `sheet`·`cell`,
    hwp `section`·`paragraph`이며 번호는 모두 1부터다.
    숫자·날짜뿐인 글, URL·메일 주소, 이미 한국어인 글은 translate가 false다.
    번역문은 apply_translation(번역본 파일)이나 make_translation_notes(정리본)에 id별로 넘긴다.
    실패하면 error와 실패한 단계(step)를 담는다.
    """

    def work(run_id: str) -> dict[str, Any]:
        path = _check_input(document)
        segments = read_segments(path)
        return {
            "document": str(path),
            "segments": [s.public() for s in segments],
            "count": len(segments),
            "to_translate": sum(1 for s in segments if s.translate),
        }

    return _run(work)


def apply_translation(document: str, translations: dict[str, str]) -> str:
    """번역문을 원래 자리에 넣어 서식이 그대로인 번역본을 원본과 같은 폴더에 만든다.

    document는 docx·pptx·xlsx 파일 경로, translations는 extract_segments의 조각 id → 번역문이다.
    결과 파일은 `<이름>.ko.<확장자>`이고 원본은 바꾸지 않는다. 결과 JSON에는 output(경로)·
    applied(넣은 조각 수)·missing(번역이 없어 원문 그대로 둔 옮길 조각 id)·unknown(문서에 없는 id)·
    warnings(pptx에서 번역문이 원문보다 2배 넘게 길어진 텍스트 상자, location.slide 포함)가 담긴다.
    한글(hwp·hwpx)은 원래 서식 그대로 저장할 수 없어 파일을 만들지 않고 error를 돌려준다
    (make_translation_notes로 정리본을 만든다). 실패하면 error와 단계(step)를 담는다.
    """

    def work(run_id: str) -> dict[str, Any]:
        path = _check_input(document)
        if is_hwp(path):
            raise TranslateError(
                "input",
                "한글(hwp·hwpx) 문서는 원래 서식 그대로 번역본을 저장할 수 없다. "
                "make_translation_notes로 번역 정리본(docx)을 만드세요.",
            )
        suffix = path.suffix.lower()
        package = _read_package(path)
        try:
            segments = _OOXML_READERS[suffix](package.parts)
            matched = match_translations(segments, dict(translations))
            parts = translated_parts(package, segments, matched.texts, _FLAVORS[suffix])
        except (OoxmlError, ET.ParseError) as exc:
            raise TranslateError("apply", f"문서 구조를 해석하지 못했다: {exc}") from exc
        final = output_path(path, f".ko{path.suffix}")
        _publish(package.write(parts), final)  # write the whole result before replacing
        return {
            "output": str(final),
            "applied": len(matched.texts),
            "missing": matched.missing,
            "unknown": matched.unknown,
            "warnings": overflow_warnings(segments, matched.texts),
        }

    return _run(work)


def make_translation_notes(
    document: str,
    translations: dict[str, str],
    summary: list[str] | None = None,
    glossary: list[dict[str, str]] | None = None,
) -> str:
    """공부·공유용 번역 정리본(docx)을 원본과 같은 폴더의 `<이름>.ko.notes.docx`로 만든다.

    document는 docx·pptx·xlsx·hwp·hwpx 파일 경로, translations는 extract_segments의 조각 id →
    번역문이다. summary는 '핵심 요약' 절에 넣을 문장 목록, glossary는 '용어 정리' 절에 넣을
    {source(원어), target(번역어)} 목록이다. '원문·번역 대조' 절의 표(원문·번역·위치)는 번역이 있는
    조각을 문서 순서로 담고, 행마다 원본 파일과 위치를 `<결과>.provenance.json`의
    sentences에 남긴다.
    원본은 바꾸지 않는다. 결과 JSON에는 output·provenance·rows·missing·unknown이 담긴다.
    실패하면 error와 단계(step)를 담는다.
    """

    def work(run_id: str) -> dict[str, Any]:
        path = _check_input(document)
        segments = read_segments(path)
        matched = match_translations(segments, dict(translations))
        rows = [
            (s.text, matched.texts[s.id], location_label(s.location))
            for s in segments
            if s.id in matched.texts
        ]
        if not rows:
            raise TranslateError("input", "대조표에 넣을 번역문이 없다 (조각 id를 확인하세요)")
        notes = Notes(
            title=f"{path.name} 번역 정리",
            summary=[line.strip() for line in summary or [] if line.strip()],
            glossary=_clean_glossary(glossary),
            rows=rows,
        )
        final = output_path(path, ".ko.notes.docx")
        sentences = notes_sentences(path, segments, matched.texts)
        data = notes_docx(notes)
        _publish_pair(data, final, dump([], sentences))
        return {
            "output": str(final),
            "provenance": str(provenance_path(final)),
            "rows": len(rows),
            "missing": matched.missing,
            "unknown": matched.unknown,
        }

    return _run(work)
