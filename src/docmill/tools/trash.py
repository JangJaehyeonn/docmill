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


def _checked_file(root: Path, path: str) -> Path:
    """작업 폴더 안의 실제 파일(링크 아님)만 돌려준다. 아니면 TrashError."""
    raw = Path(path)
    candidate = Path(os.path.abspath(raw if raw.is_absolute() else root / raw))
    if not _inside(root, candidate):
        raise TrashError("작업 폴더 밖의 파일은 지울 수 없습니다.")
    if candidate.is_symlink():
        raise TrashError("링크 파일은 지울 수 없습니다.")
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


def _move(root: Path, src: Path, dest: Path) -> None:
    """dest 의 부모 폴더가 작업 폴더 안(링크 아님)인지 확인하고 만들어 옮긴다."""
    parent = dest.parent
    parent.mkdir(parents=True, exist_ok=True)
    if not _inside(root, parent.resolve()):
        raise TrashError("작업 폴더 밖으로는 옮길 수 없습니다.")
    shutil.move(str(src), str(_free_name(dest)))


def trash_file(path: str, workspace: str) -> str:
    """파일을 휴지통으로 옮기고 `{"path", "trash"}`(작업 폴더 기준 상대 경로) JSON을 돌려준다."""
    root = _root(workspace)
    src = _checked_file(root, path)
    trash_root = root.joinpath(*TRASH_DIR)
    if _inside(trash_root, src):
        raise TrashError("이미 휴지통에 있는 파일입니다.")
    rel = src.relative_to(root)
    dest = _free_name(trash_root / rel)
    _move(root, src, dest)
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
    rel = src.relative_to(trash_root)
    dest = _free_name(root / rel)
    if not _inside(root, Path(os.path.abspath(dest))):
        raise TrashError("작업 폴더 밖으로는 되돌릴 수 없습니다.")
    _move(root, src, dest)
    return json.dumps(
        {"path": dest.relative_to(root).as_posix(), "trash": src.relative_to(root).as_posix()},
        ensure_ascii=False,
    )
