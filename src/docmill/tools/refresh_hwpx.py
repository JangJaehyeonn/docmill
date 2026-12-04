"""`refresh_links`의 한글 보고서(hwpx) 새로 고침과 작업 폴더 일괄 새로 고침 (FR-56).

`make_hwpx_report`가 만든 hwpx 옆 `<문서 이름>.provenance.json`을 원본과의 연결로 보고, 원본 엑셀을
다시 읽어 값이 바뀐 요약 줄(그룹별 합계)과 표의 숫자 칸만 고친다. 고치는 곳은 해당 숫자 글자뿐이고
나머지 바이트는 그대로 둔다. 원본이 바뀌지 않았으면 아무 파일도 쓰지 않는다.

`refresh_workspace`는 작업 폴더 안에서 한 원본을 출처로 쓰는 모든 문서(pptx·hwpx)를 차례로 고친다.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from docmill.runlog import current_run_id, new_run_id
from docmill.tools.hwpx_report import _cell_text, _total_text
from docmill.tools.ooxml import OoxmlError, Package
from docmill.tools.provenance import SUFFIX, dump, load_sentences, provenance_path
from docmill.tools.refresh import (
    RefreshError,
    _commit,
    _inside,
    _mark_read,
    _source_path,
    _Sources,
    _value,
    number_digits,
    refresh_links_within,
)

_SECTION = re.compile(r"Contents/section\d+\.xml")
_TAG = re.compile(r"<(/?)(?:[\w.-]+:)?([\w.-]+)[^>]*?(/?)>")
_TEXT = re.compile(r"(<(?:[\w.-]+:)?t(?:\s[^>]*)?>)([^<]*)(</(?:[\w.-]+:)?t>)")
_CELL = re.compile(r"<(?:[\w.-]+:)?tc\b.*?</(?:[\w.-]+:)?tc>", re.S)
_ADDR = re.compile(r"<(?:[\w.-]+:)?cellAddr\b([^>]*)>")
_TAIL = re.compile(r"-?\d[\d,]*(?:\.\d+)?(?=\s*$)")
_SUPPORTED = (".pptx", ".hwpx")

Edit = tuple[int, int, str]


def _top_paragraphs(xml: str) -> list[tuple[int, int]]:
    """구역 바로 아래 문단(`p`)의 (시작, 끝) 위치를 문서 순서대로 돌려준다."""
    found: list[tuple[int, int]] = []
    depth, start = 0, 0
    for m in _TAG.finditer(xml):
        closing, local, selfclose = m.group(1) == "/", m.group(2), m.group(3) == "/"
        if closing:
            if depth == 2 and local == "p":
                found.append((start, m.end()))
            depth -= 1
        elif selfclose:
            if depth == 1 and local == "p":
                found.append((m.start(), m.end()))
        else:
            depth += 1
            if depth == 2 and local == "p":
                start = m.start()
    return found


def _tail_edit(raw: str, base: int, old: float, new: str, label: str) -> Edit:
    """글자 끝의 숫자를 새 글자로 바꾸는 편집을 만든다. 옛 숫자가 기록과 다르면 실패한다."""
    tail = _TAIL.search(raw)
    if tail is None or float(tail.group().replace(",", "")) != old:
        raise RefreshError("locate", f"{label}의 숫자가 출처 기록과 다르다")
    return base + tail.start(), base + tail.end(), new


def _summary_edit(xml: str, span: tuple[int, int], item: dict[str, Any], new: str) -> Edit:
    label = f"요약 줄 {item['location']}"
    for t in _TEXT.finditer(xml, span[0], span[1]):
        if _TAIL.search(t.group(2)):
            return _tail_edit(t.group(2), t.start(2), float(item["value"]), new, label)
    raise RefreshError("locate", f"{label}의 숫자 글자를 찾지 못했다")


def _cell_edit(xml: str, span: tuple[int, int], item: dict[str, Any], new: str) -> Edit:
    loc = item["location"]
    label = f"표 {loc['row'] + 1}행 {loc['col'] + 1}열"
    for cell in _CELL.finditer(xml, span[0], span[1]):
        attrs = dict(re.findall(r'(\w+)="([^"]*)"', _ADDR.search(cell.group(0)).group(1)))  # type: ignore[union-attr]
        if (attrs.get("rowAddr"), attrs.get("colAddr")) != (str(loc["row"]), str(loc["col"])):
            continue
        text = _TEXT.search(xml, cell.start(), cell.end())
        if text is None or text.group(2).strip() != _cell_text(item["value"]):
            raise RefreshError("locate", f"{label}의 숫자가 출처 기록과 다르다")
        return text.start(2), text.end(2), new
    raise RefreshError("locate", f"{label} 칸을 찾지 못했다")


def _edit_sections(
    parts: dict[str, bytes], moved: list[tuple[dict[str, Any], str]]
) -> dict[str, bytes]:
    """바뀐 항목(항목, 새 글자)만 구역 XML에서 고친 파트들을 돌려준다."""
    names = sorted(n for n in parts if _SECTION.fullmatch(n))
    changed: dict[str, bytes] = {}
    by_section: dict[int, list[tuple[dict[str, Any], str]]] = {}
    for item, text in moved:
        by_section.setdefault(int(item["location"]["section"]), []).append((item, text))
    for number, items in by_section.items():
        if not 1 <= number <= len(names):
            raise RefreshError("locate", f"문서에 구역 {number}이(가) 없다")
        xml = parts[names[number - 1]].decode("utf-8")
        paragraphs = _top_paragraphs(xml)
        edits: list[Edit] = []
        for item, text in items:
            index = int(item["location"]["paragraph"])
            if not 1 <= index <= len(paragraphs):
                raise RefreshError("locate", f"문서에 문단 {index}이(가) 없다")
            make = _cell_edit if item["kind"] == "table" else _summary_edit
            edits.append(make(xml, paragraphs[index - 1], item, text))
        for start, end, text in sorted(edits, reverse=True):
            xml = xml[:start] + text + xml[end:]
        changed[names[number - 1]] = xml.encode("utf-8")
    return changed


def _well_formed(item: Any) -> bool:
    if not isinstance(item, dict) or not item.keys() >= {"value", "kind", "location", "source"}:
        return False
    loc, src = item["location"], item["source"]
    if not isinstance(loc, dict) or not isinstance(src, dict):
        return False
    if isinstance(item["value"], bool) or not isinstance(item["value"], int | float):
        return False
    need = {"section", "paragraph"} | ({"row", "col"} if item["kind"] == "table" else set())
    return item["kind"] in ("summary", "table") and need <= loc.keys() and "file" in src


def _load(document: Path, workspace: Path | None) -> list[dict[str, Any]]:
    if document.suffix.lower() != ".hwpx" or not document.is_file():
        raise RefreshError("input", f"읽을 수 있는 .hwpx 파일이 아니다: {document}")
    _inside(document, workspace, "input", "문서")
    path = provenance_path(document)
    if not path.is_file():
        raise RefreshError("provenance", f"원본 연결(출처 파일)이 없다: {path.name}")
    path = _inside(path, workspace, "provenance", "출처 파일")
    try:
        numbers = json.loads(path.read_text(encoding="utf-8"))["numbers"]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise RefreshError("provenance", f"출처 파일을 읽지 못했다: {exc}") from exc
    if not isinstance(numbers, list) or not all(_well_formed(n) for n in numbers):
        raise RefreshError("provenance", f"출처 파일 형식이 맞지 않는다: {path.name}")
    return numbers


def _summary_value(item: dict[str, Any], sources: _Sources) -> tuple[float, str]:
    """요약 줄의 새 합계와 문서에 쓸 글자."""
    src = item["source"]
    value = _value(src, sources.table(src), sources.cells(src["file"], src["sheet"]))
    old_digits = int(src.get("digits", 0))
    digits = 0 if value == int(value) else max(number_digits(value), old_digits)
    text = _total_text(value, digits)
    return float(text.replace(",", "")), text


def _cell_value(item: dict[str, Any], sources: _Sources, warnings: list[str]) -> float | None:
    src = item["source"]
    value = sources.cells(src["file"], src["sheet"]).get(src["range"])
    if isinstance(value, bool) or not isinstance(value, int | float):
        warnings.append(f"표의 {src['range']} 칸이 숫자가 아니게 되어 고치지 않았다")
        return None
    return float(value)


def _renewed(
    numbers: list[dict[str, Any]], sources: _Sources
) -> tuple[list[dict[str, Any]], list[tuple[dict[str, Any], str]], list[dict[str, Any]], list[str]]:
    """(새 출처 목록, 고칠 (항목, 글자), 변경 목록, 경고)를 만든다."""
    renewed: list[dict[str, Any]] = []
    moved: list[tuple[dict[str, Any], str]] = []
    changes: list[dict[str, Any]] = []
    warnings: list[str] = []
    for item in numbers:
        old = float(item["value"])
        if item["kind"] == "table":
            new = _cell_value(item, sources, warnings)
            text = _cell_text(new) if new is not None else ""
            label = f"표 {item['location']['row'] + 1}행 {item['location']['col'] + 1}열"
        else:
            new, text = _summary_value(item, sources)
            label = f"요약 {item['source'].get('criteria', '합계')}"
        if new is None or new == old:
            renewed.append(item)
            continue
        shown: int | float = int(new) if new == int(new) else new
        digits = len(text.partition(".")[2])
        src = {**item["source"], "digits": digits} if "digits" in item["source"] else item["source"]
        renewed.append({**item, "value": shown, "source": src})
        moved.append((item, text))
        changes.append(
            {
                "location": item["location"],
                "kind": item["kind"],
                "label": label,
                "old": item["value"],
                "new": shown,
            }
        )
    return renewed, moved, changes, warnings


def _name_warnings(numbers: list[dict[str, Any]], sources: _Sources) -> list[str]:
    found: set[str] = set()
    for pair, table in sources.tables().items():
        names = {
            str(n["source"]["criteria"]).strip()
            for n in numbers
            if "criteria" in n["source"]
            and (n["source"]["file"], n["source"]["sheet"], n["source"]["range"]) == pair[:3]
        }
        new = [name for name in table.sums if name not in names]
        if new:
            found.add(f"원본에 문서에 없는 항목이 생겼다: {', '.join(new)}")
        gone = sorted(name for name in names if name not in table.sums)
        if gone:
            found.add(f"원본에서 사라진 항목은 0으로 고쳤다: {', '.join(gone)}")
    return sorted(found)


def refresh_hwpx(document: Path, run_id: str, workspace: Path | None) -> dict[str, Any]:
    """hwpx 보고서 하나를 새로 고친다 (잠금은 호출하는 쪽이 건다)."""
    numbers = _load(document, workspace)
    sources = _Sources(document, numbers, workspace)
    renewed, moved, changes, warnings = _renewed(numbers, sources)
    new_document: bytes | None = None
    original = document.read_bytes()
    if moved:
        try:
            package = Package.read(original)
            new_document = package.write({**package.parts, **_edit_sections(package.parts, moved)})
        except (OoxmlError, ValueError, KeyError, OSError) as exc:
            raise RefreshError("locate", f"문서를 고치지 못했다: {exc}") from exc
    sentences = load_sentences(document)
    sidecar = dump(renewed, sentences) if renewed != numbers else None
    _commit(document, new_document, original, sidecar)
    _mark_read(document, sources.read_at_ns)
    summary = (
        f"숫자 {len(changes)}곳을 새 원본 값으로 고쳤다"
        if changes
        else "원본이 바뀌지 않아 고칠 숫자가 없다"
    )
    return {
        "document": str(document),
        "provenance": str(provenance_path(document)),
        "changes": changes,
        "warnings": sorted({*warnings, *_name_warnings(numbers, sources)}),
        "summary": summary,
        "run_id": run_id,
    }


def _uses_source(document: Path, source: Path, workspace: Path) -> bool:
    """문서의 출처 파일이 이 원본을 가리키는지 본다. 읽을 수 없는 연결은 아니라고 본다."""
    try:
        data = json.loads(provenance_path(document).read_text(encoding="utf-8"))
        files = {n["source"]["file"] for n in data["numbers"]}
    except (OSError, ValueError, KeyError, TypeError):
        return False
    return any(
        _points_to(f, document, workspace, source)
        for f in sorted(f for f in files if isinstance(f, str))
    )


def _points_to(name: str, document: Path, workspace: Path, source: Path) -> bool:
    """출처 파일 하나가 이 원본인지 본다. 다른 원본을 해석하지 못해도 나머지 연결은 계속 본다."""
    try:
        return _source_path(name, document, workspace) == source
    except RefreshError:
        return False


def _linked_documents(source: Path, workspace: Path) -> list[Path]:
    """작업 폴더 안에서 이 원본을 출처로 쓰는 pptx·hwpx를 경로순으로 찾는다."""
    root = workspace.resolve()
    found: list[Path] = []
    for sidecar in sorted(root.rglob(f"*{SUFFIX}")):
        document = sidecar.with_name(sidecar.name[: -len(SUFFIX)])
        real = document.resolve()
        inside = real.is_relative_to(root) and sidecar.resolve().is_relative_to(root)
        supported = document.suffix.lower() in _SUPPORTED and document.is_file()
        if supported and inside and _uses_source(real, source, root):
            found.append(real)
    return found


def refresh_workspace(source: str, workspace: str) -> str:
    """작업 폴더 안에서 `source`를 출처로 쓰는 모든 문서를 새로 고치고 결과를 JSON으로 돌려준다."""
    run_id = current_run_id() or new_run_id()
    try:
        root = Path(workspace)
        if not root.is_dir():
            raise RefreshError("workspace", f"작업 폴더가 없다: {workspace}")
        path = Path(source)
        if path.suffix.lower() != ".xlsx" or not path.is_file():
            raise RefreshError("source", f"읽을 수 있는 .xlsx 파일이 아니다: {source}")
        real = _inside(path, root, "source", "원본 파일")
        documents = [_one(doc, root) for doc in _linked_documents(real, root)]
        result: dict[str, Any] = {
            "source": str(real),
            "documents": documents,
            "summary": f"문서 {len(documents)}개를 확인했다",
            "run_id": run_id,
        }
    except RefreshError as exc:
        result = {"error": exc.message, "step": exc.step, "run_id": run_id}
    return json.dumps(result, ensure_ascii=False)


def _one(document: Path, workspace: Path) -> dict[str, Any]:
    """문서 하나를 새로 고친 결과 (실패해도 다른 문서는 계속 고친다)."""
    done = json.loads(refresh_links_within(str(document), str(workspace)))
    if "error" in done:
        return {
            "document": str(document),
            "changes": [],
            "warnings": [],
            "error": done["error"],
            "step": done.get("step", ""),
        }
    return {k: done[k] for k in ("document", "changes", "warnings", "summary")}
