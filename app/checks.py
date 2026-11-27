"""The PO checks. They run on the server: for the live form preview, on every save, and again on submit,
using what is stored, whatever the browser sent.

  1. Required fields: PO number, date, vendor, total.
  2. Valid numbers: quantity and unit price are positive (format parsing lives in values.py).
  3. Line maths: quantity x unit price = line total, within ₹1.
  4. PO maths: sum of line totals = PO total, within ₹1. No line items -> "Line items not checked".
  5. No duplicates: PO number must not already exist (the DB unique constraint is the real guard).

Each issue names the form field it belongs to (e.g. "line_items.2.line_total") so the UI can highlight it.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from app.values import format_inr, paise_to_str, quantity_to_str

TOLERANCE_PAISE = 100  # ₹1


@dataclass
class LineData:
    sku: str | None = None
    description: str | None = None
    quantity: Decimal | None = None
    unit_price_paise: int | None = None
    line_total_paise: int | None = None


@dataclass
class POData:
    po_number: str | None = None
    po_date: date | None = None
    vendor_name: str | None = None
    document_total_paise: int | None = None
    line_items: list[LineData] = field(default_factory=list)


def _issue(field_name: str, code: str, message: str, blocking: bool = True) -> dict:
    return {"field": field_name, "code": code, "message": message, "blocking": blocking}


def run_checks(data: POData, *, duplicate: bool = False) -> dict:
    issues: list[dict] = []

    # 1. Required fields
    if not data.po_number:
        issues.append(_issue("po_number", "required", "PO number is required."))
    if not data.po_date:
        issues.append(_issue("po_date", "required", "PO date is required."))
    if not data.vendor_name:
        issues.append(_issue("vendor_name", "required", "Vendor name is required."))
    if data.document_total_paise is None:
        issues.append(_issue("document_total", "required", "PO total is required."))
    elif data.document_total_paise <= 0:
        issues.append(_issue("document_total", "not_positive", "PO total must be more than zero."))

    # 5. Duplicate
    if duplicate and data.po_number:
        issues.append(_issue("po_number", "duplicate", f"PO number {data.po_number} already exists."))

    # 2 + 3. Line items
    all_line_totals_known = True
    calculated = 0
    for i, li in enumerate(data.line_items):
        n = i + 1
        prefix = f"line_items.{i}"
        if not (li.sku or li.description):
            issues.append(_issue(f"{prefix}.description", "required", f"Line {n}: SKU or description is required."))
        if li.quantity is None:
            issues.append(_issue(f"{prefix}.quantity", "required", f"Line {n}: quantity is required."))
        elif li.quantity <= 0:
            issues.append(_issue(f"{prefix}.quantity", "not_positive", f"Line {n}: quantity must be positive."))
        if li.unit_price_paise is None:
            issues.append(_issue(f"{prefix}.unit_price", "required", f"Line {n}: unit price is required."))
        elif li.unit_price_paise <= 0:
            issues.append(_issue(f"{prefix}.unit_price", "not_positive", f"Line {n}: unit price must be positive."))
        if li.line_total_paise is None:
            all_line_totals_known = False
            issues.append(_issue(f"{prefix}.line_total", "required", f"Line {n}: line total is required."))
        else:
            calculated += li.line_total_paise
            if li.quantity is not None and li.unit_price_paise is not None:
                expected = li.quantity * li.unit_price_paise  # Decimal paise
                if abs(expected - li.line_total_paise) > TOLERANCE_PAISE:
                    issues.append(_issue(
                        f"{prefix}.line_total", "line_math",
                        f"Line {n}: {quantity_to_str(li.quantity)} × {format_inr(li.unit_price_paise)} = "
                        f"{format_inr(int(expected))}, but the line total says {format_inr(li.line_total_paise)}.",
                    ))

    # 4. PO maths
    line_items_checked = bool(data.line_items)
    totals_match: bool | None = None
    calculated_total: int | None = calculated if data.line_items and all_line_totals_known else None
    if not data.line_items:
        issues.append(_issue("line_items", "line_items_not_checked",
                             "Line items not checked: this PO has no line items, so the total could not be verified.",
                             blocking=False))
    elif calculated_total is not None and data.document_total_paise is not None:
        totals_match = abs(calculated_total - data.document_total_paise) <= TOLERANCE_PAISE
        if not totals_match:
            issues.append(_issue(
                "document_total", "po_math",
                f"Line items add up to {format_inr(calculated_total)}, "
                f"but the PO total says {format_inr(data.document_total_paise)}.",
            ))

    return {
        "ok": not any(i["blocking"] for i in issues),
        "issues": issues,
        "calculated_total": paise_to_str(calculated_total),
        "document_total": paise_to_str(data.document_total_paise),
        "totals_match": totals_match,
        "line_items_checked": line_items_checked,
    }
