"""FR-60 공통 LLM 클라이언트 단위 테스트."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from docmill import llm


def test_fake_in_order_and_exhaustion(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    resp = tmp_path / "r.json"
    resp.write_text(json.dumps(["a", "b"]), encoding="utf-8")
    monkeypatch.setenv("DOCMILL_HOME", str(tmp_path))
    monkeypatch.setenv("DOCMILL_LLM", "fake")
    monkeypatch.setenv("DOCMILL_LLM_FAKE_RESPONSES", str(resp))
    monkeypatch.setattr(llm, "_fake_index", 0)
    assert [llm.complete("x"), llm.complete("y")] == ["a", "b"]
    with pytest.raises(llm.LLMError):
        llm.complete("z")


def test_invalid_spec(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DOCMILL_HOME", str(tmp_path))
    monkeypatch.setenv("DOCMILL_LLM", "bogus")
    with pytest.raises(llm.LLMError):
        llm.complete("x")


def test_offline_blocks_external(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DOCMILL_HOME", str(tmp_path))
    monkeypatch.setenv("DOCMILL_LLM", "ollama:m")
    monkeypatch.setenv("DOCMILL_OLLAMA_URL", "http://example.com:11434")
    monkeypatch.setenv("DOCMILL_OFFLINE", "1")
    with pytest.raises(llm.LLMError, match=r"example\.com"):
        llm.complete("x")
