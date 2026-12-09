from __future__ import annotations

from datetime import datetime
from typing import Any

from erf.schemas.common import Schema


class AuditEntryOut(Schema):
    id: int
    occurred_at: datetime
    actor_id: int | None
    actor_name: str
    category: str
    action: str
    entity: str
    entity_id: str | None
    label: str | None
    changes: dict[str, Any] | None


class AuditOption(Schema):
    value: str
    label: str


class AuditActorOption(Schema):
    id: int | None
    name: str


class AuditMetaOut(Schema):
    categories: list[AuditOption]
    actions: list[AuditOption]
    entities: dict[str, list[str]]
    actors: list[AuditActorOption]
