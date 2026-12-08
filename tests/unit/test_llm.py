"""FR-60 공통 LLM 클라이언트 단위 테스트."""

from __future__ import annotations

import http.client
import http.server
import json
import threading
import urllib.request
from pathlib import Path

import pytest

from docmill import llm


def test_fake_in_order_and_exhaustion(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    resp = tmp_path / "r.json"
    resp.write_text(json.dumps(["a", "b"]), encoding="utf-8")
    monkeypatch.setenv("DOCMILL_HOME", str(tmp_path))
    monkeypatch.setenv("DOCMILL_LLM", "fake")
    monkeypatch.setenv("DOCMILL_LLM_FAKE_RESPONSES", str(resp))
    monkeypatch.setattr(llm, "_fake_index", 0)
    assert [llm.complete("x"), llm.complete("y")] == ["a", "b"]
    with pytest.raises(llm.LLMError):
        llm.complete("z")


def test_invalid_spec(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DOCMILL_HOME", str(tmp_path))
    monkeypatch.setenv("DOCMILL_LLM", "bogus")
    with pytest.raises(llm.LLMError):
        llm.complete("x")


def test_offline_blocks_external(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DOCMILL_HOME", str(tmp_path))
    monkeypatch.setenv("DOCMILL_LLM", "ollama:m")
    monkeypatch.setenv("DOCMILL_OLLAMA_URL", "http://example.com:11434")
    monkeypatch.setenv("DOCMILL_OFFLINE", "1")
    with pytest.raises(llm.LLMError, match=r"example\.com"):
        llm.complete("x")


def test_bad_url_becomes_llm_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DOCMILL_HOME", str(tmp_path))
    monkeypatch.setenv("DOCMILL_LLM", "ollama:m")
    monkeypatch.setenv("DOCMILL_OLLAMA_URL", "http://[bad")
    with pytest.raises(llm.LLMError, match=r"\[bad"):
        llm.complete("x")


def test_incomplete_read_becomes_llm_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*args: object, **kwargs: object) -> None:
        raise http.client.IncompleteRead(b"")

    monkeypatch.setenv("DOCMILL_HOME", str(tmp_path))
    monkeypatch.setenv("DOCMILL_LLM", "ollama:m")
    monkeypatch.setattr(urllib.request, "urlopen", boom)
    with pytest.raises(llm.LLMError):
        llm.complete("x")


def test_offline_rejects_redirect(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            self.send_response(302)
            self.send_header("Location", "http://example.com/")
            self.end_headers()

        def log_message(self, *args: object) -> None:
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("DOCMILL_HOME", str(tmp_path))
    monkeypatch.setenv("DOCMILL_LLM", "ollama:m")
    monkeypatch.setenv("DOCMILL_OLLAMA_URL", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setenv("DOCMILL_OFFLINE", "1")
    try:
        with pytest.raises(llm.LLMError):
            llm.complete("x")
    finally:
        server.shutdown()
        server.server_close()


def _serve(body: bytes) -> http.server.HTTPServer:
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args: object) -> None:
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def test_bad_token_count_becomes_llm_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    server = _serve(b'{"response":"ok","prompt_eval_count":"bad","eval_count":1}')
    monkeypatch.setenv("DOCMILL_HOME", str(tmp_path))
    monkeypatch.setenv("DOCMILL_LLM", "ollama:m")
    monkeypatch.setenv("DOCMILL_OLLAMA_URL", f"http://127.0.0.1:{server.server_port}")
    try:
        with pytest.raises(llm.LLMError, match="토큰 수"):
            llm.complete("x")
    finally:
        server.shutdown()
        server.server_close()


def test_offline_ignores_env_proxy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    server = _serve(b'{"response":"ok","prompt_eval_count":1,"eval_count":1}')
    monkeypatch.setenv("DOCMILL_HOME", str(tmp_path))
    monkeypatch.setenv("DOCMILL_LLM", "ollama:m")
    monkeypatch.setenv("DOCMILL_OLLAMA_URL", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setenv("DOCMILL_OFFLINE", "1")
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:9")
    monkeypatch.delenv("no_proxy", raising=False)
    monkeypatch.delenv("NO_PROXY", raising=False)
    try:
        assert llm.complete("x") == "ok"
    finally:
        server.shutdown()
        server.server_close()


def test_server_token_count_zero_is_kept(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    server = _serve(b'{"response":"cached reply","prompt_eval_count":0,"eval_count":0}')
    monkeypatch.setenv("DOCMILL_OLLAMA_URL", f"http://127.0.0.1:{server.server_port}")
    try:
        assert llm._ollama("m", "hello world") == ("cached reply", 0, 0)
    finally:
        server.shutdown()
        server.server_close()


def test_missing_token_count_falls_back_to_word_count(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server = _serve(b'{"response":"cached reply"}')
    monkeypatch.setenv("DOCMILL_OLLAMA_URL", f"http://127.0.0.1:{server.server_port}")
    try:
        assert llm._ollama("m", "hello world again") == ("cached reply", 3, 2)
    finally:
        server.shutdown()
        server.server_close()
