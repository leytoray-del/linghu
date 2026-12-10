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
        record_type: str | None = None,
        record_id: str | None = None,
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
        conds: list[ColumnElement[bool]] = [AuditLog.summary.is_not(None)]
        if category:
            conds.append(AuditLog.category == category)
        if action:
            conds.append(AuditLog.action == action)
        if record_type:
            conds.append(AuditLog.entity == record_type)
        if record_id:
            conds.append(AuditLog.entity_id == record_id)
        if system_only:
            conds.append(AuditLog.actor_id.is_(None))
            conds.append(AuditLog.actor_name == audit.SYSTEM)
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
                    AuditLog.summary.ilike(like),
                    AuditLog.actor_name.ilike(like),
                    cast(AuditLog.details, String).ilike(like),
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
            items=[
                AuditEntryOut(
                    id=r.id,
                    occurred_at=r.occurred_at,
                    actor_id=r.actor_id,
                    actor_name=r.actor_name,
                    category=r.category,
                    action=r.action,
                    record_type=r.entity,
                    record_id=r.entity_id,
                    record=r.label,
                    summary=r.summary or "",
                    details=r.details or [],
                    link=r.link,
                )
                for r in rows
            ],
            total=total,
            page=page,
            page_size=page_size,
        )

    def meta(self) -> AuditMetaOut:
        used = self.s.execute(
            select(AuditLog.category, AuditLog.entity).where(AuditLog.summary.is_not(None)).distinct()
        )
        record_types: dict[str, set[str]] = {}
        for category_value, entity_name in used:
            record_types.setdefault(category_value, set()).add(entity_name)
        used_actions = set(
            self.s.scalars(select(AuditLog.action).where(AuditLog.summary.is_not(None)).distinct())
        )
        actions = [a for a in audit.ACTIONS] + sorted(used_actions - set(audit.ACTIONS))
        actors = self.s.execute(
            select(AuditLog.actor_id, func.max(AuditLog.actor_name))
            .where(AuditLog.actor_id.is_not(None), AuditLog.summary.is_not(None))
            .group_by(AuditLog.actor_id)
            .order_by(func.max(AuditLog.actor_name))
        )
        return AuditMetaOut(
            categories=[AuditOption(value=c.value, label=label) for c, label in audit.CATEGORY_LABEL.items()],
            actions=[AuditOption(value=a, label=a) for a in actions],
            record_types={k: sorted(v) for k, v in record_types.items()},
            actors=[AuditActorOption(id=None, name=audit.SYSTEM)]
            + [AuditActorOption(id=i, name=n) for i, n in actors],
        )
