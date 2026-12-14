"""근거 답변 에이전트의 LangGraph 상태 그래프 (FR-61).

흐름: classify → (문서 작업이면 task) → search → draft → verify
→ (맞지 않는 문장이 있으면 search로 돌아가 다시 작성, 최대 2회) → answer.
근거가 없으면 not_found로 가서 지어내지 않는다. 노드마다 이름·소요 시간을 실행 로그에 남긴다.
LLM은 FR-60 공통 클라이언트(`docmill.llm.complete`)만 쓴다.
"""

from __future__ import annotations

import inspect
import json
import logging
import re
import time
from collections.abc import Callable
from typing import Any, Protocol, TypedDict, cast

from langgraph.graph import END, START, StateGraph

from docmill import llm, runlog
from docmill.agent.grounding import (
    NOT_FOUND,
    check_answer,
    is_not_found,
    is_relevant,
    location_label,
    split_sentences,
    supporting_indexes,
)
from docmill.tools.search import index_workspace
from docmill.tools.search_docs import search_docs

logger = logging.getLogger(__name__)

MAX_REWRITES = 2
BASE_TOP_K = 5
TOP_K_STEP = 3
NODE_TOOL = "agent_node"


class SearchError(RuntimeError):
    """작업 폴더 색인·검색이 실패했다 ('문서에서 찾지 못했습니다'와 구분되는 오류)."""


class AgentState(TypedDict, total=False):
    """그래프가 노드 사이에 넘기는 상태."""

    question: str
    prompt: str
    workspace: str
    intent: str
    restricted: bool
    indexed: bool
    evidence: list[dict[str, Any]]
    search_note: str
    draft: str
    attempts: int
    mismatches: list[dict[str, str]]
    answer: str
    sources: list[dict[str, Any]]
    warnings: list[str]
    tool_calls: list[dict[str, Any]]


class Node(Protocol):
    """그래프 노드: 상태를 받아 바꿀 값만 돌려준다."""

    def __call__(self, state: AgentState) -> dict[str, Any]: ...


class Trace:
    """한 번 답하는 동안 거친 노드와 소요 시간을 순서대로 모으고 실행 로그에 남긴다."""

    def __init__(self, run_id: str) -> None:
        self.run_id = run_id
        self.steps: list[tuple[str, int]] = []

    def wrap(self, name: str, fn: Node) -> Node:
        """노드 함수를 감싸 이름·소요 시간·상태를 기록한다."""

        def timed(state: AgentState) -> dict[str, Any]:
            start = time.perf_counter()
            status, detail = "ok", ""
            try:
                update = fn(state)
                detail = _node_detail(update)
                return update
            except Exception as exc:
                status, detail = "error", f"{type(exc).__name__}: {exc}"
                raise
            finally:
                ms = int((time.perf_counter() - start) * 1000)
                self.steps.append((name, ms))
                self._record(name, ms, status, detail)

        return timed

    def _record(self, name: str, ms: int, status: str, detail: str) -> None:
        try:
            runlog.record_run(
                run_id=runlog.new_run_id(),
                tool=NODE_TOOL,
                args_summary=f"node={name}, step={len(self.steps)}, agent_run={self.run_id}",
                result=detail,
                status=status,
                duration_ms=ms,
                ai_used=name in AI_NODES,
            )
        except Exception:  # logging must never break an answer
            logger.exception("에이전트 노드 로그 기록 실패")

    def summary(self) -> str:
        """거친 노드를 `이름(ms)` 꼴로 순서대로 잇는다."""
        return " → ".join(f"{name}({ms}ms)" for name, ms in self.steps)


AI_NODES = frozenset({"classify", "draft", "task"})


def _node_detail(update: dict[str, Any]) -> str:
    parts = []
    for key in ("intent", "attempts", "answer"):
        if key in update:
            parts.append(f"{key}={str(update[key])[:80]}")
    for key in ("evidence", "mismatches", "sources"):
        if key in update:
            parts.append(f"{key}={len(update[key])}개")
    return ", ".join(parts)


# ── 노드 ────────────────────────────────────────────────────────────────


CLASSIFY_PROMPT = """사용자 요청을 분류하세요.
- 문서 내용을 묻는 질문이면 question
- 엑셀·PPT·워드·한글 문서를 만들거나 바꾸는 작업 요청이면 task
한 단어(question 또는 task)로만 답하세요.

요청:
{question}
"""


def classify(state: AgentState) -> dict[str, Any]:
    """요청이 질문(question)인지 문서 작업(task)인지 LLM으로 가른다."""
    reply = llm.complete(CLASSIFY_PROMPT.format(question=state["question"]))
    return {"intent": "task" if "task" in reply.strip().lower() else "question"}


def _json(text: str) -> dict[str, Any]:
    try:
        data = json.loads(text)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _index(workspace: str) -> int:
    """작업 폴더를 색인하고 색인된 문서 수를 돌려준다."""
    indexed = _json(runlog.logged(index_workspace)(workspace))
    if "error" in indexed:
        raise SearchError(f"작업 폴더 색인 실패: {indexed['error']}")
    files = indexed.get("files")
    return files if isinstance(files, int) else 0


def search(state: AgentState) -> dict[str, Any]:
    """작업 폴더를 색인(바뀐 파일만)하고 `search_docs`로 질문과 관련된 근거 청크를 찾는다."""
    workspace = state["workspace"]
    update: dict[str, Any] = {"indexed": True}
    if not state.get("indexed"):
        _index(workspace)
    top_k = BASE_TOP_K + TOP_K_STEP * state.get("attempts", 0)
    found = _json(runlog.logged(search_docs)(state["question"], workspace, top_k))
    if found.get("needs_index"):
        # Files changed right after indexing: re-index once and search again.
        if _index(workspace) == 0:
            # An empty index never counts as current: no documents means no evidence.
            return {**update, "evidence": [], "search_note": ""}
        found = _json(runlog.logged(search_docs)(state["question"], workspace, top_k))
        if found.get("needs_index"):
            raise SearchError("문서 검색 실패: 색인이 계속 바뀌어 검색하지 못했습니다.")
    if found.get("error"):
        raise SearchError(f"문서 검색 실패: {found['error']}")
    results = found.get("results")
    evidence = [
        r
        for r in (results if isinstance(results, list) else [])
        if isinstance(r, dict) and is_relevant(state["question"], str(r.get("excerpt", "")))
    ]
    note = str(found.get("message") or "")
    return {**update, "evidence": evidence, "search_note": note}


DRAFT_PROMPT = """아래 근거만 써서 질문에 한국어로 짧게 답하세요.
근거에 없는 숫자나 내용은 쓰지 마세요. 근거로 답할 수 없으면 "{not_found}"라고만 쓰세요.

질문:
{question}

근거:
{evidence}
{feedback}"""


def _evidence_block(evidence: list[dict[str, Any]]) -> str:
    return "\n".join(
        f"[{n}] {r.get('path')} ({location_label(_location(r))}): {r.get('excerpt')}"
        for n, r in enumerate(evidence, start=1)
    )


def _location(result: dict[str, Any]) -> dict[str, Any]:
    location = result.get("location")
    return location if isinstance(location, dict) else {}


def draft(state: AgentState) -> dict[str, Any]:
    """근거로 답 초안을 쓴다. 다시 쓰는 경우 앞 초안에서 맞지 않았던 문장을 알려 준다."""
    feedback = ""
    if state.get("mismatches"):
        lines = [f"- {m['sentence']} ({m['reason']})" for m in state["mismatches"]]
        feedback = "\n앞 답에서 근거와 맞지 않은 문장입니다. 근거대로 고쳐 쓰세요:\n" + "\n".join(
            lines
        )
    prompt = DRAFT_PROMPT.format(
        not_found=NOT_FOUND,
        question=state["question"],
        evidence=_evidence_block(state.get("evidence", [])),
        feedback=feedback,
    )
    return {"draft": llm.complete(prompt).strip(), "attempts": state.get("attempts", 0) + 1}


def _evidence_texts(state: AgentState) -> list[str]:
    return [str(r.get("excerpt", "")) for r in state.get("evidence", [])]


def verify(state: AgentState) -> dict[str, Any]:
    """초안의 숫자·문장이 근거 청크와 맞는지 AI 없이 대조한다."""
    found = check_answer(state.get("draft", ""), _evidence_texts(state))
    return {"mismatches": [{"sentence": m.sentence, "reason": m.reason} for m in found]}


def _source(result: dict[str, Any]) -> dict[str, Any]:
    location = _location(result)
    return {
        "path": result.get("path"),
        "location": location,
        "label": location_label(location),
        "excerpt": result.get("excerpt"),
    }


def answer(state: AgentState) -> dict[str, Any]:
    """맞지 않는 문장은 빼고 경고를 붙여, 근거가 된 청크를 출처로 단 답을 만든다."""
    bad = {m["sentence"] for m in state.get("mismatches", [])}
    kept = [
        s for s in split_sentences(state.get("draft", "")) if s not in bad and not is_not_found(s)
    ]
    warnings = []
    if bad:
        warnings.append(
            f"근거와 맞지 않는 문장 {len(bad)}개를 {MAX_REWRITES}번 다시 써도 고치지 못해 뺐습니다."
        )
    evidence = state.get("evidence", [])
    picked = supporting_indexes(kept, _evidence_texts(state))
    sources = [_source(evidence[n]) for n in picked]
    if not kept:
        body = "근거 문서와 맞는 답을 만들지 못했습니다." if bad else NOT_FOUND
        sources = []
    else:
        body = " ".join(kept)
    return {"answer": body, "sources": sources, "warnings": warnings}


def not_found(state: AgentState) -> dict[str, Any]:
    """근거를 찾지 못했을 때 지어내지 않고 그대로 알린다."""
    return {"answer": NOT_FOUND, "sources": [], "warnings": []}


TASK_PROMPT = """사용자의 문서 작업 요청을 처리할 docmill 업무 도구 하나와 인자를 고르세요.
JSON 한 개로만 답하세요: {{"tool": "<도구 이름>", "args": {{...}}}}
파일 경로는 아래 요청에 나온 절대 경로를 쓰세요.

도구:
{tools}

요청:
{prompt}
"""


TASK_HINT = "작업할 파일과 원하는 결과를 알려 주세요."


def _task_tools() -> dict[str, Callable[..., str]]:
    from docmill.runner import RUNNERS  # heavy imports only for document tasks

    return RUNNERS


def _describe(name: str, fn: Callable[..., str]) -> str:
    doc = (inspect.getdoc(fn) or "").splitlines()
    return f"- {name}{inspect.signature(fn)}: {doc[0] if doc else ''}"


def _plan(reply: str) -> dict[str, Any]:
    match = re.search(r"\{.*\}", reply, re.DOTALL)
    return _json(match.group(0)) if match else {}


def task(state: AgentState) -> dict[str, Any]:
    """문서 작업 요청이면 LLM이 고른 기존 업무 도구를 그대로 호출한다."""
    tools = _task_tools()
    listing = "\n".join(_describe(n, tools[n]) for n in sorted(tools))
    plan = _plan(llm.complete(TASK_PROMPT.format(tools=listing, prompt=state["prompt"])))
    name, args = plan.get("tool"), plan.get("args")
    if not isinstance(name, str) or name not in tools or not isinstance(args, dict):
        message = "요청을 처리할 문서 도구를 고르지 못했습니다. " + TASK_HINT
        return {"answer": message, "sources": [], "warnings": [], "tool_calls": []}
    try:
        result = runlog.logged(tools[name])(**args)
    except TypeError as exc:
        result = json.dumps({"error": f"도구 인자가 맞지 않습니다: {exc}"}, ensure_ascii=False)
    data = _json(result)
    if "error" in data:
        text = f"{name} 도구가 실패했습니다: {data['error']}"
    else:
        text = f"{name} 도구로 작업을 마쳤습니다."
    call = {"name": name, "input": args, "result": result}
    return {"answer": text, "sources": [], "warnings": [], "tool_calls": [call]}


# ── 그래프 ──────────────────────────────────────────────────────────────


def _after_classify(state: AgentState) -> str:
    if state.get("restricted"):
        return "search"  # 쓰기 제한 세션에서는 문서 작성 도구를 부르지 않는다 (FR-68)
    return "task" if state.get("intent") == "task" else "search"


def _after_search(state: AgentState) -> str:
    return "draft" if state.get("evidence") else "not_found"


def _after_verify(state: AgentState) -> str:
    if state.get("mismatches") and state.get("attempts", 0) <= MAX_REWRITES:
        return "search"
    return "answer"


NODES: dict[str, Node] = {
    "classify": classify,
    "search": search,
    "draft": draft,
    "verify": verify,
    "answer": answer,
    "not_found": not_found,
    "task": task,
}


def build_graph(trace: Trace) -> Any:
    """노드마다 실행 기록을 남기는 컴파일된 상태 그래프를 만든다."""
    graph = StateGraph(AgentState)
    for name, fn in NODES.items():
        graph.add_node(name, trace.wrap(name, fn))
    graph.add_edge(START, "classify")
    graph.add_conditional_edges("classify", _after_classify, ["task", "search"])
    graph.add_conditional_edges("search", _after_search, ["draft", "not_found"])
    graph.add_edge("draft", "verify")
    graph.add_conditional_edges("verify", _after_verify, ["search", "answer"])
    for last in ("answer", "not_found", "task"):
        graph.add_edge(last, END)
    return graph.compile()


def run_graph(
    question: str, prompt: str, workspace: str, trace: Trace, restricted: bool = False
) -> AgentState:
    """그래프를 끝까지 돌려 마지막 상태를 돌려준다.

    `restricted`이면 문서 작성 도구(task)를 건너뛰고 읽기 질문만 답한다.
    LLM 실패는 `llm.LLMError`, 색인·검색 실패는 `SearchError`로 올라온다.
    """
    initial: AgentState = {"question": question, "prompt": prompt, "workspace": workspace}
    if restricted:
        initial["restricted"] = True
    final = build_graph(trace).invoke(initial)
    return cast(AgentState, final)
