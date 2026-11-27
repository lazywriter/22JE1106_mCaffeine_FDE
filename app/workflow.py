"""Status changes and history.

Every status change is a single conditional UPDATE, e.g.

    UPDATE purchase_orders SET status='APPROVED', ...
     WHERE id = :id AND status = 'SUBMITTED' AND created_by <> :actor

followed by an INSERT into the action history, in the same transaction. If two approvers click at the
same moment, only one UPDATE matches a row; the other sees rowcount 0 and gets 409. The WHERE clause
also repeats the "not your own PO" rule, so even a bug in the route could not let a creator approve
their own PO.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from sqlalchemy import func, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.checks import POData, run_checks
from app.models import (
    A_APPROVE,
    A_CREATE,
    A_EDIT,
    A_REJECT,
    A_RESUBMIT,
    A_SUBMIT,
    APPROVED,
    DRAFT,
    EDITABLE_STATUSES,
    REJECTED,
    SUBMITTED,
    ActionLog,
    LineItem,
    PurchaseOrder,
    User,
)
from app.permissions import conflict

log = logging.getLogger(__name__)


class DuplicatePONumber(Exception):
    pass


def is_duplicate_number(db: Session, po_number: str | None, exclude_po_id: int | None = None) -> bool:
    if not po_number:
        return False
    q = db.query(PurchaseOrder.id).filter(PurchaseOrder.po_number == po_number)
    if exclude_po_id is not None:
        q = q.filter(PurchaseOrder.id != exclude_po_id)
    return db.query(q.exists()).scalar()


def podata_from_po(po: PurchaseOrder) -> POData:
    from app.checks import LineData

    return POData(
        po_number=po.po_number,
        po_date=po.po_date,
        vendor_name=po.vendor_name,
        document_total_paise=po.document_total_paise,
        line_items=[
            LineData(li.sku, li.description, li.quantity, li.unit_price_paise, li.line_total_paise)
            for li in po.line_items
        ],
    )


def _apply(po: PurchaseOrder, data: POData) -> None:
    po.po_number = data.po_number
    po.po_date = data.po_date
    po.vendor_name = data.vendor_name
    po.document_total_paise = data.document_total_paise
    po.line_items.clear()
    for i, li in enumerate(data.line_items):
        po.line_items.append(LineItem(
            position=i, sku=li.sku, description=li.description, quantity=li.quantity,
            unit_price_paise=li.unit_price_paise, line_total_paise=li.line_total_paise,
        ))


def _changed_fields(before: POData, after: POData) -> list[str]:
    changed = [f for f in ("po_number", "po_date", "vendor_name", "document_total_paise")
               if getattr(before, f) != getattr(after, f)]
    if before.line_items != after.line_items:
        changed.append("line_items")
    return [c.replace("_paise", "") for c in changed]


def _commit_or_duplicate(db: Session) -> None:
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if "po_number" in str(exc.orig).lower():
            raise DuplicatePONumber() from exc
        raise


def create_po(db: Session, user: User, data: POData, *, upload_id: int | None, extraction_method: str) -> PurchaseOrder:
    po = PurchaseOrder(status=DRAFT, created_by=user.id, upload_id=upload_id, extraction_method=extraction_method)
    _apply(po, data)
    db.add(po)
    try:
        db.flush()  # INSERT now so the PO has an id; the po_number unique constraint fires here
    except IntegrityError as exc:
        db.rollback()
        if "po_number" in str(exc.orig).lower():
            raise DuplicatePONumber() from exc
        raise
    db.add(ActionLog(po_id=po.id, actor_id=user.id, action=A_CREATE, from_status=None, to_status=DRAFT,
                     remark=f"Created ({extraction_method})"))
    _commit_or_duplicate(db)
    log.info("po created id=%s number=%s by=%s", po.id, po.po_number, user.username)
    return po


def update_po(db: Session, user: User, po: PurchaseOrder, data: POData) -> PurchaseOrder:
    before = podata_from_po(po)
    _apply(po, data)
    changed = _changed_fields(before, data)
    if changed:
        db.add(ActionLog(po_id=po.id, actor_id=user.id, action=A_EDIT, from_status=po.status,
                         to_status=po.status, remark="Changed: " + ", ".join(changed)))
    _commit_or_duplicate(db)
    return po


def _transition(db: Session, po: PurchaseOrder, actor: User, action: str, *, from_statuses: tuple[str, ...],
                to_status: str, extra_where: tuple = (), values: dict | None = None,
                remark: str | None = None) -> PurchaseOrder:
    stmt = (
        update(PurchaseOrder)
        .where(PurchaseOrder.id == po.id, PurchaseOrder.status.in_(from_statuses), *extra_where)
        .values(status=to_status, updated_at=func.now(), **(values or {}))
        .execution_options(synchronize_session=False)
    )
    result = db.execute(stmt)
    if result.rowcount != 1:
        db.rollback()
        raise conflict("This PO was changed by someone else just now. Refresh to see its current status.")
    db.add(ActionLog(po_id=po.id, actor_id=actor.id, action=action, from_status=po.status,
                     to_status=to_status, remark=remark))
    db.commit()
    db.refresh(po)
    log.info("po %s id=%s %s->%s by=%s", action, po.id, from_statuses, to_status, actor.username)
    return po


def submit(db: Session, user: User, po: PurchaseOrder) -> PurchaseOrder:
    """Caller has already run the checks and the permission rules."""
    action = A_RESUBMIT if po.status == REJECTED else A_SUBMIT
    return _transition(
        db, po, user, action,
        from_statuses=EDITABLE_STATUSES, to_status=SUBMITTED,
        extra_where=(PurchaseOrder.created_by == user.id,),
        values={"submitted_at": datetime.now(timezone.utc), "rejection_reason": None,
                "decided_by": None, "decided_at": None},
    )


def approve(db: Session, user: User, po: PurchaseOrder) -> PurchaseOrder:
    return _transition(
        db, po, user, A_APPROVE,
        from_statuses=(SUBMITTED,), to_status=APPROVED,
        extra_where=(PurchaseOrder.created_by != user.id,),
        values={"decided_by": user.id, "decided_at": datetime.now(timezone.utc)},
    )


def reject(db: Session, user: User, po: PurchaseOrder, reason: str) -> PurchaseOrder:
    return _transition(
        db, po, user, A_REJECT,
        from_statuses=(SUBMITTED,), to_status=REJECTED,
        extra_where=(PurchaseOrder.created_by != user.id,),
        values={"decided_by": user.id, "decided_at": datetime.now(timezone.utc), "rejection_reason": reason},
        remark=reason,
    )


def checks_for_po(db: Session, po: PurchaseOrder) -> dict:
    data = podata_from_po(po)
    return run_checks(data, duplicate=is_duplicate_number(db, po.po_number, exclude_po_id=po.id))
