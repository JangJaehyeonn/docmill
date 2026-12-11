"""FR-67 그림판으로 끄적이고 PPT·엑셀로 옮기기 인수 테스트 (초안).

필요한 샘플: 없음 (png는 테스트가 만든다).
가정(구현 방법이 정해지면 맞춰 고친다):
- `새 그림` 버튼 → 이름 입력(레이블 `이름`, Enter) → 그림판 탭(`role=tab`, `<이름>.png`)과 `<canvas>`.
  도구 버튼: `되돌리기`, `전체 지우기`, `저장` (펜·지우개·굵기 버튼은 여기서 쓰지 않는다).
- 작업 폴더의 png는 파일 목록(`listitem`)에서 눌러 연다. 그림판 탭의 캔버스에 그림이 그려진다.
- 에이전트 입력(stdin·argv)에 활성 파일 절대 경로가 들어간다 (FR-29와 같다).
- 가짜 에이전트는 `<그림 이름>.memo.md`를 만들고, 화면은 `data-role="preview-card"` 카드
  (제목 `읽은 내용 확인`, 버튼 `적용`·`취소`)를 보인다 (FR-32의 미리보기 카드와 같은 모양).
- 적용하면 화면이 메모로 FR-66 도구(`memo_to_ppt`)를 불러 결과 pptx를 작업 폴더에 만들고 새 탭으로 연다.
"""

# ruff: noqa: E501

from __future__ import annotations

import importlib.util
import json
import struct
import sys
import textwrap
import time
import zlib
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

# draft 폴더에는 conftest가 없으므로 인수 테스트의 studio 픽스처를 가져온다.
_spec = importlib.util.spec_from_file_location(
    "_acceptance_conftest", Path(__file__).resolve().parents[2] / "acceptance" / "conftest.py"
)
assert _spec is not None and _spec.loader is not None
_conftest = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_conftest)
start_studio = _conftest.start_studio
page = _conftest.page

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
    if cfg.get("memo"):
        open(cfg["memo"], "w", encoding="utf-8").write(cfg["memo_text"])
        emit({"type": "assistant", "message": {"role": "assistant", "content": [
            {"type": "tool_use", "id": "t0", "name": "Write", "input": {"file_path": cfg["memo"]}}]}})
        emit({"type": "user", "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "t0",
             "content": [{"type": "text", "text": json.dumps({"path": cfg["memo"]}, ensure_ascii=False)}]}]}})
    emit({"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "그림을 읽었어요"}]}})
    emit({"type": "result", "subtype": "success", "result": "그림을 읽었어요"})
    """
)

MEMO_TEXT = "# 그림 메모\n- 매출 1,200 달성\n"


def _agent(tmp_path: Path, **cfg: Any) -> tuple[dict[str, str], Path]:
    script = tmp_path / "fake_agent.py"
    script.write_text(FAKE_AGENT, encoding="utf-8")
    dump = tmp_path / "agent_input.json"
    conf = tmp_path / "agent_cfg.json"
    conf.write_text(json.dumps({"dump": str(dump), **cfg}), encoding="utf-8")
    return {"DOCMILL_STUDIO_AGENT_CMD": f'"{sys.executable}" "{script}" "{conf}"'}, dump


def _png(path: Path, size: int = 64, black: bool = False) -> Path:
    """단색 png를 표준 라이브러리로 만든다."""
    px = b"\x00\x00\x00\xff" if black else b"\xff\xff\xff\xff"
    raw = b"".join(b"\x00" + px * size for _ in range(size))

    def chunk(tag: bytes, data: bytes) -> bytes:
        body = tag + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )
    return path


def _pixels(path: Path) -> bytes:
    """png의 IDAT를 풀어 픽셀 바이트를 돌려준다 (같은 크기라면 픽셀 비교로 충분하다)."""
    data = path.read_bytes()
    pos, idat = 8, b""
    while pos < len(data):
        (n,) = struct.unpack(">I", data[pos : pos + 4])
        if data[pos + 4 : pos + 8] == b"IDAT":
            idat += data[pos + 8 : pos + 8 + n]
        pos += 12 + n
    return zlib.decompress(idat)


def _wait(cond: Callable[[], bool], what: str, timeout: float = 10.0) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            if cond():
                return
        except (OSError, zlib.error, struct.error):
            pass  # 저장 중인 파일을 읽은 경우: 다시 시도
        time.sleep(0.1)
    pytest.fail(what)


def _new_drawing(page: Any, name: str) -> Any:
    page.get_by_role("button", name="새 그림").click()
    page.get_by_label("이름").fill(name)
    page.get_by_label("이름").press("Enter")
    page.get_by_role("tab", name=f"{name}.png").wait_for()
    return page.locator("canvas").first


def _stroke(page: Any, canvas: Any) -> None:
    box = canvas.bounding_box()
    assert box is not None
    page.mouse.move(box["x"] + 20, box["y"] + 20)
    page.mouse.down()
    page.mouse.move(box["x"] + 120, box["y"] + 80, steps=8)
    page.mouse.up()


def _save(page: Any) -> None:
    page.get_by_role("button", name="저장", exact=True).click()


@pytest.mark.fr("FR-67")
def test_drawn_line_is_saved_as_png_different_from_blank(
    start_studio: Callable[..., str], page: Any, tmp_path: Path
) -> None:
    ws = tmp_path / "ws"
    page.goto(start_studio(workspace=ws))
    _new_drawing(page, "빈그림")
    _save(page)
    _wait(lambda: (ws / "빈그림.png").exists(), "빈 그림 png가 없다")
    canvas = _new_drawing(page, "선그림")
    _stroke(page, canvas)
    _save(page)
    _wait(lambda: (ws / "선그림.png").exists(), "선 그림 png가 없다")
    _wait(lambda: _pixels(ws / "선그림.png") != _pixels(ws / "빈그림.png"), "선이 저장되지 않았다")


@pytest.mark.fr("FR-67")
def test_undo_removes_last_stroke_and_clear_gives_blank_png(
    start_studio: Callable[..., str], page: Any, tmp_path: Path
) -> None:
    ws = tmp_path / "ws"
    page.goto(start_studio(workspace=ws))
    canvas = _new_drawing(page, "되돌림")
    _save(page)
    _wait(lambda: (ws / "되돌림.png").exists(), "빈 png가 없다")
    blank = _pixels(ws / "되돌림.png")
    _stroke(page, canvas)
    _save(page)
    _wait(lambda: _pixels(ws / "되돌림.png") != blank, "선이 저장되지 않았다")
    page.get_by_role("button", name="되돌리기").click()
    _save(page)
    _wait(lambda: _pixels(ws / "되돌림.png") == blank, "되돌리기 후에도 선이 남아 있다")
    _stroke(page, canvas)
    page.get_by_role("button", name="전체 지우기").click()
    _save(page)
    _wait(lambda: _pixels(ws / "되돌림.png") == blank, "전체 지우기 후 빈 캔버스가 아니다")


@pytest.mark.fr("FR-67")
def test_png_in_workspace_opens_in_drawing_tab_with_its_picture(
    start_studio: Callable[..., str], page: Any, tmp_path: Path
) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    _png(ws / "기존.png", black=True)
    page.goto(start_studio(workspace=ws))
    page.get_by_role("listitem").filter(has_text="기존.png").first.click()
    page.get_by_role("tab", name="기존.png").wait_for()
    page.locator("canvas").first.wait_for()
    dark = page.evaluate(
        """() => { const c = document.querySelector('canvas');
          const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data;
          for (let i = 0; i < d.length; i += 4) if (d[i] < 50 && d[i+3] > 200) return true;
          return false; }"""
    )
    assert dark, "저장된 그림이 캔버스에 그려져 있어야 한다"


@pytest.mark.fr("FR-67")
def test_active_drawing_path_is_passed_to_agent(
    start_studio: Callable[..., str], page: Any, tmp_path: Path
) -> None:
    ws = tmp_path / "ws"
    env, dump = _agent(tmp_path)
    page.goto(start_studio(workspace=ws, env=env))
    _new_drawing(page, "채팅그림")
    _save(page)
    _wait(lambda: (ws / "채팅그림.png").exists(), "png가 없다")
    page.get_by_label("메시지").fill("PPT로 만들어 줘")
    page.get_by_role("button", name="보내기", exact=True).click()
    page.locator('[data-role="assistant"]').wait_for()
    seen = json.loads(dump.read_text(encoding="utf-8"))
    assert str(ws / "채팅그림.png") in seen["stdin"] + " ".join(seen["argv"])


def _ask_for_ppt(page: Any, ws: Path, tmp_path: Path, start: Callable[..., str]) -> Path:
    ws.mkdir(exist_ok=True)
    memo = ws / "스케치.memo.md"
    env, _ = _agent(tmp_path, memo=str(memo), memo_text=MEMO_TEXT)
    _png(ws / "스케치.png")
    page.goto(start(workspace=ws, env=env))
    page.get_by_role("listitem").filter(has_text="스케치.png").first.click()
    page.get_by_role("tab", name="스케치.png").wait_for()
    page.get_by_label("메시지").fill("PPT로 만들어 줘")
    page.get_by_role("button", name="보내기", exact=True).click()
    page.locator('[data-role="preview-card"]').wait_for(timeout=60_000)
    return memo


@pytest.mark.fr("FR-67")
def test_memo_creates_confirm_card_and_cancel_makes_no_office_file(
    start_studio: Callable[..., str], page: Any, tmp_path: Path
) -> None:
    ws = tmp_path / "ws"
    memo = _ask_for_ppt(page, ws, tmp_path, start_studio)
    card = page.locator('[data-role="preview-card"]')
    assert "읽은 내용 확인" in card.inner_text()
    assert memo.exists()
    card.get_by_role("button", name="취소").click()
    card.wait_for(state="detached")
    time.sleep(1)
    assert not list(ws.rglob("*.pptx")) and not list(ws.rglob("*.xlsx"))


@pytest.mark.fr("FR-67")
def test_apply_opens_generated_pptx_in_new_tab(
    start_studio: Callable[..., str], page: Any, tmp_path: Path
) -> None:
    ws = tmp_path / "ws"
    _ask_for_ppt(page, ws, tmp_path, start_studio)
    page.locator('[data-role="preview-card"]').get_by_role("button", name="적용").click()
    _wait(lambda: bool(list(ws.rglob("*.pptx"))), "메모로 만든 pptx가 없다", timeout=90)
    made = sorted(ws.rglob("*.pptx"))[0]
    page.get_by_role("tab", name=made.name).wait_for(timeout=60_000)
