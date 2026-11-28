"""Run PDF reading in a separate process with a hard time limit.

Uploaded PDFs are untrusted. A malformed or deliberately hostile file (deeply nested objects, huge
images for OCR) could keep a parser busy for minutes. Python threads cannot be stopped from outside,
so each extraction runs in a child PROCESS that is killed when the deadline passes. The upload still
succeeds: the file is stored and the user gets the manual-entry form.

At most MAX_CONCURRENT extractions run at once, which keeps memory inside the 512 MB free tier.
"""
from __future__ import annotations

import logging
import multiprocessing as mp
import sys
import threading
import time

from app.checks import POData

log = logging.getLogger(__name__)

MAX_CONCURRENT = 2
_slots = threading.BoundedSemaphore(MAX_CONCURRENT)
# forkserver on Linux: fast, and safe in a multi-threaded server (plain fork is not).
# spawn elsewhere (Windows/macOS dev machines).
_ctx = mp.get_context("forkserver" if sys.platform.startswith("linux") else "spawn")


class ExtractionTimeout(RuntimeError):
    pass


class ExtractionCrashed(RuntimeError):
    pass


def _child(conn, func, args) -> None:
    try:
        conn.send(("ok", func(*args)))
    except BaseException as exc:  # report every failure to the parent instead of dying silently
        conn.send(("error", exc))
    finally:
        conn.close()


def run_with_timeout(func, args: tuple, timeout: float):
    """Call func(*args) in a child process. Re-raises the child's exception; raises ExtractionTimeout
    or ExtractionCrashed if it runs too long or dies (e.g. out of memory)."""
    with _slots:
        parent, child = _ctx.Pipe(duplex=False)
        proc = _ctx.Process(target=_child, args=(child, func, args), daemon=True)
        started = time.monotonic()
        proc.start()
        child.close()
        try:
            if not parent.poll(timeout):
                raise ExtractionTimeout(f"no result after {timeout:.0f}s")
            try:
                status, payload = parent.recv()
            except EOFError as exc:
                raise ExtractionCrashed(f"worker exited with code {proc.exitcode}") from exc
        finally:
            if proc.is_alive():
                proc.kill()
            proc.join(5)
            parent.close()
        log.debug("extraction worker finished in %.2fs", time.monotonic() - started)
    if status == "error":
        raise payload
    return payload


def manual_entry_result(message: str, reason: str) -> dict:
    """The same shape extract_pdf returns, with nothing filled in."""
    return {
        "extraction_method": "none", "readable": False, "message": message, "pages": None,
        "text_layer_check": {"readable": False, "reason": reason, "message": message},
        "ocr_check": None, "ocr_available": None, "warnings": [], "found": {}, "data": POData(),
        "seconds": None,
    }


def extract_pdf_limited(pdf_bytes: bytes, timeout: float) -> dict:
    """extract_pdf with a deadline. InvalidPDF (not a PDF, password-protected) still propagates."""
    from app.extraction.service import extract_pdf

    try:
        return run_with_timeout(extract_pdf, (pdf_bytes,), timeout)
    except ExtractionTimeout:
        log.warning("pdf extraction stopped after %.0fs (size=%d bytes)", timeout, len(pdf_bytes))
        return manual_entry_result(
            "This PDF took too long to read automatically, so please type the details in by hand.", "timeout")
    except ExtractionCrashed as exc:
        log.error("pdf extraction worker crashed: %s (size=%d bytes)", exc, len(pdf_bytes))
        return manual_entry_result(
            "This PDF could not be read automatically, so please type the details in by hand.", "crashed")
