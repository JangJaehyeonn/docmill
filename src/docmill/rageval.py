"""검색·답변 품질 평가 (FR-63).

`evals/rag/questions.json`의 질문마다 `search_docs`로 근거를 찾고, 근거만 써서 답을 만든 뒤
다음 지표를 JSON으로 낸다: recall_at_5·mrr·source_accuracy·ungrounded_ratio·avg_latency_ms.
기준값은 설정 파일(`thresholds.json`)에 두고, 못 미치면 `failures`에 이유를 담아 CI 관문으로 쓴다.
`DOCMILL_LLM=fake`이고 응답 파일이 없으면 모범 답을 그대로 응답으로 써 같은 입력이 같은 지표를 낸다.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from docmill import llm, runlog
from docmill.agent.graph import DRAFT_PROMPT, _evidence_block
from docmill.agent.grounding import (
    NOT_FOUND,
    check_answer,
    is_not_found,
    split_sentences,
    supporting_indexes,
)
from docmill.tools.search import index_workspace
from docmill.tools.search_docs import search_docs

RECALL_K = 5
_RESPONSES_ENV = "DOCMILL_LLM_FAKE_RESPONSES"
DIGITS = 4
_RANGE = re.compile(r"^[A-Z]+(\d+):[A-Z]+(\d+)$")
# threshold key -> (metric, True when the metric must be at least the value)
_RULES: dict[str, tuple[str, bool]] = {
    "recall_at_5_min": ("recall_at_5", True),
    "mrr_min": ("mrr", True),
    "source_accuracy_min": ("source_accuracy", True),
    "ungrounded_ratio_max": ("ungrounded_ratio", False),
    "avg_latency_ms_max": ("avg_latency_ms", False),
}


class RagEvalError(Exception):
    """평가를 끝내지 못했을 때 실패한 단계와 원인을 담는다."""

    def __init__(self, step: str, message: str) -> None:
        super().__init__(message)
        self.step = step
        self.message = message


def _load_json(path: Path, step: str) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RagEvalError(step, f"{path}를 읽을 수 없습니다: {exc}") from exc


def load_questions(path: Path) -> list[dict[str, Any]]:
    """질문 파일을 읽고 항목마다 question·source·answer가 있는지 확인한다."""
    items = _load_json(path, "questions")
    if not isinstance(items, list) or not items:
        raise RagEvalError("questions", "질문 파일은 비어 있지 않은 배열이어야 합니다")
    for n, item in enumerate(items, start=1):
        ok = isinstance(item, dict) and all(item.get(k) for k in ("question", "source", "answer"))
        source = item.get("source") if isinstance(item, dict) else None
        if not ok or not isinstance(source, dict) or not source.get("file"):
            raise RagEvalError(
                "questions", f"{n}번째 질문에 question·source(file)·answer가 필요합니다"
            )
    return list(items)


def load_thresholds(path: Path) -> dict[str, float]:
    """기준값 설정 파일을 읽는다. 모르는 키는 오류로 알린다."""
    data = _load_json(path, "config")
    if not isinstance(data, dict):
        raise RagEvalError("config", "기준값 파일은 객체여야 합니다")
    for key, value in data.items():
        if key not in _RULES or isinstance(value, bool) or not isinstance(value, int | float):
            raise RagEvalError("config", f"알 수 없거나 숫자가 아닌 기준값입니다: {key}")
    return {k: float(v) for k, v in data.items()}


def _rows(range_text: str) -> tuple[int, int] | None:
    m = _RANGE.match(range_text)
    return (int(m.group(1)), int(m.group(2))) if m else None


def matches(source: dict[str, Any], result: dict[str, Any]) -> bool:
    """검색 결과 청크가 정답 출처 위치를 담고 있는가."""
    if result.get("path") != source.get("file"):
        return False
    loc = result.get("location")
    loc = loc if isinstance(loc, dict) else {}
    if "slide" in source:
        return bool(loc.get("slide") == source["slide"])
    if "paragraph" in source:
        first = loc.get("paragraph")
        last = loc.get("paragraph_end", first)
        return (
            isinstance(first, int)
            and isinstance(last, int)
            and first <= source["paragraph"] <= last
        )
    if "row" in source:
        rows = _rows(str(loc.get("range", "")))
        same_sheet = source.get("sheet") in (None, loc.get("sheet"))
        return same_sheet and rows is not None and rows[0] <= source["row"] <= rows[1]
    return True


def _retrieve(question: str, workspace: Path, top_k: int) -> list[dict[str, Any]]:
    if top_k < 1:
        return []
    found = json.loads(runlog.logged(search_docs)(question, str(workspace), top_k))
    if found.get("error"):
        raise RagEvalError("search", str(found["error"]))
    results = found.get("results")
    return [r for r in results if isinstance(r, dict)] if isinstance(results, list) else []


def _answer(question: str, evidence: list[dict[str, Any]]) -> str:
    if not evidence:
        return NOT_FOUND
    prompt = DRAFT_PROMPT.format(
        not_found=NOT_FOUND, question=question, evidence=_evidence_block(evidence), feedback=""
    )
    return llm.complete(prompt).strip()


def _grade(draft: str, evidence: list[dict[str, Any]]) -> tuple[int, int, list[int]]:
    """(근거 없는 문장 수, 판정한 문장 수, 출처로 고른 근거 순번)."""
    texts = [str(r.get("excerpt", "")) for r in evidence]
    sentences = [s for s in split_sentences(draft) if not is_not_found(s)]
    mismatches = check_answer(draft, texts)
    bad = {m.sentence for m in mismatches}
    kept = [s for s in sentences if s not in bad]
    return len(mismatches), len(sentences), supporting_indexes(kept, texts)


@contextlib.contextmanager
def _fake_responses(items: list[dict[str, Any]], with_evidence: list[bool]) -> Iterator[None]:
    """fake LLM이 응답 파일 없이 돌 때, 근거가 있는 질문마다 모범 답을 차례로 돌려주게 한다."""
    if os.environ.get("DOCMILL_LLM") != "fake" or os.environ.get(_RESPONSES_ENV):
        yield
        return
    answers = [str(i["answer"]) for i, found in zip(items, with_evidence, strict=True) if found]
    with tempfile.TemporaryDirectory(prefix="docmill-rag-eval-") as tmp:
        path = Path(tmp) / "responses.json"
        path.write_text(json.dumps(answers, ensure_ascii=False), encoding="utf-8")
        os.environ[_RESPONSES_ENV] = str(path)
        llm._fake_index = 0
        try:
            yield
        finally:
            del os.environ[_RESPONSES_ENV]


def _evaluate(items: list[dict[str, Any]], workspace: Path, top_k: int) -> dict[str, float]:
    hits: list[list[bool]] = []
    evidences: list[list[dict[str, Any]]] = []
    spent: list[float] = []
    for item in items:
        start = time.perf_counter()
        found = _retrieve(str(item["question"]), workspace, top_k)
        spent.append(time.perf_counter() - start)
        evidences.append(found)
        hits.append([matches(item["source"], r) for r in found])
    bad = total = right = 0
    with _fake_responses(items, [bool(e) for e in evidences]):
        for n, item in enumerate(items):
            start = time.perf_counter()
            draft = _answer(str(item["question"]), evidences[n])
            spent[n] += time.perf_counter() - start
            wrong, count, picked = _grade(draft, evidences[n])
            bad, total = bad + wrong, total + count
            right += any(hits[n][i] for i in picked)
    count_q = len(items)
    top = [h[:RECALL_K] for h in hits]
    reciprocal = [next((1 / r for r, ok in enumerate(h, 1) if ok), 0.0) for h in hits]
    return {
        "recall_at_5": sum(any(h) for h in top) / count_q,
        "mrr": sum(reciprocal) / count_q,
        "source_accuracy": right / count_q,
        "ungrounded_ratio": bad / total if total else 0.0,
        "avg_latency_ms": sum(spent) / count_q * 1000,
    }


def run_eval(questions: Path, workspace: Path, config: Path, top_k: int) -> dict[str, Any]:
    """질문 전체를 평가해 지표·기준·통과 여부가 담긴 보고서를 만든다."""
    items = load_questions(questions)
    thresholds = load_thresholds(config)
    if not workspace.is_dir():
        raise RagEvalError("workspace", f"평가용 문서 폴더를 찾을 수 없습니다: {workspace}")
    indexed = json.loads(runlog.logged(index_workspace)(str(workspace)))
    if indexed.get("error"):
        raise RagEvalError("index", str(indexed["error"]))
    try:
        metrics = _evaluate(items, workspace, top_k)
    except llm.LLMError as exc:
        raise RagEvalError("llm", str(exc)) from exc
    rounded = {k: round(v, DIGITS) for k, v in metrics.items()}
    failures = []
    for key in sorted(thresholds):
        name, at_least = _RULES[key]
        value, limit = metrics[name], thresholds[key]
        if (value < limit) if at_least else (value > limit):
            op = "미만" if at_least else "초과"
            failures.append(f"{name} {rounded[name]} {op} (기준 {limit})")
    return {
        "questions": len(items),
        "top_k": top_k,
        **rounded,
        "thresholds": {k: thresholds[k] for k in sorted(thresholds)},
        "passed": not failures,
        "failures": failures,
    }
