"""사내(인터넷이 막힌) 서버용 설치 번들 내보내기·가져오기 (FR-62).

`export`는 compose가 쓰는 이미지와 Ollama 모델을 다이제스트와 함께 폴더 하나에 묶고,
`import_bundle`은 파일 해시를 확인한 뒤 이미지를 `docker load`하고 모델을 Ollama 저장소에 복사한다.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

MANIFEST_NAME = "bundle.json"
IMAGES_TAR = "images.tar"
HUB_AUTH = "https://auth.docker.io/token?service=registry.docker.io&scope=repository:{repo}:pull"
HUB_REGISTRY = "https://registry-1.docker.io/v2"
OLLAMA_REGISTRY = "https://registry.ollama.ai/v2/library"
OLLAMA_HOST_DIR = "registry.ollama.ai/library"
MANIFEST_ACCEPT = ", ".join(
    [
        "application/vnd.oci.image.index.v1+json",
        "application/vnd.docker.distribution.manifest.list.v2+json",
        "application/vnd.oci.image.manifest.v1+json",
        "application/vnd.docker.distribution.manifest.v2+json",
    ]
)

# compose.yaml과 같은 태그를 쓴다 (바꿀 때 함께 고친다).
PULLED_IMAGES: tuple[str, ...] = ("pgvector/pgvector:pg16", "ollama/ollama:0.5.7")
DEFAULT_MODELS: tuple[str, ...] = ("bge-m3:latest", "qwen2.5:7b")
DEFAULT_DOCMILL_IMAGE = "docmill-onprem:local"


class BundleError(Exception):
    """번들 작업 실패. 메시지는 사용자에게 그대로 보여 준다."""


Fetch = Callable[[str, dict[str, str]], tuple[dict[str, str], bytes]]
Stream = Callable[[str], Iterator[bytes]]
Inspect = Callable[[str], str | None]
CHUNK = 1 << 20


def http_fetch(url: str, headers: dict[str, str]) -> tuple[dict[str, str], bytes]:
    """GET 요청을 보내 (소문자 헤더, 본문)을 돌려준다. 실패는 BundleError."""
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return {k.lower(): v for k, v in resp.headers.items()}, resp.read()
    except (urllib.error.URLError, OSError) as exc:
        raise BundleError(f"레지스트리에 연결하지 못했습니다: {url} ({exc})") from exc


def http_stream(url: str) -> Iterator[bytes]:
    """GET 응답 본문을 1MiB 조각으로 내보낸다 (큰 모델 파일을 메모리에 다 올리지 않는다)."""
    req = urllib.request.Request(url)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            while chunk := resp.read(CHUNK):
                yield chunk
    except (urllib.error.URLError, OSError) as exc:
        raise BundleError(f"레지스트리에 연결하지 못했습니다: {url} ({exc})") from exc


def local_image_id(ref: str) -> str | None:
    """로컬 Docker 이미지 ID(`sha256:...`). 이미지가 없거나 Docker를 쓸 수 없으면 None."""
    try:
        proc = subprocess.run(
            ["docker", "image", "inspect", "--format", "{{.Id}}", ref],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    out = proc.stdout.strip()
    return out if proc.returncode == 0 and out.startswith("sha256:") else None


def split_model(name: str) -> tuple[str, str]:
    """`bge-m3` 또는 `qwen2.5:7b`를 (이름, 태그)로 나눈다. 태그가 없으면 latest."""
    base, _, tag = name.partition(":")
    return base, tag or "latest"


def image_digest(ref: str, fetch: Fetch = http_fetch) -> str:
    """Docker Hub 이미지(`저장소:태그`)의 매니페스트 다이제스트(`sha256:...`)."""
    repo, _, tag = ref.partition(":")
    _, body = fetch(HUB_AUTH.format(repo=repo), {})
    token = json.loads(body).get("token", "")
    headers = {"Authorization": f"Bearer {token}", "Accept": MANIFEST_ACCEPT}
    resp_headers, _ = fetch(f"{HUB_REGISTRY}/{repo}/manifests/{tag or 'latest'}", headers)
    digest = resp_headers.get("docker-content-digest", "")
    if not digest.startswith("sha256:"):
        raise BundleError(f"이미지 다이제스트를 알 수 없습니다: {ref}")
    return digest


def model_manifest(name: str, fetch: Fetch = http_fetch) -> tuple[str, bytes]:
    """Ollama 모델 매니페스트를 받아 (다이제스트, 본문)을 돌려준다."""
    base, tag = split_model(name)
    _, body = fetch(f"{OLLAMA_REGISTRY}/{base}/manifests/{tag}", {})
    return "sha256:" + hashlib.sha256(body).hexdigest(), body


def plan(
    models: tuple[str, ...] = DEFAULT_MODELS,
    fetch: Fetch = http_fetch,
    docmill_image: str | None = None,
    inspect: Inspect = local_image_id,
) -> dict[str, Any]:
    """묶을 이미지·모델 목록과 다이제스트. 같은 입력이면 같은 순서로 나온다.

    docmill 이미지는 레지스트리가 아니라 로컬에서 빌드하므로 로컬 이미지 ID를 다이제스트로 쓴다.
    """
    images: list[dict[str, str | None]] = [
        {"ref": ref, "digest": image_digest(ref, fetch)} for ref in PULLED_IMAGES
    ]
    ref = docmill_image or DEFAULT_DOCMILL_IMAGE
    images.append({"ref": ref, "digest": inspect(ref)})
    return {
        "images": images,
        "models": [{"name": m, "digest": model_manifest(m, fetch)[0]} for m in models],
    }


def format_plan(data: dict[str, Any]) -> str:
    """`plan` 결과를 사람이 읽는 줄로 만든다."""
    lines = ["[이미지]"]
    for img in data["images"]:
        digest = img["digest"] or "(로컬에 없음: 먼저 docker build로 만드세요)"
        lines.append(f"  {img['ref']}  {digest}")
    lines.append("[모델]")
    lines.extend(f"  {m['name']}  {m['digest']}" for m in data["models"])
    return "\n".join(lines)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _run(*cmd: str) -> str:
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=3600, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise BundleError(f"명령을 실행하지 못했습니다: {' '.join(cmd)} ({exc})") from exc
    if proc.returncode != 0:
        raise BundleError(f"명령이 실패했습니다: {' '.join(cmd)}\n{proc.stderr.strip()}")
    return proc.stdout


def _download_blob(base: str, digest: str, dest: Path, stream: Stream) -> None:
    """블롭을 조각으로 임시 파일에 쓰며 해시를 확인하고, 맞을 때만 `dest`로 확정한다."""
    part = dest.with_name(dest.name + ".part")
    h = hashlib.sha256()
    try:
        with part.open("wb") as f:
            for chunk in stream(f"{OLLAMA_REGISTRY}/{base}/blobs/{digest}"):
                h.update(chunk)
                f.write(chunk)
        if "sha256:" + h.hexdigest() != digest:
            raise BundleError(f"모델 파일 해시가 맞지 않습니다: {digest}")
        part.replace(dest)
    finally:
        part.unlink(missing_ok=True)


def _pull_pinned(ref: str, digest: str) -> None:
    """`plan`에서 조회한 다이제스트로 받고 compose가 쓰는 태그를 붙인다.

    그사이 태그가 바뀌어도 `bundle.json`에 적힌 다이제스트와 같은 이미지를 저장한다.
    """
    pinned = f"{ref.partition(':')[0]}@{digest}"
    _run("docker", "pull", pinned)
    _run("docker", "tag", pinned, ref)


def _export_model(name: str, out: Path, fetch: Fetch, stream: Stream) -> str:
    base, tag = split_model(name)
    digest, body = model_manifest(name, fetch)
    manifest = json.loads(body)
    blobs = out / "models" / "blobs"
    blobs.mkdir(parents=True, exist_ok=True)
    layers = [manifest["config"], *manifest["layers"]]
    for layer in layers:
        d = str(layer["digest"])
        _download_blob(base, d, blobs / d.replace(":", "-"), stream)
    mdir = out / "models" / "manifests" / OLLAMA_HOST_DIR / base
    mdir.mkdir(parents=True, exist_ok=True)
    (mdir / tag).write_bytes(body)
    return digest


def export_bundle(
    out: Path,
    models: tuple[str, ...] = DEFAULT_MODELS,
    docmill_image: str | None = None,
    fetch: Fetch = http_fetch,
    stream: Stream = http_stream,
) -> dict[str, Any]:
    """이미지와 모델을 `out` 폴더에 묶고 `bundle.json`에 다이제스트와 파일 해시를 적는다."""
    image = docmill_image or DEFAULT_DOCMILL_IMAGE
    data = plan(models, fetch, image)
    out.mkdir(parents=True, exist_ok=True)
    refs = [i["ref"] for i in data["images"]]
    for entry in data["images"][: len(PULLED_IMAGES)]:
        _pull_pinned(entry["ref"], entry["digest"])
    image_id = local_image_id(image)
    if image_id is None:
        raise BundleError(f"docmill 이미지가 없습니다. 먼저 빌드하세요: docker build -t {image} .")
    data["images"][-1]["digest"] = image_id
    _run("docker", "save", "-o", str(out / IMAGES_TAR), *refs)
    for m, entry in zip(models, data["models"], strict=True):
        entry["digest"] = _export_model(m, out, fetch, stream)
    files = {
        p.relative_to(out).as_posix(): _sha256_file(p)
        for p in sorted(out.rglob("*"))
        if p.is_file() and p.name != MANIFEST_NAME
    }
    data["files"] = files
    (out / MANIFEST_NAME).write_text(
        json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8"
    )
    return data


def verify_bundle(src: Path) -> dict[str, Any]:
    """`bundle.json`을 읽고 모든 파일의 해시를 확인한다. 다르면 BundleError."""
    path = src / MANIFEST_NAME
    if not path.is_file():
        raise BundleError(f"{MANIFEST_NAME}가 없습니다: {src}")
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    for rel, expected in sorted(data.get("files", {}).items()):
        f = src / rel
        if not f.is_file() or _sha256_file(f) != expected:
            raise BundleError(f"번들 파일이 손상되었거나 없습니다: {rel}")
    return data


def import_bundle(src: Path, models_dir: Path) -> dict[str, Any]:
    """번들을 검증한 뒤 이미지를 불러오고 모델 파일을 `models_dir`에 복사한다."""
    data = verify_bundle(src)
    _run("docker", "load", "-i", str(src / IMAGES_TAR))
    shutil.copytree(src / "models", models_dir, dirs_exist_ok=True)
    return data


def default_models_dir() -> Path:
    """가져온 모델을 둘 기본 폴더 (compose가 `DOCMILL_OLLAMA_MODELS`로 같은 폴더를 붙인다)."""
    return Path(os.environ.get("DOCMILL_OLLAMA_MODELS", "deploy/onprem/ollama-models"))
