"""PDF processing time limit (separate killable process) and browser security headers."""
import os
import time

import pytest

from app.extraction.sandbox import (
    ExtractionCrashed,
    ExtractionTimeout,
    extract_pdf_limited,
    run_with_timeout,
)
from app.extraction.service import InvalidPDF
from tests.conftest import sample


# top-level so the child process can import them
def _slow(seconds):
    time.sleep(seconds)
    return "finished"


def _boom():
    raise ValueError("bad input")


def _die():
    os._exit(3)


def test_worker_result_is_returned():
    assert run_with_timeout(_slow, (0,), timeout=60) == "finished"


def test_runaway_work_is_killed_at_the_deadline():
    started = time.monotonic()
    with pytest.raises(ExtractionTimeout):
        run_with_timeout(_slow, (30,), timeout=1)
    assert time.monotonic() - started < 15  # killed, not waited for


def test_worker_exceptions_reach_the_caller():
    with pytest.raises(ValueError, match="bad input"):
        run_with_timeout(_boom, (), timeout=60)


def test_crashed_worker_is_reported():
    with pytest.raises(ExtractionCrashed):
        run_with_timeout(_die, (), timeout=60)


def test_real_pdf_through_the_sandbox():
    r = extract_pdf_limited(sample("sample_1_digital.pdf"), timeout=60)
    assert r["extraction_method"] == "text_layer" and r["data"].po_number == "PO-2026-001"
    with pytest.raises(InvalidPDF):
        extract_pdf_limited(b"%PDF-1.4 broken", timeout=60)


def test_timeout_falls_back_to_manual_entry():
    r = extract_pdf_limited(sample("sample_1_digital.pdf"), timeout=0.001)
    assert r["extraction_method"] == "none" and r["readable"] is False
    assert "took too long" in r["message"] and r["data"].po_number is None


def test_security_headers_on_pages_and_api(client):
    for path in ("/", "/static/app.js", "/api/pos", "/health"):
        h = client.get(path).headers
        assert h["x-frame-options"] == "DENY" and h["x-content-type-options"] == "nosniff", path
        csp = h["content-security-policy"]
        assert "script-src 'self'" in csp and "frame-ancestors 'none'" in csp and "unsafe-eval" not in csp, path
    assert client.get("/api/pos").headers["cache-control"] == "no-store"


def test_api_docs_keep_working_without_csp(client):
    r = client.get("/api/docs")
    assert r.status_code == 200 and "content-security-policy" not in r.headers
