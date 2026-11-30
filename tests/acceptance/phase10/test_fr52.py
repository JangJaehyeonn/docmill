"""FR-52 영어 문서 번역·정리 인수 테스트.

필요한 샘플: tests/fixtures/ 의 company_intro.pptx, official_style.hwp, meeting_1111.docx (있음).
영어 docx는 테스트가 zipfile로 만들고, 영어 pptx는 company_intro.pptx의 글자를 영어로 바꿔 만든다.
가정(구현 방법이 정해지면 맞춰 고친다):
- MCP 도구
  - `extract_segments(document)` → `{"segments": [{"id", "text", "location", "translate"}]}` (문서 순서).
    pptx `location.slide`(1부터), hwp `location.section`·`location.paragraph`.
  - `apply_translation(document, translations: {id: 번역문})` → `{"output", "applied", "missing", "unknown", "warnings"}`.
    결과 파일은 원본과 같은 폴더의 `<이름>.ko.<확장자>`. hwp·hwpx면 `{"error": ...}`(정리본을 쓰라는 안내)이고 파일을 만들지 않는다.
    `warnings` 항목은 문자열 또는 `location`(pptx는 `slide`)이 있는 객체다.
  - `make_translation_notes(document, translations, summary: [문장], glossary: [{"source", "target"}])` → `{"output", ...}`.
    결과는 원본과 같은 폴더의 `<이름>.ko.notes.docx`, provenance는 `<결과>.provenance.json`의 `sentences`(FR-47 형식).
- studio: 채팅에 `button` "번역하기"가 있고, 활성 탭 파일 경로와 '번역'을 에이전트 입력에 넣는다.
"""

# ruff: noqa: E501

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import shutil
import sys
import textwrap
import zipfile
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"

HEADING = "Introduction"
ENGLISH = [
    "The quarterly results improved significantly.",
    "Next steps are listed below for the team.",
]
NO_TRANSLATE = ["2024-11-30 1,234.5", "https://example.com/report", "이미 한국어로 쓴 문장이다."]

FAKE_AGENT = textwrap.dedent(
    """
    import json, os, select, sys
    fd = sys.stdin.fileno()
    chunks = []
    while select.select([fd], [], [], 2.0)[0]:
        b = os.read(fd, 65536)
        if not b:
            break
        chunks.append(b)
    cfg = json.load(open(sys.argv[1], encoding="utf-8"))
    json.dump({"stdin": b"".join(chunks).decode("utf-8", "replace"), "argv": sys.argv[2:]},
              open(cfg["dump"], "w", encoding="utf-8"))
    def emit(o):
        print(json.dumps(o, ensure_ascii=False), flush=True)
    emit({"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "번역할게요"}]}})
    emit({"type": "result", "subtype": "success", "result": "번역할게요"})
    """
)

_FR = "FR-52"
pytestmark = pytest.mark.skipif(
    _FR not in {x.strip().upper() for x in os.environ.get("DOCMILL_ACTIVE_FRS", "").split(",")},
    reason=f"{_FR}: 아직 구현 전인 요구사항",
)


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


def _sync(home: Path, name: str, args: dict[str, Any]) -> dict[str, Any]:
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, asyncio.wait_for(_call(home, name, args), 120)).result()


def _make_english_docx(path: Path) -> Path:
    heading = (
        '<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr>'
        f"<w:r><w:rPr><w:b/></w:rPr><w:t>{HEADING}</w:t></w:r></w:p>"
    )
    rest = "".join(
        f"<w:p><w:r><w:t>{escape(t)}</w:t></w:r></w:p>"
        for t in [ENGLISH[0], *NO_TRANSLATE, ENGLISH[1]]
    )
    doc = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{heading}{rest}</w:body></w:document>"
    )
    types = (
        '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>'
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>'
    )
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", types)
        z.writestr("_rels/.rels", rels)
        z.writestr("word/document.xml", doc)
    return path


def _make_english_pptx(path: Path) -> Path:
    """company_intro.pptx의 글자(a:t)마다 서로 다른 영어 문장을 넣는다."""
    counter = iter(range(1, 10_000))

    def repl(m: re.Match[str]) -> str:
        return f"{m.group(1)}Sentence number {next(counter)} describes our company.{m.group(3)}"

    with (
        zipfile.ZipFile(FIXTURES / "company_intro.pptx") as src,
        zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as dst,
    ):
        for info in src.infolist():
            data = src.read(info.filename)
            if re.fullmatch(r"ppt/slides/slide\d+\.xml", info.filename):
                data = re.sub(r"(<a:t>)([^<]*)(</a:t>)", repl, data.decode("utf-8")).encode("utf-8")
            dst.writestr(info, data)
    return path


def _paragraphs(docx: Path) -> list[ET.Element]:
    with zipfile.ZipFile(docx) as z:
        root = ET.fromstring(z.read("word/document.xml"))
    return list(root.iter(f"{_W}p"))


def _ptext(p: ET.Element) -> str:
    return "".join(t.text or "" for t in p.iter(f"{_W}t"))


def _doc_text(docx: Path) -> str:
    return "\n".join(_ptext(p) for p in _paragraphs(docx))


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _segments(home: Path, doc: Path) -> list[dict[str, Any]]:
    out = _sync(home, "extract_segments", {"document": str(doc)})
    assert "error" not in out, out
    return list(out["segments"])


def _setup(tmp_path: Path) -> tuple[Path, Path]:
    home = tmp_path / "home"
    home.mkdir()
    ws = tmp_path / "ws"
    ws.mkdir()
    return home, ws


def _ko(text: str) -> str:
    return f"[번역] {text}"


@pytest.mark.fr("FR-52")
def test_extract_segments_docx_is_ordered_complete_and_stable(tmp_path: Path) -> None:
    home, ws = _setup(tmp_path)
    doc = _make_english_docx(ws / "eng.docx")
    first = _segments(home, doc)
    second = _segments(home, doc)
    assert first == second, "같은 파일이면 같은 결과"
    texts = [s["text"] for s in first]
    assert texts == [HEADING, ENGLISH[0], *NO_TRANSLATE, ENGLISH[1]], texts
    ids = [s["id"] for s in first]
    assert len(set(ids)) == len(ids), "조각 id는 겹치지 않는다"
    for s in first:
        assert s["location"], s


@pytest.mark.fr("FR-52")
def test_extract_segments_marks_what_not_to_translate(tmp_path: Path) -> None:
    home, ws = _setup(tmp_path)
    flags = {
        s["text"]: s["translate"] for s in _segments(home, _make_english_docx(ws / "eng.docx"))
    }
    for t in [HEADING, *ENGLISH]:
        assert flags[t] is True, t
    for t in NO_TRANSLATE:
        assert flags[t] is False, t


@pytest.mark.fr("FR-52")
def test_extract_segments_locations_for_pptx_and_hwp(tmp_path: Path) -> None:
    home, ws = _setup(tmp_path)
    pptx = _make_english_pptx(ws / "deck.pptx")
    slides = {s["location"]["slide"] for s in _segments(home, pptx) if s["translate"]}
    assert len(slides) >= 2, slides
    assert all(isinstance(n, int) and n >= 1 for n in slides)
    hwp = ws / "official_style.hwp"
    shutil.copy(FIXTURES / "official_style.hwp", hwp)
    segs = [s for s in _segments(home, hwp) if s["text"].strip()]
    assert segs, "한글 문단이 조각으로 나와야 한다"
    for s in segs:
        assert isinstance(s["location"]["section"], int), s
        assert isinstance(s["location"]["paragraph"], int), s
    assert any("일시" in s["text"] for s in segs)


@pytest.mark.fr("FR-52")
def test_apply_translation_docx_keeps_format_and_original(tmp_path: Path) -> None:
    home, ws = _setup(tmp_path)
    doc = _make_english_docx(ws / "eng.docx")
    before = _sha(doc)
    segs = _segments(home, doc)
    translations = {s["id"]: _ko(s["text"]) for s in segs if s["translate"]}
    out = _sync(home, "apply_translation", {"document": str(doc), "translations": translations})
    assert "error" not in out, out
    result = ws / "eng.ko.docx"
    assert Path(out["output"]).resolve() == result.resolve()
    assert result.is_file()
    assert _sha(doc) == before, "원본은 바뀌지 않는다"
    assert out["missing"] == [] and out["unknown"] == []
    paras = [p for p in _paragraphs(result) if _ptext(p).strip()]
    texts = [_ptext(p) for p in paras]
    assert texts == [_ko(HEADING), _ko(ENGLISH[0]), *NO_TRANSLATE, _ko(ENGLISH[1])], texts
    head = paras[0]
    style = head.find(f"{_W}pPr/{_W}pStyle")
    assert style is not None and style.get(f"{_W}val") == "Heading1", "문단 스타일 유지"
    assert any(
        r.find(f"{_W}rPr/{_W}b") is not None
        for r in head.iter(f"{_W}r")
        if "".join(t.text or "" for t in r.iter(f"{_W}t")).strip()
    ), "굵게 유지"


@pytest.mark.fr("FR-52")
def test_apply_translation_reports_missing_and_unknown_ids(tmp_path: Path) -> None:
    home, ws = _setup(tmp_path)
    doc = _make_english_docx(ws / "eng.docx")
    segs = [s for s in _segments(home, doc) if s["translate"]]
    skipped = segs[-1]
    translations = {s["id"]: _ko(s["text"]) for s in segs[:-1]}
    translations["no-such-segment"] = "없는 조각"
    out = _sync(home, "apply_translation", {"document": str(doc), "translations": translations})
    assert out["missing"] == [skipped["id"]], out
    assert out["unknown"] == ["no-such-segment"], out
    text = _doc_text(Path(out["output"]))
    assert skipped["text"] in text, "번역이 없으면 원문 그대로"
    assert "없는 조각" not in text


@pytest.mark.fr("FR-52")
def test_apply_translation_pptx_warns_on_overflowing_text(tmp_path: Path) -> None:
    home, ws = _setup(tmp_path)
    pptx = _make_english_pptx(ws / "deck.pptx")
    segs = [s for s in _segments(home, pptx) if s["translate"]]
    target = next(s for s in segs if s["location"]["slide"] == 2)
    translations = {s["id"]: _ko(s["text"])[: len(s["text"])] for s in segs}
    translations[target["id"]] = "아주 긴 번역문 " * (len(target["text"]) // 3 + 5)
    assert len(translations[target["id"]]) > 2 * len(target["text"])
    out = _sync(home, "apply_translation", {"document": str(pptx), "translations": translations})
    assert "error" not in out, out
    assert (ws / "deck.ko.pptx").is_file()
    flagged = json.dumps(out["warnings"], ensure_ascii=False)
    assert out["warnings"], out
    assert re.search(r"(slide\D{0,4}2\b|2\s*번?\s*슬라이드|슬라이드\s*2\b)", flagged), flagged
    # 길이가 그대로인 다른 슬라이드는 경고가 없다
    assert not re.search(r"(slide\D{0,4}1\b|1\s*번?\s*슬라이드|슬라이드\s*1\b)", flagged), flagged


@pytest.mark.fr("FR-52")
def test_apply_translation_refuses_hwp(tmp_path: Path) -> None:
    home, ws = _setup(tmp_path)
    hwp = ws / "official_style.hwp"
    shutil.copy(FIXTURES / "official_style.hwp", hwp)
    segs = [s for s in _segments(home, hwp) if s["text"].strip()]
    out = _sync(
        home, "apply_translation", {"document": str(hwp), "translations": {segs[0]["id"]: "Notice"}}
    )
    assert "error" in out, out
    assert "make_translation_notes" in out["error"] or "정리본" in out["error"], out
    assert sorted(p.name for p in ws.iterdir()) == ["official_style.hwp"], "파일을 만들지 않는다"


def _notes(home: Path, doc: Path, translations: dict[str, str]) -> tuple[Path, dict[str, Any]]:
    out = _sync(
        home,
        "make_translation_notes",
        {
            "document": str(doc),
            "translations": translations,
            "summary": ["이 문서의 핵심은 실적 개선이다."],
            "glossary": [{"source": "quarterly results", "target": "분기 실적"}],
        },
    )
    assert "error" not in out, out
    return Path(out["output"]), out


def _check_notes(notes: Path, source: Path, rows: list[tuple[str, str]]) -> None:
    assert notes.is_file()
    text = _doc_text(notes)
    for title in ("핵심 요약", "용어 정리", "원문·번역 대조"):
        assert title in text, title
    assert "이 문서의 핵심은 실적 개선이다." in text
    assert "quarterly results" in text and "분기 실적" in text
    with zipfile.ZipFile(notes) as z:
        root = ET.fromstring(z.read("word/document.xml"))
    tables = [
        [
            ["".join(t.text or "" for t in c.iter(f"{_W}t")) for c in r.iter(f"{_W}tc")]
            for r in tbl.iter(f"{_W}tr")
        ]
        for tbl in root.iter(f"{_W}tbl")
    ]
    table = next((t for t in tables if t and {"원문", "번역", "위치"} <= set(t[0])), None)
    assert table is not None, tables
    head = table[0]
    body = [(r[head.index("원문")], r[head.index("번역")]) for r in table[1:]]
    assert body == rows, body
    prov = json.loads(notes.with_name(notes.name + ".provenance.json").read_text(encoding="utf-8"))
    sentences = prov["sentences"]
    assert len(sentences) == len(rows), sentences
    for s in sentences:
        assert Path(s["source"]["file"]).name == source.name, s
        assert s["source"].get("location") or s["source"].get("paragraph") is not None, s


@pytest.mark.fr("FR-52")
def test_make_translation_notes_from_docx(tmp_path: Path) -> None:
    home, ws = _setup(tmp_path)
    doc = _make_english_docx(ws / "eng.docx")
    segs = [s for s in _segments(home, doc) if s["translate"]]
    translations = {s["id"]: _ko(s["text"]) for s in segs}
    notes, _ = _notes(home, doc, translations)
    assert notes.resolve() == (ws / "eng.ko.notes.docx").resolve()
    _check_notes(notes, doc, [(s["text"], _ko(s["text"])) for s in segs])


@pytest.mark.fr("FR-52")
def test_make_translation_notes_from_hwp(tmp_path: Path) -> None:
    home, ws = _setup(tmp_path)
    hwp = ws / "official_style.hwp"
    shutil.copy(FIXTURES / "official_style.hwp", hwp)
    before = _sha(hwp)
    segs = [s for s in _segments(home, hwp) if s["text"].strip()][:3]
    translations = {s["id"]: f"EN {i}" for i, s in enumerate(segs)}
    notes, _ = _notes(home, hwp, translations)
    assert notes.resolve() == (ws / "official_style.ko.notes.docx").resolve()
    assert _sha(hwp) == before
    _check_notes(notes, hwp, [(s["text"], f"EN {i}") for i, s in enumerate(segs)])


@pytest.mark.fr("FR-52")
def test_studio_translate_suggestion_sends_file_to_agent(
    start_studio: Callable[..., str], page: Any, tmp_path: Path
) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    shutil.copy(FIXTURES / "meeting_1111.docx", ws / "meeting_1111.docx")
    script = tmp_path / "fake_agent.py"
    script.write_text(FAKE_AGENT, encoding="utf-8")
    dump = tmp_path / "agent_input.json"
    conf = tmp_path / "cfg.json"
    conf.write_text(json.dumps({"dump": str(dump)}), encoding="utf-8")
    env = {"DOCMILL_STUDIO_AGENT_CMD": f'"{sys.executable}" "{script}" "{conf}"'}
    page.goto(start_studio(workspace=ws, env=env))
    page.get_by_role("list", name="문서 파일 목록").get_by_role(
        "button", name="meeting_1111.docx", exact=True
    ).click()
    page.get_by_role("tab").filter(has_text="meeting_1111.docx").first.wait_for(timeout=30_000)
    page.get_by_role("button", name="번역하기", exact=True).click()
    page.locator('[data-role="assistant"]').first.wait_for(timeout=60_000)
    seen = json.loads(dump.read_text(encoding="utf-8"))
    blob = seen["stdin"] + " ".join(seen["argv"])
    assert "meeting_1111.docx" in blob
    assert "번역" in blob
