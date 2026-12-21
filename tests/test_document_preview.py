from hashlib import sha256
from io import BytesIO
from types import SimpleNamespace

import pytest
from pptx import Presentation

from sandbox_harness.services.api.document_preview import (is_presentation, presentation_pdf)
from sandbox_harness.services.api.app import (SAFE_INLINE_MIMES)


ROOT = __import__("pathlib").Path(__file__).resolve().parents[1]


def test_presentation_preview_converts_and_reuses_content_cache(tmp_path, monkeypatch):
    presentation = Presentation()
    presentation.slides.add_slide(presentation.slide_layouts[5]).shapes.title.text = "Preview"
    stream = BytesIO()
    presentation.save(stream)
    data = stream.getvalue()
    digest = sha256(data).hexdigest()
    first = presentation_pdf(data, filename="deck.pptx",
        mime="application/vnd.openxmlformats-officedocument.presentationml.presentation",
        digest=digest, cache_root=tmp_path, maximum=10_000_000)
    assert first.startswith(b"%PDF-")
    monkeypatch.setattr("sandbox_harness.services.api.document_preview.subprocess.run",
        lambda *args, **kwargs: pytest.fail("cached preview should not run LibreOffice"))
    assert presentation_pdf(data, filename="deck.pptx",
        mime="application/vnd.openxmlformats-officedocument.presentationml.presentation",
        digest=digest, cache_root=tmp_path, maximum=10_000_000) == first


def test_presentation_preview_rejects_other_formats(tmp_path):
    assert "image/svg+xml" in SAFE_INLINE_MIMES
    assert is_presentation("slides.ppt", "application/octet-stream")
    assert not is_presentation("report.pdf", "application/pdf")
    with pytest.raises(ValueError, match="unsupported"):
        presentation_pdf(b"not a document", filename="report.pdf", mime="application/pdf",
            digest="1" * 64, cache_root=tmp_path, maximum=1000)


def test_presentation_preview_isolates_shared_extension_cache(tmp_path, monkeypatch):
    presentation = Presentation(); stream = BytesIO(); presentation.save(stream); data = stream.getvalue()
    captured = {}
    def convert(argv, **kwargs):
        captured["argv"] = argv
        Path = __import__("pathlib").Path
        Path(argv[argv.index("--outdir") + 1], "presentation.pdf").write_bytes(b"%PDF-isolated")
        return SimpleNamespace(returncode=0, stderr=b"")
    monkeypatch.setattr("sandbox_harness.services.api.document_preview.subprocess.run", convert)
    result = presentation_pdf(data, filename="deck.pptx", mime="application/octet-stream",
        digest=sha256(data).hexdigest(), cache_root=tmp_path, maximum=10_000_000)
    assert result == b"%PDF-isolated"
    assert any(value.startswith("-env:UNO_SHARED_PACKAGES_CACHE=file:") for value in captured["argv"])


def test_api_preview_temporary_files_stay_under_project_data():
    runner = (ROOT / "deploy/ali/run-service.sh").read_text()
    assert 'export TMPDIR="$root/.data/tmp"' in runner
    assert 'XDG_CACHE_HOME="$root/.data/cache"' in runner


def test_ali_start_reasserts_private_service_directory_ownership():
    start = (ROOT / "deploy/ali/start.sh").read_text()
    assert "writable_service_paths" in start
    for path in ("logs", "service-logs", "diagnostics", "tmp", "cache", "preview-cache",
            "controlled-operations", "tmp/job-artifacts", "tmp/child-job-artifacts",
            "tmp/controlled-job-artifacts", "tmp/operation-job-artifacts",
            "tmp/provider-job-artifacts", "tmp/provider-outputs", "tmp/runtime-downloads",
            "tmp/site-stages"):
        assert f'"$root/.data/{path}"' in start
    assert "install -d -o sandbox-harness -g sandbox-harness -m 0700" in start


def test_preview_timeout_does_not_cache_partial_pdf_or_remove_original(tmp_path, monkeypatch):
    import subprocess
    original = tmp_path / "original.pptx"
    original.write_bytes(b"fixture")
    digest = sha256(original.read_bytes()).hexdigest()
    cache = tmp_path / "preview-cache"

    def timeout(argv, **kwargs):
        raise subprocess.TimeoutExpired(["private-path"], kwargs["timeout"])

    monkeypatch.setattr("sandbox_harness.services.api.document_preview.subprocess.run", timeout)
    with pytest.raises(RuntimeError, match="^document_preview_conversion_failed$"):
        presentation_pdf(original.read_bytes(), filename=original.name, mime="application/octet-stream",
            digest=digest, cache_root=cache, maximum=1024)
    assert original.read_bytes() == b"fixture"
    assert not list(cache.iterdir())


def test_damaged_preview_rebuilds_without_returning_cached_garbage(tmp_path,monkeypatch):
    data=b"fixture"
    digest=sha256(data).hexdigest()
    cached=tmp_path/(digest+".pdf")
    cached.write_bytes(b"broken")
    def convert(argv,**kwargs):
        from pathlib import Path
        Path(argv[-1]).with_suffix(".pdf").write_bytes(b"%PDF-1.7 fixture")
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr("sandbox_harness.services.api.document_preview.subprocess.run",convert)
    result=presentation_pdf(data,filename="fixture.pptx",mime="application/octet-stream",
        digest=digest,cache_root=tmp_path,maximum=4096)
    assert result==cached.read_bytes()==b"%PDF-1.7 fixture"


def test_interrupted_preview_download_keeps_immutable_source_available(tmp_path):
    from sandbox_harness.common.storage.objects import ObjectStore
    objects=ObjectStore(tmp_path/"objects")
    data=b"%PDF-1.7"+b"fixture"*(512*1024)
    ref,digest=objects.put(data)
    stream=objects.iter_bytes(ref,maximum=len(data),start=0,end=len(data)-1)
    part=next(stream)
    assert data.startswith(part) and len(part)<len(data)
    stream.close()
    assert sha256(objects.get(ref,maximum=len(data))).hexdigest()==digest
