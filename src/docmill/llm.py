"""공통 LLM 클라이언트 (FR-60).

`DOCMILL_LLM`으로 모델을 고른다: `ollama:<모델>` 또는 테스트용 `fake`.
FR-61 에이전트에서만 쓰며, 업무 도구의 결정적 결과에는 쓰지 않는다.
호출마다 모델·토큰 수·지연 시간을 실행 로그(SQLite)에 남긴다.
"""

from __future__ import annotations

import ipaddress
import json
import logging
import os
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from docmill import runlog

logger = logging.getLogger(__name__)

DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"
TIMEOUT_SECONDS = 120.0
_fake_index = 0


class LLMError(Exception):
    """LLM 호출 실패 (연결 실패, 외부 전송 차단, 설정 오류 등)."""


def _is_local_host(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _record(model: str, status: str, detail: str, tokens: tuple[int, int], ms: int) -> None:
    summary = f"model={model}, input_tokens={tokens[0]}, output_tokens={tokens[1]}"
    try:
        runlog.record_run(
            run_id=runlog.current_run_id() or runlog.new_run_id(),
            tool="llm_call",
            args_summary=summary,
            result=detail,
            status=status,
            duration_ms=ms,
            ai_used=True,
        )
    except Exception:  # logging must never break a call
        logger.exception("LLM 호출 로그 기록 실패")


def _count(text: str) -> int:
    return len(text.split())


def _fake(prompt: str) -> tuple[str, int, int]:
    global _fake_index
    path = os.environ.get("DOCMILL_LLM_FAKE_RESPONSES")
    if not path:
        raise LLMError("DOCMILL_LLM_FAKE_RESPONSES가 설정되지 않았습니다")
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise LLMError(f"응답 파일을 읽을 수 없습니다: {path}") from exc
    if not isinstance(data, list) or not all(isinstance(x, str) for x in data):
        raise LLMError("응답 파일은 문자열 배열이어야 합니다")
    if _fake_index >= len(data):
        raise LLMError("fake 응답을 모두 사용했습니다")
    text = data[_fake_index]
    _fake_index += 1
    return text, _count(prompt), _count(text)


def _ollama(model: str, prompt: str) -> tuple[str, int, int]:
    base = (os.environ.get("DOCMILL_OLLAMA_URL") or DEFAULT_OLLAMA_URL).rstrip("/")
    host = urlparse(base).hostname or ""
    if os.environ.get("DOCMILL_OFFLINE") == "1" and not _is_local_host(host):
        raise LLMError(f"오프라인 모드에서 외부 주소로 보낼 수 없어 차단했습니다: {base}")
    body = json.dumps({"model": model, "prompt": prompt, "stream": False}).encode("utf-8")
    req = urllib.request.Request(
        f"{base}/api/generate", data=body, headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_SECONDS) as resp:
            data: Any = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise LLMError(f"Ollama에 연결하지 못했습니다: {base} ({exc})") from exc
    if not isinstance(data, dict) or not isinstance(data.get("response"), str):
        raise LLMError(f"Ollama 응답 형식이 올바르지 않습니다: {base}")
    return (
        data["response"],
        int(data.get("prompt_eval_count") or _count(prompt)),
        int(data.get("eval_count") or _count(data["response"])),
    )


def _dispatch(spec: str, prompt: str) -> tuple[str, int, int]:
    if spec == "fake":
        return _fake(prompt)
    if spec.startswith("ollama:") and spec[len("ollama:") :]:
        return _ollama(spec[len("ollama:") :], prompt)
    raise LLMError(f"DOCMILL_LLM 값이 올바르지 않습니다: {spec!r} (ollama:<모델> 또는 fake)")


def complete(prompt: str) -> str:
    """프롬프트를 `DOCMILL_LLM`이 가리키는 모델에 보내 응답 글을 돌려준다. 실패는 `LLMError`."""
    spec = os.environ.get("DOCMILL_LLM", "")
    start = time.perf_counter()
    try:
        text, n_in, n_out = _dispatch(spec, prompt)
    except LLMError as exc:
        ms = int((time.perf_counter() - start) * 1000)
        _record(spec or "-", "error", str(exc), (0, 0), ms)
        raise
    _record(spec, "ok", f"{len(text)}자", (n_in, n_out), int((time.perf_counter() - start) * 1000))
    return text
