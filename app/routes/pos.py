"""Purchase-order API. Each route: authenticate (current_user) -> authorize (permissions.*) -> act (workflow.*).

    GET    /api/pos                    list POs I may see          (?scope=mine|to_decide|all&status=...)
    POST   /api/uploads                upload a PDF, read it, return the review form data (nothing saved as PO yet)
    GET    /api/uploads/{id}/file      the uploaded PDF (uploader only)
    POST   /api/checks                 run the checks on unsaved form data (live highlighting)
    POST   /api/pos                    save a new DRAFT (from an upload or typed by hand)
    GET    /api/pos/{id}               PO + checks + history + what I may do with it
    PUT    /api/pos/{id}               edit (creator, DRAFT/REJECTED only)
    POST   /api/pos/{id}/submit        DRAFT|REJECTED -> SUBMITTED (creator; checks must pass)
    POST   /api/pos/{id}/approve       SUBMITTED -> APPROVED (approver, not the creator)
    POST   /api/pos/{id}/reject        SUBMITTED -> REJECTED (approver, not the creator, reason required)
    GET    /api/pos/{id}/file          the original PDF (signed, short-lived link)

There is deliberately no route that edits or deletes the action history.
"""
from __future__ import annotations

import hashlib
import json
import logging

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import JSONResponse, RedirectResponse, Response
from sqlalchemy.orm import Session

from app import permissions, workflow
from app.checks import run_checks
from app.config import get_settings
from app.db import get_db
from app.extraction.sandbox import extract_pdf_limited
from app.extraction.service import InvalidPDF
from app.models import STATUSES, SUBMITTED, PurchaseOrder, Upload, User
from app.permissions import allowed_actions
from app.schemas import CheckIn, POIn, RejectIn, parse_po_input, podata_to_json
from app.security import current_user
from app.storage import StorageError, get_storage, new_key
from app.values import paise_to_str, quantity_to_str

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["purchase orders"])


# ---- serialization ----------------------------------------------------------------------------

def _user_ref(u: User | None) -> dict | None:
    return None if u is None else {"id": u.id, "username": u.username, "display_name": u.display_name}


def po_summary(po: PurchaseOrder) -> dict:
    return {
        "id": po.id,
        "po_number": po.po_number,
        "po_date": po.po_date.isoformat() if po.po_date else None,
        "vendor_name": po.vendor_name,
        "document_total": paise_to_str(po.document_total_paise),
        "status": po.status,
        "extraction_method": po.extraction_method,
        "created_by": _user_ref(po.creator),
        "created_at": po.created_at.isoformat() if po.created_at else None,
        "updated_at": po.updated_at.isoformat() if po.updated_at else None,
    }


def po_detail(db: Session, po: PurchaseOrder, user: User) -> dict:
    out = po_summary(po)
    out.update({
        "line_items": [
            {"sku": li.sku, "description": li.description, "quantity": quantity_to_str(li.quantity),
             "unit_price": paise_to_str(li.unit_price_paise), "line_total": paise_to_str(li.line_total_paise)}
            for li in po.line_items
        ],
        "rejection_reason": po.rejection_reason,
        "decided_by": _user_ref(po.decider),
        "decided_at": po.decided_at.isoformat() if po.decided_at else None,
        "submitted_at": po.submitted_at.isoformat() if po.submitted_at else None,
        "file": {"filename": po.upload.original_filename, "url": f"/api/pos/{po.id}/file"} if po.upload else None,
        "checks": workflow.checks_for_po(db, po),
        "history": [
            {"id": h.id, "action": h.action, "from_status": h.from_status, "to_status": h.to_status,
             "remark": h.remark, "actor": _user_ref(h.actor), "at": h.created_at.isoformat() if h.created_at else None}
            for h in po.history
        ],
        "permissions": allowed_actions(user, po),
    })
    return out


def _duplicate_response() -> JSONResponse:
    # Says the number exists; never whose PO it is or what is in it.
    return JSONResponse(status_code=409, content={
        "error": "A PO with this number already exists. Duplicate POs cannot be entered.",
        "field_errors": [{"field": "po_number", "code": "duplicate",
                          "message": "This PO number already exists.", "blocking": True}],
    })


def _field_error_response(errors: list[dict]) -> JSONResponse:
    return JSONResponse(status_code=422, content={
        "error": "Some values could not be read. Please correct the highlighted fields.", "field_errors": errors,
    })


# ---- list ---------------------------------------------------------------------------------------

@router.get("/pos")
def list_pos(scope: str = Query("all", pattern="^(all|mine|to_decide)$"), status: str | None = None,
             user: User = Depends(current_user), db: Session = Depends(get_db)):
    q = db.query(PurchaseOrder).filter(permissions.visible_filter(user))
    if scope == "mine":
        q = q.filter(PurchaseOrder.created_by == user.id)
    elif scope == "to_decide":
        permissions.ensure_approver_role(user)
        q = q.filter(PurchaseOrder.status == SUBMITTED, PurchaseOrder.created_by != user.id)
    if status:
        if status not in STATUSES:
            raise HTTPException(status_code=400, detail=f"Unknown status '{status}'.")
        q = q.filter(PurchaseOrder.status == status)
    pos = q.order_by(PurchaseOrder.updated_at.desc(), PurchaseOrder.id.desc()).limit(500).all()
    return {"items": [po_summary(p) for p in pos]}


# ---- upload + extraction ------------------------------------------------------------------------

@router.post("/uploads", status_code=201)
def upload_pdf(file: UploadFile = File(...), user: User = Depends(current_user), db: Session = Depends(get_db)):
    permissions.ensure_creator_role(user)
    max_bytes = get_settings().max_upload_mb * 1024 * 1024
    data = file.file.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise HTTPException(status_code=413, detail=f"The PDF is larger than {get_settings().max_upload_mb} MB.")
    if not data.startswith(b"%PDF-"):
        raise HTTPException(status_code=400, detail="That file is not a PDF. Please upload a .pdf file.")

    try:
        # separate process + hard deadline: a hostile or broken PDF can't tie up the server
        result = extract_pdf_limited(data, get_settings().extraction_timeout_seconds)
    except InvalidPDF as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    key = new_key()
    try:
        get_storage().put(key, data, "application/pdf")
    except StorageError as exc:
        log.error("storage upload failed key=%s: %s", key, exc)
        raise HTTPException(status_code=502, detail="We could not store the PDF right now. Please try again.") from exc

    po_json = podata_to_json(result["data"])
    stored = {k: v for k, v in result.items() if k != "data"}
    stored["data"] = po_json
    upload = Upload(
        owner_id=user.id, storage_key=key, original_filename=(file.filename or "upload.pdf")[:255],
        size_bytes=len(data), sha256=hashlib.sha256(data).hexdigest(),
        extraction_method=result["extraction_method"], extraction_json=json.dumps(stored),
    )
    db.add(upload)
    db.commit()
    log.info("upload stored id=%s key=%s bytes=%d method=%s by=%s",
             upload.id, key, len(data), result["extraction_method"], user.username)

    checks = run_checks(result["data"], duplicate=workflow.is_duplicate_number(db, result["data"].po_number))
    return {
        "upload_id": upload.id,
        "filename": upload.original_filename,
        "file_url": f"/api/uploads/{upload.id}/file",
        "extraction": stored,
        # Same shape as the example in the brief:
        "result": {**po_json, "calculated_total": checks["calculated_total"],
                   "totals_match": checks["totals_match"], "extraction_method": result["extraction_method"]},
        "checks": checks,
    }


def _serve_file(storage_key: str, filename: str):
    storage = get_storage()
    try:
        url = storage.signed_url(storage_key, filename)
        if url:
            return RedirectResponse(url, status_code=302)
        content = storage.get(storage_key)
    except (StorageError, FileNotFoundError) as exc:
        log.error("could not fetch file key=%s: %s", storage_key, exc)
        raise HTTPException(status_code=502, detail="The PDF could not be fetched right now. Please try again.") from exc
    safe = "".join(c for c in filename if c.isalnum() or c in "._- ") or "po.pdf"
    return Response(content, media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="{safe}"'})


@router.get("/uploads/{upload_id}/file")
def upload_file(upload_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    upload = db.get(Upload, upload_id)
    if upload is None or upload.owner_id != user.id:
        raise HTTPException(status_code=404, detail="File not found.")
    return _serve_file(upload.storage_key, upload.original_filename)


# ---- checks preview ------------------------------------------------------------------------------

@router.post("/checks")
def preview_checks(body: CheckIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    data, field_errors = parse_po_input(body)
    if body.po_id is not None:
        permissions.get_visible_po(db, user, body.po_id)  # don't leak anything about POs you can't see
    checks = run_checks(data, duplicate=workflow.is_duplicate_number(db, data.po_number, body.po_id))
    checks["issues"] = field_errors + checks["issues"]
    checks["ok"] = checks["ok"] and not field_errors
    return checks


# ---- create / read / edit ------------------------------------------------------------------------

@router.post("/pos", status_code=201)
def create_po(body: POIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    permissions.ensure_creator_role(user)
    data, field_errors = parse_po_input(body)
    if field_errors:
        return _field_error_response(field_errors)
    method = "manual"
    if body.upload_id is not None:
        upload = db.get(Upload, body.upload_id)
        if upload is None or upload.owner_id != user.id:
            raise HTTPException(status_code=404, detail="Uploaded file not found.")
        if db.query(PurchaseOrder.id).filter(PurchaseOrder.upload_id == upload.id).first():
            raise HTTPException(status_code=409, detail="This uploaded PDF is already attached to a PO.")
        method = upload.extraction_method if upload.extraction_method != "none" else "manual"
    try:
        po = workflow.create_po(db, user, data, upload_id=body.upload_id, extraction_method=method)
    except workflow.DuplicatePONumber:
        return _duplicate_response()
    db.refresh(po)
    return po_detail(db, po, user)


@router.get("/pos/{po_id}")
def get_po(po_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    po = permissions.get_visible_po(db, user, po_id)
    return po_detail(db, po, user)


@router.put("/pos/{po_id}")
def edit_po(po_id: int, body: POIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    po = permissions.get_visible_po(db, user, po_id, lock=True)
    permissions.ensure_can_edit(user, po)
    data, field_errors = parse_po_input(body)
    if field_errors:
        db.rollback()
        return _field_error_response(field_errors)
    try:
        workflow.update_po(db, user, po, data)
    except workflow.DuplicatePONumber:
        return _duplicate_response()
    db.refresh(po)
    return po_detail(db, po, user)


# ---- status changes -------------------------------------------------------------------------------

@router.post("/pos/{po_id}/submit")
def submit_po(po_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    po = permissions.get_visible_po(db, user, po_id, lock=True)
    permissions.ensure_can_submit(user, po)
    checks = workflow.checks_for_po(db, po)  # re-run on the stored data, whatever the browser showed
    if not checks["ok"]:
        db.rollback()
        return JSONResponse(status_code=422, content={
            "error": "This PO has problems that must be fixed before it can be submitted.", "checks": checks,
        })
    workflow.submit(db, user, po)
    return po_detail(db, po, user)


@router.post("/pos/{po_id}/approve")
def approve_po(po_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    permissions.ensure_approver_role(user)              # 403 for non-approvers, before anything else
    po = permissions.get_visible_po(db, user, po_id)    # 404 if not visible
    permissions.ensure_can_decide(user, po)             # 403 own PO, 409 wrong status
    workflow.approve(db, user, po)                      # atomic conditional UPDATE (409 if lost a race)
    return po_detail(db, po, user)


@router.post("/pos/{po_id}/reject")
def reject_po(po_id: int, body: RejectIn | None = None, user: User = Depends(current_user),
              db: Session = Depends(get_db)):
    permissions.ensure_approver_role(user)
    po = permissions.get_visible_po(db, user, po_id)
    permissions.ensure_can_decide(user, po)
    reason = (body.reason if body else None) or ""
    reason = " ".join(reason.split())
    if not reason:
        raise HTTPException(status_code=400, detail="A reason is required to reject a PO.")
    workflow.reject(db, user, po, reason)
    return po_detail(db, po, user)


@router.get("/pos/{po_id}/file")
def po_file(po_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    po = permissions.get_visible_po(db, user, po_id)
    if po.upload is None:
        raise HTTPException(status_code=404, detail="This PO has no PDF attached (it was entered by hand).")
    return _serve_file(po.upload.storage_key, po.upload.original_filename)
