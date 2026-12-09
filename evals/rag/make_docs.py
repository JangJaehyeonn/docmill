"""평가용 가상 회사 문서를 결정적으로 만든다 (FR-63).

사용: `python evals/rag/make_docs.py` → `evals/rag/docs/`의 문서 4개를 다시 쓴다.
같은 입력이면 같은 바이트가 나오도록 zip 시각을 고정한다. 문서 속 회사와 숫자는 모두 지어낸 것이다.
"""

# ruff: noqa: E501

from __future__ import annotations

import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

OUT = Path(__file__).resolve().parent / "docs"
_STAMP = (2026, 1, 1, 0, 0, 0)
_XML = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
_REL = "http://schemas.openxmlformats.org/package/2006/relationships"
_OFFICE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"

REGULATIONS = [
    "한빛상사 취업규칙",
    "제1조(근무시간) 근무시간은 평일 09시부터 18시까지이며 점심시간 1시간은 근무시간에서 제외한다.",
    "제2조(연차휴가) 1년 이상 근무한 직원에게 연차휴가 15일을 주고, 3년을 넘기면 2년마다 1일씩 더한다.",
    "제3조(연차 사용) 연차휴가는 사용 3일 전까지 전자결재로 신청하며 남은 연차는 다음 해 1월 말까지 소멸한다.",
    "제4조(경조휴가) 본인 결혼 시 경조휴가 5일, 배우자 출산 시 10일, 부모 사망 시 5일을 준다.",
    "제5조(출장비) 국내 출장 숙박비는 1박 12만원까지, 식비는 하루 3만원까지 실비로 지급한다.",
    "제6조(해외출장) 해외 출장은 임원 승인 후 출발 14일 전까지 출장계획서를 제출해야 한다.",
    "제7조(재택근무) 재택근무는 주 2일까지 가능하며 전날 오후 5시까지 팀장에게 알려야 한다.",
    "제8조(보안) 고객 개인정보가 담긴 파일은 사내 문서함에만 저장하고 개인 메일로 보내지 않는다.",
    "제9조(장비) 업무용 노트북은 입사 시 지급하며 분실하면 즉시 정보보안팀에 신고한다.",
    "제10조(교육) 직원은 연 1회 정보보안 교육을 받아야 하고 미이수 시 성과급 지급을 보류한다.",
    "제11조(복지) 직원 건강검진은 2년에 한 번 회사가 전액 부담하며 가족 검진은 50%를 지원한다.",
    "제12조(징계) 무단결근이 3일 이상 이어지면 경고 조치 후 인사위원회에 회부한다.",
]

MINUTES = [
    "2026년 3월 경영회의 회의록",
    "일시: 2026년 3월 12일 오전 10시, 장소: 본사 대회의실, 참석자: 대표이사 김서연, 영업본부장 박도윤.",
    "안건 1. 부산 지점 신규 개설: 부산 지점은 2026년 5월 1일 개점하고 초기 인원은 8명으로 정했다.",
    "안건 2. 신제품 한빛노트 가격: 출시 가격은 월 9,900원으로 확정하고 첫 달은 무료로 제공한다.",
    "안건 3. 협력사 계약 갱신: 대한물류와의 계약은 2026년 6월 30일 만료이며 단가 3% 인하를 조건으로 갱신한다.",
    "안건 4. 보안 점검: 정보보안팀 이하윤 팀장이 4월 중 전 직원 대상 모의 훈련을 실시하기로 했다.",
    "결정 사항: 영업본부는 3월 28일까지 부산 지점 채용 계획서를 제출한다.",
    "다음 회의: 2026년 4월 9일 오전 10시.",
]

SALES_HEADER = ["지점", "매출(백만원)", "영업이익(백만원)"]
# One sheet per quarter keeps every row inside the 400-char excerpt of its chunk.
SALES = {
    "2026년 1분기": [
        ["서울", "1250", "180"],
        ["대전", "620", "70"],
        ["광주", "415", "32"],
        ["인천", "533", "57"],
        ["제주", "210", "-12"],
        ["대구", "377", "29"],
    ],
    "2026년 2분기": [
        ["서울", "1410", "215"],
        ["대전", "684", "88"],
        ["광주", "468", "41"],
        ["인천", "590", "66"],
        ["제주", "256", "9"],
        ["대구", "401", "35"],
    ],
}

SLIDES = [
    ["2026년 상반기 사업 보고", "한빛상사 경영기획팀"],
    ["상반기 핵심 성과", "전사 매출 7,214백만원 달성", "신규 고객 120곳 확보"],
    [
        "고객 만족도",
        "고객 만족도 조사 점수는 4.6점(5점 만점)",
        "재구매율은 72%로 전년보다 4%p 올랐다.",
    ],
    [
        "하반기 계획",
        "한빛노트 정식 출시는 9월 15일로 잡았다.",
        "해외 시장 진출은 베트남을 우선 검토한다.",
    ],
    [
        "위험 요인",
        "원자재 가격 상승으로 원가율이 2%p 오를 수 있다.",
        "핵심 개발자 3명의 이직 가능성을 관리한다.",
    ],
    ["예산", "하반기 마케팅 예산은 450백만원이다.", "연구개발 예산은 800백만원으로 편성했다."],
]


def _write(path: Path, parts: dict[str, str]) -> None:
    """파트 이름 순서를 고정해 zip을 쓴다."""
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, body in parts.items():
            info = zipfile.ZipInfo(name, _STAMP)
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, _XML + body)


def _root_rels(target: str, kind: str) -> str:
    return (
        f'<Relationships xmlns="{_REL}"><Relationship Id="rId1" '
        f'Type="{_OFFICE}/{kind}" Target="{target}"/></Relationships>'
    )


def make_docx(path: Path, paragraphs: list[str]) -> None:
    """문단 목록으로 최소 docx를 쓴다."""
    ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    body = "".join(f"<w:p><w:r><w:t>{escape(p)}</w:t></w:r></w:p>" for p in paragraphs)
    _write(
        path,
        {
            "[Content_Types].xml": (
                '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                '<Default Extension="xml" ContentType="application/xml"/>'
                '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
                "</Types>"
            ),
            "_rels/.rels": _root_rels("word/document.xml", "officeDocument"),
            "word/document.xml": f'<w:document xmlns:w="{ns}"><w:body>{body}</w:body></w:document>',
        },
    )


def _sheet_xml(ns: str, rows: list[list[str]]) -> str:
    cells = []
    for r, row in enumerate(rows, start=1):
        cols = "".join(
            f'<c r="{"ABCDEFG"[c]}{r}" t="inlineStr"><is><t>{escape(v)}</t></is></c>'
            for c, v in enumerate(row)
        )
        cells.append(f'<row r="{r}">{cols}</row>')
    return f'<worksheet xmlns="{ns}"><sheetData>{"".join(cells)}</sheetData></worksheet>'


def make_xlsx(path: Path, sheets: dict[str, list[list[str]]]) -> None:
    """시트마다 첫 줄이 머리글인 표로 최소 xlsx를 쓴다 (숫자도 글로 적어 읽기만 한다)."""
    ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    names = list(sheets)
    entries = "".join(
        f'<sheet name="{escape(n)}" sheetId="{i}" r:id="rId{i}"/>' for i, n in enumerate(names, 1)
    )
    rels = "".join(
        f'<Relationship Id="rId{i}" Type="{_OFFICE}/worksheet" Target="worksheets/sheet{i}.xml"/>'
        for i in range(1, len(names) + 1)
    )
    parts = {
        "[Content_Types].xml": (
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            "</Types>"
        ),
        "_rels/.rels": _root_rels("xl/workbook.xml", "officeDocument"),
        "xl/workbook.xml": (
            f'<workbook xmlns="{ns}" xmlns:r="{_OFFICE}"><sheets>{entries}</sheets></workbook>'
        ),
        "xl/_rels/workbook.xml.rels": f'<Relationships xmlns="{_REL}">{rels}</Relationships>',
    }
    for i, name in enumerate(names, 1):
        parts[f"xl/worksheets/sheet{i}.xml"] = _sheet_xml(ns, sheets[name])
    _write(path, parts)


def make_pptx(path: Path, slides: list[list[str]]) -> None:
    """슬라이드마다 글 상자 하나(문단 여러 개)를 둔 최소 pptx를 쓴다."""
    a = "http://schemas.openxmlformats.org/drawingml/2006/main"
    p = "http://schemas.openxmlformats.org/presentationml/2006/main"
    parts: dict[str, str] = {
        "[Content_Types].xml": (
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            "</Types>"
        ),
        "_rels/.rels": _root_rels("ppt/presentation.xml", "officeDocument"),
    }
    ids, rels = [], []
    for n, lines in enumerate(slides, start=1):
        paras = "".join(f"<a:p><a:r><a:t>{escape(t)}</a:t></a:r></a:p>" for t in lines)
        parts[f"ppt/slides/slide{n}.xml"] = (
            f'<p:sld xmlns:a="{a}" xmlns:p="{p}"><p:cSld><p:spTree><p:sp><p:txBody>'
            f"{paras}</p:txBody></p:sp></p:spTree></p:cSld></p:sld>"
        )
        ids.append(f'<p:sldId id="{255 + n}" r:id="rId{n}"/>')
        rels.append(
            f'<Relationship Id="rId{n}" Type="{_OFFICE}/slide" Target="slides/slide{n}.xml"/>'
        )
    parts["ppt/presentation.xml"] = (
        f'<p:presentation xmlns:p="{p}" xmlns:r="{_OFFICE}"><p:sldIdLst>{"".join(ids)}</p:sldIdLst>'
        "</p:presentation>"
    )
    parts["ppt/_rels/presentation.xml.rels"] = (
        f'<Relationships xmlns="{_REL}">{"".join(rels)}</Relationships>'
    )
    _write(path, parts)


def main() -> None:
    """문서 4개를 `evals/rag/docs/`에 쓴다."""
    OUT.mkdir(exist_ok=True)
    make_docx(OUT / "취업규칙.docx", REGULATIONS)
    make_docx(OUT / "경영회의_2026-03.docx", MINUTES)
    sheets = {name: [SALES_HEADER, *rows] for name, rows in SALES.items()}
    make_xlsx(OUT / "지점별_실적_2026.xlsx", sheets)
    make_pptx(OUT / "상반기_사업보고.pptx", SLIDES)


if __name__ == "__main__":
    main()
