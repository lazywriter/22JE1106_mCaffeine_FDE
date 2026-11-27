"""Is this text usable, or garbage?

Counting characters is not enough: sample_4_garbled.pdf has hundreds of characters in its text layer,
but they are symbols like '×¸÷ ¿«°×¦¶' (the font maps glyphs to the wrong codes). So we check whether the
text *makes sense*:

  1. enough text at all (a pure scan has none),
  2. most characters are ordinary printable characters (letters, digits, punctuation, ₹),
  3. real purchase-order words appear (purchase, order, total, qty, vendor, ...).

All three must pass; otherwise the PDF is "not readable automatically".
"""
from __future__ import annotations

import re

MIN_CHARS = 30
MIN_PRINTABLE_RATIO = 0.90
MIN_KEYWORD_HITS = 3

PO_KEYWORDS = {
    "purchase", "order", "po", "total", "grand", "vendor", "supplier", "qty", "quantity", "date",
    "amount", "price", "rate", "unit", "description", "item", "sku", "code", "gst", "gstin",
    "invoice", "delivery", "payment", "terms", "signatory", "authorised", "authorized",
}
_EXTRA_OK = set("₹–—‘’“”•·×")


def assess_text(text: str) -> dict:
    chars = [c for c in text if not c.isspace()]
    n = len(chars)
    if n < MIN_CHARS:
        return {
            "readable": False, "reason": "no_text", "chars": n, "printable_ratio": None, "keyword_hits": 0,
            "message": "This PDF has no usable text layer (it looks like a scan or photo).",
        }
    ok = sum(1 for c in chars if (c.isascii() and c.isprintable()) or c in _EXTRA_OK)
    ratio = ok / n
    words = set(re.findall(r"[a-z]{2,}", text.lower()))
    hits = sorted(words & PO_KEYWORDS)
    readable = ratio >= MIN_PRINTABLE_RATIO and len(hits) >= MIN_KEYWORD_HITS
    return {
        "readable": readable,
        "reason": "ok" if readable else "garbled",
        "chars": n,
        "printable_ratio": round(ratio, 3),
        "keyword_hits": len(hits),
        "message": "Text layer looks good." if readable
        else "This PDF has a text layer, but it is garbled (the text does not make sense).",
    }
