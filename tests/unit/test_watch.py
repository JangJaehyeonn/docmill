"""폴더 감시(FR-50) 단위 테스트."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import patch

from docmill import watch as w


def _fake_run(result: str) -> Any:
    return patch.object(w, "run_recipe", lambda recipe, input, out: result)


def test_same_content_processed_once(tmp_path: Path) -> None:
    (tmp_path / "a.xlsx").write_bytes(b"x")
    (tmp_path / "b.xlsx").write_bytes(b"x")
    (tmp_path / "c.txt").write_bytes(b"y")
    sizes: dict[Path, int] = {}
    seen: set[str] = set()
    with _fake_run('{"path": "p"}'):
        args = ("r", tmp_path, tmp_path / "out", sizes, seen)
        assert w.scan_once(*args, home=tmp_path) == 0  # first pass: size not yet stable
        assert w.scan_once(*args, home=tmp_path) == 1
        assert w.scan_once(*args, home=tmp_path) == 0


def test_preflight_failure_is_logged_without_ok(tmp_path: Path) -> None:
    from docmill import runlog

    f = tmp_path / "a.xlsx"
    f.write_bytes(b"x")
    with _fake_run('{"error": "없는 열: 매출", "step": "preflight"}'):
        assert w.process_file("r", f, tmp_path / "out", tmp_path) is False
    [rec] = runlog.list_recipe_runs("r", home=tmp_path)
    assert rec["status"] == "preflight_failed"
    assert "매출" in rec["result"]


def test_stop_request_ends_batch_before_next_file(tmp_path: Path) -> None:
    for name, data in (("a.xlsx", b"1"), ("b.xlsx", b"2"), ("c.xlsx", b"3")):
        (tmp_path / name).write_bytes(data)
    sizes: dict[Path, int] = {}
    seen: set[str] = set()
    ran: list[str] = []
    stop = {"now": False}

    def run(recipe: str, input: str, out: str) -> str:
        ran.append(Path(input).name)
        stop["now"] = True  # SIGTERM arrives while the first file runs
        return '{"path": "p"}'

    with patch.object(w, "run_recipe", run):
        args = ("r", tmp_path, tmp_path / "out", sizes, seen)
        w.scan_once(*args, home=tmp_path)  # sizes settle
        handled = w.scan_once(*args, home=tmp_path, should_stop=lambda: stop["now"])
    assert ran == ["a.xlsx"] and handled == 1
    assert len(seen) == 1  # b, c are not marked as handled and run next time


def test_watch_returns_after_stop_without_sleeping(tmp_path: Path) -> None:
    calls = {"n": 0}

    def stop() -> bool:
        calls["n"] += 1
        return calls["n"] > 1

    with patch.object(w.time, "sleep", side_effect=AssertionError("slept after stop")):
        w.watch("r", tmp_path, tmp_path / "out", home=tmp_path, should_stop=stop, poll=10)
