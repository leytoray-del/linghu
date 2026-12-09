"""Automatic audit trail of every record that is created, changed or deleted.

A listener runs after every flush of a database session. It looks at the records the flush added, changed and
deleted, and writes one audit row for each, in the same transaction: if the change is rolled back, so is its
audit row. Who made the change is read from the session; requests set it when the user is identified, and
anything else (scheduled jobs, the command line, the first setup) is recorded as "System".

Writes that bypass the ORM (bulk ``delete()`` statements) are not seen by the listener, so the few places that
use them record their own audit row with :func:`record`.
"""

from __future__ import annotations

import enum
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import event, insert, inspect
from sqlalchemy.orm import Session, sessionmaker

from erf.db.base import utcnow
from erf.db.models.audit import AuditLog

ACTOR_KEY = "audit_actor"
SYSTEM = "System"


class Action(enum.StrEnum):
    CREATE = "CREATE"
    UPDATE = "UPDATE"
    DELETE = "DELETE"
    SIGN_IN = "SIGN_IN"
    SIGN_OUT = "SIGN_OUT"


class Category(enum.StrEnum):
    ACCESS = "ACCESS"
    ORGANISATION = "ORGANISATION"
    SETTINGS = "SETTINGS"
    REQUESTS = "REQUESTS"
    INVENTORY = "INVENTORY"
    OTHER = "OTHER"


CATEGORY_LABEL: dict[Category, str] = {
    Category.ACCESS: "Users and access",
    Category.ORGANISATION: "Organisation",
    Category.SETTINGS: "Settings",
    Category.REQUESTS: "Resource requests",
    Category.INVENTORY: "Inventory",
    Category.OTHER: "Other",
}

ACTION_LABEL: dict[Action, str] = {
    Action.CREATE: "Created",
    Action.UPDATE: "Changed",
    Action.DELETE: "Deleted",
    Action.SIGN_IN: "Signed in",
    Action.SIGN_OUT: "Signed out",
}

# Table -> (category, readable name of one record).
ENTITIES: dict[str, tuple[Category, str]] = {
    "users": (Category.ACCESS, "User"),
    "user_roles": (Category.ACCESS, "User role"),
    "user_sessions": (Category.ACCESS, "Sign-in"),
    "roles": (Category.ACCESS, "Role"),
    "role_permissions": (Category.ACCESS, "Role permission"),
    "teams": (Category.ORGANISATION, "Team"),
    "team_approvers": (Category.ORGANISATION, "Team approver"),
    "projects": (Category.ORGANISATION, "Project"),
    "locations": (Category.ORGANISATION, "Location"),
    "support_types": (Category.ORGANISATION, "Support type"),
    "system_settings": (Category.SETTINGS, "Setting"),
    "holidays": (Category.SETTINGS, "Public holiday"),
    "resource_requests": (Category.REQUESTS, "Resource request"),
    "request_preferred_engineers": (Category.REQUESTS, "Preferred engineer"),
    "request_changes": (Category.REQUESTS, "Change of dates"),
    "request_events": (Category.REQUESTS, "Request history entry"),
    "approval_tasks": (Category.REQUESTS, "Approval task"),
    "resource_allocations": (Category.REQUESTS, "Engineer assignment"),
    "inv_categories": (Category.INVENTORY, "Kind of equipment"),
    "inv_models": (Category.INVENTORY, "Model"),
    "inv_suppliers": (Category.INVENTORY, "Supplier"),
    "inv_deliveries": (Category.INVENTORY, "Delivery"),
    "inv_items": (Category.INVENTORY, "Item"),
    "inv_movements": (Category.INVENTORY, "Item history entry"),
    "inv_withdrawals": (Category.INVENTORY, "Withdrawal"),
    "inv_withdrawal_items": (Category.INVENTORY, "Withdrawal item"),
    "inv_withdrawal_tasks": (Category.INVENTORY, "Withdrawal approval task"),
    "inv_withdrawal_events": (Category.INVENTORY, "Withdrawal history entry"),
}

# Housekeeping tables whose rows are not business data: the log itself, queued emails, number counters,
# the list of known permissions, and sign-in sessions (sign-in and sign-out are recorded explicitly).
SKIPPED_TABLES = frozenset(
    {"audit_logs", "notification_outbox", "sequences", "known_permissions", "user_sessions"}
)
# Columns that change as a side effect of other changes and say nothing on their own.
IGNORED_COLUMNS = frozenset({"created_at", "updated_at", "version", "last_login_at", "failed_login_count"})
SECRET_MARKERS = ("password", "token", "secret", "hash")
REDACTED = "(hidden)"
MAX_TEXT = 500
LABEL_FIELDS = (
    "request_no",
    "serial_no",
    "delivery_no",
    "display_name",
    "name",
    "code",
    "key",
    "email",
    "holiday_date",
)


def set_actor(session: Session, user_id: int | None, name: str) -> None:
    """Record who is making the changes in this session from now on."""
    session.info[ACTOR_KEY] = (user_id, name)


def _actor(session: Session) -> tuple[int | None, str]:
    actor: tuple[int | None, str] = session.info.get(ACTOR_KEY, (None, SYSTEM))
    return actor


def _plain(value: Any, column: str) -> Any:
    if value is None:
        return None
    if any(m in column for m in SECRET_MARKERS):
        return REDACTED
    if isinstance(value, enum.Enum):
        return value.value
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, bytes):
        return "(binary)"
    if isinstance(value, str) and len(value) > MAX_TEXT:
        return value[:MAX_TEXT] + "…"
    if isinstance(value, bool | int | float | str):
        return value
    if isinstance(value, dict | list):
        text = str(value)
        return value if len(text) <= MAX_TEXT else text[:MAX_TEXT] + "…"
    return str(value)[:MAX_TEXT]


def _label(obj: Any) -> str | None:
    table = obj.__table__.name
    if table == "user_roles":
        user = getattr(obj, "user", None)
        return f"{getattr(user, 'display_name', f'user {obj.user_id}')} · {obj.role}"
    if table == "role_permissions":
        return f"{obj.role_code} · {obj.permission}"
    if table == "team_approvers":
        return f"team {obj.team_id} · user {obj.user_id}"
    for field in LABEL_FIELDS:
        value = getattr(obj, field, None)
        if value:
            return str(_plain(value, field))[:200]
    return None


def _entity_id(obj: Any) -> str | None:
    state = inspect(obj)
    identity = state.mapper.primary_key_from_instance(obj)
    if not identity or all(v is None for v in identity):
        return None
    return "/".join(str(v) for v in identity)[:64]


def _snapshot(obj: Any) -> dict[str, Any]:
    state = inspect(obj)
    out: dict[str, Any] = {}
    for attr in state.mapper.column_attrs:
        key = attr.key
        if key in IGNORED_COLUMNS:
            continue
        value = state.dict.get(key)
        if value is not None:
            out[key] = _plain(value, key)
    return out


def _diff(obj: Any) -> dict[str, list[Any]]:
    state = inspect(obj)
    out: dict[str, list[Any]] = {}
    for attr in state.mapper.column_attrs:
        key = attr.key
        if key in IGNORED_COLUMNS:
            continue
        history = state.attrs[key].history
        if not history.has_changes():
            continue
        old = history.deleted[0] if history.deleted else None
        new = history.added[0] if history.added else None
        if old == new:
            continue
        out[key] = [_plain(old, key), _plain(new, key)]
    return out


def _row(session: Session, action: Action, obj: Any, changes: dict[str, Any] | None) -> dict[str, Any]:
    table = obj.__table__.name
    category, entity = ENTITIES.get(table, (Category.OTHER, table))
    actor_id, actor_name = _actor(session)
    return {
        "occurred_at": utcnow(),
        "actor_id": actor_id,
        "actor_name": actor_name[:120],
        "category": category.value,
        "action": action.value,
        "entity": entity,
        "entity_id": _entity_id(obj),
        "label": _label(obj),
        "changes": changes or None,
    }


def _tracked(obj: Any) -> bool:
    table = getattr(obj, "__table__", None)
    return table is not None and table.name not in SKIPPED_TABLES


def _after_flush(session: Session, _context: Any) -> None:
    rows: list[dict[str, Any]] = []
    for obj in session.new:
        if _tracked(obj):
            rows.append(_row(session, Action.CREATE, obj, _snapshot(obj)))
    for obj in session.dirty:
        if _tracked(obj) and session.is_modified(obj, include_collections=False):
            changes = _diff(obj)
            if changes:
                rows.append(_row(session, Action.UPDATE, obj, changes))
    for obj in session.deleted:
        if _tracked(obj):
            rows.append(_row(session, Action.DELETE, obj, _snapshot(obj)))
    if rows:
        session.connection().execute(insert(AuditLog), rows)


def record(
    session: Session,
    action: Action,
    category: Category,
    entity: str,
    *,
    entity_id: str | None = None,
    label: str | None = None,
    changes: dict[str, Any] | None = None,
) -> None:
    """Write an audit row by hand, for changes the automatic listener cannot see."""
    actor_id, actor_name = _actor(session)
    session.connection().execute(
        insert(AuditLog),
        [
            {
                "occurred_at": utcnow(),
                "actor_id": actor_id,
                "actor_name": actor_name[:120],
                "category": category.value,
                "action": action.value,
                "entity": entity,
                "entity_id": entity_id,
                "label": label,
                "changes": changes,
            }
        ],
    )


def install(factory: sessionmaker[Session]) -> None:
    """Turn on automatic auditing for every session the factory makes."""
    if not event.contains(factory, "after_flush", _after_flush):
        event.listen(factory, "after_flush", _after_flush)
