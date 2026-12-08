"""FR-60 로컬 LLM 연결 (외부 전송 없음) 인수 테스트 (초안).

필요한 샘플: 없음.
가정 (구현 방법이 정해지면 맞춰 고친다):
- 공통 클라이언트: `docmill.llm.complete(prompt: str) -> str` (환경 변수에서 모델을 고른다). 실패는 `docmill.llm.LLMError`.
- fake 응답 파일: `DOCMILL_LLM_FAKE_RESPONSES`가 가리키는 JSON 배열(문자열 목록)을 순서대로 돌려준다.
- 호출 기록은 DOCMILL_HOME 아래 SQLite 로그(*.db)에 남고, 한 줄에 모델 이름·토큰 수·지연 시간이 들어간다.
- 환경 변수를 격리하려고 자식 프로세스(python -c)에서 클라이언트를 부른다.
"""

# ruff: noqa: E501

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest


def _run(home: Path, code: str, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    home.mkdir(parents=True, exist_ok=True)
    return subprocess.run(
        [sys.executable, "-c", textwrap.dedent(code)],
        env={**os.environ, "DOCMILL_HOME": str(home), **env},
        capture_output=True,
        text=True,
        timeout=120,
        cwd=home,
    )


def log_lines(home: Path) -> list[str]:
    """SQLite 로그의 모든 표를 한 줄씩 글로 만든다 (표 구조에 기대지 않고 내용만 본다)."""
    lines: list[str] = []
    for db in sorted(home.rglob("*.db")):
        con = sqlite3.connect(db)
        try:
            tables = con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            for (table,) in tables:
                for row in con.execute(f'SELECT * FROM "{table}"').fetchall():
                    lines.append(" ".join(str(x) for x in row))
        except sqlite3.DatabaseError:
            pass
        finally:
            con.close()
    return lines


def _fake_env(tmp_path: Path, responses: list[str]) -> dict[str, str]:
    resp = tmp_path / "resp.json"
    resp.write_text(json.dumps(responses, ensure_ascii=False), encoding="utf-8")
    return {"DOCMILL_LLM": "fake", "DOCMILL_LLM_FAKE_RESPONSES": str(resp)}


@pytest.mark.fr("FR-60")
def test_fake_returns_responses_in_order(tmp_path: Path) -> None:
    proc = _run(
        tmp_path / "home",
        """
        from docmill import llm
        print(llm.complete("a"))
        print(llm.complete("b"))
        """,
        _fake_env(tmp_path, ["첫째응답", "둘째응답"]),
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.split() == ["첫째응답", "둘째응답"]


@pytest.mark.fr("FR-60")
def test_ollama_down_reports_address_without_crashing(tmp_path: Path) -> None:
    url = "http://127.0.0.1:9"  # 아무도 듣지 않는 포트
    proc = _run(
        tmp_path / "home",
        """
        from docmill import llm
        try:
            llm.complete("안녕")
        except llm.LLMError as e:
            print("ERR", e)
        print("ALIVE")
        """,
        {"DOCMILL_LLM": "ollama:test-model", "DOCMILL_OLLAMA_URL": url},
    )
    assert proc.returncode == 0, proc.stderr
    assert "ALIVE" in proc.stdout
    assert url in proc.stdout, proc.stdout


@pytest.mark.fr("FR-60")
def test_offline_blocks_external_address_and_logs_it(tmp_path: Path) -> None:
    home = tmp_path / "home"
    proc = _run(
        home,
        """
        from docmill import llm
        try:
            llm.complete("안녕")
        except llm.LLMError as e:
            print("BLOCKED", e)
        """,
        {
            "DOCMILL_LLM": "ollama:test-model",
            "DOCMILL_OLLAMA_URL": "http://example.com:11434",
            "DOCMILL_OFFLINE": "1",
        },
    )
    assert proc.returncode == 0, proc.stderr
    assert "BLOCKED" in proc.stdout
    assert any("example.com" in ln for ln in log_lines(home)), log_lines(home)


@pytest.mark.fr("FR-60")
def test_each_call_leaves_one_log_line_with_model_tokens_latency(tmp_path: Path) -> None:
    home = tmp_path / "home"
    proc = _run(
        home,
        """
        from docmill import llm
        llm.complete("a")
        llm.complete("b")
        """,
        _fake_env(tmp_path, ["하나", "둘"]),
    )
    assert proc.returncode == 0, proc.stderr
    lines = [ln for ln in log_lines(home) if "fake" in ln]
    assert len(lines) == 2, lines
    assert all(sum(ch.isdigit() for ch in ln) >= 3 for ln in lines), lines  # 토큰 수·지연 시간 숫자
