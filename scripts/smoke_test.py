"""Check the access-control rules against a RUNNING deployment, exactly as curl/Postman would.

    python scripts/smoke_test.py https://your-app.onrender.com <test-user-password>

It creates a few POs numbered SMOKE-<timestamp>-N (they stay in the database as test data)
and prints PASS/FAIL for each rule. Exit code 1 if anything fails.
"""
from __future__ import annotations

import sys
import time

import httpx

if len(sys.argv) != 3:
    sys.exit(__doc__)
BASE, PASSWORD = sys.argv[1].rstrip("/"), sys.argv[2]
c = httpx.Client(base_url=BASE, timeout=90)  # free hosts can take ~60 s to wake up
failures = 0
stamp = time.strftime("%m%d%H%M%S")
seq = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global failures
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"   <- {detail}"))
    failures += 0 if cond else 1


def login(u: str) -> dict:
    r = c.post("/api/auth/login", json={"username": u, "password": PASSWORD})
    r.raise_for_status()
    return {"Authorization": f"Bearer {r.json()['token']}"}


def new_po(h: dict, total: str = "88500") -> dict:
    global seq
    seq += 1
    r = c.post("/api/pos", headers=h, json={
        "po_number": f"SMOKE-{stamp}-{seq}", "po_date": "15-11-2026", "vendor_name": "Smoke Test Vendor",
        "document_total": total, "line_items": [
            {"sku": "MC-001", "description": "Body Wash", "quantity": "500", "unit_price": "120", "line_total": "60000"},
            {"sku": "MC-014", "description": "Face Scrub", "quantity": "300", "unit_price": "95", "line_total": "28500"}]})
    r.raise_for_status()
    return r.json()


h = c.get("/health")
check("/health is 200 and database ok", h.status_code == 200 and h.json().get("database") == "ok", h.text)
check("no login -> 401", c.get("/api/pos").status_code == 401)

c1, c2, a1, l1 = (login(u) for u in ("creator1", "creator2", "approver1", "lead1"))

po = new_po(c1)
check("creator2 cannot open creator1's PO (404)", c.get(f"/api/pos/{po['id']}", headers=c2).status_code == 404)
check("approver cannot see a DRAFT (404)", c.get(f"/api/pos/{po['id']}", headers=a1).status_code == 404)
c.post(f"/api/pos/{po['id']}/submit", headers=c1).raise_for_status()
check("creator cannot approve (403)", c.post(f"/api/pos/{po['id']}/approve", headers=c1).status_code == 403)
check("submitted PO is locked for edits (409)",
      c.put(f"/api/pos/{po['id']}", headers=c1, json={"po_number": po["po_number"]}).status_code == 409)
check("reject without reason refused (400)",
      c.post(f"/api/pos/{po['id']}/reject", headers=a1, json={"reason": " "}).status_code == 400)
check("approver1 approves (200)", c.post(f"/api/pos/{po['id']}/approve", headers=a1).status_code == 200)
check("second approve refused (409)", c.post(f"/api/pos/{po['id']}/approve", headers=l1).status_code == 409)

own = new_po(l1)
c.post(f"/api/pos/{own['id']}/submit", headers=l1).raise_for_status()
check("lead1 cannot approve own PO (403)", c.post(f"/api/pos/{own['id']}/approve", headers=l1).status_code == 403)
r = c.post(f"/api/pos/{own['id']}/reject", headers=a1, json={"reason": "smoke test rejection"})
check("approver1 rejects with reason (200)", r.status_code == 200 and r.json()["status"] == "REJECTED")
r = c.post(f"/api/pos/{own['id']}/submit", headers=l1)
check("creator resubmits rejected PO (200)", r.status_code == 200 and r.json()["status"] == "SUBMITTED")
actions = [x["action"] for x in r.json()["history"]]
check("history records submit/reject/resubmit", actions[-3:] == ["SUBMIT", "REJECT", "RESUBMIT"], str(actions))

dup = c.post("/api/pos", headers=c2, json={"po_number": po["po_number"]})
check("duplicate PO number refused (409)", dup.status_code == 409 and "Smoke Test Vendor" not in dup.text)
bad = new_po(c1, total="142500")
check("PO with wrong total cannot be submitted (422)", c.post(f"/api/pos/{bad['id']}/submit", headers=c1).status_code == 422)

# ---- PDF reading + object storage, with the four sample PDFs ---------------------------------
# Uploads only read the PDF and store it; the sample PO numbers are NOT saved as POs, so reviewers
# can still upload sample 1 themselves and get a clean result.
from pathlib import Path  # noqa: E402

FIX = Path(__file__).resolve().parent.parent / "tests" / "fixtures"


def upload(name: str) -> dict:
    r = c.post("/api/uploads", headers=c1, files={"file": (name, (FIX / name).read_bytes(), "application/pdf")})
    check(f"upload {name} (201)", r.status_code == 201, f"{r.status_code} {r.text[:300]}")
    return r.json() if r.status_code == 201 else {}


u1 = upload("sample_1_digital.pdf")
if u1:
    res = u1["result"]
    check("sample 1: PO-2026-001, 5 lines, total 254200.00, totals match",
          res["po_number"] == "PO-2026-001" and len(res["line_items"]) == 5
          and res["document_total"] == "254200.00" and res["totals_match"] is True, str(res)[:300])
    data = {**u1["extraction"]["data"], "po_number": f"SMOKE-{stamp}-PDF", "upload_id": u1["upload_id"]}
    r = c.post("/api/pos", headers=c1, json=data)
    check("save draft from uploaded PDF (201)", r.status_code == 201, r.text[:300])
    if r.status_code == 201:
        po_pdf = r.json()
        f = c.get(po_pdf["file"]["url"], headers=c1, follow_redirects=False)
        signed = f.headers.get("location", "")
        if f.status_code == 200:  # local-disk storage (development) streams the file directly
            check("original PDF opens again from storage (local disk)", f.content[:5] == b"%PDF-")
        else:
            check("PDF link is a short-lived signed Supabase URL (302)",
                  f.status_code == 302 and "/object/sign/" in signed, f"{f.status_code} {f.text[:200]}")
            if signed:
                pdf = httpx.get(signed, timeout=60)
                check("original PDF opens again from Supabase storage",
                      pdf.status_code == 200 and pdf.content[:5] == b"%PDF-", f"{pdf.status_code}")
        check("creator2 cannot open creator1's PDF (404)",
              c.get(po_pdf["file"]["url"], headers=c2, follow_redirects=False).status_code == 404)

u2 = upload("sample_2_mismatch.pdf")
if u2:
    check("sample 2: total mismatch flagged (124500 vs 142500)",
          u2["result"]["totals_match"] is False and u2["result"]["calculated_total"] == "124500.00", str(u2["result"])[:200])

u3 = upload("sample_3_resent.pdf")
if u3:
    check("sample 3: PO-2026-001 read (duplicate is stopped once PO-2026-001 is saved)",
          u3["result"]["po_number"] == "PO-2026-001", str(u3["result"])[:200])

u4 = upload("sample_4_garbled.pdf")
if u4:
    method = u4["result"]["extraction_method"]
    if method == "ocr":
        check("sample 4: read with OCR -> PO-2026-005, 4 lines, total 191400.00, totals match",
              u4["result"]["po_number"] == "PO-2026-005" and len(u4["result"]["line_items"]) == 4
              and u4["result"]["totals_match"] is True, str(u4["result"])[:300])
    else:
        check("sample 4: recognised as unreadable, nothing filled in",
              method == "none" and u4["result"]["po_number"] is None, str(u4["result"])[:200])

print(f"\n{'ALL PASSED' if failures == 0 else f'{failures} FAILED'}")
sys.exit(1 if failures else 0)
