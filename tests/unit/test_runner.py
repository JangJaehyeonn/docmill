"""run_recipe 단위 테스트 (FR-10)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from docmill import runner
from docmill.recipes import RecipeError
from docmill.runner import bind_args, run_recipe


def _save(home: Path, name: str, steps: list[dict[str, Any]]) -> None:
    folder = home / "recipes"
    folder.mkdir(parents=True)
    (folder / f"{name}.json").write_text(json.dumps({"name": name, "steps": steps}))


@pytest.fixture(autouse=True)
def _home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DOCMILL_HOME", str(tmp_path))


def test_bind_args_replaces_variables() -> None:
    bound = bind_args({"input": "$input", "n": 1}, {"$input": "a.xlsx"}, "s")
    assert bound == {"input": "a.xlsx", "n": 1}


def test_bind_args_unknown_variable() -> None:
    with pytest.raises(RecipeError):
        bind_args({"input": "$other"}, {"$input": "a"}, "s")


def test_missing_recipe_returns_error() -> None:
    out = json.loads(run_recipe("none", "a.xlsx"))
    assert out["step"] == "recipe" and out["run_id"]


def test_runs_steps_and_copies_output(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    built = tmp_path / "built.pptx"
    built.write_bytes(b"x")
    seen: list[str] = []

    def fake(input: str) -> str:
        seen.append(input)
        return json.dumps({"path": str(built), "summary": "ok"})

    monkeypatch.setitem(runner.RUNNERS, "excel_to_report_ppt", fake)
    _save(tmp_path, "r", [{"tool": "excel_to_report_ppt", "args": {"input": "$input"}}])
    out = json.loads(run_recipe("r", "new.xlsx", str(tmp_path / "out")))
    assert seen == ["new.xlsx"]
    assert out["path"] == str(tmp_path / "out" / "r.pptx")
    assert Path(out["path"]).read_bytes() == b"x"
    assert out["ai_used"] is False


def test_failed_step_stops_with_step_name(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(input: str) -> str:
        return json.dumps({"error": "boom", "step": "columns"})

    monkeypatch.setitem(runner.RUNNERS, "excel_to_report_ppt", fail)
    _save(tmp_path, "r", [{"tool": "excel_to_report_ppt", "args": {"input": "$input"}}])
    out = json.loads(run_recipe("r", "x.xlsx"))
    assert out["error"] == "boom" and out["step"] == "1:excel_to_report_ppt(columns)"


def test_unknown_tool_in_recipe(tmp_path: Path) -> None:
    _save(tmp_path, "r", [{"tool": "rm_rf", "args": {}}])
    assert json.loads(run_recipe("r", "x"))["step"] == "1:rm_rf"


def test_bind_args_step_variable() -> None:
    bound = bind_args({"document": "$step1"}, {"$input": "a", "$step1": "made.pptx"}, "s")
    assert bound == {"document": "made.pptx"}


def test_unknown_variable_error_names_step_and_variable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _save(tmp_path, "r", [{"tool": "verify_numbers", "args": {"source": "$input2"}}])
    out = json.loads(run_recipe("r", "x.xlsx"))
    assert out["step"] == "1:verify_numbers" and "$input2" in out["error"]


def test_saved_report_then_verify_session_replays_with_new_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from docmill.recipes import SessionRecorder, make_save_recipe, recording

    built = tmp_path / "built.pptx"
    built.write_bytes(b"x")

    def excel_to_report_ppt(input: str) -> str:
        return json.dumps({"path": str(built), "summary": "one"})

    def verify_numbers(document: str, source: str) -> str:
        return json.dumps({"summary": "checked"})

    rec = SessionRecorder()
    recording(excel_to_report_ppt, rec)(input="/a.xlsx")
    recording(verify_numbers, rec)(document=str(built), source="/a.xlsx")
    steps = json.loads(make_save_recipe(rec)("r"))["steps"]
    assert steps[1]["args"] == {"document": "$step1", "source": "$input"}

    seen: list[dict[str, str]] = []

    def replay_verify(document: str, source: str) -> str:
        seen.append({"document": document, "source": source})
        return json.dumps({"path": document, "summary": "checked"})

    monkeypatch.setitem(runner.RUNNERS, "excel_to_report_ppt", excel_to_report_ppt)
    monkeypatch.setitem(runner.RUNNERS, "verify_numbers", replay_verify)
    out = json.loads(run_recipe("r", "/b.xlsx"))
    assert seen == [{"document": str(built), "source": "/b.xlsx"}]
    assert out["summary"] == "checked"


def test_deliver_leaves_no_partial_files_and_is_repeatable(tmp_path: Path) -> None:
    source = tmp_path / "s.pptx"
    source.write_bytes(b"abc")
    out_dir = tmp_path / "out"
    for _ in range(3):
        runner._deliver(str(source), str(out_dir), "r")
    assert [p.name for p in out_dir.iterdir()] == ["r.pptx"]


def test_required_columns_only_from_input_report_steps() -> None:
    steps = [
        {
            "tool": "excel_to_report_ppt",
            "args": {"input": "$input", "group_by": "부서", "value": "매출"},
        },
        {
            "tool": "excel_to_report_ppt",
            "args": {"input": "/fixed.xlsx", "group_by": "x", "value": "y"},
        },
        {"tool": "verify_numbers", "args": {"source": "$input"}},
    ]
    assert runner.required_columns(steps) == ["부서", "매출"]


def test_preflight_reports_missing_columns_before_any_step(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(runner, "_read_sheet", lambda source, workdir: [["부서", "금액"]])
    called: list[str] = []

    def fake(**kwargs: str) -> str:
        called.append("x")
        return json.dumps({"path": "p"})

    monkeypatch.setitem(runner.RUNNERS, "excel_to_report_ppt", fake)
    src = tmp_path / "in.xlsx"
    src.write_bytes(b"x")
    args = {"input": "$input", "group_by": "부서", "value": "매출"}
    _save(tmp_path, "r", [{"tool": "excel_to_report_ppt", "args": args}])
    out = json.loads(run_recipe("r", str(src), str(tmp_path / "out")))
    assert out["step"] == "preflight" and "'매출'" in out["error"] and "'부서'" not in out["error"]
    assert called == [] and not (tmp_path / "out").exists()


def test_preflight_applies_column_map_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from docmill.inputschema import map_header, using_column_map

    # Like the real _read_sheet: the active map is already applied to the header it returns.
    monkeypatch.setattr(
        runner, "_read_sheet", lambda source, workdir: map_header([["부서", "금액"], ["영업", 1]])
    )
    src = tmp_path / "in.xlsx"
    src.write_bytes(b"x")
    steps = [
        {
            "tool": "excel_to_report_ppt",
            "args": {"input": "$input", "group_by": "부서", "value": "매출"},
        }
    ]
    with using_column_map({"금액": "매출"}):
        runner.preflight(steps, str(src))  # a valid map must not be rejected


def test_preflight_includes_verify_numbers_columns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(runner, "_read_sheet", lambda source, workdir: [["부서", "매출"]])
    called: list[str] = []

    def fake(**kwargs: str) -> str:
        called.append("x")
        return json.dumps({"path": "p"})

    monkeypatch.setitem(runner.RUNNERS, "excel_to_report_ppt", fake)
    monkeypatch.setitem(runner.RUNNERS, "verify_numbers", fake)
    src = tmp_path / "in.xlsx"
    src.write_bytes(b"x")
    report = {"input": "$input", "group_by": "부서", "value": "매출"}
    check = {"document": "$step1", "source": "$input", "group_by": "부서", "value": "이익"}
    _save(
        tmp_path,
        "r",
        [
            {"tool": "excel_to_report_ppt", "args": report},
            {"tool": "verify_numbers", "args": check},
        ],
    )
    out = json.loads(run_recipe("r", str(src), str(tmp_path / "out")))
    assert out["step"] == "preflight" and "'이익'" in out["error"]
    assert called == [] and not (tmp_path / "out").exists()


def test_check_variables_reports_missing_names() -> None:
    from docmill.runner import MissingVariablesError, check_variables

    steps = [{"tool": "compare_periods", "args": {"current": "$step1", "previous": "$previous"}}]
    with pytest.raises(MissingVariablesError) as info:
        check_variables(steps, {"input"})
    assert info.value.missing == ["previous"]
    check_variables(steps, {"input", "previous"})


def test_sentences_with_dollar_prefix_are_literal() -> None:
    from docmill.runner import bind_args, check_variables

    args = {"sentences": ["$50 up"], "source": "$input"}
    check_variables([{"tool": "make_hwpx_report", "args": args}], {"input"})
    bound = bind_args(args, {"$input": "/w/a.xlsx"}, "1")
    assert bound["sentences"] == ["$50 up"]
    assert bound["source"] == "/w/a.xlsx"


def test_expected_values_with_dollar_prefix_are_literal() -> None:
    from docmill.runner import check_variables

    args = {"expected": ["$VIP", "B"], "sources": ["$input", "$input2"]}
    check_variables([{"tool": "consolidate_workbooks", "args": args}], {"input", "input2"})
    bound = bind_args(
        args, {"$input": "/w/a.xlsx", "$input2": "/w/b.xlsx"}, "1", "consolidate_workbooks"
    )
    assert bound["expected"] == ["$VIP", "B"]
    assert bound["sources"] == ["/w/a.xlsx", "/w/b.xlsx"]


def test_template_is_variable_only_for_hwpx_report() -> None:
    from docmill.runner import MissingVariablesError, check_variables

    hwpx = [{"tool": "make_hwpx_report", "args": {"template": "$input2"}}]
    with pytest.raises(MissingVariablesError):
        check_variables(hwpx, {"input"})
    theme = {"template": "$theme", "input": "$input"}
    check_variables([{"tool": "apply_template", "args": theme}], {"input"})
    bound = bind_args(theme, {"$input": "/w/a.pptx"}, "1", "apply_template")
    assert bound == {"template": "$theme", "input": "/w/a.pptx"}
