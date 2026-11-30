"""작업 폴더 파일 삭제(휴지통)와 되돌리기 (FR-51).

파일을 지우지 않고 `<작업 폴더>/.docmill/trash/` 아래로 원래 상대 경로를 유지해 옮긴다.
이름이 겹치면 `이름 (2).확장자`처럼 번호를 붙인다.
작업 폴더 밖(`..`·절대 경로·링크 포함)은 거부한다.
AI는 부르지 않으며, 현재 시각·난수는 쓰지 않는다.
"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

TRASH_DIR = (".docmill", "trash")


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


def _claim(src: Path, dest: Path) -> bool:
    """dest 를 덮어쓰지 않고 src 를 옮긴다. 이미 있으면 False."""
    try:
        os.link(src, dest)
    except FileExistsError:
        return False
    except OSError:
        try:
            with open(src, "rb") as r, open(dest, "xb") as w:
                shutil.copyfileobj(r, w)
        except FileExistsError:
            return False
        shutil.copystat(src, dest)
    src.unlink()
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


def _index_path(root: Path) -> Path:
    return root / ".docmill" / "trash-origins.json"


def _read_index(root: Path) -> dict[str, str]:
    try:
        data = json.loads(_index_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}


def _write_index(root: Path, index: dict[str, str]) -> None:
    """휴지통 경로 → 원래 상대 경로 대응을 저장한다 (정렬해 재현 가능)."""
    path = _index_path(root)
    if not index:
        path.unlink(missing_ok=True)
        return
    path.write_text(json.dumps(index, ensure_ascii=False, sort_keys=True), encoding="utf-8")


def trash_file(path: str, workspace: str) -> str:
    """파일을 휴지통으로 옮기고 `{"path", "trash"}`(작업 폴더 기준 상대 경로) JSON을 돌려준다."""
    root = _root(workspace)
    src = _checked_file(root, path)
    trash_root = root.joinpath(*TRASH_DIR)
    if _inside(trash_root, src):
        raise TrashError("이미 휴지통에 있는 파일입니다.")
    rel = src.relative_to(root)
    dest = _move(root, src, trash_root / rel)
    index = _read_index(root)
    stored = dest.relative_to(root).as_posix()
    if dest != trash_root / rel:
        index[stored] = rel.as_posix()
    else:
        index.pop(stored, None)
    _write_index(root, index)
    return json.dumps(
        {"path": rel.as_posix(), "trash": dest.relative_to(root).as_posix()},
        ensure_ascii=False,
    )


def restore_file(path: str, workspace: str) -> str:
    """휴지통 파일을 원래 위치로 되돌리고 `{"path", "trash"}` JSON을 돌려준다.

    원래 위치에 같은 이름이 이미 있으면 덮어쓰지 않고 ` (2)` 등을 붙인다.
    """
    root = _root(workspace)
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
    dest = _move(root, src, root / rel)
    _write_index(root, index)
    return json.dumps(
        {"path": dest.relative_to(root).as_posix(), "trash": src.relative_to(root).as_posix()},
        ensure_ascii=False,
    )
