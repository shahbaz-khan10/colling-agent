"""Test drives (visits) and callback requests the AI arranged on a call.

A row is written only after the customer confirmed the details, and the AI says
"booked" only after the row was saved. The CRM turns each row into a follow-up."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class Appointment(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "appointments"

    conversation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)  # "visit" | "callback"
    # What the visit is called for this product: "test drive", "demo", "property viewing" ...
    label: Mapped[str | None] = mapped_column(String(40))
    # booked: inside the configured hours and a free slot; requested: hours unknown, the team confirms.
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    starts_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    product_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("products.id", ondelete="SET NULL"))
    product_name: Mapped[str | None] = mapped_column(String(200))
    when_text: Mapped[str] = mapped_column(String(120), nullable=False)  # as said back to the customer
    follow_up_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("follow_ups.id", ondelete="SET NULL"))
