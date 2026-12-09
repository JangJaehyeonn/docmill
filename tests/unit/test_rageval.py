"""검색·답변 품질 평가 단위 테스트 (FR-63)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from docmill import rageval
from docmill.cli import app

REPO = Path(__file__).resolve().parents[2]
QUESTIONS = REPO / "evals" / "rag" / "questions.json"
DOCS = REPO / "evals" / "rag" / "docs"
CONFIG = REPO / "evals" / "rag" / "thresholds.json"


@pytest.fixture(autouse=True)
def _hash_fake(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DOCMILL_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("DOCMILL_EMBEDDER", "hash")
    monkeypatch.setenv("DOCMILL_LLM", "fake")
    monkeypatch.delenv("DOCMILL_LLM_FAKE_RESPONSES", raising=False)


def test_default_set_passes_the_gate() -> None:
    report = rageval.run_eval(QUESTIONS, DOCS, CONFIG, 5)
    assert report["passed"], report["failures"]
    assert report["questions"] >= 30
    assert report["recall_at_5"] >= 0.8
    assert report["ungrounded_ratio"] == 0


def test_same_metrics_twice() -> None:
    a = rageval.run_eval(QUESTIONS, DOCS, CONFIG, 5)
    b = rageval.run_eval(QUESTIONS, DOCS, CONFIG, 5)
    for report in (a, b):
        report.pop("avg_latency_ms")
    assert a == b


def test_empty_retrieval_fails() -> None:
    report = rageval.run_eval(QUESTIONS, DOCS, CONFIG, 0)
    assert not report["passed"]
    assert report["recall_at_5"] == 0
    assert any("recall_at_5" in line for line in report["failures"])


def test_thresholds_come_from_config(tmp_path: Path) -> None:
    config = tmp_path / "t.json"
    config.write_text(json.dumps({"mrr_min": 1.01}), encoding="utf-8")
    report = rageval.run_eval(QUESTIONS, DOCS, config, 5)
    assert not report["passed"]
    assert report["failures"] == [f"mrr {report['mrr']} 미만 (기준 1.01)"]


def test_unknown_threshold_key_is_rejected(tmp_path: Path) -> None:
    config = tmp_path / "t.json"
    config.write_text(json.dumps({"nope": 1}), encoding="utf-8")
    with pytest.raises(rageval.RagEvalError) as err:
        rageval.load_thresholds(config)
    assert err.value.step == "config"


def test_question_without_source_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "q.json"
    path.write_text(json.dumps([{"question": "q", "answer": "a"}]), encoding="utf-8")
    with pytest.raises(rageval.RagEvalError) as err:
        rageval.load_questions(path)
    assert err.value.step == "questions"


@pytest.mark.parametrize(
    ("source", "location", "expected"),
    [
        ({"file": "a.docx", "paragraph": 3}, {"paragraph": 0, "paragraph_end": 4}, True),
        ({"file": "a.docx", "paragraph": 5}, {"paragraph": 0, "paragraph_end": 4}, False),
        ({"file": "a.pptx", "slide": 2}, {"slide": 2}, True),
        ({"file": "a.pptx", "slide": 2}, {"slide": 3}, False),
        ({"file": "a.xlsx", "sheet": "S", "row": 12}, {"sheet": "S", "range": "A2:D11"}, False),
        ({"file": "a.xlsx", "sheet": "S", "row": 11}, {"sheet": "S", "range": "A2:D11"}, True),
    ],
)
def test_matches_source_location(
    source: dict[str, Any], location: dict[str, Any], expected: bool
) -> None:
    assert rageval.matches(source, {"path": source["file"], "location": location}) is expected


def test_matches_requires_same_file() -> None:
    assert not rageval.matches(
        {"file": "a.pptx", "slide": 1}, {"path": "b.pptx", "location": {"slide": 1}}
    )


def test_cli_exit_codes() -> None:
    runner = CliRunner()
    ok = runner.invoke(app, ["eval", "rag"])
    assert ok.exit_code == 0, ok.output
    assert json.loads(ok.stdout)["passed"] is True
    bad = runner.invoke(app, ["eval", "rag", "--top-k", "0"])
    assert bad.exit_code == 1
