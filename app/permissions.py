"""Every authorization rule lives in this one file, and every route calls into it.

Status-code policy (also in the README):
  401  no valid login                                  -> security.current_user
  404  the PO does not exist OR you are not allowed to see it.
       We deliberately do not say "403 it exists but is not yours": a creator probing IDs
       must not learn which PO numbers/IDs exist for other creators.
  403  you can see the PO (or the action needs a role you lack) but may not do this:
       a non-approver approving/rejecting, an approver approving their own PO,
       an approver trying to edit contents, a non-creator creating POs.
  409  the action is not allowed in the PO's current status (editing a SUBMITTED PO,
       approving an already-APPROVED PO, double clicks).

Visibility:
  * A creator sees only POs they created (any status).
  * An approver additionally sees every PO that has left DRAFT (SUBMITTED, APPROVED, REJECTED)
    so they can decide and audit. Other people's DRAFTs are private work in progress.
"""
from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.models import DRAFT, EDITABLE_STATUSES, SUBMITTED, PurchaseOrder, User


def forbidden(msg: str) -> HTTPException:
    return HTTPException(status_code=403, detail=msg)


def not_found() -> HTTPException:
    return HTTPException(status_code=404, detail="Purchase order not found.")


def conflict(msg: str) -> HTTPException:
    return HTTPException(status_code=409, detail=msg)


# ---- visibility -----------------------------------------------------------------------------

def visible_filter(user: User):
    """SQL WHERE clause for 'POs this user may see'. Used by the list endpoint."""
    if user.is_approver:
        return or_(PurchaseOrder.created_by == user.id, PurchaseOrder.status != DRAFT)
    return PurchaseOrder.created_by == user.id


def can_view(user: User, po: PurchaseOrder) -> bool:
    return po.created_by == user.id or (user.is_approver and po.status != DRAFT)


def get_visible_po(db: Session, user: User, po_id: int, *, lock: bool = False) -> PurchaseOrder:
    """Load a PO or raise 404 if it doesn't exist or the user may not see it (rule 4)."""
    q = db.query(PurchaseOrder).filter(PurchaseOrder.id == po_id)
    if lock:
        q = q.with_for_update(of=PurchaseOrder)  # row lock on Postgres; ignored by SQLite
    po = q.one_or_none()
    if po is None or not can_view(user, po):
        raise not_found()
    return po


# ---- creator actions --------------------------------------------------------------------------

def ensure_creator_role(user: User) -> None:
    if not user.is_creator:
        raise forbidden("Only users with the Creator role can raise purchase orders.")


def ensure_can_edit(user: User, po: PurchaseOrder) -> None:
    """Rule 4: only the PO's own creator edits, and only while DRAFT or REJECTED. Rule 7: approvers never edit."""
    if po.created_by != user.id:
        raise forbidden("Only the person who created this PO can change it.")
    if po.status not in EDITABLE_STATUSES:
        raise conflict(f"This PO is {po.status} and locked; it can only be edited while DRAFT or REJECTED.")


def ensure_can_submit(user: User, po: PurchaseOrder) -> None:
    if po.created_by != user.id:
        raise forbidden("Only the person who created this PO can submit it.")
    if po.status not in EDITABLE_STATUSES:
        raise conflict(f"This PO is already {po.status}; only DRAFT or REJECTED POs can be submitted.")


# ---- approver actions -------------------------------------------------------------------------

def ensure_approver_role(user: User) -> None:
    """Rule 2: checked BEFORE loading the PO, so a non-approver gets 403 for any id."""
    if not user.is_approver:
        raise forbidden("Only Approvers can approve or reject purchase orders.")


def ensure_can_decide(user: User, po: PurchaseOrder) -> None:
    """Rules 3 and 5. The workflow's conditional UPDATE re-checks both inside the database."""
    ensure_approver_role(user)
    if po.created_by == user.id:
        raise forbidden("You cannot approve or reject a PO you created.")
    if po.status != SUBMITTED:
        raise conflict(f"This PO is {po.status}; only SUBMITTED POs can be approved or rejected.")


# ---- helpers for the UI (the server still enforces everything above) --------------------------

def allowed_actions(user: User, po: PurchaseOrder) -> dict:
    own = po.created_by == user.id
    return {
        "can_edit": own and po.status in EDITABLE_STATUSES,
        "can_submit": own and po.status in EDITABLE_STATUSES,
        "can_decide": user.is_approver and not own and po.status == SUBMITTED,
    }
