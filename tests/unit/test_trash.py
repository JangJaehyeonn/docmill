"""FR-51 휴지통 도구 단위 테스트."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest

import docmill.tools.trash as trash_mod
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


def test_refuses_dotdot_and_linked_parent(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    (ws / "sub").mkdir(parents=True)
    (ws / "a.docx").write_text("x")
    (ws / "sub" / "b.docx").write_text("y")
    (ws / "alias").symlink_to(ws / "sub")
    for bad in ("sub/../a.docx", "alias/b.docx"):
        with pytest.raises(TrashError):
            trash_file(bad, str(ws))
    assert (ws / "a.docx").exists() and (ws / "sub" / "b.docx").exists()


def test_no_directory_created_outside_when_trash_is_link(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    (ws / "sub").mkdir(parents=True)
    (ws / "sub" / "a.docx").write_text("x")
    out = tmp_path / "out"
    out.mkdir()
    (ws / ".docmill").mkdir()
    (ws / ".docmill" / "trash").symlink_to(out)
    with pytest.raises(TrashError):
        trash_file("sub/a.docx", str(ws))
    assert list(out.iterdir()) == []
    assert (ws / "sub" / "a.docx").exists()


def test_restore_keeps_original_name_after_collision(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "a.docx").write_text("one")
    trash_file("a.docx", str(ws))
    (ws / "a.docx").write_text("two")
    second = json.loads(trash_file("a.docx", str(ws)))
    assert second["trash"].endswith("a (2).docx")
    back = json.loads(restore_file(second["trash"], str(ws)))
    assert back["path"] == "a.docx"
    assert (ws / "a.docx").read_text() == "two"


def _collide(ws: Path) -> None:
    """같은 이름을 두 번 지워 휴지통 기록이 생기게 한다."""
    (ws / "a.docx").write_text("one")
    trash_file("a.docx", str(ws))
    (ws / "a.docx").write_text("two")


def test_refuses_linked_index_file(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    (ws / ".docmill").mkdir(parents=True)
    outside = tmp_path / "out.json"
    outside.write_text('{"enabled":true}')
    (ws / ".docmill" / "trash-origins.json").symlink_to(outside)
    (ws / "a.docx").write_text("x")
    with pytest.raises(TrashError):
        trash_file("a.docx", str(ws))
    assert outside.read_text() == '{"enabled":true}'
    assert (ws / "a.docx").read_text() == "x"


def test_refuses_linked_docmill_dir(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    out = tmp_path / "out"
    out.mkdir()
    (ws / ".docmill").symlink_to(out)
    (ws / "a.docx").write_text("x")
    with pytest.raises(TrashError):
        trash_file("a.docx", str(ws))
    assert list(out.iterdir()) == []
    assert (ws / "a.docx").exists()


def test_index_written_without_following_temp_link(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    outside = tmp_path / "out.json"
    outside.write_text("keep")
    _collide(ws)
    (ws / ".docmill" / "trash-origins.json.tmp").symlink_to(outside)
    out = json.loads(trash_file("a.docx", str(ws)))
    assert outside.read_text() == "keep"
    index = json.loads((ws / ".docmill" / "trash-origins.json").read_text())
    assert index == {out["trash"]: "a.docx"}
    assert not (ws / ".docmill" / "trash-origins.json").is_symlink()


@pytest.mark.parametrize("content", ["{broken", "[1, 2]"])
def test_broken_index_changes_nothing(tmp_path: Path, content: str) -> None:
    ws = tmp_path / "ws"
    (ws / ".docmill" / "trash").mkdir(parents=True)
    index = ws / ".docmill" / "trash-origins.json"
    index.write_text(content)
    (ws / "a.docx").write_text("x")
    (ws / ".docmill" / "trash" / "b.docx").write_text("y")
    with pytest.raises(TrashError):
        trash_file("a.docx", str(ws))
    with pytest.raises(TrashError):
        restore_file(".docmill/trash/b.docx", str(ws))
    assert index.read_text() == content
    assert (ws / "a.docx").exists()
    assert (ws / ".docmill" / "trash" / "b.docx").exists()


def test_unreadable_index_is_error_not_empty(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    (ws / ".docmill" / "trash-origins.json").mkdir(parents=True)
    (ws / "a.docx").write_text("x")
    with pytest.raises(TrashError):
        trash_file("a.docx", str(ws))
    assert (ws / "a.docx").exists()


def _no_hardlink(src: object, dst: object) -> None:
    raise OSError(18, "Invalid cross-device link")


def test_copy_fallback_moves_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "a.docx").write_bytes(b"data")
    monkeypatch.setattr(trash_mod.os, "link", _no_hardlink)
    out = json.loads(trash_file("a.docx", str(tmp_path)))
    assert (tmp_path / out["trash"]).read_bytes() == b"data"
    assert not (tmp_path / "a.docx").exists()


def test_copy_failure_removes_partial_and_keeps_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "a.docx").write_bytes(b"data")

    def broken_copy(reader: object, writer: Any) -> None:
        writer.write(b"da")
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(trash_mod.os, "link", _no_hardlink)
    monkeypatch.setattr(trash_mod.shutil, "copyfileobj", broken_copy)
    with pytest.raises(TrashError):
        trash_file("a.docx", str(tmp_path))
    assert (tmp_path / "a.docx").read_bytes() == b"data"
    assert list((tmp_path / ".docmill" / "trash").iterdir()) == []


def test_copy_does_not_touch_existing_destination(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = tmp_path / "a.docx"
    dest = tmp_path / "b.docx"
    src.write_bytes(b"new")
    dest.write_bytes(b"old")
    monkeypatch.setattr(trash_mod.os, "link", _no_hardlink)
    assert trash_mod._claim(src, dest) is False
    assert dest.read_bytes() == b"old" and src.read_bytes() == b"new"


def _broken_replace(src: object, dst: object) -> None:
    raise OSError(13, "Permission denied")


def test_index_write_failure_undoes_trash(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _collide(tmp_path)
    before = (tmp_path / ".docmill" / "trash-origins.json").exists()
    monkeypatch.setattr(trash_mod.os, "replace", _broken_replace)
    with pytest.raises(TrashError):
        trash_file("a.docx", str(tmp_path))
    assert (tmp_path / "a.docx").read_text() == "two"
    assert not (tmp_path / ".docmill" / "trash" / "a (2).docx").exists()
    assert (tmp_path / ".docmill" / "trash-origins.json").exists() == before
    assert list((tmp_path / ".docmill").glob("trash-origins.*.tmp")) == []


def test_index_write_failure_undoes_restore(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _collide(tmp_path)
    second = json.loads(trash_file("a.docx", str(tmp_path)))
    (tmp_path / "keep.docx").write_text("k")
    trash_file("keep.docx", str(tmp_path))
    (tmp_path / "keep.docx").write_text("k2")
    third = json.loads(trash_file("keep.docx", str(tmp_path)))
    monkeypatch.setattr(trash_mod.os, "replace", _broken_replace)
    with pytest.raises(TrashError):
        restore_file(second["trash"], str(tmp_path))
    assert (tmp_path / second["trash"]).read_text() == "two"
    assert not (tmp_path / "a.docx").exists()
    index = json.loads((tmp_path / ".docmill" / "trash-origins.json").read_text())
    assert index == {second["trash"]: "a.docx", third["trash"]: "keep.docx"}


@pytest.mark.parametrize("error", [OSError("denied"), TrashError("copy failed")])
def test_undo_failure_reports_moved_location(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    (tmp_path / "a.docx").write_text("x")
    real_claim = trash_mod._claim
    calls: list[Path] = []

    def claim(src: Path, dest: Path) -> bool:
        calls.append(dest)
        if len(calls) > 1:
            raise error
        return real_claim(src, dest)

    def broken_write(root: Path, index: dict[str, str]) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(trash_mod, "_claim", claim)
    monkeypatch.setattr(trash_mod, "_write_index", broken_write)
    with pytest.raises(TrashError) as info:
        trash_file("a.docx", str(tmp_path))
    assert ".docmill/trash/a.docx" in str(info.value)
    assert info.value.__cause__ is error
    assert isinstance(error.__context__, OSError)
    assert str(error.__context__) == "disk full"
    assert (tmp_path / ".docmill" / "trash" / "a.docx").read_text() == "x"


def test_waits_for_workspace_lock(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fcntl = pytest.importorskip("fcntl")
    (tmp_path / "a.docx").write_text("x")
    (tmp_path / ".docmill").mkdir()
    monkeypatch.setattr(trash_mod, "LOCK_TIMEOUT", 0.2)
    with open(tmp_path / ".docmill" / "trash.lock", "a+b") as holder:
        fcntl.flock(holder.fileno(), fcntl.LOCK_EX)
        with pytest.raises(TrashError):
            trash_file("a.docx", str(tmp_path))
        assert (tmp_path / "a.docx").exists()
        fcntl.flock(holder.fileno(), fcntl.LOCK_UN)
    out = json.loads(trash_file("a.docx", str(tmp_path)))
    assert (tmp_path / out["trash"]).read_text() == "x"


def test_lock_keeps_every_index_entry_under_concurrency(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    for i in range(8):
        (ws / f"d{i}").mkdir(parents=True)
        (ws / f"d{i}" / "a.docx").write_text(f"new{i}")
        (ws / ".docmill" / "trash" / f"d{i}").mkdir(parents=True)
        (ws / ".docmill" / "trash" / f"d{i}" / "a.docx").write_text(f"old{i}")
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(trash_file, f"d{i}/a.docx", str(ws)) for i in range(8)]
        results = [json.loads(f.result()) for f in futures]
    index = json.loads((ws / ".docmill" / "trash-origins.json").read_text())
    assert index == {r["trash"]: r["path"] for r in results}
    assert len(index) == 8


def test_index_temp_does_not_delete_same_named_file(tmp_path: Path) -> None:
    """임시 기록 파일은 호출마다 새 이름이라, 같은 이름의 파일을 지우거나 덮지 않는다."""
    _collide(tmp_path)
    meta = tmp_path / ".docmill"
    (meta / "trash-origins.json.tmp").write_text("user data")
    (tmp_path / "doc.docx").write_text("body")
    (meta / "trash" / "doc.docx").write_text("older")
    moved = json.loads(trash_file("doc.docx", str(tmp_path)))
    back = json.loads(restore_file(moved["trash"], str(tmp_path)))
    assert back["path"] == "doc.docx"
    assert (tmp_path / "doc.docx").read_text() == "body"
    assert (meta / "trash-origins.json.tmp").read_text() == "user data"
    assert sorted(p.name for p in meta.glob("trash-origins.*.tmp")) == ["trash-origins.json.tmp"]


@pytest.mark.parametrize(
    "target", [".docmill/trash.lock", ".docmill/trash-origins.json", ".docmill/x.tmp"]
)
def test_refuses_docmill_metadata(tmp_path: Path, target: str) -> None:
    _collide(tmp_path)
    (tmp_path / ".docmill" / "trash.lock").touch()
    (tmp_path / ".docmill" / "x.tmp").write_text("t")
    (tmp_path / ".docmill" / "trash-origins.json").write_text("{}")
    before = (tmp_path / target).read_bytes()
    with pytest.raises(TrashError):
        trash_file(target, str(tmp_path))
    assert (tmp_path / target).read_bytes() == before


def test_restore_refuses_docmill_destination(tmp_path: Path) -> None:
    trash = tmp_path / ".docmill" / "trash"
    (trash / ".docmill").mkdir(parents=True)
    (trash / ".docmill" / "trash.lock").write_text("x")
    with pytest.raises(TrashError):
        restore_file(".docmill/trash/.docmill/trash.lock", str(tmp_path))
    assert (trash / ".docmill" / "trash.lock").read_text() == "x"
    (trash / "b.docx").write_text("b")
    (tmp_path / ".docmill" / "trash-origins.json").write_text(
        json.dumps({".docmill/trash/b.docx": ".docmill/trash-origins.json.tmp"})
    )
    with pytest.raises(TrashError):
        restore_file(".docmill/trash/b.docx", str(tmp_path))
    assert (trash / "b.docx").read_text() == "b"
