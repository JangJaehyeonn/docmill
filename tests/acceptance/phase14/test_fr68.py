"""FR-68 채팅으로 그림판에 그리기 인수 테스트 (초안).

필요한 샘플: 없음 (png·획 파일은 테스트가 만든다).
가정(구현 방법이 정해지면 맞춰 고친다):
- FR-67과 같다: `새 그림` 버튼 → 이름 입력(레이블 `이름`, Enter) → 탭 `<이름>.png`과 `<canvas>`, 버튼 `되돌리기`·`저장`.
- 에이전트가 `<그림 이름>.strokes.json`을 작업 폴더에 만들면 화면은 `data-role="preview-card"` 카드
  (제목 `그림 미리보기`, 버튼 `적용`·`취소`)를 보인다.
- 검사 실패 오류 문구는 `role="alert"` 요소에 보인다.
- 쓰기 권한은 에이전트 실행 인자(argv)와 `--settings`가 가리키는 파일에 담긴다.
"""

# ruff: noqa: E501

from __future__ import annotations

import json
import re
import sys
import textwrap
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

# studio 픽스처(start_studio·page): 이 초안 폴더에는 conftest가 없어 직접 가져온다.
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
pytest_plugins = ["tests.acceptance.conftest"]

FAKE_AGENT = textwrap.dedent(
    """
    import json, sys
    def _read_stdin(timeout=2.0):
        import os, select
        fd = sys.stdin.fileno()
        chunks = []
        while select.select([fd], [], [], timeout)[0]:
            b = os.read(fd, 65536)
            if not b:
                break
            chunks.append(b)
        return b"".join(chunks).decode("utf-8", "replace")
    cfg = json.load(open(sys.argv[1], encoding="utf-8"))
    stdin = _read_stdin()
    with open(cfg["dump"], "w", encoding="utf-8") as f:
        json.dump({"stdin": stdin, "argv": sys.argv[2:]}, f)
    def emit(o):
        print(json.dumps(o, ensure_ascii=False), flush=True)
    emit({"type": "system", "subtype": "init"})
    if cfg.get("strokes"):
        open(cfg["strokes"], "w", encoding="utf-8").write(cfg["strokes_text"])
        emit({"type": "assistant", "message": {"role": "assistant", "content": [
            {"type": "tool_use", "id": "t0", "name": "Write", "input": {"file_path": cfg["strokes"]}}]}})
        emit({"type": "user", "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "t0",
             "content": [{"type": "text", "text": json.dumps({"path": cfg["strokes"]}, ensure_ascii=False)}]}]}})
    emit({"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "그렸어요"}]}})
    emit({"type": "result", "subtype": "success", "result": "그렸어요"})
    """
)


def _agent(tmp_path: Path, **cfg: Any) -> tuple[dict[str, str], Path]:
    script = tmp_path / "fake_agent.py"
    script.write_text(FAKE_AGENT, encoding="utf-8")
    dump = tmp_path / "agent_input.json"
    conf = tmp_path / "agent_cfg.json"
    conf.write_text(json.dumps({"dump": str(dump), **cfg}), encoding="utf-8")
    return {"DOCMILL_STUDIO_AGENT_CMD": f'"{sys.executable}" "{script}" "{conf}"'}, dump


def _strokes_json(strokes: list[dict[str, Any]]) -> str:
    return json.dumps({"version": 1, "strokes": strokes}, ensure_ascii=False)


GOOD = _strokes_json(
    [
        {"color": "#ff0000", "width": 8, "points": [[10, 10], [100, 60], [150, 120]]},
        {"color": "#0000ff", "width": 4, "points": [[20, 150], [140, 40]]},
    ]
)
BAD_COLOR = _strokes_json([{"color": "red", "width": 4, "points": [[1, 1], [50, 50]]}])
TOO_MANY = _strokes_json(
    [{"color": "#112233", "width": 3, "points": [[i % 100, 5], [5, i % 100]]} for i in range(501)]
)
OUT_OF_CANVAS = _strokes_json(
    [{"color": "#000000", "width": 12, "points": [[-50, 99999], [60, 60]]}]
)


def _wait(cond: Callable[[], bool], what: str, timeout: float = 10.0) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            if cond():
                return
        except OSError:
            pass  # 저장 중인 파일을 읽은 경우: 다시 시도
        time.sleep(0.1)
    pytest.fail(what)


def _new_drawing(page: Any, name: str) -> None:
    page.get_by_role("button", name="새 그림").click()
    page.get_by_label("이름").fill(name)
    page.get_by_label("이름").press("Enter")
    page.get_by_role("tab", name=f"{name}.png").wait_for()
    page.locator("canvas").first.wait_for()


def _canvas_hash(page: Any) -> str:
    """캔버스 픽셀 전체를 크기와 함께 문자열 해시로 돌려준다."""
    return str(
        page.evaluate(
            """() => { const c = document.querySelector('canvas');
              const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data;
              let h = 5381;
              for (let i = 0; i < d.length; i++) h = ((h * 33) ^ d[i]) >>> 0;
              return c.width + 'x' + c.height + ':' + h; }"""
        )
    )


def _canvas_size(page: Any) -> tuple[int, int]:
    w, h = page.evaluate(
        "() => { const c = document.querySelector('canvas'); return [c.width, c.height]; }"
    )
    return int(w), int(h)


def _save(page: Any) -> None:
    page.get_by_role("button", name="저장", exact=True).click()


def _setup(
    page: Any,
    start: Callable[..., str],
    tmp_path: Path,
    strokes_text: str | None,
) -> tuple[Path, Path, Path]:
    """빈 그림을 만들어 저장하고 채팅으로 그리기를 요청한다. (작업 폴더, 획 파일, 에이전트 덤프)를 돌려준다."""
    ws = tmp_path / "ws"
    ws.mkdir(exist_ok=True)
    strokes = ws / "그림1.strokes.json"
    cfg: dict[str, Any] = {}
    if strokes_text is not None:
        cfg = {"strokes": str(strokes), "strokes_text": strokes_text}
    env, dump = _agent(tmp_path, **cfg)
    page.goto(start(workspace=ws, env=env))
    _new_drawing(page, "그림1")
    _save(page)
    _wait(lambda: (ws / "그림1.png").exists(), "빈 png가 없다")
    page.get_by_label("메시지").fill("곰 그려 줘")
    page.get_by_role("button", name="보내기", exact=True).click()
    return ws, strokes, dump


@pytest.mark.fr("FR-68")
def test_agent_input_has_canvas_size_and_strokes_format(
    start_studio: Callable[..., str], page: Any, tmp_path: Path
) -> None:
    _, _, dump = _setup(page, start_studio, tmp_path, None)
    page.locator('[data-role="assistant"]').wait_for(timeout=60_000)
    w, h = _canvas_size(page)
    seen = json.loads(dump.read_text(encoding="utf-8"))
    text = seen["stdin"] + " ".join(seen["argv"])
    assert "그림1.strokes.json" in text
    assert str(w) in text and str(h) in text
    for token in ("version", "strokes", "color", "width", "points", "#rrggbb"):
        assert token in text, f"획 파일 형식 안내에 {token}이 없다"


@pytest.mark.fr("FR-68")
def test_preview_card_shows_and_canvas_unchanged_until_apply(
    start_studio: Callable[..., str], page: Any, tmp_path: Path
) -> None:
    _setup(page, start_studio, tmp_path, GOOD)
    card = page.locator('[data-role="preview-card"]')
    card.wait_for(timeout=60_000)
    assert "그림 미리보기" in card.inner_text()
    before = _canvas_hash(page)
    time.sleep(1)
    assert _canvas_hash(page) == before, "적용 전에는 캔버스 픽셀이 바뀌면 안 된다"


@pytest.mark.fr("FR-68")
def test_apply_changes_canvas_and_save_writes_png(
    start_studio: Callable[..., str], page: Any, tmp_path: Path
) -> None:
    ws, _, _ = _setup(page, start_studio, tmp_path, GOOD)
    card = page.locator('[data-role="preview-card"]')
    card.wait_for(timeout=60_000)
    before = _canvas_hash(page)
    blank_png = (ws / "그림1.png").read_bytes()
    card.get_by_role("button", name="적용").click()
    _wait(lambda: _canvas_hash(page) != before, "적용 뒤 캔버스가 바뀌어야 한다")
    assert (ws / "그림1.png").read_bytes() == blank_png, "적용만으로는 저장하지 않는다"
    _save(page)
    _wait(lambda: (ws / "그림1.png").read_bytes() != blank_png, "저장한 png에 획이 반영되지 않았다")


@pytest.mark.fr("FR-68")
def test_one_undo_removes_all_agent_strokes(
    start_studio: Callable[..., str], page: Any, tmp_path: Path
) -> None:
    _setup(page, start_studio, tmp_path, GOOD)
    card = page.locator('[data-role="preview-card"]')
    card.wait_for(timeout=60_000)
    before = _canvas_hash(page)
    card.get_by_role("button", name="적용").click()
    _wait(lambda: _canvas_hash(page) != before, "적용 뒤 캔버스가 바뀌어야 한다")
    page.get_by_role("button", name="되돌리기").click()
    _wait(lambda: _canvas_hash(page) == before, "되돌리기 한 번에 모든 획이 사라져야 한다")


@pytest.mark.fr("FR-68")
def test_cancel_keeps_canvas_and_png_and_deletes_strokes_file(
    start_studio: Callable[..., str], page: Any, tmp_path: Path
) -> None:
    ws, strokes, _ = _setup(page, start_studio, tmp_path, GOOD)
    card = page.locator('[data-role="preview-card"]')
    card.wait_for(timeout=60_000)
    before = _canvas_hash(page)
    blank_png = (ws / "그림1.png").read_bytes()
    card.get_by_role("button", name="취소").click()
    card.wait_for(state="detached")
    _wait(lambda: not strokes.exists(), "취소하면 획 파일이 지워져야 한다")
    assert _canvas_hash(page) == before
    assert (ws / "그림1.png").read_bytes() == blank_png


@pytest.mark.fr("FR-68")
@pytest.mark.parametrize("bad", [BAD_COLOR, TOO_MANY], ids=["named-color", "501-strokes"])
def test_invalid_strokes_file_is_rejected_with_error(
    start_studio: Callable[..., str], page: Any, tmp_path: Path, bad: str
) -> None:
    ws, _, _ = _setup(page, start_studio, tmp_path, bad)
    before = _canvas_hash(page)
    alert = page.get_by_role("alert").first
    alert.wait_for(timeout=60_000)
    assert alert.inner_text().strip(), "오류 문구가 보여야 한다"
    assert page.locator('[data-role="preview-card"]').count() == 0
    time.sleep(1)
    assert _canvas_hash(page) == before
    _save(page)
    time.sleep(1)
    assert (ws / "그림1.png").exists()
    assert _canvas_hash(page) == before


@pytest.mark.fr("FR-68")
def test_out_of_canvas_points_are_clamped_without_page_error(
    start_studio: Callable[..., str], page: Any, tmp_path: Path
) -> None:
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    _setup(page, start_studio, tmp_path, OUT_OF_CANVAS)
    card = page.locator('[data-role="preview-card"]')
    card.wait_for(timeout=60_000)
    before = _canvas_hash(page)
    card.get_by_role("button", name="적용").click()
    _wait(
        lambda: _canvas_hash(page) != before,
        "캔버스 밖 좌표가 든 획도 가장자리로 잘려 그려져야 한다",
    )
    assert not errors, f"페이지 오류: {errors}"


@pytest.mark.fr("FR-68")
def test_drawing_session_write_permission_limited_to_strokes_and_memo(
    start_studio: Callable[..., str], page: Any, tmp_path: Path
) -> None:
    _setup(page, start_studio, tmp_path, None)
    page.locator('[data-role="assistant"]').wait_for(timeout=60_000)
    seen = json.loads((tmp_path / "agent_input.json").read_text(encoding="utf-8"))
    argv: list[str] = seen["argv"]
    blob = " ".join(argv)
    for i, arg in enumerate(argv[:-1]):
        if arg == "--settings" and Path(argv[i + 1]).is_file():
            blob += " " + Path(argv[i + 1]).read_text(encoding="utf-8")
    assert "strokes.json" in blob, "획 파일 쓰기 권한이 있어야 한다"
    scoped = re.findall(r"(?:Write|Edit|MultiEdit)\(([^)]*)\)", blob)
    assert scoped, "쓰기 권한은 경로로 제한되어야 한다"
    for pattern in scoped:
        assert pattern.strip() not in ("", "*", "**", "./**", "/**"), (
            f"너무 넓은 쓰기 권한: {pattern}"
        )
        assert ".strokes.json" in pattern or ".memo." in pattern, (
            f"허용 범위 밖 쓰기 권한: {pattern}"
        )
    # 경로 제한 없는 쓰기 도구를 통째로 허용하면 안 된다.
    assert not re.search(
        r"(?<![\w(])(Write|Edit|MultiEdit)(?![\w(])(?=[\s,\"\]]|$)", _allow_part(blob)
    )
    assert "Bash" not in _allow_part(blob)
    assert "mcp__" not in _allow_part(blob)


def _allow_part(blob: str) -> str:
    """차단 목록(--disallowedTools·deny) 이후 부분을 대략 잘라 낸 허용 쪽 문자열."""
    return re.split(r"--disallowedTools|\"deny\"", blob)[0]
