"""FR-51 휴지통 도구 단위 테스트."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from docmill.tools.trash import TrashError, restore_file, trash_file


def test_trash_keeps_relative_path_and_restore_returns(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    (ws / "sub").mkdir(parents=True)
    (ws / "sub" / "a.docx").write_bytes(b"one")
    out = json.loads(trash_file("sub/a.docx", str(ws)))
    assert out == {"path": "sub/a.docx", "trash": ".docmill/trash/sub/a.docx"}
    assert not (ws / "sub" / "a.docx").exists()
    assert (ws / ".docmill/trash/sub/a.docx").read_bytes() == b"one"
    back = json.loads(restore_file(out["trash"], str(ws)))
    assert back["path"] == "sub/a.docx"
    assert (ws / "sub" / "a.docx").read_bytes() == b"one"


def test_name_collision_gets_number(tmp_path: Path) -> None:
    (tmp_path / "a.docx").write_bytes(b"1")
    trash_file("a.docx", str(tmp_path))
    (tmp_path / "a.docx").write_bytes(b"2")
    out = json.loads(trash_file("a.docx", str(tmp_path)))
    assert out["trash"] == ".docmill/trash/a (2).docx"
    assert (tmp_path / ".docmill/trash/a.docx").read_bytes() == b"1"


def test_restore_does_not_overwrite(tmp_path: Path) -> None:
    (tmp_path / "a.docx").write_bytes(b"1")
    out = json.loads(trash_file("a.docx", str(tmp_path)))
    (tmp_path / "a.docx").write_bytes(b"new")
    back = json.loads(restore_file(out["trash"], str(tmp_path)))
    assert back["path"] == "a (2).docx"
    assert (tmp_path / "a.docx").read_bytes() == b"new"


def test_refuses_outside_and_links(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    outside = tmp_path / "out.txt"
    outside.write_text("x")
    (ws / "link.txt").symlink_to(outside)
    for bad in (str(outside), "../out.txt", "link.txt", "missing.txt", "."):
        with pytest.raises(TrashError):
            trash_file(bad, str(ws))
    assert outside.read_text() == "x"
    with pytest.raises(TrashError):
        restore_file("link.txt", str(ws))
