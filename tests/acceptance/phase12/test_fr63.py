"""FR-63 검색·답변 품질 평가 세트 인수 테스트 (초안).

필요한 샘플: `evals/rag/` (이 요구사항이 만든다).
가정 (구현 방법이 정해지면 맞춰 고친다):
- 질문 파일 `evals/rag/questions.json`(배열). 항목마다 `question`, `source`(정답 출처 위치: 파일·위치), `answer`(모범 답).
- `docmill eval rag`는 지표 JSON(recall_at_5, mrr, source_accuracy, ungrounded_ratio, avg_latency_ms)을 stdout에 낸다.
  평균 지연은 실행마다 달라지므로 같은지 비교할 때 뺀다.
- `--top-k 0` 옵션으로 검색 결과를 비울 수 있다 (기준 미달 확인용).
"""

# ruff: noqa: E501

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[3]
QUESTIONS = REPO / "evals" / "rag" / "questions.json"


def _eval(tmp_path: Path, name: str, *extra: str) -> subprocess.CompletedProcess[str]:
    home = tmp_path / name
    home.mkdir()
    env = {
        **os.environ,
        "DOCMILL_HOME": str(home),
        "DOCMILL_EMBEDDER": "hash",
        "DOCMILL_LLM": "fake",
    }
    return subprocess.run(
        [sys.executable, "-m", "docmill.cli", "eval", "rag", *extra],
        env=env,
        capture_output=True,
        text=True,
        timeout=600,
        cwd=REPO,
    )


def _metrics(proc: subprocess.CompletedProcess[str]) -> dict[str, Any]:
    assert proc.stdout.strip(), proc.stderr
    data = dict(json.loads(proc.stdout[proc.stdout.index("{") :]))
    data.pop("avg_latency_ms", None)
    return data


@pytest.mark.fr("FR-63")
def test_at_least_30_questions_each_with_source_location() -> None:
    items = json.loads(QUESTIONS.read_text(encoding="utf-8"))
    assert len(items) >= 30
    for it in items:
        assert str(it["question"]).strip(), it
        assert it["source"], it
        assert str(it["answer"]).strip(), it


@pytest.mark.fr("FR-63")
def test_two_runs_give_same_metrics(tmp_path: Path) -> None:
    a, b = _metrics(_eval(tmp_path, "h1")), _metrics(_eval(tmp_path, "h2"))
    assert a == b
    assert {"recall_at_5", "mrr", "source_accuracy", "ungrounded_ratio"} <= set(a)


@pytest.mark.fr("FR-63")
def test_empty_retrieval_fails_the_gate(tmp_path: Path) -> None:
    proc = _eval(tmp_path, "h3", "--top-k", "0")
    assert proc.returncode != 0, proc.stdout
