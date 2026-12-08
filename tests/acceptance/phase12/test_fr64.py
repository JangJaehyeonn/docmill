"""FR-64 쿠버네티스 배포 (Helm 차트) 인수 테스트 (초안).

필요한 샘플: 없음. helm이 필요하고, kind 테스트는 kind·kubectl·docker와 미리 만든 docmill 이미지가 있어야 한다.
도구가 없으면 테스트는 실패한다 (CI가 항상 설치한다).
가정 (구현 방법이 정해지면 맞춰 고친다):
- 차트: `deploy/k8s/docmill`. values 키: `image.repository`, `image.tag`, `auth.token`(Secret으로 들어간다),
  `ollama.enabled`, `ollama.externalUrl`.
- docmill 파드 라벨 `app.kubernetes.io/name=docmill`, 서비스 `<릴리스>-docmill` 포트 8000.
- 이미지는 환경 변수 DOCMILL_TEST_IMAGE (기본 docmill:ci).
"""

# ruff: noqa: E501

from __future__ import annotations

import os
import shutil
import subprocess
import time
import urllib.request
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
CHART = REPO / "deploy" / "k8s" / "docmill"
IMAGE = os.environ.get("DOCMILL_TEST_IMAGE", "docmill:ci")
TOKEN = "test-token-not-real"
EXTERNAL = "http://ollama.example:11434"


def _run(*cmd: str, timeout: int = 300) -> subprocess.CompletedProcess[str]:
    return subprocess.run(list(cmd), capture_output=True, text=True, timeout=timeout, cwd=REPO)


def _need(*tools: str) -> None:
    for tool in tools:
        if shutil.which(tool) is None:
            pytest.fail(f"{tool}이(가) 필요합니다 (CI는 항상 설치합니다)")


@pytest.mark.fr("FR-64")
def test_helm_lint_passes() -> None:
    _need("helm")
    out = _run("helm", "lint", str(CHART), "--set", f"auth.token={TOKEN}")
    assert out.returncode == 0, out.stdout + out.stderr


@pytest.mark.fr("FR-64")
def test_install_on_kind_pod_ready_and_healthz_200() -> None:
    _need("helm", "kind", "kubectl")
    name, ctx = "docmill-test", "kind-docmill-test"
    repo, _, tag = IMAGE.partition(":")
    try:
        assert (
            _run(
                "kind", "create", "cluster", "--name", name, "--wait", "120s", timeout=600
            ).returncode
            == 0
        )
        assert _run("kind", "load", "docker-image", IMAGE, "--name", name).returncode == 0
        inst = _run(
            "helm", "install", "dm", str(CHART), "--kube-context", ctx, "--wait", "--timeout", "300s",
            "--set", f"auth.token={TOKEN}", "--set", f"image.repository={repo}", "--set", f"image.tag={tag}",
            "--set", "ollama.enabled=false", "--set", f"ollama.externalUrl={EXTERNAL}",
            timeout=400,
        )  # fmt: skip
        assert inst.returncode == 0, inst.stderr
        ready = _run(
            "kubectl", "--context", ctx, "wait", "--for=condition=Ready", "pod",
            "-l", "app.kubernetes.io/name=docmill", "--timeout=180s",
        )  # fmt: skip
        assert ready.returncode == 0, ready.stderr
        pf = subprocess.Popen(
            ["kubectl", "--context", ctx, "port-forward", "svc/dm-docmill", "18000:8000"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            time.sleep(5)
            with urllib.request.urlopen("http://127.0.0.1:18000/healthz", timeout=10) as r:
                assert r.status == 200
        finally:
            pf.terminate()
    finally:
        _run("kind", "delete", "cluster", "--name", name)


@pytest.mark.fr("FR-64")
def test_external_ollama_has_no_ollama_pod_and_uses_address() -> None:
    _need("helm")
    out = _run(
        "helm", "template", "dm", str(CHART), "--set", f"auth.token={TOKEN}",
        "--set", "ollama.enabled=false", "--set", f"ollama.externalUrl={EXTERNAL}",
    )  # fmt: skip
    assert out.returncode == 0, out.stderr
    assert EXTERNAL in out.stdout
    assert "ollama/ollama" not in out.stdout, "Ollama 파드가 나오면 안 된다"
