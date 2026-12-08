"""근거 대조 규칙 (FR-61).

에이전트 답의 문장이 근거 청크와 맞는지 AI 없이 확인한다.
- 숫자: 문장의 숫자는 모두 근거 글에 있어야 한다.
- 문장: 문장의 핵심어(조사를 뗀 두 글자 이상 낱말)가 하나 이상 근거 글에 있어야 한다.
같은 입력이면 같은 결과를 낸다.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

NOT_FOUND = "문서에서 찾지 못했습니다."

_WORD = re.compile(r"\b[^\W\d_]\w*")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
_SENTENCE_END = re.compile(r"(?<=[.!?。])\s+|\n+")
# Longest first so "에서" is stripped before "서".
_PARTICLES = (
    "으로부터",
    "에서는",
    "까지는",
    "에게서",
    "까지",
    "부터",
    "에서",
    "에게",
    "으로",
    "이나",
    "이며",
    "보다",
    "처럼",
    "마다",
    "은",
    "는",
    "이",
    "가",
    "을",
    "를",
    "의",
    "에",
    "도",
    "로",
    "와",
    "과",
    "만",
    "나",
)
# Question words, auxiliaries and verb endings that say nothing about the content.
_STOPWORDS = frozenset(
    {
        "무엇",
        "어떻게",
        "얼마",
        "얼마나",
        "언제",
        "어디",
        "누구",
        "며칠",
        "몇",
        "알려",
        "알려줘",
        "주세요",
        "있나",
        "있나요",
        "있는",
        "있다",
        "있습니다",
        "없나",
        "없다",
        "없습니다",
        "합니다",
        "한다",
        "하나",
        "되나",
        "된다",
        "됩니다",
        "인가",
        "인가요",
        "입니다",
        "이다",
        "그리고",
        "또는",
        "the",
        "and",
        "what",
        "how",
    }
)
_ENDINGS = ("습니다", "니다", "나요", "까요", "는가", "인가", "한가")


def _stem(word: str) -> str:
    for particle in _PARTICLES:
        if word.endswith(particle) and len(word) - len(particle) >= 2:
            return word[: -len(particle)]
    return word


def key_terms(text: str) -> list[str]:
    """내용을 나타내는 핵심어를 순서대로(중복 없이) 뽑는다. 조사·질문어·어미는 뺀다."""
    terms: list[str] = []
    for raw in _WORD.findall(text.lower()):
        if raw in _STOPWORDS or raw.endswith(_ENDINGS):
            continue
        term = _stem(raw)
        if len(term) >= 2 and term not in _STOPWORDS and term not in terms:
            terms.append(term)
    return terms


def numbers(text: str) -> list[str]:
    """글에 나온 숫자를 쉼표를 뗀 모양으로 순서대로 돌려준다."""
    return [n.replace(",", "") for n in _NUMBER.findall(text)]


def split_sentences(text: str) -> list[str]:
    """답 글을 문장으로 나눈다 (빈 문장은 뺀다)."""
    return [s.strip() for s in _SENTENCE_END.split(text) if s.strip()]


def is_relevant(question: str, evidence: str) -> bool:
    """근거 글에 질문의 핵심어가 하나라도 있는가."""
    lower = evidence.lower()
    return any(term in lower for term in key_terms(question))


def is_not_found(sentence: str) -> bool:
    """'문서에서 찾지 못했습니다' 문장인가 (근거가 필요 없는 문장)."""
    return NOT_FOUND.rstrip(".") in sentence


@dataclass(frozen=True)
class Mismatch:
    """근거와 맞지 않는 문장과 그 이유."""

    sentence: str
    reason: str


def check_sentence(sentence: str, evidence: str) -> str | None:
    """문장이 근거와 맞으면 None, 아니면 이유를 돌려준다."""
    known = set(numbers(evidence))
    missing = [n for n in numbers(sentence) if n not in known]
    if missing:
        return f"근거에 없는 숫자: {', '.join(missing)}"
    terms = key_terms(sentence)
    lower = evidence.lower()
    if terms and not any(t in lower for t in terms):
        return "근거 문서에 없는 내용"
    return None


def check_answer(draft: str, evidence: str) -> list[Mismatch]:
    """답의 문장마다 근거와 대조해 맞지 않는 문장을 돌려준다."""
    found: list[Mismatch] = []
    for sentence in split_sentences(draft):
        if is_not_found(sentence):
            continue
        reason = check_sentence(sentence, evidence)
        if reason is not None:
            found.append(Mismatch(sentence, reason))
    return found


def location_label(location: dict[str, Any]) -> str:
    """청크 위치를 사람이 읽는 문구로 바꾼다 (studio 문장 출처와 같은 꼴)."""
    rng = location.get("range")
    if isinstance(rng, str) and rng:
        sheet = location.get("sheet")
        return f"{sheet}!{rng}" if isinstance(sheet, str) and sheet else rng
    slide = location.get("slide")
    if isinstance(slide, int):
        return f"슬라이드 {slide}"
    first = location.get("paragraph")
    if isinstance(first, int):
        last = location.get("paragraph_end")
        if isinstance(last, int) and last > first:
            return f"{first + 1}~{last + 1}번째 문단"
        return f"{first + 1}번째 문단"
    return "위치 정보 없음"


def supports(sentence: str, chunk_text: str) -> bool:
    """청크가 문장의 근거가 되는가 (숫자가 모두 있고 핵심어가 하나 이상 겹친다)."""
    lower = chunk_text.lower()
    known = set(numbers(chunk_text))
    if any(n not in known for n in numbers(sentence)):
        return False
    terms = key_terms(sentence)
    return not terms or any(t in lower for t in terms)


def supporting_indexes(sentences: Sequence[str], chunk_texts: Sequence[str]) -> list[int]:
    """문장들의 근거가 되는 청크 순번을 청크 순서대로 돌려준다."""
    return [n for n, text in enumerate(chunk_texts) if any(supports(s, text) for s in sentences)]
