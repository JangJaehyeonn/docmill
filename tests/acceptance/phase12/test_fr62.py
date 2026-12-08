"""FR-62 사내 설치 번들 (온프레미스 compose) 인수 테스트 (초안).

필요한 샘플: 없음 (docx를 테스트가 만든다). Docker·docker compose가 필요하다 (CI는 항상 띄운다).
가정 (구현 방법이 정해지면 맞춰 고친다):
- `deploy/onprem/compose.yaml` 서비스: docmill(MCP, 컨테이너 포트 8000), postgres, ollama.
  테스트가 DOCMILL_HTTP_TOKEN·DOCMILL_HTTP_PORT(호스트 포트)·DOCMILL_WORKSPACE(볼륨)·DOCMILL_LLM=fake를 환경으로 넘긴다.
- postgres 컨테이너의 사용자·DB 이름은 환경 변수 POSTGRES_USER·POSTGRES_DB (기본 docmill).
- docmill 컨테이너 안에서 `python -m docmill.cli`로 색인·검색을 돌릴 수 있고, DOCMILL_DATABASE_URL이 postgres 주소다.
  (CLI 하위 명령 `index`·`search`는 아직 정해지지 않아 MCP 도구 함수를 직접 부른다.)
- compose에 `internal: true` 네트워크(인터넷 차단)가 있고 postgres는 그 네트워크에 붙는다.
  docmill은 그 네트워크와 호스트 포트를 여는 네트워크에 함께 붙는다 (internal 네트워크만으로는 포트를 열 수 없다).
- docmill 이미지 안의 `python`은 docmill이 설치된 파이썬이다 (예: PATH에 /app/.venv/bin).
- 내부 네트워크 확인은 같은 이미지를 internal 네트워크에만 붙여 `docker run`으로 한 번 더 띄워서 한다.
- `docmill bundle export --dry-run`은 이미지·모델 목록과 `sha256:` 다이제스트를 stdout에 낸다.
"""

# ruff: noqa: E501

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import zipfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

import pytest

REPO = Path(__file__).resolve().parents[3]
COMPOSE = REPO / "deploy" / "onprem" / "compose.yaml"
TOKEN = "test-token-not-real"


def make_docx(path: Path, paragraphs: list[str]) -> Path:
    body = "".join(f"<w:p><w:r><w:t>{escape(t)}</w:t></w:r></w:p>" for t in paragraphs)
    ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    doc = f'<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="{ns}"><w:body>{body}</w:body></w:document>'
    types = (
        '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>'
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>'
    )
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", types)
        z.writestr("_rels/.rels", rels)
        z.writestr("word/document.xml", doc)
    return path


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _compose(
    env: dict[str, str], *args: str, timeout: int = 900
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["docker", "compose", "-p", "docmill-onprem-test", "-f", str(COMPOSE), *args],
        env={**os.environ, **env},
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def _get(url: str, headers: dict[str, str] | None = None) -> int:
    req = urllib.request.Request(url, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return int(r.status)
    except urllib.error.HTTPError as e:
        return int(e.code)


@pytest.fixture
def stack(tmp_path: Path) -> Iterator[tuple[dict[str, str], int]]:
    assert COMPOSE.exists(), "deploy/onprem/compose.yaml이 없다"
    ws = tmp_path / "ws"
    ws.mkdir()
    make_docx(ws / "휴가규정.docx", ["휴가 규정", "연차는 1년에 최대 15일까지 쓸 수 있다."])
    port = _free_port()
    env = {
        "DOCMILL_HTTP_TOKEN": TOKEN,
        "DOCMILL_HTTP_PORT": str(port),
        "DOCMILL_WORKSPACE": str(ws),
        "DOCMILL_LLM": "fake",
        "DOCMILL_EMBEDDER": "hash",
    }
    try:
        up = _compose(env, "up", "-d", "--wait")
        assert up.returncode == 0, up.stderr
        yield env, port
    finally:
        _compose(env, "down", "-v")


_PY_INDEX_SEARCH = (
    "from docmill.tools.search import index_workspace, search_docs;"
    "print(index_workspace('/workspace'));print(search_docs('연차는 며칠까지', '/workspace'))"
)


@pytest.mark.fr("FR-62")
def test_healthz_200_and_pgvector_enabled(stack: tuple[dict[str, str], int]) -> None:
    env, port = stack
    deadline = time.monotonic() + 120
    status = 0
    while time.monotonic() < deadline and status != 200:
        try:
            status = _get(f"http://127.0.0.1:{port}/healthz")
        except OSError:
            time.sleep(2)
    assert status == 200
    sql = 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -tAc "SELECT extname FROM pg_extension"'
    out = _compose(env, "exec", "-T", "postgres", "sh", "-c", sql)
    assert out.returncode == 0, out.stderr
    assert "vector" in out.stdout.split()


@pytest.mark.fr("FR-62")
def test_index_and_search_work_on_postgres(stack: tuple[dict[str, str], int]) -> None:
    env, _ = stack
    url = _compose(env, "exec", "-T", "docmill", "sh", "-c", "echo $DOCMILL_DATABASE_URL")
    assert url.stdout.strip().startswith("postgres"), url.stdout
    out = _compose(env, "exec", "-T", "docmill", "python", "-c", _PY_INDEX_SEARCH)
    assert out.returncode == 0, out.stderr
    assert "휴가규정.docx" in out.stdout


_PY_OFFLINE_CHECK = (
    "import urllib.request\n"
    "try:\n"
    "    urllib.request.urlopen('https://example.com', timeout=5)\n"
    "    print('NET_OPEN')\n"
    "except Exception:\n"
    "    print('NET_BLOCKED')\n"
)


@pytest.mark.fr("FR-62")
def test_docmill_container_on_internal_network_still_works(
    stack: tuple[dict[str, str], int], tmp_path: Path
) -> None:
    env, _ = stack
    cfg = _compose(env, "config", "--format", "json")
    assert cfg.returncode == 0, cfg.stderr
    conf: dict[str, Any] = json.loads(cfg.stdout)
    internal = [n for n, v in conf.get("networks", {}).items() if v and v.get("internal")]
    assert internal, "internal: true 네트워크가 있어야 한다"
    pg_nets = conf["services"]["postgres"].get("networks") or {}
    shared = [
        n
        for n in internal
        if n in pg_nets and n in (conf["services"]["docmill"].get("networks") or {})
    ]
    assert shared, f"docmill과 postgres가 함께 붙은 internal 네트워크가 있어야 한다: {internal}"
    net_name = conf["networks"][shared[0]].get("name") or f"docmill-onprem-test_{shared[0]}"
    image = _compose(env, "images", "-q", "docmill").stdout.strip().splitlines()
    assert image, "docmill 이미지를 찾지 못했다"
    db_url = _compose(
        env, "exec", "-T", "docmill", "sh", "-c", "echo $DOCMILL_DATABASE_URL"
    ).stdout.strip()
    assert db_url.startswith("postgres"), db_url
    fake = tmp_path / "fake"
    fake.mkdir()
    (fake / "resp.json").write_text(
        json.dumps(["question", "연차는 최대 15일까지 쓸 수 있습니다.", "ok"], ensure_ascii=False),
        encoding="utf-8",
    )

    def run(*cmd: str, stdin: str | None = None) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [
                "docker", "run", "--rm", "-i", "--network", net_name,
                "-v", f"{env['DOCMILL_WORKSPACE']}:/workspace",
                "-v", f"{fake}:/fake:ro",
                "-e", f"DOCMILL_DATABASE_URL={db_url}",
                "-e", "DOCMILL_EMBEDDER=hash",
                "-e", "DOCMILL_LLM=fake",
                "-e", "DOCMILL_LLM_FAKE_RESPONSES=/fake/resp.json",
                "-e", "DOCMILL_STUDIO_WORKSPACE=/workspace",
                "--entrypoint", cmd[0], image[0], *cmd[1:],
            ],
            input=stdin, capture_output=True, text=True, timeout=300,
        )  # fmt: skip

    net = run("python", "-c", _PY_OFFLINE_CHECK)
    assert "NET_BLOCKED" in net.stdout, net.stdout + net.stderr
    out = run("python", "-c", _PY_INDEX_SEARCH)
    assert out.returncode == 0, out.stderr
    assert "휴가규정.docx" in out.stdout
    agent = run("python", "-m", "docmill.cli", "agent", stdin="연차는 며칠까지 쓸 수 있나")
    assert agent.returncode == 0, agent.stderr
    lines = [ln for ln in agent.stdout.splitlines() if ln.strip()]
    assert lines and json.loads(lines[-1])["type"] == "result", agent.stdout


@pytest.mark.fr("FR-62")
def test_mcp_without_token_is_401(stack: tuple[dict[str, str], int]) -> None:
    _, port = stack
    assert _get(f"http://127.0.0.1:{port}/mcp") == 401
    assert _get(f"http://127.0.0.1:{port}/mcp", {"Authorization": "Bearer wrong"}) == 401


@pytest.mark.fr("FR-62")
def test_bundle_export_dry_run_lists_images_models_and_digests() -> None:
    proc = subprocess.run(
        [sys.executable, "-m", "docmill.cli", "bundle", "export", "--dry-run"],
        capture_output=True,
        text=True,
        timeout=120,
        cwd=REPO,
    )
    assert proc.returncode == 0, proc.stderr
    out = proc.stdout.lower()
    assert "pgvector" in out and "ollama" in out
    assert "bge-m3" in out
    assert "sha256:" in out
