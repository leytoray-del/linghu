"""The audit log: one row for every record that is created, changed or deleted."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, DateTime, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from erf.db.base import Base, utcnow


class AuditLog(Base):
    __tablename__ = "audit_logs"
    __table_args__ = (
        Index("ix_audit_logs_occurred_at", "occurred_at"),
        Index("ix_audit_logs_category_occurred_at", "category", "occurred_at"),
        Index("ix_audit_logs_entity", "entity", "entity_id"),
        Index("ix_audit_logs_actor_id", "actor_id"),
        Index("ix_audit_logs_action", "action"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    actor_id: Mapped[int | None] = mapped_column(Integer)
    """Who made the change. Not a foreign key, so the log survives the removal of a user."""
    actor_name: Mapped[str] = mapped_column(String(120), nullable=False)
    category: Mapped[str] = mapped_column(String(32), nullable=False)
    action: Mapped[str] = mapped_column(String(16), nullable=False)
    entity: Mapped[str] = mapped_column(String(64), nullable=False)
    entity_id: Mapped[str | None] = mapped_column(String(64))
    label: Mapped[str | None] = mapped_column(String(200))
    changes: Mapped[dict[str, object] | None] = mapped_column(JSON)
    """Only on entries from before the audit log described actions; kept, not shown by default."""
    summary: Mapped[str | None] = mapped_column(String(300))
    """What happened, in one sentence. Empty only on the early, row-by-row entries."""
    details: Mapped[list[dict[str, str]] | None] = mapped_column(JSON)
    """Key facts ({field, value}) or changes ({field, before, after})."""
    link: Mapped[str | None] = mapped_column(String(200))
    """Where the record opens in the application."""
