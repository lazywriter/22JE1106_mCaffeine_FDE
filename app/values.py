"""Parsing and formatting of money, quantities and dates.

Money: '₹1,24,500.00', 'Rs. 124500', 'INR 1,24,500', '124,500' all parse to Decimal('124500.00').
Stored as integer paise. Never float.
Dates: day-month-year is assumed ('15-11-2026', '15/11/2026', '15.11.2026', '15 Nov 2026');
ISO '2026-11-15' is also accepted (that is what the API returns).
"""
from __future__ import annotations

import re
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

_CURRENCY_RE = re.compile(r"(₹|\bRs\b\.?|\bINR\b|/-)", re.IGNORECASE)
# 1,24,500.00 (Indian grouping), 124,500 (western), 124500, 124500.5
_NUMBER_RE = re.compile(r"^[+-]?(?:\d{1,3}(?:,\d{2,3})+|\d+)(?:\.\d+)?$")


def _to_decimal(raw: object, *, currency: bool) -> Decimal | None:
    if raw is None:
        return None
    if isinstance(raw, bool):
        raise ValueError("not a number")
    if isinstance(raw, Decimal):
        return raw
    if isinstance(raw, int):
        return Decimal(raw)
    if isinstance(raw, float):
        return Decimal(str(raw))  # str() avoids binary float artefacts like 0.1000000000000000055
    s = str(raw).strip()
    if not s:
        return None
    if currency:
        s = _CURRENCY_RE.sub("", s)
    s = s.replace(" ", "").replace(" ", "")
    if not _NUMBER_RE.match(s):
        raise ValueError(f"'{raw}' is not a valid number")
    try:
        return Decimal(s.replace(",", ""))
    except InvalidOperation as exc:  # pragma: no cover - regex already guards this
        raise ValueError(f"'{raw}' is not a valid number") from exc


def parse_money(raw: object) -> Decimal | None:
    """Return rupees as Decimal rounded to 2 places, None for empty input, ValueError if unreadable."""
    d = _to_decimal(raw, currency=True)
    return None if d is None else d.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def parse_quantity(raw: object) -> Decimal | None:
    d = _to_decimal(raw, currency=False)
    if d is None:
        return None
    if d != d.quantize(Decimal("0.001")):
        raise ValueError("quantity can have at most 3 decimal places")
    return d


def rupees_to_paise(d: Decimal | None) -> int | None:
    if d is None:
        return None
    return int((d * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def paise_to_str(p: int | None) -> str | None:
    """API representation: a decimal string like '124500.00' (exact, unlike a JSON float)."""
    if p is None:
        return None
    sign = "-" if p < 0 else ""
    p = abs(p)
    return f"{sign}{p // 100}.{p % 100:02d}"


def format_inr(p: int | None) -> str:
    """₹1,24,500.00 style (Indian digit grouping) for human-readable messages."""
    if p is None:
        return "—"
    sign = "-" if p < 0 else ""
    p = abs(p)
    rupees, paise = divmod(p, 100)
    s = str(rupees)
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        s = ",".join(groups + [tail])
    return f"{sign}₹{s}.{paise:02d}"


def quantity_to_str(q: Decimal | None) -> str | None:
    if q is None:
        return None
    return format(Decimal(q).normalize(), "f")  # Decimal('500.000') -> '500', '2.500' -> '2.5'


_MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "sept": 9, "oct": 10, "nov": 11, "dec": 12,
}

_ISO_RE = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})$")
_DMY_NUM_RE = re.compile(r"^(\d{1,2})\s*[-/.]\s*(\d{1,2})\s*[-/.]\s*(\d{2}|\d{4})$")
_DMY_TXT_RE = re.compile(r"^(\d{1,2})(?:st|nd|rd|th)?[\s\-/.]+([A-Za-z]{3,9})\.?,?[\s\-/.]+(\d{2}|\d{4})$")
_MDY_TXT_RE = re.compile(r"^([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})$")

# Used by the PDF parser to find a date inside a longer line of text.
DATE_SEARCH_RE = re.compile(
    r"\b(\d{4}-\d{1,2}-\d{1,2}"
    r"|\d{1,2}\s*[-/.]\s*\d{1,2}\s*[-/.]\s*(?:\d{4}|\d{2})"
    r"|\d{1,2}(?:st|nd|rd|th)?[\s\-]+[A-Za-z]{3,9}\.?,?[\s\-]+\d{4})\b"
)


def _year(y: str) -> int:
    n = int(y)
    return 2000 + n if len(y) == 2 else n


def _month(name: str) -> int:
    key = name.lower()[:4] if name.lower().startswith("sept") else name.lower()[:3]
    if key not in _MONTHS:
        raise ValueError(f"unknown month '{name}'")
    return _MONTHS[key]


def parse_date(raw: object) -> date | None:
    if raw is None:
        return None
    if isinstance(raw, date):
        return raw
    s = str(raw).strip()
    if not s:
        return None
    try:
        if m := _ISO_RE.match(s):
            return date(int(m[1]), int(m[2]), int(m[3]))
        if m := _DMY_NUM_RE.match(s):
            return date(_year(m[3]), int(m[2]), int(m[1]))
        if m := _DMY_TXT_RE.match(s):
            return date(_year(m[3]), _month(m[2]), int(m[1]))
        if m := _MDY_TXT_RE.match(s):
            return date(int(m[3]), _month(m[1]), int(m[2]))
    except ValueError as exc:
        raise ValueError(f"'{s}' is not a valid date") from exc
    raise ValueError(f"'{s}' is not a date we understand (use DD-MM-YYYY)")


def normalize_po_number(raw: str | None) -> str | None:
    """'  po-2026-001 ' and 'PO-2026-001' are the same PO; store one canonical form."""
    if raw is None:
        return None
    s = re.sub(r"\s+", "", str(raw)).upper()
    return s or None


def clean_text(raw: str | None, max_len: int) -> str | None:
    if raw is None:
        return None
    s = re.sub(r"\s+", " ", str(raw)).strip()
    return s[:max_len] or None
