from datetime import date
from decimal import Decimal

import pytest

from app.checks import LineData, POData, run_checks
from app.values import format_inr, normalize_po_number, parse_date, parse_money, rupees_to_paise


@pytest.mark.parametrize("raw", ["₹1,24,500.00", "Rs. 124500", "INR 1,24,500", "124,500", "124500", "Rs 1,24,500/-", 124500])
def test_money_formats_parse_to_same_value(raw):
    assert parse_money(raw) == Decimal("124500.00")


@pytest.mark.parametrize("raw", ["abc", "12.34.56", "1,2", "₹"])
def test_bad_money_is_rejected(raw):
    with pytest.raises(ValueError):
        parse_money(raw)


def test_money_never_float():
    assert rupees_to_paise(parse_money(0.1)) == 10
    assert rupees_to_paise(parse_money("245.50")) == 24550


@pytest.mark.parametrize("raw", ["15-11-2026", "15/11/2026", "15.11.2026", "15 Nov 2026", "2026-11-15", "15th November 2026"])
def test_dates_day_first(raw):
    assert parse_date(raw) == date(2026, 11, 15)


def test_invalid_date():
    with pytest.raises(ValueError):
        parse_date("31-02-2026")


def test_inr_format_and_po_number():
    assert format_inr(12450000) == "₹1,24,500.00"
    assert normalize_po_number(" po-2026-001 ") == "PO-2026-001"


def _po(total, lines):
    return POData("PO-1", date(2026, 11, 15), "ABC", total, lines)


def test_checks_pass_for_good_po():
    lines = [LineData("MC-001", "Body Wash", Decimal(500), 12000, 6000000)]
    r = run_checks(_po(6000000, lines))
    assert r["ok"] and r["totals_match"] is True


def test_po_total_mismatch_flagged():
    lines = [LineData("A-1", "x", Decimal(500), 12000, 6000000),
             LineData("A-2", "y", Decimal(300), 9500, 2850000),
             LineData("A-3", "z", Decimal(200), 18000, 3600000)]
    r = run_checks(_po(14250000, lines))
    assert not r["ok"] and r["totals_match"] is False
    assert any(i["code"] == "po_math" and i["field"] == "document_total" for i in r["issues"])


def test_line_maths_within_one_rupee():
    ok = run_checks(_po(6000050, [LineData("A", "x", Decimal(500), 12000, 6000050)]))
    assert ok["ok"]
    bad = run_checks(_po(600000, [LineData("A", "x", Decimal(500), 12000, 600000)]))
    assert any(i["code"] == "line_math" and i["field"] == "line_items.0.line_total" for i in bad["issues"])


def test_no_line_items_is_not_silently_passed():
    r = run_checks(_po(100, []))
    assert r["line_items_checked"] is False
    assert any(i["code"] == "line_items_not_checked" for i in r["issues"])


def test_required_and_positive():
    r = run_checks(POData(line_items=[LineData("A", "x", Decimal(-1), 0, 100)]))
    codes = {(i["field"], i["code"]) for i in r["issues"]}
    assert ("po_number", "required") in codes and ("vendor_name", "required") in codes
    assert ("line_items.0.quantity", "not_positive") in codes and ("line_items.0.unit_price", "not_positive") in codes


def test_duplicate_flag():
    r = run_checks(_po(100, []), duplicate=True)
    assert any(i["code"] == "duplicate" for i in r["issues"]) and not r["ok"]
