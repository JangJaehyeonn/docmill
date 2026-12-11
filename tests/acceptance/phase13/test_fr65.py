"""FR-65 메모장 탭 인수 테스트 (초안).

필요한 샘플: 없음 (작업 폴더의 todo.txt 등은 테스트가 만든다).
가정(구현 방법이 정해지면 맞춰 고친다):
- 시작 화면과 파일 목록 위에 `새 메모` 버튼이 있다. 누르면 이름 입력(`<input>` 레이블 `이름`)이 나오고
  Enter로 확정한다. 거부되면 `role=alert`에 이유가 보인다.
- 메모 탭: `role=tab` 이름은 파일 이름(`회의 메모.md`), `<textarea>` 레이블 `메모`, 버튼 `저장`.
- 파일 목록은 `role=listitem` + 파일 이름 텍스트(FR-26과 같다).
- 에이전트 입력(stdin·argv)에 활성 파일 절대 경로가 들어간다 (FR-29와 같다).
"""

# ruff: noqa: E501

from __future__ import annotations

import importlib.util
import json
import sys
import textwrap
import time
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
    emit({"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "완료했어요"}]}})
    emit({"type": "result", "subtype": "success", "result": "완료했어요"})
    """
)


def _agent(tmp_path: Path) -> tuple[dict[str, str], Path]:
    script = tmp_path / "fake_agent.py"
    script.write_text(FAKE_AGENT, encoding="utf-8")
    dump = tmp_path / "agent_input.json"
    conf = tmp_path / "agent_cfg.json"
    conf.write_text(json.dumps({"dump": str(dump)}), encoding="utf-8")
    return {"DOCMILL_STUDIO_AGENT_CMD": f'"{sys.executable}" "{script}" "{conf}"'}, dump


def _new_memo(page: Any, name: str) -> None:
    page.get_by_role("button", name="새 메모").click()
    page.get_by_label("이름").fill(name)
    page.get_by_label("이름").press("Enter")


def _wait_content(path: Path, expected: str, timeout: float) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if path.exists() and path.read_text(encoding="utf-8") == expected:
            return True
        time.sleep(0.1)
    return False


@pytest.mark.fr("FR-65")
def test_new_memo_creates_md_file_and_opens_tab(
    start_studio: Callable[..., str], page: Any, tmp_path: Path
) -> None:
    ws = tmp_path / "ws"
    page.goto(start_studio(workspace=ws))
    _new_memo(page, "회의 메모")
    page.get_by_role("tab", name="회의 메모.md").wait_for()
    assert _wait_content(ws / "회의 메모.md", "", 10) or (ws / "회의 메모.md").exists()


@pytest.mark.fr("FR-65")
def test_typed_text_is_saved_by_button(
    start_studio: Callable[..., str], page: Any, tmp_path: Path
) -> None:
    ws = tmp_path / "ws"
    page.goto(start_studio(workspace=ws))
    _new_memo(page, "저장시험")
    page.get_by_label("메모").fill("첫째 줄\n- 매출 1,200 달성")
    page.get_by_role("button", name="저장", exact=True).click()
    assert _wait_content(ws / "저장시험.md", "첫째 줄\n- 매출 1,200 달성", 10)


@pytest.mark.fr("FR-65")
def test_typed_text_is_autosaved_after_one_second(
    start_studio: Callable[..., str], page: Any, tmp_path: Path
) -> None:
    ws = tmp_path / "ws"
    page.goto(start_studio(workspace=ws))
    _new_memo(page, "자동저장")
    page.get_by_label("메모").fill("자동 저장 내용")
    # 저장 버튼을 누르지 않는다. 입력이 멈추고 1초 뒤 저장되어야 한다.
    assert _wait_content(ws / "자동저장.md", "자동 저장 내용", 8)


@pytest.mark.fr("FR-65")
def test_txt_file_is_listed_and_opens_in_memo_tab(
    start_studio: Callable[..., str], page: Any, tmp_path: Path
) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "todo.txt").write_text("우유 사기\n보고서 쓰기", encoding="utf-8")
    (ws / "notes.md").write_text("# 노트", encoding="utf-8")
    page.goto(start_studio(workspace=ws))
    page.get_by_role("listitem").filter(has_text="notes.md").first.wait_for()
    page.get_by_role("listitem").filter(has_text="todo.txt").first.click()
    page.get_by_role("tab", name="todo.txt").wait_for()
    assert page.get_by_label("메모").input_value() == "우유 사기\n보고서 쓰기"


@pytest.mark.fr("FR-65")
def test_active_memo_path_is_passed_to_agent(
    start_studio: Callable[..., str], page: Any, tmp_path: Path
) -> None:
    ws = tmp_path / "ws"
    env, dump = _agent(tmp_path)
    page.goto(start_studio(workspace=ws, env=env))
    _new_memo(page, "채팅용")
    page.get_by_role("tab", name="채팅용.md").wait_for()
    page.get_by_label("메시지").fill("안녕")
    page.get_by_role("button", name="보내기", exact=True).click()
    page.locator('[data-role="assistant"]').wait_for()
    seen = json.loads(dump.read_text(encoding="utf-8"))
    assert str(ws / "채팅용.md") in seen["stdin"] + " ".join(seen["argv"])


@pytest.mark.fr("FR-65")
def test_name_outside_workspace_is_rejected_with_reason(
    start_studio: Callable[..., str], page: Any, tmp_path: Path
) -> None:
    ws = tmp_path / "ws"
    page.goto(start_studio(workspace=ws))
    _new_memo(page, "../x")
    alert = page.get_by_role("alert")
    alert.wait_for()
    assert alert.inner_text().strip(), "거부 이유가 보여야 한다"
    assert not (tmp_path / "x.md").exists()
    assert page.get_by_role("tab").count() == 0
