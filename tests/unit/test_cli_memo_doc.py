"""`docmill memo-doc` (FR-67 그림판 확인 카드가 부르는 CLI) 단위 테스트."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from docmill.cli import app

runner = CliRunner()


def _fake(calls: list[tuple[str, tuple[Any, ...]]], name: str, result: dict[str, Any]) -> Any:
    def tool(memo: str, structure: Any = None, out_dir: str | None = None) -> str:
        calls.append((name, (memo, structure, out_dir)))
        return json.dumps(result, ensure_ascii=False)

    tool.__name__ = name
    return tool


@pytest.mark.parametrize(("kind", "tool"), [("ppt", "memo_to_ppt"), ("xlsx", "memo_to_xlsx")])
def test_kind_selects_memo_tool_and_prints_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str, tool: str
) -> None:
    monkeypatch.setenv("DOCMILL_HOME", str(tmp_path))
    calls: list[tuple[str, tuple[Any, ...]]] = []
    monkeypatch.setattr(f"docmill.tools.memo.{tool}", _fake(calls, tool, {"path": "/o/a"}))
    result = runner.invoke(app, ["memo-doc", "a.memo.md", "--kind", kind, "--out-dir", "/o"])
    assert result.exit_code == 0
    assert json.loads(result.stdout) == {"path": "/o/a"}
    assert calls == [(tool, ("a.memo.md", None, "/o"))]


def test_tool_error_is_printed_with_exit_code_1(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DOCMILL_HOME", str(tmp_path))
    calls: list[tuple[str, tuple[Any, ...]]] = []
    failing = _fake(calls, "memo_to_ppt", {"error": "없는 숫자", "step": "verify_numbers"})
    monkeypatch.setattr("docmill.tools.memo.memo_to_ppt", failing)
    result = runner.invoke(app, ["memo-doc", "a.md", "--kind", "ppt"])
    assert result.exit_code == 1
    assert json.loads(result.stdout)["step"] == "verify_numbers"
    assert calls == [("memo_to_ppt", ("a.md", None, None))]


def test_unknown_kind_is_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DOCMILL_HOME", str(tmp_path))
    result = runner.invoke(app, ["memo-doc", "a.md", "--kind", "docx"])
    assert result.exit_code == 1
    assert "error" in json.loads(result.stdout)


def test_real_memo_to_ppt_writes_into_out_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DOCMILL_HOME", str(tmp_path))
    memo = tmp_path / "스케치.memo.md"
    memo.write_text("# 그림 메모\n- 매출 1,200 달성\n", encoding="utf-8")
    out = tmp_path / "결과"
    # The engine runs as a child process, so call the CLI in a real process (not CliRunner).
    args = ["-m", "docmill.cli", "memo-doc", str(memo), "--kind", "ppt", "--out-dir", str(out)]
    done = subprocess.run([sys.executable, *args], capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stdout + done.stderr
    made = Path(json.loads(done.stdout)["path"])
    assert made.parent == out and made.suffix == ".pptx" and made.exists()
