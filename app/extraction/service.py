"""Orchestrates reading one PDF.

    PDF bytes
      -> text layer words (pdfplumber)
      -> sense check (quality.assess_text)
           readable?   -> parse                          extraction_method = "text_layer"
           not readable and Tesseract installed?
                       -> OCR words -> sense check -> parse   extraction_method = "ocr"
           otherwise   -> nothing is filled in             extraction_method = "none"
      -> the checks in checks.py run on whatever came out (done by the caller)

We never fill the form with garbage: if the text fails the sense check, the fields stay empty and the
user is told the PDF can't be read automatically.
"""
from __future__ import annotations

import io
import logging
import time

import pdfplumber
from pdfminer.pdfdocument import PDFPasswordIncorrect

from app.checks import POData
from app.extraction import ocr
from app.extraction.layout import Word, group_lines
from app.extraction.parser import parse_po
from app.extraction.quality import assess_text

log = logging.getLogger(__name__)

MAX_PAGES = 20


class InvalidPDF(ValueError):
    pass


def _text_layer_words(pdf_bytes: bytes) -> tuple[list[Word], int]:
    try:
        pdf = pdfplumber.open(io.BytesIO(pdf_bytes))
    except PDFPasswordIncorrect as exc:
        raise InvalidPDF("This PDF is password-protected. Please upload an unlocked copy.") from exc
    except Exception as exc:  # pdfminer raises many different types for broken files
        raise InvalidPDF("This file could not be opened as a PDF.") from exc
    words: list[Word] = []
    with pdf:
        pages = len(pdf.pages)
        if pages == 0:
            raise InvalidPDF("This PDF has no pages.")
        for page_no, page in enumerate(pdf.pages[:MAX_PAGES]):
            for w in page.extract_words(keep_blank_chars=False, use_text_flow=False):
                words.append(Word(w["text"], w["x0"], w["x1"], w["top"], w["bottom"], page_no))
    return words, pages


def extract_pdf(pdf_bytes: bytes) -> dict:
    started = time.monotonic()
    words, pages = _text_layer_words(pdf_bytes)
    lines = group_lines(words)
    text = "\n".join(line.text for line in lines)
    text_quality = assess_text(text)

    method = "none"
    quality = text_quality
    parsed = None
    ocr_quality = None
    ocr_tried = False

    if text_quality["readable"]:
        method = "text_layer"
        parsed = parse_po(lines)
    elif ocr.ocr_available():
        ocr_tried = True
        try:
            ocr_lines = group_lines(ocr.ocr_words(pdf_bytes))
            ocr_quality = assess_text("\n".join(line.text for line in ocr_lines))
            if ocr_quality["readable"]:
                method = "ocr"
                quality = ocr_quality
                parsed = parse_po(ocr_lines)
        except Exception:  # OCR is best effort; manual entry is always possible
            log.exception("ocr failed")

    if method == "text_layer":
        message = "Read from the PDF's text layer. Please review the highlighted fields."
    elif method == "ocr":
        message = ("This PDF has no usable text, so it was read with OCR (image recognition). "
                   "OCR can misread characters: check every value against the PDF before saving.")
    else:
        message = f"{text_quality['message']} It can't be read automatically, so please type the details in by hand."
        if ocr_tried:
            message += " (OCR was tried but could not read it reliably either.)"

    result = {
        "extraction_method": method,
        "readable": method != "none",
        "message": message,
        "pages": pages,
        "text_layer_check": text_quality,
        "ocr_check": ocr_quality,
        "ocr_available": ocr.ocr_available(),
        "warnings": parsed.warnings if parsed else [],
        "found": parsed.found if parsed else {},
        "data": parsed.data if parsed else POData(),
        "seconds": round(time.monotonic() - started, 2),
    }
    log.info("extracted pdf: method=%s pages=%d text_ok=%s found=%s in %.2fs",
             method, pages, text_quality["readable"], result["found"], result["seconds"])
    return result
