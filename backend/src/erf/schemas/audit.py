from __future__ import annotations

from datetime import datetime

from erf.schemas.common import Schema


class AuditEntryOut(Schema):
    id: int
    occurred_at: datetime
    actor_id: int | None
    actor_name: str
    category: str
    action: str
    record_type: str
    record_id: str | None
    record: str | None
    summary: str
    details: list[dict[str, str]]
    """Key facts ({field, value}) or changes ({field, before, after})."""
    link: str | None


class AuditOption(Schema):
    value: str
    label: str


class AuditActorOption(Schema):
    id: int | None
    name: str


class AuditMetaOut(Schema):
    categories: list[AuditOption]
    actions: list[AuditOption]
    record_types: dict[str, list[str]]
    actors: list[AuditActorOption]
