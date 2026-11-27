"""Request bodies, and the conversion from raw form input to typed PO data.

Money/quantity/date fields arrive as strings (or numbers) and are parsed on the server with the same
rules used for PDFs, so a user may type 'Rs. 1,24,500' into the form. Values that cannot be read at all
come back as field errors (HTTP 422) instead of being silently stored as garbage.
"""
from __future__ import annotations

from datetime import date

from pydantic import BaseModel, Field

from app.checks import LineData, POData
from app.values import (
    clean_text,
    normalize_po_number,
    paise_to_str,
    parse_date,
    parse_money,
    parse_quantity,
    quantity_to_str,
    rupees_to_paise,
)

Scalar = str | int | float | None


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=200)


class LineItemIn(BaseModel):
    sku: str | None = Field(default=None, max_length=64)
    description: str | None = Field(default=None, max_length=500)
    quantity: Scalar = None
    unit_price: Scalar = None
    line_total: Scalar = None


class POIn(BaseModel):
    po_number: str | None = Field(default=None, max_length=64)
    po_date: str | None = Field(default=None, max_length=40)
    vendor_name: str | None = Field(default=None, max_length=200)
    document_total: Scalar = None
    line_items: list[LineItemIn] = Field(default_factory=list, max_length=200)
    upload_id: int | None = None


class CheckIn(POIn):
    po_id: int | None = None  # when previewing an existing PO, don't flag its own number as a duplicate


class RejectIn(BaseModel):
    reason: str | None = Field(default=None, max_length=2000)


def _is_blank_line(li: LineItemIn) -> bool:
    return all(v is None or str(v).strip() == "" for v in
               (li.sku, li.description, li.quantity, li.unit_price, li.line_total))


def parse_po_input(body: POIn) -> tuple[POData, list[dict]]:
    """Returns (data, field_errors). Empty values become None; unreadable values become field errors."""
    errors: list[dict] = []

    def attempt(field_name, fn, raw):
        try:
            return fn(raw)
        except ValueError as exc:
            errors.append({"field": field_name, "code": "invalid", "message": str(exc), "blocking": True})
            return None

    data = POData(
        po_number=normalize_po_number(body.po_number),
        po_date=attempt("po_date", parse_date, body.po_date),
        vendor_name=clean_text(body.vendor_name, 200),
        document_total_paise=rupees_to_paise(attempt("document_total", parse_money, body.document_total)),
    )
    for li in body.line_items:
        if _is_blank_line(li):  # ignore empty rows the user added and left blank
            continue
        i = len(data.line_items)
        data.line_items.append(LineData(
            sku=clean_text(li.sku, 64),
            description=clean_text(li.description, 500),
            quantity=attempt(f"line_items.{i}.quantity", parse_quantity, li.quantity),
            unit_price_paise=rupees_to_paise(attempt(f"line_items.{i}.unit_price", parse_money, li.unit_price)),
            line_total_paise=rupees_to_paise(attempt(f"line_items.{i}.line_total", parse_money, li.line_total)),
        ))
    return data, errors


def podata_to_json(data: POData) -> dict:
    """Same shape as the brief's example output (money as exact decimal strings)."""
    return {
        "po_number": data.po_number,
        "po_date": data.po_date.isoformat() if isinstance(data.po_date, date) else None,
        "vendor_name": data.vendor_name,
        "document_total": paise_to_str(data.document_total_paise),
        "line_items": [
            {
                "sku": li.sku,
                "description": li.description,
                "quantity": quantity_to_str(li.quantity),
                "unit_price": paise_to_str(li.unit_price_paise),
                "line_total": paise_to_str(li.line_total_paise),
            }
            for li in data.line_items
        ],
    }
