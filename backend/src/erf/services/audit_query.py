"""Reading the audit log: filters, paging and the choices offered on the audit screen."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta

from sqlalchemy import ColumnElement, String, cast, func, or_, select

from erf.db.models import AuditLog
from erf.schemas.audit import AuditActorOption, AuditEntryOut, AuditMetaOut, AuditOption
from erf.schemas.common import Page
from erf.services import audit
from erf.services.context import ServiceContext

MAX_PAGE_SIZE = 200


class AuditQuery:
    def __init__(self, ctx: ServiceContext):
        self.ctx = ctx
        self.s = ctx.session

    def _utc(self, day: date) -> datetime:
        local = datetime.combine(day, time.min, tzinfo=self.ctx.clock.tz)
        return local.astimezone(UTC).replace(tzinfo=None)

    def search(
        self,
        *,
        category: str | None = None,
        action: str | None = None,
        entity: str | None = None,
        entity_id: str | None = None,
        actor_id: int | None = None,
        system_only: bool = False,
        q: str | None = None,
        date_from: date | None = None,
        date_to: date | None = None,
        page: int = 1,
        page_size: int = 50,
    ) -> Page[AuditEntryOut]:
        page = max(1, page)
        page_size = min(max(1, page_size), MAX_PAGE_SIZE)
        conds: list[ColumnElement[bool]] = []
        if category:
            conds.append(AuditLog.category == category)
        if action:
            conds.append(AuditLog.action == action)
        if entity:
            conds.append(AuditLog.entity == entity)
        if entity_id:
            conds.append(AuditLog.entity_id == entity_id)
        if system_only:
            conds.append(AuditLog.actor_id.is_(None))
        elif actor_id is not None:
            conds.append(AuditLog.actor_id == actor_id)
        if date_from:
            conds.append(AuditLog.occurred_at >= self._utc(date_from))
        if date_to:
            conds.append(AuditLog.occurred_at < self._utc(date_to + timedelta(days=1)))
        if q and q.strip():
            like = f"%{q.strip()}%"
            conds.append(
                or_(
                    AuditLog.label.ilike(like),
                    AuditLog.entity_id == q.strip(),
                    AuditLog.actor_name.ilike(like),
                    cast(AuditLog.changes, String).ilike(like),
                )
            )
        total = self.s.scalar(select(func.count()).select_from(AuditLog).where(*conds)) or 0
        rows = self.s.scalars(
            select(AuditLog)
            .where(*conds)
            .order_by(AuditLog.occurred_at.desc(), AuditLog.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        return Page[AuditEntryOut](
            items=[AuditEntryOut.model_validate(r) for r in rows],
            total=total,
            page=page,
            page_size=page_size,
        )

    def meta(self) -> AuditMetaOut:
        entities: dict[str, list[str]] = {}
        for category, entity in audit.ENTITIES.values():
            entities.setdefault(category.value, []).append(entity)
        seen = self.s.execute(select(AuditLog.category, AuditLog.entity).distinct())
        for category_value, entity_name in seen:
            names = entities.setdefault(category_value, [])
            if entity_name not in names:
                names.append(entity_name)
        actors = self.s.execute(
            select(AuditLog.actor_id, func.max(AuditLog.actor_name))
            .where(AuditLog.actor_id.is_not(None))
            .group_by(AuditLog.actor_id)
            .order_by(func.max(AuditLog.actor_name))
        )
        return AuditMetaOut(
            categories=[AuditOption(value=c.value, label=label) for c, label in audit.CATEGORY_LABEL.items()],
            actions=[AuditOption(value=a.value, label=label) for a, label in audit.ACTION_LABEL.items()],
            entities={k: sorted(v) for k, v in entities.items()},
            actors=[AuditActorOption(id=None, name=audit.SYSTEM)]
            + [AuditActorOption(id=i, name=n) for i, n in actors],
        )
