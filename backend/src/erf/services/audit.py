"""The audit log: one entry for every action a person takes that adds, changes or removes data.

Each use case writes its own entry, in the same transaction as the change, so an entry exists exactly when the
change was saved. An entry says who did what, to which record, and when, in plain words:

* a creation lists the key facts of what was created, with names rather than internal numbers;
* an edit lists only the fields the person changed, with their values before and after;
* a removal, rejection or cancellation carries the reason given.

Who acted is read from the session: requests set it once the user is identified, and anything else (scheduled
jobs, the command line, first setup) is recorded as "System". Passwords and similar secrets are never written.
"""

from __future__ import annotations

import enum
from collections.abc import Iterable, Mapping
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import insert
from sqlalchemy.orm import Session

from erf.db.base import utcnow
from erf.db.models.audit import AuditLog

ACTOR_KEY = "audit_actor"
SYSTEM = "System"
EMPTY = "(empty)"
MAX_TEXT = 300


class Category(enum.StrEnum):
    ACCESS = "ACCESS"
    ORGANISATION = "ORGANISATION"
    SETTINGS = "SETTINGS"
    REQUESTS = "REQUESTS"
    INVENTORY = "INVENTORY"


CATEGORY_LABEL: dict[Category, str] = {
    Category.ACCESS: "Users and access",
    Category.ORGANISATION: "Organisation",
    Category.SETTINGS: "Settings",
    Category.REQUESTS: "Resource requests",
    Category.INVENTORY: "Inventory",
}

# The actions offered as a filter. Entries store the action word itself, as shown on screen.
ACTIONS = (
    "Added",
    "Edited",
    "Deleted",
    "Restored",
    "Registered",
    "Returned",
    "Imported",
    "Submitted",
    "Approved",
    "Rejected",
    "Sent back",
    "Withdrew",
    "Cancelled",
    "Closed",
    "Requested change",
    "Activated",
    "Deactivated",
    "Reset password",
    "Changed password",
    "Signed in",
    "Signed out",
    "Failed sign-in",
)


def set_actor(session: Session, user_id: int | None, name: str) -> None:
    """Record who is acting in this session from now on."""
    session.info[ACTOR_KEY] = (user_id, name)


def actor(session: Session) -> tuple[int | None, str]:
    found: tuple[int | None, str] = session.info.get(ACTOR_KEY, (None, SYSTEM))
    return found


def text(value: Any) -> str:
    """A value as a person would read it."""
    if value is None or value == "" or value == [] or value == {}:
        return EMPTY
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, datetime):
        return value.strftime("%-d %b %Y, %H:%M")
    if isinstance(value, date):
        return value.strftime("%-d %b %Y")
    if isinstance(value, enum.Enum):
        return str(value.value).replace("_", " ").capitalize()
    if isinstance(value, Decimal):
        return format(value.normalize(), "f")
    if isinstance(value, Mapping):
        return "; ".join(f"{k}: {text(v)}" for k, v in value.items()) or EMPTY
    if isinstance(value, Iterable) and not isinstance(value, str | bytes):
        items = [text(v) for v in value]
        return ", ".join(items) if items else EMPTY
    out = str(value).strip()
    return out if len(out) <= MAX_TEXT else out[:MAX_TEXT] + "…"


def facts(values: Mapping[str, Any]) -> list[dict[str, str]]:
    """The key facts of something created or removed. Empty values are left out."""
    return [{"field": k, "value": text(v)} for k, v in values.items() if text(v) != EMPTY]


def changes(before: Mapping[str, Any], after: Mapping[str, Any]) -> list[dict[str, str]]:
    """The fields that differ between two descriptions of the same record, in the order of ``after``."""
    out: list[dict[str, str]] = []
    for key in dict.fromkeys([*after.keys(), *before.keys()]):
        old, new = text(before.get(key)), text(after.get(key))
        if old != new:
            out.append({"field": key, "before": old, "after": new})
    return out


def log(
    session: Session,
    *,
    category: Category,
    action: str,
    record_type: str,
    record: str | None,
    summary: str,
    record_id: int | str | None = None,
    details: list[dict[str, str]] | None = None,
    link: str | None = None,
) -> None:
    """Write one audit entry for an action."""
    actor_id, actor_name = actor(session)
    session.execute(
        insert(AuditLog).values(
            occurred_at=utcnow(),
            actor_id=actor_id,
            actor_name=actor_name[:120],
            category=category.value,
            action=action,
            entity=record_type,
            entity_id=None if record_id is None else str(record_id)[:64],
            label=None if record is None else record[:200],
            summary=summary[:300],
            details=details or None,
            link=link,
        )
    )


def log_edit(
    session: Session,
    *,
    category: Category,
    record_type: str,
    record: str | None,
    before: Mapping[str, Any],
    after: Mapping[str, Any],
    summary: str | None = None,
    action: str = "Edited",
    record_id: int | str | None = None,
    link: str | None = None,
) -> bool:
    """Write an edit entry listing what changed. Nothing is written when nothing changed."""
    diff = changes(before, after)
    if not diff:
        return False
    log(
        session,
        category=category,
        action=action,
        record_type=record_type,
        record=record,
        summary=summary or f"Edited {record_type.lower()} {record or ''}".strip(),
        record_id=record_id,
        details=diff,
        link=link,
    )
    return True


def log_save(
    session: Session,
    *,
    created: bool,
    category: Category,
    record_type: str,
    record: str | None,
    before: Mapping[str, Any],
    after: Mapping[str, Any],
    record_id: int | str | None = None,
    link: str | None = None,
) -> None:
    """Log a save from an add-or-edit form: the key facts when it was added, the changes when edited."""
    noun = record_type.lower()
    if created:
        log(
            session,
            category=category,
            action="Added",
            record_type=record_type,
            record=record,
            summary=f"Added {noun} {record or ''}".strip(),
            record_id=record_id,
            details=facts(after),
            link=link,
        )
    else:
        log_edit(
            session,
            category=category,
            record_type=record_type,
            record=record,
            before=before,
            after=after,
            summary=f"Edited {noun} {record or ''}".strip(),
            record_id=record_id,
            link=link,
        )
