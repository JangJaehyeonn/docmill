"""근거 대조 규칙 (FR-61).

에이전트 답의 문장이 근거 청크와 맞는지 AI 없이 확인한다.
- 숫자: 문장의 숫자는 부호·바로 붙은 단위(`15일`, `-10억원`)까지 근거 글에 있어야 한다.
  근거의 같은 값에 다른 단위만 붙어 있으면(`제2조`의 2와 `2일`) 맞지 않는 것으로 본다.
- 문장: 문장의 핵심어(조사를 뗀 두 글자 이상 낱말)가 하나 이상 근거 글에 있어야 한다.
- 근거는 청크 목록으로 받는다. 문장의 숫자·핵심어가 여러 청크에 나뉘어 있어도 되며,
  검증과 출처 고르기는 같은 규칙(`sentence_support`)을 쓴다.
같은 입력이면 같은 결과를 낸다.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

NOT_FOUND = "문서에서 찾지 못했습니다."

_WORD = re.compile(r"[^\W\d_]+")
# A leading minus counts only when it is not glued to a word or number ("2026-12" is two numbers).
# Digits must not continue another number ("1,234" stays whole), but a list comma after a
# unit starts a new one ("15일,30일" is two numbers). A bare leading decimal point (".5") is
# part of the number, but a sentence-ending period glued to a word is not ("입니다.5일").
_NUMBER = re.compile(
    r"(?:(?<![\w.])([-−]))?"
    r"(?:(?<![\w.,])(\.\d+)|(?<!\d)(?<!\d[.,])(\d+(?:[.,]\d+)*))"
    r"([^\W\d_]+|%)?"
)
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


@dataclass(frozen=True)
class Quantity:
    """글에 나온 수치: 부호를 포함한 값과 바로 뒤에 붙은 단위(없으면 빈 글자)."""

    value: str
    unit: str


def quantities(text: str) -> list[Quantity]:
    """글에 나온 수치를 순서대로 돌려준다. 값은 쉼표를 떼고(`.5`는 `0.5`) 부호를 남긴다."""
    found = []
    for sign, fraction, digits, unit in _NUMBER.findall(text):
        number = "0" + fraction if fraction else digits.replace(",", "")
        value = ("-" if sign else "") + number
        found.append(Quantity(value, unit.lower()))
    return found


def numbers(text: str) -> list[str]:
    """글에 나온 숫자를 쉼표를 뗀 모양(음수면 `-` 포함)으로 순서대로 돌려준다."""
    return [q.value for q in quantities(text)]


def _units_match(claim: str, known: str) -> bool:
    # Korean units are glued to particles/endings ("15일입니다" vs "15일까지"), so the
    # unit's first letter decides: 일·원·억·조·% ... A bare number cannot be tied to a unit.
    return not claim or not known or claim[0] == known[0]


def quantity_in(claim: Quantity, text: str) -> bool:
    """수치가 같은 값·맞는 단위로 글에 있는가."""
    return any(
        q.value == claim.value and _units_match(claim.unit, q.unit) for q in quantities(text)
    )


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


def _shares_term(terms: list[str], text: str) -> bool:
    lower = text.lower()
    return any(t in lower for t in terms)


def sentence_support(sentence: str, chunks: Sequence[str]) -> tuple[str | None, list[int]]:
    """문장을 근거 청크들과 대조한다.

    맞으면 (None, 근거가 된 청크 순번), 아니면 (이유, [])를 돌려준다.
    수치는 각각 어느 한 청크에 같은 값·단위로 있어야 하고,
    핵심어는 하나 이상 어느 청크에 있어야 한다.
    """
    terms = key_terms(sentence)
    related = [n for n, text in enumerate(chunks) if not terms or _shares_term(terms, text)]
    if terms and not related:
        return "근거 문서에 없는 내용", []
    picked: set[int] = set()
    missing: list[str] = []
    for claim in quantities(sentence):
        holders = [n for n, text in enumerate(chunks) if quantity_in(claim, text)]
        if not holders:
            missing.append(claim.value + claim.unit[:1])
            continue
        # Prefer chunks that also talk about the same subject.
        picked.update([n for n in holders if n in related] or holders)
    if missing:
        return f"근거에 없는 숫자: {', '.join(missing)}", []
    if not picked:
        picked.update(related)
    return None, sorted(picked)


def check_sentence(sentence: str, chunks: Sequence[str]) -> str | None:
    """문장이 근거 청크와 맞으면 None, 아니면 이유를 돌려준다."""
    return sentence_support(sentence, chunks)[0]


def check_answer(draft: str, chunks: Sequence[str]) -> list[Mismatch]:
    """답의 문장마다 근거 청크와 대조해 맞지 않는 문장을 돌려준다."""
    found: list[Mismatch] = []
    for sentence in split_sentences(draft):
        if is_not_found(sentence):
            continue
        reason = check_sentence(sentence, chunks)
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


def supporting_indexes(sentences: Sequence[str], chunk_texts: Sequence[str]) -> list[int]:
    """문장들의 근거가 되는 청크 순번을 청크 순서대로 돌려준다 (검증과 같은 규칙)."""
    picked: set[int] = set()
    for sentence in sentences:
        reason, indexes = sentence_support(sentence, chunk_texts)
        if reason is None:
            picked.update(indexes)
    return sorted(picked)
