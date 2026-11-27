"""Database tables.

Money is stored as integer paise (BigInteger), never as float.
Dates are stored as DATE (ISO, YYYY-MM-DD) and shown as DD-MM-YYYY in the UI.
"""
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base

DRAFT = "DRAFT"
SUBMITTED = "SUBMITTED"
APPROVED = "APPROVED"
REJECTED = "REJECTED"
STATUSES = (DRAFT, SUBMITTED, APPROVED, REJECTED)
EDITABLE_STATUSES = (DRAFT, REJECTED)

# Action history verbs
A_CREATE = "CREATE"
A_EDIT = "EDIT"
A_SUBMIT = "SUBMIT"
A_RESUBMIT = "RESUBMIT"
A_APPROVE = "APPROVE"
A_REJECT = "REJECT"


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(100), nullable=False)  # bcrypt
    is_creator: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_approver: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    @property
    def roles(self) -> list[str]:
        roles = []
        if self.is_creator:
            roles.append("CREATOR")
        if self.is_approver:
            roles.append("APPROVER")
        return roles


class Upload(Base):
    """An uploaded PDF in object storage, plus what the extractor read from it."""

    __tablename__ = "uploads"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    storage_key: Mapped[str] = mapped_column(String(300), unique=True, nullable=False)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    extraction_method: Mapped[str] = mapped_column(String(16), nullable=False)  # text_layer | ocr | none
    extraction_json: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PurchaseOrder(Base):
    __tablename__ = "purchase_orders"
    __table_args__ = (
        # Duplicate POs are stopped by the database itself, whatever the API or UI does.
        UniqueConstraint("po_number", name="uq_purchase_orders_po_number"),
        UniqueConstraint("upload_id", name="uq_purchase_orders_upload_id"),
        CheckConstraint(
            "status IN ('DRAFT','SUBMITTED','APPROVED','REJECTED')", name="ck_purchase_orders_status"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # Nullable so a draft from an unreadable scan can be saved before the number is typed in.
    # Postgres/SQLite allow many NULLs under a UNIQUE constraint; submit requires a value.
    po_number: Mapped[str | None] = mapped_column(String(64), nullable=True)
    po_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    vendor_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    document_total_paise: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default=DRAFT, index=True)
    extraction_method: Mapped[str] = mapped_column(String(16), nullable=False, default="manual")
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    upload_id: Mapped[int | None] = mapped_column(ForeignKey("uploads.id"), nullable=True)
    rejection_reason: Mapped[str | None] = mapped_column(Text, nullable=True)  # latest one; history keeps all
    decided_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    creator: Mapped[User] = relationship(foreign_keys=[created_by], lazy="joined")
    decider: Mapped[User | None] = relationship(foreign_keys=[decided_by], lazy="joined")
    upload: Mapped[Upload | None] = relationship(lazy="joined")
    line_items: Mapped[list[LineItem]] = relationship(
        back_populates="po", order_by="LineItem.position", cascade="all, delete-orphan"
    )
    history: Mapped[list[ActionLog]] = relationship(order_by="ActionLog.id", viewonly=True)


class LineItem(Base):
    __tablename__ = "po_line_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    po_id: Mapped[int] = mapped_column(ForeignKey("purchase_orders.id"), nullable=False, index=True)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    sku: Mapped[str | None] = mapped_column(String(64), nullable=True)
    description: Mapped[str | None] = mapped_column(String(500), nullable=True)
    quantity: Mapped[object | None] = mapped_column(Numeric(14, 3), nullable=True)  # Decimal
    unit_price_paise: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    line_total_paise: Mapped[int | None] = mapped_column(BigInteger, nullable=True)

    po: Mapped[PurchaseOrder] = relationship(back_populates="line_items")


class ActionLog(Base):
    """Append-only audit trail. There is no update/delete route, and on Postgres a trigger rejects
    UPDATE and DELETE on this table outright (see db.APPEND_ONLY_TRIGGER_SQL)."""

    __tablename__ = "po_action_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    po_id: Mapped[int] = mapped_column(ForeignKey("purchase_orders.id"), nullable=False, index=True)
    actor_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    action: Mapped[str] = mapped_column(String(16), nullable=False)
    from_status: Mapped[str | None] = mapped_column(String(16), nullable=True)
    to_status: Mapped[str | None] = mapped_column(String(16), nullable=True)
    remark: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Server time, set by the database, never by the client.
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    actor: Mapped[User] = relationship(lazy="joined")
