"""근거 답변 에이전트 `docmill agent` (FR-61).

질문을 받아 LangGraph 상태 그래프(`docmill.agent.graph`)로 답하고, Claude Code의
stream-json 형식(한 줄에 JSON 하나, 마지막 줄은 result 이벤트)으로 stdout에 쓴다.
그래서 `DOCMILL_STUDIO_AGENT_CMD="docmill agent"`로 studio 채팅에 그대로 붙는다.
"""

from __future__ import annotations

import json
import logging
import os
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from docmill import llm, runlog
from docmill.agent.graph import AgentState, SearchError, Trace, run_graph

logger = logging.getLogger(__name__)

MESSAGE_MARK = "사용자 메시지:"
WORKSPACE_MARK = "작업 폴더:"
Emit = Callable[[dict[str, Any]], None]


def extract_question(prompt: str) -> str:
    """studio 프롬프트면 마지막 `사용자 메시지:` 뒤 글을, 아니면 입력 전체를 질문으로 쓴다."""
    lines = prompt.splitlines()
    marks = [n for n, line in enumerate(lines) if line.strip() == MESSAGE_MARK]
    if marks:
        return "\n".join(lines[marks[-1] + 1 :]).strip()
    return prompt.strip()


def resolve_workspace(prompt: str, given: str | None = None) -> str:
    """작업 폴더: 인자 > `DOCMILL_STUDIO_WORKSPACE` > 프롬프트의 `작업 폴더:` 줄 > 현재 폴더."""
    if given:
        return given
    env = os.environ.get("DOCMILL_STUDIO_WORKSPACE")
    if env:
        return env
    for line in prompt.splitlines():
        if line.startswith(WORKSPACE_MARK) and line[len(WORKSPACE_MARK) :].strip():
            return line[len(WORKSPACE_MARK) :].strip()
    return str(Path.cwd())


def _assistant(session: str, content: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "type": "assistant",
        "message": {"type": "message", "role": "assistant", "content": content},
        "session_id": session,
    }


def _tool_events(session: str, calls: list[dict[str, Any]]) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for n, call in enumerate(calls, start=1):
        tool_id = f"docmill_{session[:8]}_{n}"
        use = {"type": "tool_use", "id": tool_id, "name": call["name"], "input": call["input"]}
        events.append(_assistant(session, [use]))
        result = {"type": "tool_result", "tool_use_id": tool_id, "content": call["result"]}
        events.append(
            {
                "type": "user",
                "message": {"role": "user", "content": [result]},
                "session_id": session,
            }
        )
    return events


def format_answer(state: AgentState) -> str:
    """답 본문 뒤에 경고와 출처 목록을 붙인 글을 만든다."""
    parts = [state.get("answer", "")]
    for warning in state.get("warnings", []):
        parts.append(f"⚠ 경고: {warning}")
    sources = state.get("sources", [])
    if sources:
        listed = "\n".join(f"- {s['path']} ({s['label']})" for s in sources)
        parts.append(f"출처:\n{listed}")
    return "\n\n".join(p for p in parts if p)


def answer_events(state: AgentState, session: str, ms: int) -> list[dict[str, Any]]:
    """그래프 결과를 stream-json 이벤트(도구 호출·답·result)로 바꾼다."""
    text = format_answer(state)
    events = _tool_events(session, state.get("tool_calls", []))
    events.append(_assistant(session, [{"type": "text", "text": text}]))
    events.append(
        {
            "type": "result",
            "subtype": "success",
            "is_error": False,
            "duration_ms": ms,
            "num_turns": 1,
            "result": text,
            "session_id": session,
            "sources": state.get("sources", []),
            "warnings": state.get("warnings", []),
        }
    )
    return events


def error_events(message: str, session: str, ms: int) -> list[dict[str, Any]]:
    """실패를 답 글과 오류 result 이벤트로 알린다 (프로세스는 정상 종료)."""
    text = f"답을 만들지 못했습니다: {message}"
    return [
        _assistant(session, [{"type": "text", "text": text}]),
        {
            "type": "result",
            "subtype": "error_during_execution",
            "is_error": True,
            "duration_ms": ms,
            "num_turns": 1,
            "result": text,
            "session_id": session,
            "sources": [],
            "warnings": [],
        },
    ]


def _record(trace: Trace, status: str, ms: int) -> None:
    try:
        runlog.record_run(
            run_id=trace.run_id,
            tool="agent",
            args_summary=f"nodes={len(trace.steps)}",
            result=trace.summary(),
            status=status,
            duration_ms=ms,
            ai_used=True,
        )
    except Exception:  # logging must never break an answer
        logger.exception("에이전트 실행 로그 기록 실패")


def run_agent(
    prompt: str, emit: Emit, workspace: str | None = None, restricted: bool = False
) -> None:
    """질문 하나에 답하고 이벤트를 `emit`으로 하나씩 보낸다. 예외는 밖으로 내지 않는다."""
    trace = Trace(runlog.new_run_id())
    session = trace.run_id
    emit(
        {
            "type": "system",
            "subtype": "init",
            "session_id": session,
            "tools": [],
            "model": os.environ.get("DOCMILL_LLM", ""),
        }
    )
    start = time.perf_counter()
    question = extract_question(prompt)
    status = "ok"
    if not question:
        events = error_events("질문이 비어 있습니다.", session, 0)
        status = "error"
    else:
        try:
            state = run_graph(
                question, prompt, resolve_workspace(prompt, workspace), trace, restricted
            )
            events = answer_events(state, session, int((time.perf_counter() - start) * 1000))
        except (llm.LLMError, SearchError) as exc:
            status = "error"
            events = error_events(str(exc), session, int((time.perf_counter() - start) * 1000))
        except Exception as exc:  # the agent must answer, not crash
            status = "error"
            detail = f"{type(exc).__name__}: {exc}"
            events = error_events(detail, session, int((time.perf_counter() - start) * 1000))
    for event in events:
        emit(event)
    _record(trace, status, int((time.perf_counter() - start) * 1000))


def json_line(event: dict[str, Any]) -> str:
    """이벤트 하나를 stream-json 한 줄로 만든다."""
    return json.dumps(event, ensure_ascii=False)
