"""FR-51 작업 폴더 파일 삭제 (휴지통·되돌리기) 인수 테스트.

필요한 샘플: tests/fixtures/ 의 meeting_1111.docx, sales_q3.xlsx, company_intro.pptx (있음).
가정(구현 방법이 정해지면 맞춰 고친다):
- 왼쪽 `list` "문서 파일 목록"의 파일마다 `button` "삭제: <파일 이름>"이 있다.
- 누르면 `dialog` "파일 삭제"가 뜨고 그 안에 `button` "삭제"·"취소"가 있다.
  그 파일을 출처로 쓰는 문서가 있으면 창에 '연결된 문서 n개'가 보인다.
- 삭제하면 파일은 `<작업 폴더>/.docmill/trash/<원래 상대 경로>`로 옮겨지고, 화면에 `button` "되돌리기"가 나온다.
- CLI: `docmill trash <파일> --workspace <폴더>` (작업 폴더 밖이면 0이 아닌 코드로 끝난다).
- 이 파일은 conftest의 start_studio·page 픽스처를 쓴다.
"""

# ruff: noqa: E501

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"
DOC = "meeting_1111.docx"

_FR = "FR-51"
pytestmark = pytest.mark.skipif(
    _FR not in {x.strip().upper() for x in os.environ.get("DOCMILL_ACTIVE_FRS", "").split(",")},
    reason=f"{_FR}: 아직 구현 전인 요구사항",
)


def _workspace(tmp_path: Path) -> Path:
    ws = tmp_path / "ws"
    ws.mkdir()
    for name in (DOC, "sales_q3.xlsx", "company_intro.pptx"):
        shutil.copy(FIXTURES / name, ws / name)
    return ws


def _file_list(page: Any) -> Any:
    return page.get_by_role("list", name="문서 파일 목록")


def _ask_delete(page: Any, name: str) -> Any:
    _file_list(page).get_by_role("button", name=f"삭제: {name}", exact=True).click()
    dialog = page.get_by_role("dialog", name="파일 삭제")
    dialog.wait_for(timeout=10_000)
    return dialog


def _wait_listed(page: Any, name: str, listed: bool) -> None:
    item = _file_list(page).get_by_role("listitem").filter(has_text=name)
    if listed:
        item.first.wait_for(timeout=10_000)
    else:
        item.first.wait_for(state="detached", timeout=10_000)


@pytest.mark.fr("FR-51")
def test_delete_moves_file_to_trash_and_hides_it(
    start_studio: Callable[..., str], page: Any, tmp_path: Path
) -> None:
    ws = _workspace(tmp_path)
    original = (ws / DOC).read_bytes()
    page.goto(start_studio(workspace=ws))
    _wait_listed(page, DOC, True)
    _ask_delete(page, DOC).get_by_role("button", name="삭제", exact=True).click()
    _wait_listed(page, DOC, False)
    assert not (ws / DOC).exists(), "원래 위치에는 없어야 한다"
    trashed = ws / ".docmill" / "trash" / DOC
    assert trashed.is_file(), "휴지통 폴더로 옮겨야 한다"
    assert trashed.read_bytes() == original
    # 다른 파일은 그대로
    assert (ws / "sales_q3.xlsx").is_file()


@pytest.mark.fr("FR-51")
def test_cancel_keeps_file(start_studio: Callable[..., str], page: Any, tmp_path: Path) -> None:
    ws = _workspace(tmp_path)
    page.goto(start_studio(workspace=ws))
    _wait_listed(page, DOC, True)
    dialog = _ask_delete(page, DOC)
    dialog.get_by_role("button", name="취소", exact=True).click()
    dialog.wait_for(state="hidden", timeout=10_000)
    assert (ws / DOC).is_file()
    assert not (ws / ".docmill" / "trash" / DOC).exists()
    _wait_listed(page, DOC, True)


@pytest.mark.fr("FR-51")
def test_undo_restores_file(start_studio: Callable[..., str], page: Any, tmp_path: Path) -> None:
    ws = _workspace(tmp_path)
    original = (ws / DOC).read_bytes()
    page.goto(start_studio(workspace=ws))
    _wait_listed(page, DOC, True)
    _ask_delete(page, DOC).get_by_role("button", name="삭제", exact=True).click()
    _wait_listed(page, DOC, False)
    page.get_by_role("button", name="되돌리기").click()
    _wait_listed(page, DOC, True)
    assert (ws / DOC).read_bytes() == original
    assert not (ws / ".docmill" / "trash" / DOC).exists()


@pytest.mark.fr("FR-51")
def test_deleting_open_file_closes_its_tab(
    start_studio: Callable[..., str], page: Any, tmp_path: Path
) -> None:
    ws = _workspace(tmp_path)
    page.goto(start_studio(workspace=ws))
    _file_list(page).get_by_role("button", name=DOC, exact=True).click()
    tab = page.get_by_role("tab").filter(has_text=DOC)
    tab.first.wait_for(timeout=30_000)
    _ask_delete(page, DOC).get_by_role("button", name="삭제", exact=True).click()
    tab.first.wait_for(state="detached", timeout=10_000)
    assert page.get_by_role("tab").filter(has_text=DOC).count() == 0


@pytest.mark.fr("FR-51")
def test_confirm_shows_linked_document_count(
    start_studio: Callable[..., str], page: Any, tmp_path: Path
) -> None:
    ws = _workspace(tmp_path)
    shutil.copy(FIXTURES / "company_intro.pptx", ws / "report.pptx")
    prov = {
        "numbers": [
            {
                "value": 1200,
                "source": {"file": str(ws / "sales_q3.xlsx"), "sheet": "Sheet1", "cell": "C2"},
            }
        ]
    }
    (ws / "report.pptx.provenance.json").write_text(json.dumps(prov), encoding="utf-8")
    page.goto(start_studio(workspace=ws))
    _wait_listed(page, "sales_q3.xlsx", True)
    dialog = _ask_delete(page, "sales_q3.xlsx")
    assert "연결된 문서 1개" in dialog.inner_text()
    dialog.get_by_role("button", name="취소", exact=True).click()
    # 연결이 없는 파일에는 이 문구가 없다
    dialog = _ask_delete(page, DOC)
    assert "연결된 문서" not in dialog.inner_text()


def _trash_cli(path: str, ws: Path, home: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "docmill.cli", "trash", path, "--workspace", str(ws)],
        env={**os.environ, "DOCMILL_HOME": str(home)},
        capture_output=True,
        text=True,
        timeout=60,
    )


@pytest.mark.fr("FR-51")
def test_trash_cli_refuses_paths_outside_workspace(tmp_path: Path) -> None:
    ws = _workspace(tmp_path)
    outside = tmp_path / "outside.txt"
    outside.write_text("keep", encoding="utf-8")
    home = tmp_path / "home"
    home.mkdir()
    for target in (str(outside), str(ws / ".." / "outside.txt")):
        res = _trash_cli(target, ws, home)
        assert res.returncode != 0, (target, res.stdout, res.stderr)
        assert outside.read_text(encoding="utf-8") == "keep"
    # 작업 폴더 안 파일은 CLI로도 휴지통으로 간다
    res = _trash_cli(str(ws / DOC), ws, home)
    assert res.returncode == 0, res.stderr
    assert (ws / ".docmill" / "trash" / DOC).is_file()
