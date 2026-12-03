"""`compare_periods` 업무 도구 (FR-54).

이번 달과 지난달 엑셀을 group_by 열 기준 value 합계로 비교한다. 규칙 기반이며(AI·엔진 호출 없음)
같은 입력이면 같은 결과를 낸다. 결과 첫 시트는 `구분·전월·당월·증감·증감률`이고, 행은 이번 달에
처음 나온 순서 뒤에 지난달에만 있는 구분이 붙는다. 전월·당월 칸의 출처는 결과 옆
`<결과>.provenance.json`의 `numbers`에 기록한다 (FR-21 형식, FR-37로 갱신 가능).
"""

from __future__ import annotations

import json
import shutil
import tempfile
import zipfile
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

from docmill.runlog import current_run_id, new_run_id
from docmill.tools.compare import _sheet_parts
from docmill.tools.consolidate import (
    Cell,
    ConsolidateError,
    _stage_input,
    _write_xlsx,
    read_first_sheet,
)
from docmill.tools.provenance import column_letter, dump, provenance_path

HEADER = ["구분", "전월", "당월", "증감", "증감률"]
RESULT_SHEET = "기간 비교"


@dataclass
class Period:
    """한 달 파일에서 읽은 구분별 합계와 출처 정보."""

    totals: dict[str, Decimal]
    file: str
    sheet: str
    keys: str
    values: str
    excluded: list[int]


def _sheet_name(path: Path) -> str:
    with zipfile.ZipFile(path) as archive:
        return _sheet_parts(archive)[0][0]


def _find(headers: dict[int, str], name: str, label: str, path: Path) -> int:
    for col in sorted(headers):
        if headers[col] == name:
            return col
    raise ConsolidateError("read", f"{label} 파일에 '{name}' 열이 없다: {path.name}")


def read_period(path: Path, group_by: str, value: str, label: str, work: Path) -> Period:
    """파일 첫 시트에서 group_by별 value 합계를 구한다 (구분은 앞뒤 공백 제거)."""
    if path.suffix.lower() != ".xlsx" or not path.is_file():
        raise ConsolidateError("read", f"읽을 수 있는 .xlsx 파일이 아니다: {path}")
    staged = _stage_input(work, 0 if label == "당월" else 1, path)
    grid = read_first_sheet(staged)
    headers = {c: x.text.strip() for c, x in grid.get(1, {}).items()}
    gcol, vcol = _find(headers, group_by, label, path), _find(headers, value, label, path)
    totals: dict[str, Decimal] = {}
    excluded: list[int] = []
    rows = sorted(r for r in grid if r > 1)
    for r in rows:
        key: Cell | None = grid[r].get(gcol)
        num: Cell | None = grid[r].get(vcol)
        if key is None or not key.text.strip() or num is None or num.number is None:
            excluded.append(r)
            continue
        name = key.text.strip()
        totals[name] = totals.get(name, Decimal(0)) + _dec(num.number)
    last = max([*rows, 2])
    g, v = column_letter(gcol), column_letter(vcol)
    sheet = _sheet_name(staged)
    return Period(totals, str(path), sheet, f"{g}2:{g}{last}", f"{v}2:{v}{last}", excluded)


def _dec(value: float | Decimal) -> Decimal:
    """float의 최단 표기(repr)로 Decimal을 만들어 이진 오차를 피한다."""
    return value if isinstance(value, Decimal) else Decimal(repr(value))


def _pct(change: float | Decimal, previous: float | Decimal) -> float | None:
    """증감률(%)을 소수 첫째 자리로 반올림한다. 전월이 0이면 None."""
    if previous == 0:
        return None
    exact = _dec(change) / _dec(previous) * 100
    return float(exact.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


def build_rows(current: Period, previous: Period) -> list[dict[str, Any]]:
    """이번 달 등장 순서 → 지난달에만 있는 구분 순서로 비교 행을 만든다."""
    names = list(current.totals) + [n for n in previous.totals if n not in current.totals]
    rows = []
    for name in names:
        prev = previous.totals.get(name, Decimal(0))
        cur = current.totals.get(name, Decimal(0))
        change = cur - prev
        rows.append(
            {
                "group": name,
                "previous": float(prev),
                "current": float(cur),
                "change": float(change),
                "change_pct": _pct(change, prev),
            }
        )
    return rows


def _source(period: Period, name: str) -> dict[str, Any]:
    src: dict[str, Any] = {
        "file": period.file,
        "sheet": period.sheet,
        "aggregation": "sumif",
        "range": period.values,
        "criteria_range": period.keys,
        "criteria": name,
        "normalize": "strip",
    }
    if period.excluded:
        src["excluded_rows"] = period.excluded
    return src


def _shown(value: float) -> int | float:
    return int(value) if value == int(value) else value


def _numbers(rows: list[dict[str, Any]], current: Period, previous: Period) -> list[dict[str, Any]]:
    entries = []
    for r, row in enumerate(rows, start=2):
        for col, field, period in ((2, "previous", previous), (3, "current", current)):
            entries.append(
                {
                    "value": _shown(row[field]),
                    "kind": "table",
                    "location": {"sheet": RESULT_SHEET, "cell": f"{column_letter(col)}{r}"},
                    "source": _source(period, row["group"]),
                }
            )
    return entries


def _publish(work: Path, out_path: Path, rows: list[Any], numbers: list[dict[str, Any]]) -> None:
    staged = work / "out" / out_path.name
    staged.parent.mkdir(parents=True)
    _write_xlsx(staged, rows, RESULT_SHEET)
    provenance_path(staged).write_bytes(dump(numbers))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(staged, out_path)
    shutil.copyfile(provenance_path(staged), provenance_path(out_path))


def compare(
    current: str, previous: str, group_by: str, value: str, out: str, threshold: float
) -> dict[str, Any]:
    """두 달 파일을 비교해 out에 쓰고 rows·outliers·new·dropped를 돌려준다."""
    with tempfile.TemporaryDirectory(prefix="docmill-periods-") as tmp:
        work = Path(tmp)
        cur = read_period(Path(current), group_by, value, "당월", work)
        prev = read_period(Path(previous), group_by, value, "전월", work)
        rows = build_rows(cur, prev)
        sheet: list[list[Any]] = [list(HEADER)]
        for row in rows:
            sheet.append(
                [row["group"], row["previous"], row["current"], row["change"], row["change_pct"]]
            )
        _publish(work, Path(out), sheet, _numbers(rows, cur, prev))
    return {
        "output": out,
        "rows": rows,
        "outliers": [
            r for r in rows if r["change_pct"] is not None and abs(r["change_pct"]) >= threshold
        ],
        "new": [n for n in cur.totals if n not in prev.totals],
        "dropped": [n for n in prev.totals if n not in cur.totals],
    }


def compare_periods(
    current: str,
    previous: str,
    group_by: str,
    value: str,
    out: str,
    threshold: float = 30,
) -> str:
    """이번 달과 지난달 엑셀을 group_by 열 기준 value 합계로 비교한다 (규칙 기반, AI 없음).

    결과 xlsx 첫 시트는 `구분·전월·당월·증감·증감률`이다. 행은 이번 달에 처음 나온 순서, 지난달에만
    있는 구분은 그 뒤다. 없는 쪽 합계는 0, 증감은 당월-전월, 증감률은 (당월-전월)/전월×100을
    소수 첫째 자리로 반올림하며 전월이 0이면 비운다. 결과 JSON은 rows·outliers(|증감률| ≥
    threshold)·new(이번 달에만)·dropped(지난달에만)를 담고, 전월·당월 칸의 출처는
    `<out>.provenance.json`에 기록한다. 실패하면 error와 step을 담는다.
    """
    run_id = current_run_id() or new_run_id()
    try:
        result = compare(current, previous, group_by, value, out, threshold)
    except ConsolidateError as exc:
        result = {"error": exc.message, "step": exc.step}
    except Exception as exc:  # file failures must not kill the server
        result = {"error": f"{type(exc).__name__}: {exc}", "step": "unexpected"}
    result["run_id"] = run_id
    return json.dumps(result, ensure_ascii=False)
