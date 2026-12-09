import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from docmill import llm
from docmill.agent import (
    extract_question,
    format_answer,
    resolve_workspace,
    run_agent,
)
from docmill.agent import graph as agent_graph
from docmill.agent.grounding import (
    NOT_FOUND,
    Quantity,
    check_answer,
    check_sentence,
    is_relevant,
    key_terms,
    location_label,
    numbers,
    quantities,
    sentence_support,
    split_sentences,
    supporting_indexes,
)
from docmill.cli import app
from tests.unit.test_index_workspace import make_docx

RULE = "제2조 연차는 1년에 최대 15일까지 쓸 수 있다."


@pytest.fixture()
def ws(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("DOCMILL_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("DOCMILL_EMBEDDER", "hash")
    monkeypatch.setenv("DOCMILL_LLM", "fake")
    monkeypatch.delenv("DOCMILL_STUDIO_WORKSPACE", raising=False)
    monkeypatch.setattr(llm, "_fake_index", 0)
    root = tmp_path / "ws"
    root.mkdir()
    make_docx(root / "휴가규정.docx", ["휴가 규정", RULE, "제3조 병가는 소견서가 필요하다."])
    return root


def _responses(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, items: list[str]) -> None:
    path = tmp_path / "resp.json"
    path.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setenv("DOCMILL_LLM_FAKE_RESPONSES", str(path))


def _ask(ws: Path, prompt: str) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    run_agent(prompt, events.append, str(ws))
    return events


def _nodes(home: Path) -> list[tuple[str, int]]:
    con = sqlite3.connect(home / "docmill.db")
    try:
        rows = con.execute(
            "SELECT args_summary, duration_ms FROM tool_runs"
            " WHERE tool = 'agent_node' ORDER BY rowid"
        ).fetchall()
    finally:
        con.close()
    return [(str(a).split(",")[0].removeprefix("node="), int(d)) for a, d in rows]


def test_grounding_helpers() -> None:
    assert key_terms("연차는 며칠까지 쓸 수 있나") == ["연차"]
    assert key_terms("회사 주차장은 몇 대까지 세울 수 있나") == ["회사", "주차장", "대까지", "세울"]
    assert numbers("1,000원과 15일") == ["1000", "15"]
    assert split_sentences("가. 나!\n다") == ["가.", "나!", "다"]
    assert is_relevant("연차는 며칠", RULE)
    assert not is_relevant("회사 주차장은 몇 대까지 세울 수 있나", RULE)
    found = check_answer("연차는 최대 30일입니다. 연차는 15일입니다. 주차장은 넓습니다.", [RULE])
    assert [m.reason for m in found] == ["근거에 없는 숫자: 30일", "근거 문서에 없는 내용"]
    assert location_label({"sheet": "S", "range": "A1:B2"}) == "S!A1:B2"
    assert location_label({"range": "A1"}) == "A1"
    assert location_label({"slide": 3}) == "슬라이드 3"
    assert location_label({"paragraph": 0, "paragraph_end": 2}) == "1~3번째 문단"
    assert location_label({"paragraph": 4}) == "5번째 문단"
    assert location_label({}) == "위치 정보 없음"
    assert supporting_indexes(["연차는 15일"], ["병가", RULE]) == [1]


def test_numbers_keep_sign() -> None:
    assert numbers("매출은 -10억원, 비용은 1,000원, 손익 −3%") == ["-10", "1000", "-3"]
    # A hyphen glued to a number or word is not a minus sign.
    assert numbers("2026-12-08 A-3") == ["2026", "12", "08", "3"]
    assert quantities("-10억원") == [Quantity("-10", "억원")]
    evidence = ["매출은 -10억원입니다."]
    assert check_sentence("매출은 10억원입니다.", evidence) == "근거에 없는 숫자: 10억"
    assert check_sentence("매출은 -10억원입니다.", evidence) is None
    assert supporting_indexes(["매출은 10억원입니다."], evidence) == []


def test_numbers_are_tied_to_units() -> None:
    # "제2조" must not back up "2일".
    assert check_sentence("연차는 최대 2일까지 쓸 수 있습니다.", [RULE]) == "근거에 없는 숫자: 2일"
    assert check_sentence("연차는 최대 15일입니다.", [RULE]) is None
    assert check_sentence("연차는 1년에 15일까지 쓸 수 있습니다.", [RULE]) is None
    assert check_sentence("연차 규정은 제2조입니다.", [RULE]) is None
    assert check_sentence("매출은 10만원입니다.", ["매출은 10억원입니다."]) is not None
    assert supporting_indexes(["연차는 최대 2일입니다."], [RULE]) == []


def test_sources_cover_combined_chunks() -> None:
    chunks = ["연차는 15일입니다.", "병가는 10일입니다.", "식대는 8,000원입니다."]
    sentence = "연차는 15일이고 병가는 10일입니다."
    assert check_answer(sentence, chunks) == []
    assert sentence_support(sentence, chunks) == (None, [0, 1])
    assert supporting_indexes([sentence], chunks) == [0, 1]
    # Verification and source picking agree: a rejected sentence picks no source.
    assert check_answer("연차는 15일이고 병가는 12일입니다.", chunks)
    assert supporting_indexes(["연차는 15일이고 병가는 12일입니다."], chunks) == []


def test_prompt_parsing(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    prompt = "작업 폴더: /w\n활성 파일: (없음)\n\n사용자 메시지:\n연차는?\n"
    assert extract_question(prompt) == "연차는?"
    assert extract_question("  그냥 질문 ") == "그냥 질문"
    monkeypatch.delenv("DOCMILL_STUDIO_WORKSPACE", raising=False)
    assert resolve_workspace(prompt, "/given") == "/given"
    assert resolve_workspace(prompt) == "/w"
    monkeypatch.setenv("DOCMILL_STUDIO_WORKSPACE", str(tmp_path))
    assert resolve_workspace(prompt) == str(tmp_path)


def test_answer_with_source(ws: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _responses(tmp_path, monkeypatch, ["question", "연차는 최대 15일까지 쓸 수 있습니다."])
    events = _ask(ws, "작업 폴더: x\n\n사용자 메시지:\n연차는 며칠까지 쓸 수 있나")
    assert events[0]["type"] == "system"
    assert events[-2]["type"] == "assistant"
    result = events[-1]
    assert result["type"] == "result" and result["is_error"] is False
    assert "15일" in result["result"] and "휴가규정.docx" in result["result"]
    assert result["sources"][0]["path"] == "휴가규정.docx"
    assert result["sources"][0]["label"] == "1~3번째 문단"
    assert result["warnings"] == []
    names = [n for n, _ in _nodes(tmp_path / "home")]
    assert names == ["classify", "search", "draft", "verify", "answer"]


def test_not_found(ws: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _responses(tmp_path, monkeypatch, ["question", "주차장은 500대입니다."])
    result = _ask(ws, "회사 주차장은 몇 대까지 세울 수 있나")[-1]
    assert result["result"] == NOT_FOUND
    assert result["sources"] == []
    names = [n for n, _ in _nodes(tmp_path / "home")]
    assert names == ["classify", "search", "not_found"]


def test_model_says_not_found(ws: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _responses(tmp_path, monkeypatch, ["question", NOT_FOUND])
    result = _ask(ws, "연차 이월 규정은?")[-1]
    assert result["result"] == NOT_FOUND and result["sources"] == []


def test_wrong_number_rewritten_then_dropped(
    ws: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mixed = "연차는 최대 30일까지 쓸 수 있습니다. 연차는 1년에 15일입니다."
    _responses(tmp_path, monkeypatch, ["question", mixed, mixed, mixed])
    result = _ask(ws, "연차는 며칠까지 쓸 수 있나")[-1]
    assert "30일" not in result["result"]
    assert "15일" in result["result"]
    assert result["warnings"] and "⚠ 경고" in result["result"]
    assert result["sources"]
    names = [n for n, _ in _nodes(tmp_path / "home")]
    assert names.count("draft") == 3
    assert names[-1] == "answer"


def test_rewrite_fixes_answer(ws: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _responses(tmp_path, monkeypatch, ["question", "연차는 30일입니다.", "연차는 15일입니다."])
    result = _ask(ws, "연차는 며칠까지 쓸 수 있나")[-1]
    assert result["result"].startswith("연차는 15일입니다.")
    assert result["warnings"] == []


def test_all_sentences_dropped(ws: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _responses(tmp_path, monkeypatch, ["question"] + ["연차는 30일입니다."] * 3)
    result = _ask(ws, "연차는 며칠까지 쓸 수 있나")[-1]
    assert "30" not in result["result"]
    assert result["sources"] == [] and result["warnings"]


def test_llm_error_is_reported(ws: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _responses(tmp_path, monkeypatch, [])
    result = _ask(ws, "연차는?")[-1]
    assert result["type"] == "result" and result["is_error"] is True
    assert "fake 응답" in result["result"]
    assert _nodes(tmp_path / "home") == [("classify", _nodes(tmp_path / "home")[0][1])]


def test_empty_question(ws: Path) -> None:
    result = _ask(ws, "   ")[-1]
    assert result["is_error"] is True


def test_unexpected_error(ws: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_: Any) -> Any:
        raise RuntimeError("x")

    monkeypatch.setattr("docmill.agent.run_graph", boom)
    assert "RuntimeError" in _ask(ws, "질문")[-1]["result"]


def test_index_error(ws: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _responses(tmp_path, monkeypatch, ["question"])
    result = _ask(tmp_path / "missing", "연차는?")[-1]
    # An index failure is an error, not a normal "not found" answer.
    assert result["type"] == "result" and result["is_error"] is True
    assert result["result"] != NOT_FOUND and "색인 실패" in result["result"]
    assert result["sources"] == []
    assert [n for n, _ in _nodes(tmp_path / "home")] == ["classify", "search"]


def test_search_error(ws: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _responses(tmp_path, monkeypatch, ["question"])

    def broken(*_: Any) -> str:
        return json.dumps({"results": [], "error": "색인 손상", "step": "search"})

    monkeypatch.setattr(agent_graph, "search_docs", broken)
    result = _ask(ws, "연차는?")[-1]
    assert result["is_error"] is True and "색인 손상" in result["result"]


def test_needs_index_reindexes_then_errors(
    ws: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _responses(tmp_path, monkeypatch, ["question"])
    calls: list[int] = []

    def stale(*_: Any) -> str:
        calls.append(1)
        return json.dumps({"results": [], "message": "재색인", "needs_index": True})

    monkeypatch.setattr(agent_graph, "search_docs", stale)
    result = _ask(ws, "연차는?")[-1]
    assert len(calls) == 2  # one re-index and one more search, no endless loop
    assert result["is_error"] is True and result["result"] != NOT_FOUND


def test_empty_workspace_is_not_found(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DOCMILL_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("DOCMILL_EMBEDDER", "hash")
    monkeypatch.setenv("DOCMILL_LLM", "fake")
    monkeypatch.setattr(llm, "_fake_index", 0)
    _responses(tmp_path, monkeypatch, ["question"])
    empty = tmp_path / "empty"
    empty.mkdir()
    result = _ask(empty, "연차는?")[-1]
    assert result["is_error"] is False
    assert result["result"] == NOT_FOUND and result["sources"] == []


def test_listed_numbers_after_comma_are_checked() -> None:
    assert [q.value for q in quantities("15일,30일 1,234원 1.5%")] == [
        "15",
        "30",
        "1234",
        "1.5",
    ]
    assert check_answer("연차는 15일,30일 중 선택합니다.", [RULE])
    assert check_answer("연차는 15일, 30일 중 선택합니다.", [RULE])


def test_leading_decimal_point_is_kept() -> None:
    assert [q.value for q in quantities(".5% -.5% 입니다.5일")] == ["0.5", "-0.5", "5"]
    evidence = ["수익률은 .5%입니다."]
    assert check_sentence("수익률은 5%입니다.", evidence) == "근거에 없는 숫자: 5%"
    assert check_sentence("수익률은 0.5%입니다.", evidence) is None
    assert supporting_indexes(["수익률은 5%입니다."], evidence) == []


def test_glued_number_is_checked() -> None:
    assert [q.value for q in quantities("연차는30일입니다. 2026-12 -10억원")] == [
        "30",
        "2026",
        "12",
        "-10",
    ]
    assert key_terms("연차는30일입니다") == ["연차"]
    assert check_answer("연차는30일입니다.", [RULE])
    assert not check_answer("연차는15일입니다.", [RULE])


def test_task_calls_business_tool(
    ws: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[dict[str, Any]] = []

    def fake_tool(input: str) -> str:
        calls.append({"input": input})
        return json.dumps({"path": "out.xlsx"})

    monkeypatch.setattr(agent_graph, "_task_tools", lambda: {"doc_to_task_table": fake_tool})
    plan = '계획: {"tool": "doc_to_task_table", "args": {"input": "/w/a.docx"}}'
    _responses(tmp_path, monkeypatch, ["task", plan])
    events = _ask(ws, "이 문서로 업무 표 만들어 줘")
    assert calls == [{"input": "/w/a.docx"}]
    use = events[1]["message"]["content"][0]
    assert use["type"] == "tool_use" and use["name"] == "doc_to_task_table"
    tool_result = events[2]["message"]["content"][0]
    assert tool_result["tool_use_id"] == use["id"]
    assert "doc_to_task_table" in events[-1]["result"]
    assert [n for n, _ in _nodes(tmp_path / "home")] == ["classify", "task"]


def test_task_failures(ws: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def failing(input: str) -> str:
        return json.dumps({"error": "없음"})

    monkeypatch.setattr(agent_graph, "_task_tools", lambda: {"t": failing})
    _responses(
        tmp_path,
        monkeypatch,
        [
            "task",
            "모름",
            "task",
            '{"tool": "t", "args": {"x": 1}}',
            "task",
            '{"tool":"t","args":{"input":"a"}}',
        ],
    )
    assert "고르지 못했습니다" in _ask(ws, "만들어 줘")[-1]["result"]
    assert "인자가 맞지 않습니다" in _ask(ws, "만들어 줘")[-1]["result"]
    assert "실패했습니다: 없음" in _ask(ws, "만들어 줘")[-1]["result"]


def test_task_tools_are_recipe_runners() -> None:
    assert "doc_to_task_table" in agent_graph._task_tools()


def test_format_answer() -> None:
    text = format_answer(
        {
            "answer": "답.",
            "warnings": ["w"],
            "sources": [{"path": "a.docx", "label": "1번째 문단"}],
        }
    )
    assert text == "답.\n\n⚠ 경고: w\n\n출처:\n- a.docx (1번째 문단)"


def test_cli_agent(ws: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _responses(tmp_path, monkeypatch, ["question", "연차는 최대 15일까지 쓸 수 있습니다."])
    monkeypatch.setenv("DOCMILL_STUDIO_WORKSPACE", str(ws))
    out = CliRunner().invoke(app, ["agent"], input="연차는 며칠까지 쓸 수 있나\n")
    assert out.exit_code == 0, out.output
    lines = [json.loads(x) for x in out.stdout.splitlines() if x.strip()]
    assert lines[-1]["type"] == "result" and lines[-1]["sources"]
