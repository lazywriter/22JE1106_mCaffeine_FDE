"""Turn positioned lines of words into PO fields.

Header fields are found by LABEL, in two layouts:
  * same line:   "PO Number : PO-2026-001"          (samples 1-3)
  * value below: "Purchase Order No."  /  "PO-2026-005"  inside a boxed grid (sample 4)
For "value below", only words horizontally under the label (before the next label on that line) count,
so the right-hand box ("Order Date", "DELIVER TO") never leaks into the left-hand value.

Line items are found between the table header (a line with "Qty" and "SKU"/"Item"/"Description") and
the total line. Each row is read from the right: the last three numbers are quantity, unit price and
amount; an optional "Sr." number and the SKU come first; everything between is the description.
A text-only line inside the table is the wrapped second line of the previous description.

Nothing here decides whether the numbers are right; checks.py does that for every source.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.checks import LineData, POData
from app.extraction.layout import Line, Word
from app.values import (
    DATE_SEARCH_RE,
    clean_text,
    normalize_po_number,
    parse_date,
    parse_money,
    parse_quantity,
    rupees_to_paise,
)

COLUMN_GAP = 24.0       # points; a wider horizontal gap between words means "next column"
FIRST_VALUE_GAP = 90.0  # label "Vendor" ... ":" ... value may be padded further apart

PO_NUMBER_LABEL = re.compile(
    r"(purchase\s+order\s+(?:no\b\.?|number|#)|p\.?\s?o\.?\s*(?:no\b\.?|number|num\b\.?|#)|order\s+(?:no\b\.?|number|#))",
    re.IGNORECASE,
)
DATE_LABEL = re.compile(r"\b((?:p\.?\s?o\.?|order|purchase\s+order)\s+date|date)\b", re.IGNORECASE)
VENDOR_LABEL = re.compile(r"\b(vendor\s+name|supplier\s+name|vendor|supplier|sold\s+by|bill\s+from)\b", re.IGNORECASE)
TOTAL_LABELS = [  # highest priority first
    re.compile(r"\bgrand\s+total\b", re.IGNORECASE),
    re.compile(r"\b(?:p\.?\s?o\.?|order)\s+total\b", re.IGNORECASE),
    re.compile(r"\btotal\s+(?:amount|value|payable)\b", re.IGNORECASE),
    re.compile(r"\bnet\s+total\b", re.IGNORECASE),
    re.compile(r"(?<!sub)(?<!sub\s)\btotal\b", re.IGNORECASE),
]
TABLE_END = re.compile(r"^(amount\s+in\s+words|terms|notes?\b|authori[sz]ed|for\s+pep)", re.IGNORECASE)
SEPARATORS = {":", "-", "#", ":-", "|", "–"}
CURRENCY_TOKENS = {"₹", "rs", "rs.", "inr", "(rs.)", "(rs)", "(inr)", "/-"}
NUMBER_TOKEN = re.compile(r"^[+-]?\d[\d,]*(?:\.\d+)?$")
SKU_TOKEN = re.compile(r"^[A-Z]{1,6}[-/]?[A-Z]{0,3}\d{1,7}[A-Z0-9\-/]*$")
PO_NUMBER_VALUE = re.compile(r"^[A-Z0-9][A-Z0-9\-/_.]*\d[A-Z0-9\-/_.]*$", re.IGNORECASE)
PO_NUMBER_ANYWHERE = re.compile(r"\b(P\.?O\.?[-/ ]?\d{2,4}[-/]\d{1,6})\b", re.IGNORECASE)


@dataclass
class ParseResult:
    data: POData
    found: dict = field(default_factory=dict)   # field -> True/False, for the UI and logs
    warnings: list[str] = field(default_factory=list)


# ---- label helpers --------------------------------------------------------------------------

def _find_label(lines: list[Line], pattern: re.Pattern, start: int = 0, stop: int | None = None):
    for li in range(start, len(lines) if stop is None else min(stop, len(lines))):
        line = lines[li]
        m = pattern.search(line.text)
        if m:
            return li, line.word_at(m.start()), line.word_at(m.end() - 1)
    return None


def _strip_sep(text: str) -> str:
    return text.lstrip(":#-–").strip()


def _value_same_line(line: Line, wend: int) -> list[Word]:
    out: list[Word] = []
    prev = line.words[wend]
    for w in line.words[wend + 1:]:
        gap = w.x0 - prev.x1
        if not out:
            if gap > FIRST_VALUE_GAP:
                break
            if w.text in SEPARATORS:
                prev = w
                continue
        elif gap > COLUMN_GAP:
            break
        out.append(w)
        prev = w
    if out:
        out[0] = Word(_strip_sep(out[0].text), out[0].x0, out[0].x1, out[0].top, out[0].bottom, out[0].page, out[0].conf)
        if not out[0].text:
            out = out[1:]
    return out


def _value_below(lines: list[Line], li: int, wstart: int, wend: int, max_lines: int = 2) -> list[Word]:
    line = lines[li]
    x_start = line.words[wstart].x0 - 6
    x_end = float("inf")
    prev = line.words[wend]
    for w in line.words[wend + 1:]:  # the next label on the same line marks the end of this column
        if w.text not in SEPARATORS and w.x0 - prev.x1 > COLUMN_GAP:
            x_end = w.x0 - 2
            break
        prev = w
    for nxt in lines[li + 1: li + 1 + max_lines]:
        if nxt.page != line.page:
            break
        cols = [w for w in nxt.words if x_start <= w.x0 < x_end]
        if cols:
            group = [cols[0]]
            for w in cols[1:]:
                if w.x0 - group[-1].x1 > COLUMN_GAP:
                    break
                group.append(w)
            return group
    return []


def _label_value(lines: list[Line], pattern: re.Pattern, accept, stop: int | None = None) -> str | None:
    """Try every occurrence of a label: same-line value first, then the value under it."""
    start = 0
    while True:
        hit = _find_label(lines, pattern, start, stop)
        if hit is None:
            return None
        li, ws, we = hit
        for candidate in (_value_same_line(lines[li], we), _value_below(lines, li, ws, we)):
            text = " ".join(w.text for w in candidate).strip()
            value = accept(text) if text else None
            if value:
                return value
        start = li + 1


# ---- field acceptors ------------------------------------------------------------------------

def _accept_po_number(text: str) -> str | None:
    token = text.split()[0].rstrip(".,;:") if text.split() else ""
    return normalize_po_number(token) if PO_NUMBER_VALUE.match(token) else None


def _accept_date(text: str):
    m = DATE_SEARCH_RE.search(text)
    if not m:
        return None
    try:
        return parse_date(m.group(1))
    except ValueError:
        return None


def _accept_vendor(text: str) -> str | None:
    text = _strip_sep(text)
    return clean_text(text, 200) if re.search(r"[A-Za-z]{2,}", text) else None


# ---- numbers --------------------------------------------------------------------------------

def _clean_number_token(tok: str) -> str | None:
    t = tok.strip()
    for prefix in ("₹", "Rs.", "Rs", "INR"):
        if t.startswith(prefix):
            t = t[len(prefix):]
    t = t.rstrip("/-").strip()
    return t if NUMBER_TOKEN.match(t) else None


def _numbers_in(words: list[Word]) -> list[str]:
    out = []
    for w in words:
        if w.text.lower() in CURRENCY_TOKENS:
            continue
        n = _clean_number_token(w.text)
        if n is not None:
            out.append(n)
    return out


def _find_total(lines: list[Line], start: int) -> tuple[int | None, int | None]:
    """Returns (line index, paise). Highest-priority label wins; for equal priority, the last one."""
    for pattern in TOTAL_LABELS:
        best = None
        for li in range(start, len(lines)):
            m = pattern.search(lines[li].text)
            if not m:
                continue
            we = lines[li].word_at(m.end() - 1)
            nums = _numbers_in(lines[li].words[we + 1:])
            if not nums and li + 1 < len(lines):
                nums = _numbers_in(lines[li + 1].words)
            if nums:
                try:
                    best = (li, rupees_to_paise(parse_money(nums[-1])))
                except ValueError:
                    continue
        if best:
            return best
    return None, None


# ---- line items -----------------------------------------------------------------------------

def _is_table_header(text: str) -> bool:
    t = text.lower()
    return bool(re.search(r"\b(qty|quantity)\b", t)) and bool(
        re.search(r"\b(sku|item|code|description|particulars|product)\b", t))


@dataclass
class _Row:
    sku: str | None
    description: str | None
    numbers: list[tuple[str, float]]  # (cleaned number, right edge x) from the right-hand end of the row
    text: str


def _split_row(words: list[Word], has_sr_column: bool) -> _Row | None:
    kept = [w for w in words if w.text not in SEPARATORS and w.text.lower() not in CURRENCY_TOKENS
            and not re.fullmatch(r"[|\[\]{}_—–=]+", w.text)]
    if not kept:
        return None
    nums: list[tuple[str, float]] = []
    i = len(kept) - 1
    while i >= 0 and len(nums) < 3:  # numbers from the right: [qty] [unit price] amount
        n = _clean_number_token(kept[i].text)
        if n is None:
            break
        nums.insert(0, (n, kept[i].x1))
        i -= 1
    head = [w.text for w in kept[: i + 1]]
    if head and has_sr_column and re.fullmatch(r"\d{1,3}\.?", head[0]) and len(head) > 1:
        head = head[1:]
    elif len(head) >= 2 and re.fullmatch(r"\d{1,3}\.?", head[0]) and SKU_TOKEN.match(head[1]):
        head = head[1:]
    sku = None
    if head and SKU_TOKEN.match(head[0]):
        sku, head = head[0], head[1:]
    return _Row(sku, clean_text(" ".join(head), 500), nums, " ".join(w.text for w in words))


def _to_line(row: _Row, qty: str | None, price: str | None, total: str | None) -> LineData | None:
    try:
        return LineData(
            sku=row.sku, description=row.description,
            quantity=parse_quantity(qty) if qty else None,
            unit_price_paise=rupees_to_paise(parse_money(price)) if price else None,
            line_total_paise=rupees_to_paise(parse_money(total)) if total else None,
        )
    except ValueError:
        return None


def _parse_items(lines: list[Line], start: int, end_idx: int, warnings: list[str], *,
                 has_sr: bool, require_sku: bool) -> list[LineData]:
    """Rows between `start` (exclusive) and `end_idx`. A row missing a number (OCR dropped it) keeps the
    numbers it has, placed by column position learned from the complete rows; the gap stays EMPTY so the
    'required' check flags it. Nothing is guessed."""
    entries: list[tuple[_Row, LineData | None]] = []
    for line in lines[start + 1: end_idx]:
        row = _split_row(line.words, has_sr)
        if row is None:
            continue
        if require_sku and not row.sku:
            continue
        if len(row.numbers) == 3:
            entries.append((row, _to_line(row, *(n for n, _ in row.numbers))))
            continue
        if row.sku and row.numbers:
            entries.append((row, None))  # partial row, resolved below
            continue
        text = row.text.strip()
        if entries and not row.numbers and not row.sku and re.search(r"[A-Za-z]", text):
            prev = entries[-1][1]  # wrapped second line of the previous description
            if prev is not None:
                prev.description = clean_text(f"{prev.description or ''} {text}", 500)

    complete = [r for r, li in entries if li is not None]
    centres = None
    if complete:
        centres = [sorted(r.numbers[k][1] for r in complete)[len(complete) // 2] for k in range(3)]

    items: list[LineData] = []
    for row, li in entries:
        if li is None:
            slots: list[str | None] = [None, None, None]
            if centres:
                for value, x in row.numbers:
                    k = min(range(3), key=lambda c: abs(centres[c] - x))
                    slots[k] = value
            else:
                slots[3 - len(row.numbers):] = [n for n, _ in row.numbers]  # amount is always rightmost
            li = _to_line(row, *slots) or LineData(sku=row.sku, description=row.description)
            warnings.append(f"Line {len(items) + 1} ({row.sku}): some numbers could not be read. "
                            "Please fill them in from the PDF.")
        items.append(li)
    return items


# ---- entry point ----------------------------------------------------------------------------

def parse_po(lines: list[Line]) -> ParseResult:
    warnings: list[str] = []
    header_idx = next((i for i, ln in enumerate(lines) if _is_table_header(ln.text)), None)
    header_stop = header_idx if header_idx is not None else None

    po_number = _label_value(lines, PO_NUMBER_LABEL, _accept_po_number, header_stop)
    if po_number is None:
        for ln in lines[: header_stop or len(lines)]:
            m = PO_NUMBER_ANYWHERE.search(ln.text)
            if m:
                po_number = normalize_po_number(m.group(1))
                break

    po_date = _label_value(lines, DATE_LABEL, _accept_date, header_stop)
    if po_date is None:
        for ln in lines[: header_stop or len(lines)]:
            po_date = _accept_date(ln.text)
            if po_date:
                break

    vendor = _label_value(lines, VENDOR_LABEL, _accept_vendor, header_stop)

    total_idx, total_paise = _find_total(lines, header_idx + 1 if header_idx is not None else 0)

    items: list[LineData] = []
    end_idx = total_idx if total_idx is not None else len(lines)
    if header_idx is not None:
        for j in range(header_idx + 1, end_idx):
            if TABLE_END.match(lines[j].text.strip()):
                end_idx = j
                break
        has_sr = bool(re.match(r"(sr|s\.\s?no|sl)\b", lines[header_idx].text.strip().lower()))
        items = _parse_items(lines, header_idx, end_idx, warnings, has_sr=has_sr, require_sku=False)
    else:
        # No header row recognised (common with OCR): accept only lines that clearly look like items,
        # i.e. start with an SKU (optionally after a serial number) and end with numbers.
        items = _parse_items(lines, -1, end_idx, warnings, has_sr=False, require_sku=True)
        if items:
            warnings.append("The table header could not be read; line items were picked up by their SKU. "
                            "Please check them.")
        else:
            warnings.append("No line-item table found; please add line items by hand.")

    data = POData(po_number=po_number, po_date=po_date, vendor_name=vendor,
                  document_total_paise=total_paise, line_items=items)
    found = {
        "po_number": po_number is not None,
        "po_date": po_date is not None,
        "vendor_name": vendor is not None,
        "document_total": total_paise is not None,
        "line_items": len(items),
    }
    for f, label in (("po_number", "PO number"), ("po_date", "PO date"),
                     ("vendor_name", "vendor"), ("document_total", "PO total")):
        if not found[f]:
            warnings.append(f"Could not find the {label} in the PDF; please type it in.")
    return ParseResult(data=data, found=found, warnings=warnings)
