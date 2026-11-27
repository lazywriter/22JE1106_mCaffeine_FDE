from datetime import date

import pytest

from app.checks import run_checks
from app.extraction import ocr
from app.extraction.quality import assess_text
from app.extraction.service import InvalidPDF, extract_pdf
from tests.conftest import sample


def test_sample1_digital_header_and_items():
    r = extract_pdf(sample("sample_1_digital.pdf"))
    d = r["data"]
    assert r["extraction_method"] == "text_layer"
    assert (d.po_number, d.po_date, d.vendor_name, d.document_total_paise) == \
        ("PO-2026-001", date(2026, 11, 15), "ABC Industries", 25420000)
    assert [li.sku for li in d.line_items] == ["MC-001", "MC-014", "HY-203", "MC-027", "HY-118"]
    # the description that wraps onto a second line is joined back together
    assert d.line_items[3].description == "Coffee Body Scrub with Arabica Extract and Walnut Shell 250g"
    assert d.line_items[4].unit_price_paise == 24550
    assert run_checks(d)["ok"]


def test_sample2_total_mismatch_is_flagged():
    r = extract_pdf(sample("sample_2_mismatch.pdf"))
    d = r["data"]
    assert d.po_number == "PO-2026-003" and d.po_date == date(2026, 11, 20)  # 'P.O. #' label, dotted date
    assert d.document_total_paise == 14250000 and len(d.line_items) == 3
    c = run_checks(d)
    assert c["calculated_total"] == "124500.00" and c["totals_match"] is False and not c["ok"]


def test_sample3_same_po_number_as_sample1():
    d = extract_pdf(sample("sample_3_resent.pdf"))["data"]
    assert d.po_number == "PO-2026-001" and d.po_date == date(2026, 11, 15)  # '15 Nov 2026'


@pytest.mark.skipif(ocr.ocr_available(), reason="with OCR installed sample 4 is read; see test below")
def test_sample4_garbled_is_recognised_as_unreadable():
    r = extract_pdf(sample("sample_4_garbled.pdf"))
    assert r["extraction_method"] == "none" and r["readable"] is False
    assert r["text_layer_check"]["reason"] == "garbled"
    d = r["data"]
    assert d.po_number is None and d.document_total_paise is None and d.line_items == []  # no garbage filled in


@pytest.mark.skipif(not ocr.ocr_available(), reason="Tesseract not installed (it is in the Docker image)")
def test_sample4_read_with_ocr():
    r = extract_pdf(sample("sample_4_garbled.pdf"))
    d = r["data"]
    assert r["extraction_method"] == "ocr"
    assert d.po_number == "PO-2026-005" and d.po_date == date(2026, 11, 22)
    assert d.vendor_name == "Green Leaf Naturals"
    assert d.document_total_paise == 19140000
    assert [li.sku for li in d.line_items] == ["HY-305", "HY-311", "MC-042", "HY-320"]
    assert run_checks(d)["ok"]


def _line(y, *cells):
    """cells: (text, x0) pairs -> a Line of Words at height y."""
    from app.extraction.layout import Line, Word
    return Line([Word(t, x, x + 6 * len(t), y, y + 10) for t, x in cells])


def test_ocr_dropped_number_is_left_empty_not_guessed():
    """OCR lost the table header and one quantity: rows are still found by SKU, the remaining numbers land
    in the right columns by position, and the missing quantity is flagged instead of invented."""
    from app.extraction.parser import parse_po
    lines = [
        _line(10, ("Purchase", 50), ("Order", 110), ("No.", 150)),
        _line(25, ("PO-2026-009", 50)),
        _line(100, ("1", 50), ("HY-305", 80), ("Toner", 150), ("600", 380), ("88.00", 450), ("52,800.00", 520)),
        _line(120, ("2", 50), ("HY-311", 80), ("Moisturiser", 150), ("132.00", 444), ("59,400.00", 520)),
        _line(140, ("Grand", 380), ("Total", 420), ("Rs.", 470), ("1,12,200.00", 500)),
    ]
    r = parse_po(lines)
    a, b = r.data.line_items
    assert (a.sku, a.quantity, a.unit_price_paise) == ("HY-305", 600, 8800)
    assert (b.sku, b.quantity, b.unit_price_paise, b.line_total_paise) == ("HY-311", None, 13200, 5940000)
    assert any("HY-311" in w for w in r.warnings)
    checks = run_checks(r.data)
    assert any(i["field"] == "line_items.1.quantity" and i["code"] == "required" for i in checks["issues"])


def test_quality_check_needs_meaning_not_just_length():
    assert assess_text("PURCHASE ORDER PO Number PO-1 Vendor ABC Qty Total 100")["readable"]
    assert not assess_text("×¸÷ ¿«°×¦¶ U«¿¦®¸÷¿°§¯ ×C±¿§¨°¤¤¦ ¶÷¯°·¨¨¸ «¬¬Y¶" * 3)["readable"]
    assert not assess_text("lorem ipsum dolor sit amet consectetur adipiscing elit sed do")["readable"]
    assert assess_text("")["reason"] == "no_text"


def test_not_a_pdf():
    with pytest.raises(InvalidPDF):
        extract_pdf(b"%PDF-1.4 this is not really a pdf")
