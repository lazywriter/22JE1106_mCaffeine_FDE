"""OCR fallback with Tesseract (installed in the Docker image).

Each page is rendered to a 300 dpi greyscale image with pdfium, Tesseract returns word boxes with a
confidence score, and the boxes are scaled back to PDF points so the same parser handles them.
If Tesseract is not installed (e.g. a laptop without it), OCR is simply reported as unavailable and the
user gets the manual-entry form.
"""
from __future__ import annotations

import logging
import shutil

from app.config import get_settings
from app.extraction.layout import Word

log = logging.getLogger(__name__)

OCR_DPI = 300
OCR_MAX_PAGES = 3
MIN_WORD_CONF = 0  # keep low-confidence words; the checks catch wrong numbers, and dropping words loses rows


def ocr_available() -> bool:
    if not get_settings().ocr_enabled:
        return False
    return shutil.which("tesseract") is not None


def ocr_words(pdf_bytes: bytes) -> list[Word]:
    import pypdfium2 as pdfium
    import pytesseract
    from pytesseract import Output

    words: list[Word] = []
    pdf = pdfium.PdfDocument(pdf_bytes)
    try:
        scale = 72 / OCR_DPI
        for page_no in range(min(len(pdf), OCR_MAX_PAGES)):
            image = pdf[page_no].render(scale=OCR_DPI / 72, grayscale=True).to_pil()
            # psm 4 = "single column of text of variable sizes": keeps table rows together AND reads the
            # light-on-dark table header. psm 6 dropped that header and one quantity on sample 4.
            data = pytesseract.image_to_data(image, lang="eng", config="--oem 1 --psm 4", output_type=Output.DICT)
            for i, text in enumerate(data["text"]):
                text = (text or "").strip()
                conf = float(data["conf"][i])
                if not text or conf < MIN_WORD_CONF:
                    continue
                left, top, w, h = data["left"][i], data["top"][i], data["width"][i], data["height"][i]
                words.append(Word(text=text, x0=left * scale, x1=(left + w) * scale,
                                  top=top * scale, bottom=(top + h) * scale, page=page_no, conf=conf))
    finally:
        pdf.close()
    log.info("ocr finished: %d words", len(words))
    return words
