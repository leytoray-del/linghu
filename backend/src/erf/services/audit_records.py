"""Readable descriptions of records for the audit log: field labels a person understands and names, not ids.

Each ``describe_*`` function returns an ordered mapping of label to value. An edit is logged by describing the
record before and after the change and keeping the labels whose value differs; a creation logs the description
itself as its key facts.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from erf.db.models import Location, Project, RoleRow, SupportType, Team, User
from erf.domain.permissions import BASE_ROLE, CATALOGUE, Permission
from erf.modules.inventory.domain import STATUS_TEXT
from erf.modules.inventory.models import InvCategory, InvItem, InvModel, InvSupplier

SETTING_LABELS: dict[str, str] = {
    "min_notice_working_days": "Minimum notice (working days)",
    "tl_due_working_days": "Team leader deadline (working days)",
    "director_due_working_days": "Director deadline (working days)",
    "urgent_due_hours": "Deadline for urgent requests (hours)",
    "reminder_interval_hours": "Hours between reminders",
    "escalate_after_reminders": "Copy the director from reminder number",
    "request_no_prefix": "Request number prefix",
    "email_link_valid_days": "Email action links valid for (days)",
}

LOCATION_KIND = {"STORE": "Store", "SITE": "Site", "REPAIR": "Repair centre", "OTHER": "Other"}


def user_name(s: Session, user_id: int | None) -> str | None:
    if user_id is None:
        return None
    u = s.get(User, user_id)
    return u.display_name if u else f"user {user_id}"


def user_names(s: Session, ids: Iterable[int]) -> list[str]:
    return [user_name(s, i) or "" for i in ids]


def team_name(s: Session, team_id: int | None) -> str | None:
    if team_id is None:
        return None
    t = s.get(Team, team_id)
    return t.name if t else f"team {team_id}"


def project_name(s: Session, project_id: int | None) -> str | None:
    if project_id is None:
        return None
    p = s.get(Project, project_id)
    return f"{p.code} {p.name}" if p else f"project {project_id}"


def location_name(s: Session, location_id: int | None) -> str | None:
    if location_id is None:
        return None
    loc = s.get(Location, location_id)
    return loc.name if loc else f"location {location_id}"


def support_type_name(s: Session, type_id: int | None) -> str | None:
    if type_id is None:
        return None
    t = s.get(SupportType, type_id)
    return t.name if t else f"type {type_id}"


def role_names(s: Session, codes: Iterable[str]) -> list[str]:
    """Role names, leaving out the role every user holds."""
    names = dict(s.execute(select(RoleRow.code, RoleRow.name)).tuples().all())
    return sorted(names.get(c, c) for c in codes if c != BASE_ROLE.value)


def permission_labels(codes: Iterable[str]) -> list[str]:
    out = []
    for c in codes:
        try:
            out.append(CATALOGUE[Permission(c)].label)
        except ValueError:
            out.append(c)
    return sorted(out)


def model_name(s: Session, model_id: int | None) -> str | None:
    if model_id is None:
        return None
    m = s.get(InvModel, model_id)
    if m is None:
        return f"model {model_id}"
    return f"{m.model_no} {m.name}" if m.name else m.model_no


def category_name(s: Session, category_id: int | None) -> str | None:
    if category_id is None:
        return None
    c = s.get(InvCategory, category_id)
    return c.name if c else f"category {category_id}"


def supplier_name(s: Session, supplier_id: int | None) -> str | None:
    if supplier_id is None:
        return None
    x = s.get(InvSupplier, supplier_id)
    return x.name if x else f"supplier {supplier_id}"


# ---------------------------------------------------------------- core records


def describe_user(s: Session, u: User, roles: Iterable[str] | None = None) -> dict[str, Any]:
    return {
        "Name": u.display_name,
        "Email": u.email,
        "Job title": u.job_title,
        "Team": team_name(s, u.team_id),
        "Skills": u.skills,
        "Roles": role_names(s, roles if roles is not None else u.roles),
        "Active": u.is_active,
    }


def describe_project(s: Session, p: Project) -> dict[str, Any]:
    return {
        "Code": p.code,
        "Name": p.name,
        "Client": p.client_name,
        "Project manager": user_name(s, p.pm_user_id),
        "Remarks": p.remarks,
        "Active": p.is_active,
    }


def describe_location(loc: Location) -> dict[str, Any]:
    return {"Name": loc.name, "Kind": LOCATION_KIND.get(loc.kind, loc.kind), "Active": loc.is_active}


def describe_support_type(s: Session, t: SupportType) -> dict[str, Any]:
    return {
        "Code": t.code,
        "Name": t.name,
        "Team": team_name(s, t.team_id),
        "Order in the list": t.sort_order,
        "Active": t.is_active,
    }


# ---------------------------------------------------------------- inventory records


def describe_item(s: Session, i: InvItem) -> dict[str, Any]:
    out: dict[str, Any] = {
        "Serial number": i.serial_no,
        "Kind of equipment": category_name(s, i.category_id),
        "Model": model_name(s, i.model_id),
        "Project": project_name(s, i.project_id),
        "Location": location_name(s, i.location_id),
        "Status": {k.value: v for k, v in STATUS_TEXT.items()}.get(i.status, i.status).capitalize(),
        "Holder": user_name(s, i.holder_user_id),
        "Warranty start": i.warranty_start,
        "Warranty end": i.warranty_end,
    }
    category = s.get(InvCategory, i.category_id)
    labels = {f.get("key"): f.get("label") for f in (category.fields or [])} if category else {}
    for key, value in (i.attributes or {}).items():
        out[labels.get(key) or str(key).replace("_", " ").capitalize()] = value
    out["Remarks"] = i.remarks
    return out


def describe_category(c: InvCategory) -> dict[str, Any]:
    return {
        "Code": c.code,
        "Name": c.name,
        "Fields": [f.get("label") or f.get("key") for f in (c.fields or [])],
        "Warranty required": c.warranty_required,
        "Active": c.is_active,
    }


def describe_model(s: Session, m: InvModel) -> dict[str, Any]:
    return {
        "Model number": m.model_no,
        "Name": m.name,
        "Kind of equipment": category_name(s, m.category_id),
        "Manufacturer": m.manufacturer,
        "Serial number format": m.serial_pattern,
        "Active": m.is_active,
    }


def describe_supplier(x: InvSupplier) -> dict[str, Any]:
    return {"Name": x.name, "Active": x.is_active}


# ---------------------------------------------------------------- resource requests

REQUEST_TYPE = {"PROJECT": "Project", "PRESALES": "Presales", "OTHER": "Other"}


def request_ref(r: Any) -> str:
    return str(r.display_no)


def describe_request(s: Session, r: Any) -> dict[str, Any]:
    return {
        "Type of request": REQUEST_TYPE.get(r.request_type, r.request_type),
        "Priority": "Urgent" if r.priority_declared == "URGENT" else "Normal",
        "Project": r.project_name,
        "WBS code": r.wbs_code,
        "Client": r.client_name,
        "Type of support": support_type_name(s, r.support_type_id),
        "Team": team_name(s, r.team_id),
        "Engineers needed": r.headcount,
        "Preferred engineers": user_names(s, [p.user_id for p in r.preferred_rows]),
        "Note on engineers": r.preferred_engineers_note,
        "Man-days": r.man_days,
        "Start": r.planned_start,
        "End": r.planned_end,
        "Scope": r.scope_description,
        "Schedule": r.task_schedule,
        "Why urgent": r.urgent_justification,
    }
