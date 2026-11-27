"""Every rule from section 3 of the brief, exercised through the HTTP API like curl/Postman would."""
import itertools

from tests.conftest import auth, sample

_n = itertools.count(1)


def good_po(number=None):
    return {
        "po_number": number or f"TEST-{next(_n):04d}",
        "po_date": "15-11-2026",
        "vendor_name": "ABC Industries",
        "document_total": "₹88,500.00",
        "line_items": [
            {"sku": "MC-001", "description": "Body Wash 200ml", "quantity": "500", "unit_price": "120", "line_total": "60,000"},
            {"sku": "MC-014", "description": "Coffee Face Scrub", "quantity": "300", "unit_price": "95", "line_total": "28500"},
        ],
    }


def create(client, token, body=None):
    r = client.post("/api/pos", json=body or good_po(), headers=auth(token))
    assert r.status_code == 201, r.text
    return r.json()


def submitted(client, token):
    po = create(client, token)
    r = client.post(f"/api/pos/{po['id']}/submit", headers=auth(token))
    assert r.status_code == 200, r.text
    return r.json()


# Rule 1 -----------------------------------------------------------------------------------------
def test_no_login_401(client):
    assert client.get("/api/pos").status_code == 401
    assert client.post("/api/pos/1/approve").status_code == 401
    assert client.get("/api/pos", headers={"Authorization": "Bearer not-a-token"}).status_code == 401


def test_wrong_password(client):
    assert client.post("/api/auth/login", json={"username": "creator1", "password": "nope"}).status_code == 401


def test_passwords_are_hashed(client):
    from app.db import session_scope
    from app.models import User
    with session_scope() as db:
        h = db.query(User).filter_by(username="creator1").one().password_hash
    assert h.startswith("$2") and "Test@12345" not in h


# Rule 2 -----------------------------------------------------------------------------------------
def test_only_approvers_approve(client, tokens):
    po = submitted(client, tokens["creator1"])
    for who in ("creator1", "creator2"):
        assert client.post(f"/api/pos/{po['id']}/approve", headers=auth(tokens[who])).status_code == 403
        assert client.post(f"/api/pos/{po['id']}/reject", json={"reason": "x"}, headers=auth(tokens[who])).status_code == 403


# Rule 3 -----------------------------------------------------------------------------------------
def test_nobody_approves_own_po(client, tokens):
    po = submitted(client, tokens["lead1"])
    r = client.post(f"/api/pos/{po['id']}/approve", headers=auth(tokens["lead1"]))
    assert r.status_code == 403
    r = client.post(f"/api/pos/{po['id']}/reject", json={"reason": "x"}, headers=auth(tokens["lead1"]))
    assert r.status_code == 403
    # ...but lead1 can decide someone else's PO, and approver1 can decide lead1's
    other = submitted(client, tokens["creator1"])
    assert client.post(f"/api/pos/{other['id']}/approve", headers=auth(tokens["lead1"])).status_code == 200
    assert client.post(f"/api/pos/{po['id']}/approve", headers=auth(tokens["approver1"])).status_code == 200


# Rule 4 -----------------------------------------------------------------------------------------
def test_creators_cannot_see_each_others_pos(client, tokens):
    po = create(client, tokens["creator1"])
    assert client.get(f"/api/pos/{po['id']}", headers=auth(tokens["creator2"])).status_code == 404
    assert client.put(f"/api/pos/{po['id']}", json=good_po(), headers=auth(tokens["creator2"])).status_code == 404
    assert client.post(f"/api/pos/{po['id']}/submit", headers=auth(tokens["creator2"])).status_code == 404
    assert client.get(f"/api/pos/{po['id']}/file", headers=auth(tokens["creator2"])).status_code == 404
    ids = [p["id"] for p in client.get("/api/pos", headers=auth(tokens["creator2"])).json()["items"]]
    assert po["id"] not in ids


def test_edit_only_while_draft_or_rejected(client, tokens):
    po = submitted(client, tokens["creator1"])
    r = client.put(f"/api/pos/{po['id']}", json=good_po(po["po_number"]), headers=auth(tokens["creator1"]))
    assert r.status_code == 409
    client.post(f"/api/pos/{po['id']}/approve", headers=auth(tokens["approver1"]))
    r = client.put(f"/api/pos/{po['id']}", json=good_po(po["po_number"]), headers=auth(tokens["creator1"]))
    assert r.status_code == 409  # APPROVED is final


# Rule 5 -----------------------------------------------------------------------------------------
def test_only_submitted_can_be_decided_and_no_double_approve(client, tokens):
    draft = create(client, tokens["lead1"])
    assert client.post(f"/api/pos/{draft['id']}/approve", headers=auth(tokens["approver1"])).status_code == 404  # drafts are private
    po = submitted(client, tokens["creator1"])
    assert client.post(f"/api/pos/{po['id']}/approve", headers=auth(tokens["approver1"])).status_code == 200
    assert client.post(f"/api/pos/{po['id']}/approve", headers=auth(tokens["approver1"])).status_code == 409
    assert client.post(f"/api/pos/{po['id']}/reject", json={"reason": "late"}, headers=auth(tokens["lead1"])).status_code == 409


def test_conditional_update_is_atomic(client, tokens):
    """Simulates the race: the PO is approved between the permission check and the UPDATE."""
    from app import workflow
    from app.db import session_scope
    from app.models import PurchaseOrder, User

    po = submitted(client, tokens["creator1"])
    with session_scope() as db:
        a1 = db.query(User).filter_by(username="approver1").one()
        stale = db.get(PurchaseOrder, po["id"])
        workflow.approve(db, a1, stale)
    with session_scope() as db:
        lead = db.query(User).filter_by(username="lead1").one()
        stale = db.get(PurchaseOrder, po["id"])
        stale.status = "SUBMITTED"  # pretend this request read the row before the approval landed
        db.expunge(stale)
        try:
            workflow.approve(db, lead, stale)
            raise AssertionError("second approval must fail")
        except Exception as exc:
            assert getattr(exc, "status_code", None) == 409


# Rule 6 -----------------------------------------------------------------------------------------
def test_reject_needs_reason_and_resubmit_flow(client, tokens):
    po = submitted(client, tokens["creator2"])
    for body in (None, {}, {"reason": ""}, {"reason": "   "}):
        r = client.post(f"/api/pos/{po['id']}/reject", json=body, headers=auth(tokens["approver1"]))
        assert r.status_code == 400
    r = client.post(f"/api/pos/{po['id']}/reject", json={"reason": "Rate for MC-014 is wrong"}, headers=auth(tokens["approver1"]))
    assert r.status_code == 200 and r.json()["status"] == "REJECTED"
    # creator fixes the SAME PO and resubmits
    fixed = good_po(po["po_number"]); fixed["vendor_name"] = "ABC Industries Pvt Ltd"
    assert client.put(f"/api/pos/{po['id']}", json=fixed, headers=auth(tokens["creator2"])).status_code == 200
    r = client.post(f"/api/pos/{po['id']}/submit", headers=auth(tokens["creator2"]))
    assert r.status_code == 200 and r.json()["status"] == "SUBMITTED"
    actions = [h["action"] for h in r.json()["history"]]
    assert actions == ["CREATE", "SUBMIT", "REJECT", "EDIT", "RESUBMIT"]
    reject = [h for h in r.json()["history"] if h["action"] == "REJECT"][0]
    assert reject["remark"] == "Rate for MC-014 is wrong" and reject["actor"]["username"] == "approver1" and reject["at"]


# Rule 7 -----------------------------------------------------------------------------------------
def test_approvers_see_submitted_but_cannot_edit(client, tokens):
    po = submitted(client, tokens["creator1"])
    queue = client.get("/api/pos?scope=to_decide", headers=auth(tokens["approver1"])).json()["items"]
    assert po["id"] in [p["id"] for p in queue]
    assert all(p["status"] == "SUBMITTED" for p in queue)
    assert client.put(f"/api/pos/{po['id']}", json=good_po(), headers=auth(tokens["approver1"])).status_code in (403, 409)
    assert client.get("/api/pos?scope=to_decide", headers=auth(tokens["creator1"])).status_code == 403
    assert client.post("/api/pos", json=good_po(), headers=auth(tokens["approver1"])).status_code == 403


# Checks block submit ---------------------------------------------------------------------------
def test_submit_blocked_until_checks_pass(client, tokens):
    body = good_po(); body["document_total"] = "1,42,500"
    po = create(client, tokens["creator1"], body)  # saving a draft with problems is allowed...
    assert po["checks"]["ok"] is False
    r = client.post(f"/api/pos/{po['id']}/submit", headers=auth(tokens["creator1"]))
    assert r.status_code == 422  # ...submitting it is not
    assert any(i["code"] == "po_math" for i in r.json()["checks"]["issues"])


def test_unreadable_values_rejected(client, tokens):
    body = good_po(); body["document_total"] = "lots"
    r = client.post("/api/pos", json=body, headers=auth(tokens["creator1"]))
    assert r.status_code == 422 and r.json()["field_errors"][0]["field"] == "document_total"


def test_duplicate_po_number_stopped_without_leaking(client, tokens):
    create(client, tokens["creator1"], good_po("DUP-0001"))
    r = client.post("/api/pos", json=good_po("dup-0001 "), headers=auth(tokens["creator2"]))
    assert r.status_code == 409
    assert "already exists" in r.json()["error"] and "creator1" not in r.text and "ABC" not in r.text


# Upload flow with the real samples --------------------------------------------------------------
def test_upload_samples_end_to_end(client, tokens):
    t = tokens["creator1"]
    r = client.post("/api/uploads", files={"file": ("s1.pdf", sample("sample_1_digital.pdf"), "application/pdf")}, headers=auth(t))
    assert r.status_code == 201, r.text
    up = r.json()
    assert up["result"]["po_number"] == "PO-2026-001" and up["result"]["totals_match"] is True
    assert up["result"]["extraction_method"] == "text_layer"
    body = {**up["extraction"]["data"], "upload_id": up["upload_id"]}
    po = client.post("/api/pos", json=body, headers=auth(t)).json()
    assert po["extraction_method"] == "text_layer" and po["file"]
    assert client.get(po["file"]["url"], headers=auth(t)).content.startswith(b"%PDF")

    # sample 3: same PO number -> flagged on upload, stopped on save
    r = client.post("/api/uploads", files={"file": ("s3.pdf", sample("sample_3_resent.pdf"), "application/pdf")}, headers=auth(tokens["creator2"]))
    up3 = r.json()
    assert any(i["code"] == "duplicate" for i in up3["checks"]["issues"])
    r = client.post("/api/pos", json={**up3["extraction"]["data"], "upload_id": up3["upload_id"]}, headers=auth(tokens["creator2"]))
    assert r.status_code == 409

    # sample 2: mismatch flagged
    up2 = client.post("/api/uploads", files={"file": ("s2.pdf", sample("sample_2_mismatch.pdf"), "application/pdf")}, headers=auth(t)).json()
    assert up2["result"]["totals_match"] is False


def test_upload_rejects_non_pdf_and_big_files(client, tokens):
    t = tokens["creator1"]
    assert client.post("/api/uploads", files={"file": ("x.pdf", b"hello", "application/pdf")}, headers=auth(t)).status_code == 400
    big = b"%PDF-1.4\n" + b"0" * (5 * 1024 * 1024 + 10)
    assert client.post("/api/uploads", files={"file": ("big.pdf", big, "application/pdf")}, headers=auth(t)).status_code == 413
    assert client.post("/api/uploads", files={"file": ("s.pdf", sample("sample_1_digital.pdf"), "application/pdf")},
                       headers=auth(tokens["approver1"])).status_code == 403


# History is append-only ---------------------------------------------------------------------------
def test_history_has_no_edit_or_delete_api(client, tokens):
    po = submitted(client, tokens["creator1"])
    for method in ("put", "patch", "delete"):
        r = getattr(client, method)(f"/api/pos/{po['id']}/history", headers=auth(tokens["creator1"]))
        assert r.status_code in (404, 405)
    assert client.delete(f"/api/pos/{po['id']}", headers=auth(tokens["creator1"])).status_code == 405


def test_history_is_append_only_in_the_database(client, tokens):
    """On Postgres a trigger rejects UPDATE/DELETE on the action log, even from raw SQL."""
    import pytest
    from sqlalchemy import text

    from app.db import get_engine
    if get_engine().dialect.name != "postgresql":
        pytest.skip("trigger is Postgres-only")
    submitted(client, tokens["creator1"])
    for stmt in ("UPDATE po_action_log SET remark='tampered'", "DELETE FROM po_action_log"):
        with pytest.raises(Exception, match="append-only"):
            with get_engine().begin() as conn:
                conn.execute(text(stmt))


def test_csrf_header_required_for_cookie_auth(client):
    r = client.post("/api/auth/login", json={"username": "creator1", "password": "Test@12345"})
    cookie = r.cookies.get("po_session")
    client.cookies.clear()
    r = client.post("/api/pos", json=good_po(), cookies={"po_session": cookie})
    assert r.status_code == 403
    r = client.post("/api/pos", json=good_po(), cookies={"po_session": cookie}, headers={"X-Requested-With": "fetch"})
    assert r.status_code == 201
    client.cookies.clear()


def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200 and r.json()["database"] == "ok"


def test_friendly_errors_no_stack_traces(client, tokens):
    r = client.get("/api/pos/not-a-number", headers=auth(tokens["creator1"]))
    assert r.status_code == 422 and "Traceback" not in r.text and "error" in r.json()
