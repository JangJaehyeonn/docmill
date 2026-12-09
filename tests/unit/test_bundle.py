"""FR-62 설치 번들 단위 테스트 (네트워크·Docker 없이)."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from typer.testing import CliRunner

from docmill import bundle
from docmill.cli import app

DIGEST = "sha256:" + "ab" * 32
MANIFEST = json.dumps({"config": {"digest": "sha256:" + "c" * 64}, "layers": []}).encode()


def fake_fetch(url: str, headers: dict[str, str]) -> tuple[dict[str, str], bytes]:
    if "auth.docker.io" in url:
        return {}, b'{"token": "t"}'
    if "registry-1.docker.io" in url:
        return {"docker-content-digest": DIGEST}, b"{}"
    return {}, MANIFEST


def test_plan_lists_images_and_models_with_digests() -> None:
    data = bundle.plan(fetch=fake_fetch)
    refs = [i["ref"] for i in data["images"]]
    assert any("pgvector" in r for r in refs) and any("ollama" in r for r in refs)
    assert data["images"][0]["digest"] == DIGEST
    expected = "sha256:" + hashlib.sha256(MANIFEST).hexdigest()
    assert [m["digest"] for m in data["models"]] == [expected, expected]
    assert "bge-m3" in bundle.format_plan(data)


def test_plan_is_deterministic() -> None:
    assert bundle.plan(fetch=fake_fetch) == bundle.plan(fetch=fake_fetch)


def test_missing_digest_header_fails() -> None:
    def no_digest(url: str, headers: dict[str, str]) -> tuple[dict[str, str], bytes]:
        return {}, b'{"token": "t"}'

    with pytest.raises(bundle.BundleError):
        bundle.image_digest("a/b:1", no_digest)


def test_split_model() -> None:
    assert bundle.split_model("bge-m3") == ("bge-m3", "latest")
    assert bundle.split_model("qwen2.5:7b") == ("qwen2.5", "7b")


def test_verify_detects_tampering(tmp_path: Path) -> None:
    (tmp_path / "images.tar").write_bytes(b"data")
    files = {"images.tar": hashlib.sha256(b"data").hexdigest()}
    (tmp_path / bundle.MANIFEST_NAME).write_text(json.dumps({"files": files}), encoding="utf-8")
    assert bundle.verify_bundle(tmp_path)["files"] == files
    (tmp_path / "images.tar").write_bytes(b"changed")
    with pytest.raises(bundle.BundleError):
        bundle.verify_bundle(tmp_path)


def test_verify_without_manifest(tmp_path: Path) -> None:
    with pytest.raises(bundle.BundleError):
        bundle.verify_bundle(tmp_path)


def test_import_copies_models(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    src = tmp_path / "b"
    (src / "models" / "blobs").mkdir(parents=True)
    (src / "models" / "blobs" / "sha256-x").write_bytes(b"m")
    (src / "images.tar").write_bytes(b"t")
    files = {
        "images.tar": hashlib.sha256(b"t").hexdigest(),
        "models/blobs/sha256-x": hashlib.sha256(b"m").hexdigest(),
    }
    (src / bundle.MANIFEST_NAME).write_text(json.dumps({"files": files}), encoding="utf-8")
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(bundle, "_run", lambda *cmd: calls.append(cmd) or "")
    bundle.import_bundle(src, tmp_path / "out")
    assert calls == [("docker", "load", "-i", str(src / "images.tar"))]
    assert (tmp_path / "out" / "blobs" / "sha256-x").read_bytes() == b"m"


def test_cli_dry_run(monkeypatch: pytest.MonkeyPatch) -> None:
    real_plan = bundle.plan
    monkeypatch.setattr(
        bundle, "plan", lambda models=bundle.DEFAULT_MODELS, **kw: real_plan(models, fake_fetch)
    )
    result = CliRunner().invoke(app, ["bundle", "export", "--dry-run"])
    assert result.exit_code == 0, result.output
    assert "sha256:" in result.output and "bge-m3" in result.output


def test_cli_import_failure_exits_1(tmp_path: Path) -> None:
    result = CliRunner().invoke(app, ["bundle", "import", str(tmp_path)])
    assert result.exit_code == 1


def test_search_docs_reexported_from_search_module() -> None:
    from docmill.tools import search, search_docs

    assert search.search_docs is search_docs.search_docs


def test_plan_includes_local_docmill_image_id() -> None:
    image_id = "sha256:" + "d" * 64
    data = bundle.plan(fetch=fake_fetch, inspect=lambda ref: image_id)
    assert data["images"][-1] == {"ref": bundle.DEFAULT_DOCMILL_IMAGE, "digest": image_id}
    assert f"{bundle.DEFAULT_DOCMILL_IMAGE}  {image_id}" in bundle.format_plan(data)


def test_plan_without_local_docmill_image() -> None:
    data = bundle.plan(fetch=fake_fetch, inspect=lambda ref: None)
    assert data["images"][-1]["digest"] is None
    assert "docker build" in bundle.format_plan(data)


def _chunks(*parts: bytes) -> bundle.Stream:
    def stream(url: str) -> Iterator[bytes]:
        yield from parts

    return stream


def test_download_blob_streams_and_verifies(tmp_path: Path) -> None:
    parts = (b"a" * 10, b"b" * 10)
    digest = "sha256:" + hashlib.sha256(b"".join(parts)).hexdigest()
    dest = tmp_path / "blob"
    bundle._download_blob("m", digest, dest, _chunks(*parts))
    assert dest.read_bytes() == b"".join(parts)
    assert list(tmp_path.iterdir()) == [dest]


def test_download_blob_hash_mismatch_leaves_no_file(tmp_path: Path) -> None:
    dest = tmp_path / "blob"
    with pytest.raises(bundle.BundleError):
        bundle._download_blob("m", DIGEST, dest, _chunks(b"wrong"))
    assert list(tmp_path.iterdir()) == []


def test_pull_pinned_uses_digest_then_tags(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(bundle, "_run", lambda *cmd: calls.append(cmd) or "")
    bundle._pull_pinned("pgvector/pgvector:pg16", DIGEST)
    pinned = f"pgvector/pgvector@{DIGEST}"
    assert calls == [
        ("docker", "pull", pinned),
        ("docker", "tag", pinned, "pgvector/pgvector:pg16"),
    ]
