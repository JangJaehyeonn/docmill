"""FR-61 근거 답변 에이전트 (docmill agent) 인수 테스트 (초안).

필요한 샘플: 없음 (휴가 규정 docx를 테스트가 만든다).
가정 (구현 방법이 정해지면 맞춰 고친다):
- `docmill agent`는 질문을 stdin으로 받아 stream-json을 stdout에 한 줄씩 낸다. 작업 폴더는 DOCMILL_STUDIO_WORKSPACE.
  마지막 줄은 {"type":"result","result":"<답>","sources":[{path, location}]}, 경고는 result 글이나 `warnings`에 있다.
- fake 응답 파일은 `DOCMILL_LLM_FAKE_RESPONSES`(JSON 문자열 배열). 에이전트가 스스로 색인한다.
- 노드 실행 기록은 DOCMILL_HOME의 SQLite 로그에 노드 이름·소요 시간으로 남는다.
  노드 이름: classify, search, draft, verify (가정).
- studio 화면: 채팅 `메시지` 입력, `보내기` 버튼, 출처 링크 `data-role="source-link"`,
  누르면 원본 탭이 활성화되고 `[data-role="source-highlight"]`가 보인다.
"""

# ruff: noqa: E501

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

import pytest


def make_docx(path: Path, paragraphs: list[str]) -> Path:
    body = "".join(f"<w:p><w:r><w:t>{escape(t)}</w:t></w:r></w:p>" for t in paragraphs)
    ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    doc = f'<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="{ns}"><w:body>{body}</w:body></w:document>'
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


def log_text(home: Path) -> str:
    parts: list[str] = []
    for db in sorted(home.rglob("*.db")):
        con = sqlite3.connect(db)
        try:
            for (table,) in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall():
                parts.extend(
                    " ".join(str(x) for x in row) for row in con.execute(f'SELECT * FROM "{table}"')
                )
        except sqlite3.DatabaseError:
            pass
        finally:
            con.close()
    return "\n".join(parts)


def _ws(tmp_path: Path) -> Path:
    ws = tmp_path / "ws"
    ws.mkdir()
    make_docx(
        ws / "휴가규정.docx",
        [
            "휴가 규정",
            "제2조 연차는 1년에 최대 15일까지 쓸 수 있다.",
            "제3조 병가는 의사 소견서를 제출해야 한다.",
        ],
    )
    return ws


def _agent_env(tmp_path: Path, responses: list[str]) -> dict[str, str]:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    resp = tmp_path / "resp.json"
    resp.write_text(json.dumps(responses, ensure_ascii=False), encoding="utf-8")
    return {
        "DOCMILL_HOME": str(home),
        "DOCMILL_EMBEDDER": "hash",
        "DOCMILL_LLM": "fake",
        "DOCMILL_LLM_FAKE_RESPONSES": str(resp),
    }


def _ask(tmp_path: Path, question: str, responses: list[str]) -> tuple[list[dict[str, Any]], Path]:
    ws = _ws(tmp_path)
    env = _agent_env(tmp_path, responses)
    proc = subprocess.run(
        [sys.executable, "-m", "docmill.cli", "agent"],
        input=question,
        env={**os.environ, **env, "DOCMILL_STUDIO_WORKSPACE": str(ws)},
        capture_output=True,
        text=True,
        timeout=180,
        cwd=env["DOCMILL_HOME"],
    )
    assert proc.returncode == 0, proc.stderr
    events = [json.loads(ln) for ln in proc.stdout.splitlines() if ln.strip()]
    return events, Path(env["DOCMILL_HOME"])


@pytest.mark.fr("FR-61")
def test_answer_has_source_and_ends_with_result_event(tmp_path: Path) -> None:
    events, _ = _ask(
        tmp_path,
        "연차는 며칠까지 쓸 수 있나",
        ["question", "연차는 최대 15일까지 쓸 수 있습니다.", "ok"],
    )
    assert events[-1]["type"] == "result", events[-1]
    assert "휴가규정.docx" in json.dumps(events[-1], ensure_ascii=False)
    assert events[-1].get("sources"), events[-1]


@pytest.mark.fr("FR-61")
def test_unknown_question_says_not_found_and_invents_nothing(tmp_path: Path) -> None:
    events, _ = _ask(
        tmp_path,
        "회사 주차장은 몇 대까지 세울 수 있나",
        ["question", "주차장은 500대입니다.", "ok"],
    )
    result = events[-1]
    assert result["type"] == "result"
    assert "문서에서 찾지 못했습니다" in result["result"]
    assert not result.get("sources")
    assert "500" not in result["result"]


@pytest.mark.fr("FR-61")
def test_wrong_number_is_rewritten_then_dropped_with_warning(tmp_path: Path) -> None:
    wrong = "연차는 최대 30일까지 쓸 수 있습니다."
    events, home = _ask(tmp_path, "연차는 며칠까지 쓸 수 있나", ["question"] + [wrong] * 8)
    result = events[-1]
    assert result["type"] == "result"
    assert "30일" not in result["result"], result["result"]
    assert "경고" in result["result"] or result.get("warnings"), result
    assert log_text(home).count("draft") >= 3, "최초 작성 + 재작성 2회"


@pytest.mark.fr("FR-61")
def test_nodes_and_durations_are_logged_in_order(tmp_path: Path) -> None:
    _, home = _ask(
        tmp_path,
        "연차는 며칠까지 쓸 수 있나",
        ["question", "연차는 최대 15일까지 쓸 수 있습니다.", "ok"],
    )
    text = log_text(home)
    positions = [text.find(n) for n in ("classify", "search", "draft", "verify")]
    assert all(p >= 0 for p in positions), positions
    assert positions == sorted(positions), positions


@pytest.mark.fr("FR-61")
def test_studio_chat_shows_answer_and_source_opens_original(
    start_studio: Callable[..., str], page: Any, tmp_path: Path
) -> None:
    ws = _ws(tmp_path)
    env = {
        **_agent_env(tmp_path, ["question", "연차는 최대 15일까지 쓸 수 있습니다.", "ok"]),
        "DOCMILL_STUDIO_AGENT_CMD": f'"{sys.executable}" -m docmill.cli agent',
    }
    page.goto(start_studio(workspace=ws, env=env))
    page.get_by_label("메시지").fill("연차는 며칠까지 쓸 수 있나")
    page.get_by_role("button", name="보내기", exact=True).click()
    page.locator('[data-role="assistant"]').filter(has_text="15일").wait_for(timeout=120_000)
    link = page.locator('[data-role="source-link"]').first
    link.wait_for()
    link.click()
    page.get_by_role("tab", name="휴가규정.docx").wait_for()
    assert page.get_by_role("tab", name="휴가규정.docx").get_attribute("aria-selected") == "true"
    assert page.locator('[data-role="source-highlight"]').first.inner_text().strip()
