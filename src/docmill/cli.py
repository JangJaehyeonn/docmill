"""docmill 명령줄 도구.

현재는 뼈대만 있다. 각 명령의 실제 동작은 GitHub 이슈(FR-xx)에서 구현한다.
"""

from __future__ import annotations

import re
from typing import Any

import typer

from docmill import __version__
from docmill.recipes import RecipeError, delete_recipe, list_recipes, rename_recipe, show_recipe

app = typer.Typer(
    name="docmill",
    help="엑셀·PPT·워드 작업을 레시피로 저장하고 AI 없이 반복 실행합니다.",
    no_args_is_help=True,
    add_completion=False,
)


@app.command()
def version() -> None:
    """설치된 docmill 버전을 출력합니다."""
    typer.echo(__version__)


@app.command()
def mcp(
    http: bool = typer.Option(False, "--http", help="stdio 대신 HTTP MCP 서버로 실행합니다."),
    host: str = typer.Option("127.0.0.1", "--host", help="HTTP 모드에서 바인딩할 주소"),
    port: int = typer.Option(8000, "--port", help="HTTP 모드에서 열 포트"),
) -> None:
    """AI 앱에 연결할 MCP 서버를 실행합니다 (기본 stdio, --http면 원격 HTTP). FR-01, FR-19.

    HTTP 모드는 DOCMILL_HTTP_TOKEN이 있으면 Bearer 토큰을 요구하고, 없으면 127.0.0.1에만
    바인딩합니다. /healthz로 엔진 준비 상태를 알려줍니다. FR-24.
    """
    from docmill.server import build_server

    server = build_server()
    if http:
        from docmill.remote import serve_http

        serve_http(server, host, port)
    else:
        server.run()


@app.command()
def suggest(path: str = typer.Argument(..., help="제안을 받을 문서 경로")) -> None:
    """열린 문서로 할 수 있는 작업 제안을 JSON으로 출력합니다 (studio가 쓴다). FR-30."""
    from docmill.tools.suggest import suggest_actions

    typer.echo(suggest_actions(path))


_LIMIT_FLAG = "--strict-mcp-config"
_LIMIT_LISTS = ("--disallowedTools", "--allowedTools")
_TOOL_RULE = re.compile(r"^(mcp__[\w*]*|[A-Z]\w*)(\(.*\))?$")


def split_limit_args(tokens: list[str]) -> tuple[str, dict[str, list[str]]]:
    """studio 쓰기 제한 인자를 질문과 나눈다. 돌려주는 값은 (질문, 옵션별 값 목록)이다.

    `--disallowedTools`·`--allowedTools`는 Claude Code처럼 뒤따르는 도구 규칙(`Bash`, `mcp__*`,
    `Edit(//경로)`)을 여러 개 받는다. 모르는 옵션은 사용법 오류로 알린다.
    """
    limits: dict[str, list[str]] = {_LIMIT_FLAG: [], **{k: [] for k in _LIMIT_LISTS}}
    words: list[str] = []
    current: str | None = None
    for token in tokens:
        if token == _LIMIT_FLAG:
            limits[_LIMIT_FLAG].append("true")
            current = None
        elif token in _LIMIT_LISTS:
            current = token
        elif token.startswith("--"):
            raise typer.BadParameter(f"알 수 없는 옵션입니다: {token}")
        elif current and _TOOL_RULE.match(token):
            limits[current].append(token)
        else:
            current = None
            words.append(token)
    return " ".join(words), limits


_AGENT_ARGS = typer.Argument(
    None, help="질문 (없으면 표준 입력에서 읽는다). studio 쓰기 제한 인자도 함께 받는다."
)


@app.command(
    "agent",
    context_settings={"ignore_unknown_options": True},
)
def agent_command(
    args: list[str] | None = _AGENT_ARGS,
    workspace: str = typer.Option(
        "", "--workspace", help="작업 폴더 (없으면 DOCMILL_STUDIO_WORKSPACE·현재 폴더)"
    ),
) -> None:
    """질문에 작업 폴더 문서를 근거로 답하고 stream-json으로 출력합니다. FR-61.

    studio 채팅에 `DOCMILL_STUDIO_AGENT_CMD="docmill agent"`로 붙여 쓴다.
    그림 세션에서 studio가 붙이는 쓰기 제한 인자(`--strict-mcp-config`, `--disallowedTools ...`,
    `--allowedTools ...`)도 받는다.
    제한이 있으면 문서 작성 도구를 건너뛰고 읽기 질문에만 답한다 (FR-68).
    """
    import sys

    from docmill.agent import json_line, run_agent

    tokens = list(args or [])
    tail: list[str] = []
    if "--" in sys.argv[1:]:  # Click은 `--`를 지우므로 argv에서 경계를 찾는다
        rest = sys.argv[sys.argv.index("--") + 1 :]
        if rest and tokens[-len(rest) :] == rest:
            tail, tokens = rest, tokens[: len(tokens) - len(rest)]
    question, limits = split_limit_args(tokens)
    question = " ".join([w for w in (question, *tail) if w])
    for stream in (sys.stdin, sys.stdout):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")

    def emit(event: dict[str, Any]) -> None:
        sys.stdout.write(json_line(event) + "\n")
        sys.stdout.flush()

    prompt = question or sys.stdin.read()
    run_agent(prompt, emit, workspace or None, restricted=any(limits.values()))


@app.command("similar")
def similar_command(
    workspace: str = typer.Argument(..., help="작업 폴더"),
    query: str = typer.Argument(..., help="시작할 작업 이름"),
) -> None:
    """작업 폴더에서 비슷한 예전 문서를 JSON으로 출력합니다 (studio가 쓴다). FR-48."""
    from docmill.tools.similar import find_similar_documents

    typer.echo(find_similar_documents(workspace, query))


@app.command("preflight")
def preflight_command(
    path: str = typer.Argument(..., help="점검할 문서 경로"),
    workspace: str = typer.Option("", help="설정 파일(.docmill/settings.json)이 있는 작업 폴더"),
) -> None:
    """문서를 보내기 전 안전 점검 결과를 JSON으로 출력합니다 (studio가 쓴다). FR-34."""
    from docmill.runlog import logged
    from docmill.tools.preflight import preflight

    typer.echo(logged(preflight, ai_used=False)(path, workspace=workspace or None))


@app.command("export-doc")
def export_doc_command(
    path: str = typer.Argument(..., help="내보낼 문서 경로"),
    kind: str = typer.Option(..., "--kind", help="mail(메일 초안 .eml) 또는 folder(폴더에 저장)"),
    folder: str = typer.Option("", "--folder", help="저장할 폴더 (작업 폴더 안의 상대 경로)"),
    workspace: str = typer.Option("", "--workspace", help="작업 폴더"),
) -> None:
    """문서를 폴더에 저장하거나 메일 초안(.eml)으로 만들고 결과를 JSON으로 출력합니다. FR-46."""
    from docmill.runlog import logged
    from docmill.tools.export import export_document

    out = logged(export_document, ai_used=False)(path, kind, folder, "", workspace or None)
    typer.echo(out)


@app.command("trash")
def trash_command(
    path: str = typer.Argument(..., help="휴지통으로 옮길 파일 경로"),
    workspace: str = typer.Option(..., "--workspace", help="작업 폴더"),
) -> None:
    """파일을 지우지 않고 `<작업 폴더>/.docmill/trash/`로 옮깁니다 (studio가 쓴다). FR-51."""
    from docmill.runlog import logged
    from docmill.tools.trash import TrashError, trash_file

    try:
        typer.echo(logged(trash_file, ai_used=False)(path, workspace))
    except TrashError as exc:
        typer.echo(f"실패: {exc}", err=True)
        raise typer.Exit(code=1) from exc


@app.command("restore")
def restore_command(
    path: str = typer.Argument(..., help="되돌릴 휴지통 파일 경로"),
    workspace: str = typer.Option(..., "--workspace", help="작업 폴더"),
) -> None:
    """휴지통 파일을 원래 위치로 되돌립니다 (studio가 쓴다). FR-51."""
    from docmill.runlog import logged
    from docmill.tools.trash import TrashError, restore_file

    try:
        typer.echo(logged(restore_file, ai_used=False)(path, workspace))
    except TrashError as exc:
        typer.echo(f"실패: {exc}", err=True)
        raise typer.Exit(code=1) from exc


@app.command("refresh-links")
def refresh_links_command(
    path: str = typer.Argument(..., help="새 숫자로 고칠 문서 경로"),
    workspace: str | None = typer.Option(
        None, "--workspace", help="이 폴더 안의 문서·출처 파일·원본만 읽습니다 (studio가 쓴다)."
    ),
) -> None:
    """연결된 원본 엑셀의 최신 값으로 문서 숫자를 고치고 결과를 JSON으로 출력합니다. FR-37."""
    from docmill.runlog import logged
    from docmill.tools.refresh import refresh_links_within

    def refresh_links(document: str) -> str:
        return refresh_links_within(document, workspace)

    typer.echo(logged(refresh_links, ai_used=False)(path))


@app.command("insert-range")
def insert_range_command(
    document: str = typer.Argument(..., help="표를 넣을 pptx 문서 경로"),
    source: str = typer.Argument(..., help="원본 xlsx 경로"),
    cell_range: str = typer.Argument(..., help="넣을 셀 범위 (예: A1:C16)"),
    sheet: str = typer.Option("", "--sheet", help="범위를 읽을 시트 이름 (비우면 첫 시트)"),
    receipt: str = typer.Option(
        "", "--receipt", help="발행을 마치면 완료 표시를 쓸 파일 (studio가 응답을 잃었을 때 쓴다)"
    ),
) -> None:
    """엑셀 셀 범위를 pptx에 표로 넣고 숫자 출처를 기록해 결과를 JSON으로 출력합니다. FR-44."""
    import functools
    import json

    from docmill.runlog import logged
    from docmill.tools.dropin import insert_range, insert_range_with_receipt

    class _Failed(Exception):
        """도구가 오류 JSON을 돌려줬음을 실행 로그에 `error`로 남기기 위한 예외."""

    @functools.wraps(insert_range)
    def failing_on_error(document: str, source: str, cell_range: str, sheet: str) -> str:
        result = insert_range_with_receipt(
            document, source, cell_range, sheet or None, receipt or None
        )
        if "error" in json.loads(result):
            raise _Failed(result)
        return result

    try:
        typer.echo(logged(failing_on_error, ai_used=False)(document, source, cell_range, sheet))
    except _Failed as failed:
        typer.echo(str(failed))  # studio reads the error JSON from stdout


@app.command("recover-insert")
def recover_insert_command(
    document: str = typer.Argument(..., help="끊긴 삽입을 되돌릴 pptx 문서 경로"),
    receipt: str = typer.Option(
        "",
        "--receipt",
        help="응답을 잃은 insert-range에 넘긴 완료 표시 경로 (그 호출의 결과인지 확인)",
    ),
) -> None:
    """끊긴 범위 넣기(문서만 바뀌고 출처는 옛것)를 되돌리고 결과를 JSON으로 출력합니다. FR-44."""
    import functools
    import json

    from docmill.runlog import logged
    from docmill.tools.dropin import recover_insert

    class _Failed(Exception):
        """도구가 오류 JSON을 돌려줬음을 실행 로그에 `error`로 남기기 위한 예외."""

    @functools.wraps(recover_insert)
    def failing_on_error(document: str) -> str:
        result = recover_insert(document, receipt or None)
        if "error" in json.loads(result):
            raise _Failed(result)
        return result

    try:
        typer.echo(logged(failing_on_error, ai_used=False)(document))
    except _Failed as failed:
        typer.echo(str(failed))  # studio reads the error JSON from stdout


@app.command("memo-doc")
def memo_doc_command(
    memo: str = typer.Argument(..., help="문서로 옮길 메모 파일(.md·.txt) 경로"),
    kind: str = typer.Option(..., "--kind", help="ppt(pptx) 또는 xlsx"),
    out_dir: str = typer.Option("", "--out-dir", help="결과를 저장할 폴더 (비우면 기본 출력 폴더)"),
) -> None:
    """메모로 pptx·xlsx를 만들고 결과를 JSON으로 출력합니다 (studio 그림판 확인 카드가 쓴다). FR-67.

    memo_to_ppt·memo_to_xlsx(FR-66) 도구를 그대로 부르며, 실패하면 error와 step이 담긴 JSON을
    출력하고 종료 코드 1로 끝냅니다.
    """
    import json

    from docmill.runlog import logged
    from docmill.tools.memo import memo_to_ppt, memo_to_xlsx

    if kind == "ppt":
        out = logged(memo_to_ppt, ai_used=False)(memo, None, out_dir or None)
    elif kind == "xlsx":
        out = logged(memo_to_xlsx, ai_used=False)(memo, None, out_dir or None)
    else:
        typer.echo(json.dumps({"error": f"알 수 없는 종류: {kind} (ppt·xlsx)"}, ensure_ascii=False))
        raise typer.Exit(code=1)
    typer.echo(out)
    if "error" in json.loads(out):
        raise typer.Exit(code=1)


@app.command("mask-doc")
def mask_doc_command() -> None:
    """stdin의 JSON 요청(문서 경로·메시지·이름·대응표)을 가려 JSON으로 출력합니다. FR-39."""
    import json
    import sys

    from docmill.tools.mask import mask_documents

    request = json.loads(sys.stdin.read() or "{}")
    typer.echo(json.dumps(mask_documents(request), ensure_ascii=False))


@app.command("unmask-doc")
def unmask_doc_command(path: str = typer.Argument(..., help="자리표를 되돌릴 문서 경로")) -> None:
    """stdin의 대응표(JSON)로 문서 안의 자리표를 원래 값으로 되돌립니다 (studio가 쓴다). FR-39."""
    import json
    import sys
    from pathlib import Path

    from docmill.tools.mask import unmask_document

    table = json.loads(sys.stdin.read() or "{}")
    typer.echo(json.dumps({"restored": unmask_document(Path(path), table)}))


@app.command()
def setup() -> None:
    """고정된 버전의 엔진(GridCraft·DeckCraft·WordCraft)을 설치하고 버전을 출력합니다. FR-04."""
    from docmill.engines.install import ENGINES, EngineInstallError, ensure_installed

    failed = False
    for spec in ENGINES:
        try:
            version, downloaded = ensure_installed(spec)
        except (EngineInstallError, OSError) as exc:
            typer.echo(f"실패({spec.display}): {exc}", err=True)
            failed = True
            continue
        note = "설치함" if downloaded else "이미 설치됨"
        typer.echo(f"{spec.display}: {version} ({note})")
    if failed:
        raise typer.Exit(code=1)


_MAP_OPTION = typer.Option(
    None, "--map", help="바뀐 열 이름을 원래 열로 대응합니다 (새 열=원래 열, 여러 번 가능)"
)

_SET_OPTION = typer.Option(None, "--set", help="추가 변수 값 (이름=경로, 여러 번 가능)")


@app.command()
def run(
    recipe: str = typer.Argument(..., help="실행할 레시피 이름"),
    input_path: str = typer.Option(..., "--input", help="레시피에 넣을 입력 파일 경로"),
    out: str | None = typer.Option(None, "--out", help="결과를 저장할 폴더"),
    column_map: list[str] | None = _MAP_OPTION,
    variables: list[str] | None = _SET_OPTION,
) -> None:
    """레시피를 AI 없이 실행합니다. 성공하면 결과 파일 경로를 출력하고 종료 코드 0을 돌려줍니다.

    입력 열 구조가 레시피와 다르면 결과 파일을 쓰지 않고 열 매핑 제안을 JSON으로 출력합니다. FR-22.
    """
    import json

    from docmill.inputschema import SchemaError, parse_column_map, using_column_map
    from docmill.runlog import logged
    from docmill.runner import run_recipe
    from docmill.webhook import send_summary

    try:
        mapping = parse_column_map(column_map or [])
    except SchemaError as exc:
        typer.echo(f"실패(map): {exc}", err=True)
        raise typer.Exit(code=2) from exc
    extra: dict[str, str] = {}
    for item in variables or []:
        name, sep, path = item.partition("=")
        if not sep or not name.strip() or not path:
            typer.echo(f"실패(set): 이름=경로 형식이어야 한다: {item!r}", err=True)
            raise typer.Exit(code=2)
        extra[name.strip()] = path
    with using_column_map(mapping):
        run = logged(run_recipe, ai_used=False)
        result = json.loads(run(recipe, input_path, out, extra or None))
    ok = "error" not in result
    summary = {"recipe": recipe, "status": "success" if ok else "failure"}
    summary.update({"path": result["path"]} if ok else {"error": str(result["error"])})
    send_summary(summary)
    if not ok:
        if "suggestions" in result:
            keys = ("error", "step", "missing", "suggestions")
            typer.echo(json.dumps({k: result[k] for k in keys}, ensure_ascii=False, indent=2))
        typer.echo(f"실패({result.get('step', 'unexpected')}): {result['error']}", err=True)
        raise typer.Exit(code=1)
    typer.echo(result["path"])


@app.command("watch")
def watch_cmd(
    recipe: str = typer.Argument(..., help="자동 실행할 레시피 이름"),
    watch_dir: str = typer.Option(..., "--dir", help="감시할 폴더"),
    out: str = typer.Option(..., "--out", help="결과를 저장할 폴더"),
    ext: str = typer.Option(".xlsx", "--ext", help="처리할 파일 확장자"),
) -> None:
    """감시 폴더에 새 파일이 들어오면 레시피를 자동 실행합니다. 종료하려면 Ctrl+C. FR-50."""
    import contextlib
    import signal
    from pathlib import Path

    from docmill.watch import watch

    folder = Path(watch_dir)
    folder.mkdir(parents=True, exist_ok=True)
    typer.echo(f"감시 시작: {folder}", err=True)
    stop = False

    def _request_stop(_signum: int, _frame: object) -> None:
        nonlocal stop
        stop = True  # let the in-flight run finish and be logged before exiting

    signal.signal(signal.SIGTERM, _request_stop)
    with contextlib.suppress(KeyboardInterrupt):
        watch(recipe, folder, Path(out), ext=ext.lower(), should_stop=lambda: stop)


recipes_app = typer.Typer(help="저장된 레시피를 관리합니다.", invoke_without_command=True)
app.add_typer(recipes_app, name="recipes")


@recipes_app.callback()
def recipes(ctx: typer.Context) -> None:
    """저장된 레시피 목록을 보여줍니다. FR-13."""
    if ctx.invoked_subcommand is None:
        for name in list_recipes():
            typer.echo(name)


def _fail(exc: RecipeError) -> typer.Exit:
    typer.echo(f"실패({exc.step}): {exc.message}", err=True)
    return typer.Exit(code=1)


@recipes_app.command("rename")
def recipes_rename(
    old: str = typer.Argument(..., help="기존 레시피 이름"),
    new: str = typer.Argument(..., help="새 이름"),
) -> None:
    """레시피 이름을 바꿉니다."""
    try:
        typer.echo(f"이름 변경: {old} -> {rename_recipe(old, new)}")
    except RecipeError as exc:
        raise _fail(exc) from exc


@recipes_app.command("show")
def recipes_show(
    name: str = typer.Argument(..., help="볼 레시피 이름"),
    as_json: bool = typer.Option(False, "--json", help="레시피 내용을 JSON 그대로 출력합니다"),
) -> None:
    """레시피의 단계와 저장된 입력 구조(시트·열 이름·열 형식)를 보여줍니다. FR-22."""
    import json

    try:
        data = show_recipe(name)
    except RecipeError as exc:
        raise _fail(exc) from exc
    if as_json:
        typer.echo(json.dumps(data, ensure_ascii=False, indent=2))
        return
    typer.echo(f"레시피: {data.get('name', name)}")
    for number, step in enumerate(data.get("steps", []), start=1):
        typer.echo(
            f"{number}. {step.get('tool')} {json.dumps(step.get('args', {}), ensure_ascii=False)}"
        )
    schema = data.get("input_schema")
    if isinstance(schema, dict):
        typer.echo(f"시트: {', '.join(schema.get('sheets', []))}")
        types = schema.get("column_types", {})
        columns = [f"{c}({types.get(c, '?')})" for c in schema.get("columns", [])]
        typer.echo(f"열: {', '.join(columns)}")


@recipes_app.command("suggest")
def recipes_suggest(
    accept_name: str | None = typer.Option(
        None, "--accept", help="제안을 수락해 이 이름의 레시피로 저장합니다"
    ),
    pick: int = typer.Option(1, "--pick", help="수락할 제안 번호(1부터)"),
) -> None:
    """같은 순서로 3번 이상 반복한 작업을 레시피로 저장하자고 제안합니다. FR-49."""
    import json

    from docmill.learn import accept, suggest

    if accept_name is None:
        found = [s.to_dict() for s in suggest()]
        typer.echo(json.dumps({"suggestions": found}, ensure_ascii=False, indent=2))
        return
    try:
        saved = accept(accept_name, pick)
    except RecipeError as exc:
        raise _fail(exc) from exc
    typer.echo(json.dumps(saved, ensure_ascii=False, indent=2))


@recipes_app.command("delete")
def recipes_delete(name: str = typer.Argument(..., help="삭제할 레시피 이름")) -> None:
    """레시피를 삭제합니다."""
    try:
        delete_recipe(name)
    except RecipeError as exc:
        raise _fail(exc) from exc
    typer.echo(f"삭제: {name}")


def _verdict(record: dict[str, Any]) -> str:
    """로그 한 건의 검증 결과를 '통과' 또는 '실패: 원인'으로 바꾼다."""
    import json
    import re

    text = str(record["result"])
    error: str | None = None
    if record["status"] != "ok":
        error = text
    else:
        try:
            data = json.loads(text)
            error = str(data["error"]) if isinstance(data, dict) and "error" in data else None
        except ValueError:  # result was clipped; look for the error text directly
            found = re.search(r'"error": "([^"]*)', text)
            error = found.group(1) if found else None
    return "통과" if error is None else f"실패: {error}"


@app.command()
def history(recipe: str = typer.Argument(..., help="기록을 볼 레시피 이름")) -> None:
    """레시피 실행 기록을 시간·소요 시간·AI 사용 여부·검증 결과 표로 보여줍니다. FR-17."""
    from docmill.runlog import list_recipe_runs

    records = list_recipe_runs(recipe)
    if not records:
        typer.echo(f"실행 기록이 없습니다: {recipe}")
        return
    rows = [("시간", "소요(초)", "AI", "검증")]
    for rec in records:
        ai = "사용" if rec["ai_used"] else "사용 안 함"
        seconds = f"{int(rec['duration_ms']) / 1000:.2f}"
        rows.append((str(rec["started_at"]), seconds, ai, _verdict(rec)))
    for row in rows:
        typer.echo(" | ".join(row))


_EVAL_MODELS = ("claude-code", "fake")
_COMPARE_OPTION = typer.Option(
    None, "--compare", help="두 JSON 보고서(이전, 새)의 도구별 정확도 변화를 출력합니다"
)


eval_app = typer.Typer(help="평가를 돌립니다.", invoke_without_command=True)
app.add_typer(eval_app, name="eval")


@eval_app.callback()
def eval_tools(
    ctx: typer.Context,
    model: str = typer.Option("claude-code", "--model", help="평가할 모델 (claude-code 또는 fake)"),
    date: str | None = typer.Option(None, "--date", help="보고서 날짜 (YYYY-MM-DD)"),
    scenarios: str = typer.Option("evals/scenarios", "--scenarios", help="시나리오 폴더"),
    out_dir: str = typer.Option("evals/reports", "--out-dir", help="보고서를 저장할 폴더"),
    responses: str | None = typer.Option(
        None, "--responses", help="fake 모델의 시나리오별 응답 JSON"
    ),
    compare: tuple[str, str] | None = _COMPARE_OPTION,
) -> None:
    """도구 선택·인자 정확도를 평가해 보고서를 남기거나, 두 보고서를 비교합니다. FR-23.

    실제 모델은 Claude Code CLI(구독 인증)로만 호출하며 Anthropic API 키는 쓰지 않습니다.
    """
    from pathlib import Path

    from docmill import evals

    if ctx.invoked_subcommand is not None:
        return
    try:
        if compare is not None:
            before, after = (evals.load_report(Path(p)) for p in compare)
            for line in evals.compare_lines(before, after):
                typer.echo(line)
            return
        if date is None:
            raise evals.EvalError("date", "--date YYYY-MM-DD 로 보고서 날짜를 주세요")
        evals.check_date(date)
        if model not in _EVAL_MODELS:
            raise evals.EvalError("model", f"지원하지 않는 모델입니다: {model}")
        if model == "fake":
            if responses is None:
                raise evals.EvalError("responses", "fake 모델은 --responses 가 필요합니다")
            chosen = evals.fake_model(Path(responses))
        else:
            chosen = evals.claude_code_model()
        report = evals.evaluate(evals.load_scenarios(Path(scenarios)), chosen, model, date)
        for path in evals.write_report(report, Path(out_dir)):
            typer.echo(str(path))
    except evals.EvalError as exc:
        typer.echo(f"실패({exc.step}): {exc.message}", err=True)
        raise typer.Exit(code=1) from exc


@eval_app.command("rag")
def eval_rag(
    questions: str = typer.Option("evals/rag/questions.json", "--questions", help="질문 파일"),
    workspace: str = typer.Option("evals/rag/docs", "--workspace", help="평가용 문서 폴더"),
    config: str = typer.Option("evals/rag/thresholds.json", "--config", help="기준값 설정 파일"),
    top_k: int = typer.Option(5, "--top-k", help="질문마다 가져올 근거 수 (0이면 검색을 비운다)"),
) -> None:
    """검색·답변 품질을 지표 JSON으로 내고, 기준에 못 미치면 종료 코드 1을 냅니다. FR-63."""
    import json
    from pathlib import Path

    from docmill import rageval

    try:
        report = rageval.run_eval(Path(questions), Path(workspace), Path(config), top_k)
    except rageval.RagEvalError as exc:
        typer.echo(f"실패({exc.step}): {exc.message}", err=True)
        raise typer.Exit(code=1) from exc
    typer.echo(json.dumps(report, ensure_ascii=False, indent=2))
    if not report["passed"]:
        for line in report["failures"]:
            typer.echo(f"기준 미달: {line}", err=True)
        raise typer.Exit(code=1)


bundle_app = typer.Typer(
    help="인터넷이 막힌 서버용 설치 번들을 만들고 풉니다.", no_args_is_help=True
)
app.add_typer(bundle_app, name="bundle")


_MODEL_OPTION = typer.Option(
    None, "--model", help="묶을 Ollama 모델 (여러 번 지정 가능, 기본 bge-m3·qwen2.5:7b)"
)


@bundle_app.command("export")
def bundle_export(
    out: str = typer.Option("docmill-bundle", "--out", help="번들을 만들 폴더"),
    model: list[str] | None = _MODEL_OPTION,
    image: str = typer.Option(
        "", "--image", help="묶을 docmill 이미지 (기본 docmill-onprem:local)"
    ),
    dry_run: bool = typer.Option(False, "--dry-run", help="받지 않고 목록과 다이제스트만 출력"),
) -> None:
    """필요한 이미지와 모델을 다이제스트와 함께 한 폴더로 묶습니다. FR-62."""
    from pathlib import Path

    from docmill import bundle

    models = tuple(model or ()) or bundle.DEFAULT_MODELS
    try:
        if dry_run:
            typer.echo(bundle.format_plan(bundle.plan(models, docmill_image=image or None)))
            return
        data = bundle.export_bundle(Path(out), models, image or None)
    except bundle.BundleError as exc:
        typer.echo(f"실패: {exc}", err=True)
        raise typer.Exit(1) from exc
    typer.echo(bundle.format_plan(data))
    typer.echo(f"번들을 만들었습니다: {out}")


@bundle_app.command("import")
def bundle_import(
    src: str = typer.Argument(..., help="export로 만든 번들 폴더"),
    models_dir: str = typer.Option("", "--models-dir", help="Ollama 모델을 복사할 폴더"),
) -> None:
    """번들의 파일 해시를 확인하고 이미지를 불러오고 모델을 복사합니다. FR-62."""
    from pathlib import Path

    from docmill import bundle

    target = Path(models_dir) if models_dir else bundle.default_models_dir()
    try:
        bundle.import_bundle(Path(src), target)
    except bundle.BundleError as exc:
        typer.echo(f"실패: {exc}", err=True)
        raise typer.Exit(1) from exc
    typer.echo("번들을 풀었습니다.")


if __name__ == "__main__":
    app()
