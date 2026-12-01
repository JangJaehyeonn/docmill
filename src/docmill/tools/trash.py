"""작업 폴더 파일 삭제(휴지통)와 되돌리기 (FR-51).

파일을 지우지 않고 `<작업 폴더>/.docmill/trash/` 아래로 원래 상대 경로를 유지해 옮긴다.
이름이 겹치면 `이름 (2).확장자`처럼 번호를 붙인다.
작업 폴더 밖(`..`·절대 경로·링크 포함)은 거부한다.
AI는 부르지 않으며, 현재 시각·난수는 쓰지 않는다.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import sys
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

META_DIR = ".docmill"
TRASH_DIR = (META_DIR, "trash")
LOCK_TIMEOUT = 10.0
_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)


class TrashError(Exception):
    """삭제·되돌리기를 할 수 없을 때의 한국어 사유."""


def _root(workspace: str) -> Path:
    root = Path(workspace).resolve()
    if not root.is_dir():
        raise TrashError("작업 폴더가 없습니다.")
    return root


def _inside(root: Path, target: Path) -> bool:
    return target == root or root in target.parents


def _no_links(root: Path, candidate: Path) -> None:
    """작업 폴더 아래 경로의 모든 요소가 링크가 아닌지 확인한다."""
    cur = root
    for part in candidate.relative_to(root).parts:
        cur = cur / part
        if cur.is_symlink():
            raise TrashError("링크 파일은 지울 수 없습니다.")


def _checked_file(root: Path, path: str) -> Path:
    """작업 폴더 안의 실제 파일(링크 아님)만 돌려준다. 아니면 TrashError."""
    raw = Path(path)
    if ".." in raw.parts:
        raise TrashError("작업 폴더 밖의 파일은 지울 수 없습니다.")
    candidate = Path(os.path.abspath(raw if raw.is_absolute() else root / raw))
    if not _inside(root, candidate):
        raise TrashError("작업 폴더 밖의 파일은 지울 수 없습니다.")
    _no_links(root, candidate)
    if not candidate.exists():
        raise TrashError("그런 파일이 없습니다.")
    if not _inside(root, candidate.resolve()):
        raise TrashError("작업 폴더 밖의 파일은 지울 수 없습니다.")
    if not candidate.is_file():
        raise TrashError("파일이 아닙니다.")
    return candidate


def _free_name(target: Path) -> Path:
    """이미 있으면 ` (2)`, ` (3)` … 을 확장자 앞에 붙여 비어 있는 이름을 찾는다."""
    if not target.exists() and not target.is_symlink():
        return target
    n = 2
    while True:
        alt = target.with_name(f"{target.stem} ({n}){target.suffix}")
        if not alt.exists() and not alt.is_symlink():
            return alt
        n += 1


def _safe_parent(root: Path, parent: Path) -> None:
    """만들기 전에, 이미 있는 가장 가까운 상위 폴더가 작업 폴더 안(링크 아님)인지 확인한다."""
    existing = parent
    while not existing.exists() and not existing.is_symlink():
        existing = existing.parent
    if not _inside(root, Path(os.path.abspath(existing))):
        raise TrashError("작업 폴더 밖으로는 옮길 수 없습니다.")
    _no_links(root, Path(os.path.abspath(existing)))
    if not _inside(root, existing.resolve()):
        raise TrashError("작업 폴더 밖으로는 옮길 수 없습니다.")


def _copy_exclusive(src: Path, dest: Path) -> bool:
    """dest 를 배타적으로 만들어 복사한다. 이미 있으면 False, 실패하면 만든 dest 만 지운다."""
    try:
        writer = open(dest, "xb")  # noqa: SIM115 - closed below
    except FileExistsError:
        return False
    try:
        with writer, open(src, "rb") as reader:
            shutil.copyfileobj(reader, writer)
        shutil.copystat(src, dest)
    except OSError as exc:
        dest.unlink(missing_ok=True)
        raise TrashError("파일을 옮기지 못했습니다.") from exc
    return True


def _claim(src: Path, dest: Path) -> bool:
    """dest 를 덮어쓰지 않고 src 를 옮긴다. 이미 있으면 False."""
    try:
        os.link(src, dest)
    except FileExistsError:
        return False
    except OSError:
        if not _copy_exclusive(src, dest):
            return False
    try:
        src.unlink()
    except OSError as exc:
        dest.unlink(missing_ok=True)
        raise TrashError("파일을 옮기지 못했습니다.") from exc
    return True


def _move(root: Path, src: Path, dest: Path) -> Path:
    """dest 의 부모를 안전하게 만들고 덮어쓰지 않게 옮긴다. 실제 목적지를 돌려준다."""
    _safe_parent(root, dest.parent)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not _inside(root, dest.parent.resolve()):
        raise TrashError("작업 폴더 밖으로는 옮길 수 없습니다.")
    target = _free_name(dest)
    while not _claim(src, target):
        target = _free_name(dest)
    return target


def _meta_dir(root: Path) -> Path:
    """`.docmill` 폴더를 돌려준다 (없으면 만든다). 링크이거나 폴더가 아니면 거부한다."""
    meta = root / META_DIR
    if meta.is_symlink():
        raise TrashError("작업 폴더의 .docmill 폴더가 링크라서 쓸 수 없습니다.")
    try:
        meta.mkdir(exist_ok=True)
    except OSError as exc:
        raise TrashError("작업 폴더의 .docmill 폴더를 만들지 못했습니다.") from exc
    return meta


def _index_path(root: Path) -> Path:
    path = _meta_dir(root) / "trash-origins.json"
    if path.is_symlink():
        raise TrashError("휴지통 기록 파일이 링크라서 쓸 수 없습니다.")
    return path


def _read_index(root: Path) -> dict[str, str]:
    """휴지통 기록을 읽는다. 파일이 없으면 빈 기록, 읽을 수 없거나 깨졌으면 TrashError."""
    path = _index_path(root)
    try:
        fd = os.open(path, os.O_RDONLY | _NOFOLLOW)
    except FileNotFoundError:
        return {}
    except OSError as exc:
        raise TrashError("휴지통 기록을 읽지 못했습니다.") from exc
    try:
        with os.fdopen(fd, "rb") as handle:
            data = json.loads(handle.read().decode("utf-8"))
    except (OSError, ValueError) as exc:
        raise TrashError("휴지통 기록을 읽지 못했습니다.") from exc
    if not isinstance(data, dict) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in data.items()
    ):
        raise TrashError("휴지통 기록 형식이 맞지 않습니다.")
    return dict(data)


def _write_index(root: Path, index: dict[str, str]) -> None:
    """휴지통 경로 → 원래 상대 경로 대응을 저장한다 (정렬해 재현 가능).

    같은 폴더의 임시 파일을 배타적으로 만들어 쓴 뒤 이름 바꾸기로 교체하므로 링크를 따라가지 않는다.
    실패하면 OSError 를 그대로 낸다.
    """
    path = _index_path(root)
    if not index:
        path.unlink(missing_ok=True)
        return
    data = json.dumps(index, ensure_ascii=False, sort_keys=True).encode("utf-8")
    fd, name = tempfile.mkstemp(dir=path.parent, prefix="trash-origins.", suffix=".tmp")
    temp = Path(name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.replace(temp, path)
    except BaseException:
        temp.unlink(missing_ok=True)  # only the file this call created
        raise


def _try_lock(handle: Any) -> bool:
    if sys.platform == "win32":
        import msvcrt

        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        return True
    import fcntl

    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


def _unlock(handle: Any) -> None:
    if sys.platform == "win32":
        import msvcrt

        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        return
    import fcntl

    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


@contextlib.contextmanager
def _workspace_lock(root: Path) -> Iterator[None]:
    """같은 작업 폴더의 휴지통 기록을 동시에 고치지 않도록 프로세스 사이 잠금을 건다."""
    lock = _meta_dir(root) / "trash.lock"
    if lock.is_symlink():
        raise TrashError("휴지통 잠금 파일이 링크라서 쓸 수 없습니다.")
    try:
        fd = os.open(lock, os.O_RDWR | os.O_CREAT | _NOFOLLOW, 0o644)
    except OSError as exc:
        raise TrashError("휴지통 잠금 파일을 만들지 못했습니다.") from exc
    deadline = time.monotonic() + LOCK_TIMEOUT
    with os.fdopen(fd, "r+b") as handle:
        while not _try_lock(handle):
            if time.monotonic() >= deadline:
                raise TrashError("같은 작업 폴더의 다른 삭제·되돌리기가 끝나지 않았습니다.")
            time.sleep(0.05)
        try:
            yield
        finally:
            _unlock(handle)


def _in_meta(rel: Path) -> bool:
    """작업 폴더 기준 상대 경로가 `.docmill/` 아래(메타데이터)인지 본다."""
    return bool(rel.parts) and rel.parts[0] == META_DIR


def _save_or_undo(root: Path, index: dict[str, str], moved: Path, origin: Path) -> None:
    """기록을 저장한다. 실패하면 옮긴 파일을 원래 자리로 되돌리고 TrashError."""
    try:
        _write_index(root, index)
    except OSError as exc:
        where = moved.relative_to(root).as_posix()
        stuck = f"휴지통 기록을 저장하지 못했습니다. 파일은 {where}에 있습니다."
        try:
            undone = _claim(moved, origin)
        except (OSError, TrashError) as undo_exc:
            # undo_exc.__context__ keeps the original index write error.
            raise TrashError(stuck) from undo_exc
        if undone:
            raise TrashError("휴지통 기록을 저장하지 못해 파일을 원래 자리에 두었습니다.") from exc
        raise TrashError(stuck) from exc


def trash_file(path: str, workspace: str) -> str:
    """파일을 휴지통으로 옮기고 `{"path", "trash"}`(작업 폴더 기준 상대 경로) JSON을 돌려준다."""
    root = _root(workspace)
    _checked_file(root, path)
    with _workspace_lock(root):
        src = _checked_file(root, path)
        trash_root = root.joinpath(*TRASH_DIR)
        if _inside(trash_root, src):
            raise TrashError("이미 휴지통에 있는 파일입니다.")
        rel = src.relative_to(root)
        if _in_meta(rel):
            raise TrashError("docmill 관리 파일(.docmill)은 지울 수 없습니다.")
        index = _read_index(root)
        dest = _move(root, src, trash_root / rel)
        stored = dest.relative_to(root).as_posix()
        if dest != trash_root / rel:
            index[stored] = rel.as_posix()
        else:
            index.pop(stored, None)
        _save_or_undo(root, index, dest, src)
    return json.dumps(
        {"path": rel.as_posix(), "trash": stored},
        ensure_ascii=False,
    )


def restore_file(path: str, workspace: str) -> str:
    """휴지통 파일을 원래 위치로 되돌리고 `{"path", "trash"}` JSON을 돌려준다.

    원래 위치에 같은 이름이 이미 있으면 덮어쓰지 않고 ` (2)` 등을 붙인다.
    """
    root = _root(workspace)
    _checked_file(root, path)
    with _workspace_lock(root):
        src = _checked_file(root, path)
        trash_root = root.joinpath(*TRASH_DIR)
        if not _inside(trash_root, src) or src == trash_root:
            raise TrashError("휴지통 안의 파일이 아닙니다.")
        stored = src.relative_to(root).as_posix()
        index = _read_index(root)
        origin = index.pop(stored, None)
        rel = Path(origin) if origin else src.relative_to(trash_root)
        if ".." in rel.parts or rel.is_absolute():
            raise TrashError("작업 폴더 밖으로는 되돌릴 수 없습니다.")
        if _in_meta(rel):
            raise TrashError("docmill 관리 폴더(.docmill)로는 되돌릴 수 없습니다.")
        dest = _move(root, src, root / rel)
        _save_or_undo(root, index, dest, src)
    return json.dumps(
        {"path": dest.relative_to(root).as_posix(), "trash": stored},
        ensure_ascii=False,
    )
