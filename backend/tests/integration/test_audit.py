from __future__ import annotations

from typing import Any

from sqlalchemy import insert

from erf.db.models import AuditLog
from erf.db.session import session_scope

ADMIN = "admin@example.com"
DIRECTOR = "grace.wong@example.com"
ENGINEER = "jason.teo@example.com"
CLERK = "muthu.selvam@example.com"
PM = "alex.tan@example.com"
TL = "priya.nair@example.com"


def entries(session: Any, **params: Any) -> list[dict[str, Any]]:
    r = session.get("/admin/audit", params={"page_size": 200, **params})
    assert r.status_code == 200, r.text
    items: list[dict[str, Any]] = r.json()["items"]
    return items


def total(session: Any) -> int:
    count: int = session.get("/admin/audit", params={"page_size": 1}).json()["total"]
    return count


def details(entry: dict[str, Any]) -> dict[str, Any]:
    return {d["field"]: d.get("value", (d.get("before"), d.get("after"))) for d in entry["details"]}


def test_registering_editing_and_deleting_a_device(login) -> None:  # type: ignore[no-untyped-def]
    admin = login(ADMIN)
    clerk = login(CLERK)
    data = clerk.get("/inventory/lookups").json()
    project = next(p for p in data["projects"] if p["name"] == "HSA Permit Portal")
    store = next(loc for loc in data["locations"] if loc["name"] == "NEC Store, Level 3")
    model = next(m for m in data["models"] if m["model_no"] == "FRX-200")

    start = total(admin)
    r = clerk.post(
        "/inventory/deliveries",
        json={
            "project_id": project["id"],
            "received_on": "2026-11-04",
            "location_id": store["id"],
            "delivery_order_no": "DO-77001",
            "items": [
                {
                    "serial_no": "FRX26A7001",
                    "model_id": model["id"],
                    "warranty_start": "2026-11-01",
                    "warranty_end": "2029-10-31",
                }
            ],
        },
    )
    assert r.status_code == 201, r.text
    # One action, one entry: no separate entries for the item or its history.
    assert total(admin) == start + 1
    entry = entries(admin)[0]
    assert entry["actor_name"] == "Muthu Selvam"
    assert entry["action"] == "Registered"
    assert entry["record_type"] == "Delivery" and entry["record"].startswith("GRN-")
    assert entry["summary"] == f"Registered 1 device for project {project['code']} at NEC Store, Level 3"
    facts = details(entry)
    assert facts["Location"] == "NEC Store, Level 3"
    assert facts["Delivery order"] == "DO-77001"
    assert facts["Received on"] == "4 Nov 2026"
    assert facts["Device 1"].startswith("FRX26A7001 — FRX-200")
    assert "warranty 1 Nov 2026 to 31 Oct 2029" in facts["Device 1"]
    item_id = clerk.get("/inventory/items/check-serial", params={"serial": "FRX26A7001"}).json()["item_id"]
    assert entry["link"] == f"/inventory/items/{item_id}"

    # An edit lists only what changed, with names and readable values.
    item = clerk.get(f"/inventory/items/{item_id}").json()
    body = {
        "version": item["version"],
        "warranty_start": item["warranty_start"],
        "warranty_end": "2030-10-31",
        "attributes": item["attributes"],
        "remarks": "Spare unit",
    }
    assert clerk.put(f"/inventory/items/{item_id}", json=body).status_code == 200
    edit = entries(admin)[0]
    assert edit["action"] == "Edited" and edit["summary"] == "Edited device FRX26A7001"
    assert edit["details"] == [
        {"field": "Warranty end", "before": "31 Oct 2029", "after": "31 Oct 2030"},
        {"field": "Remarks", "before": "(empty)", "after": "Spare unit"},
    ]

    # Saving without a change writes nothing.
    count = total(admin)
    item = clerk.get(f"/inventory/items/{item_id}").json()
    body["version"] = item["version"]
    assert clerk.put(f"/inventory/items/{item_id}", json=body).status_code == 200
    assert total(admin) == count

    item = admin.get(f"/inventory/items/{item_id}").json()
    r = admin.post(
        f"/inventory/items/{item_id}/delete", json={"version": item["version"], "reason": "Broken"}
    )
    assert r.status_code == 200, r.text
    deleted = entries(admin)[0]
    assert deleted["action"] == "Deleted" and details(deleted)["Reason"] == "Broken"


def test_each_step_of_a_request_is_one_readable_entry(login, lookups) -> None:  # type: ignore[no-untyped-def]
    admin = login(ADMIN)
    pm = login(PM)
    start = total(admin)
    body = {
        "request_type": "PROJECT",
        "priority_declared": "NORMAL",
        "project_name": "Audit Rollout",
        "wbs_code": "P26-7777",
        "client_name": "NLB",
        "support_type_id": lookups["types"]["PE"],
        "headcount": 2,
        "man_days": 20,
        "planned_start": "2026-11-23",
        "planned_end": "2026-12-18",
        "scope_description": "Roll out the system.",
        "task_schedule": "Three days per week.",
    }
    req = pm.post("/requests?submit=true", json=body).json()
    assert total(admin) == start + 1
    submitted = entries(admin, category="REQUESTS")[0]
    assert submitted["action"] == "Submitted"
    assert submitted["record"] == req["request_no"]
    assert submitted["summary"] == f"Submitted request {req['request_no']} for 2 engineers on Audit Rollout"
    facts = details(submitted)
    assert facts["Client"] == "NLB" and facts["Start"] == "23 Nov 2026" and facts["Team"] == "Support Team"

    ids = [lookups["engineers"]["Chua Mei Ling"], lookups["engineers"]["Nurul Huda"]]
    tl = login(TL)
    r = tl.post(
        f"/requests/{req['id']}/decision",
        json={"action": "APPROVE", "version": req["version"], "engineer_ids": ids, "comment": "Fine"},
    )
    assert r.status_code == 200, r.text
    approved = entries(admin, category="REQUESTS")[0]
    assert approved["actor_name"] == "Priya Nair" and approved["action"] == "Approved"
    assert "Chua Mei Ling" in details(approved)["Engineers"]
    assert details(approved)["Comment"] == "Fine"

    req = r.json()
    r = login(DIRECTOR).post(
        f"/requests/{req['id']}/decision",
        json={"action": "REJECT", "version": req["version"], "comment": "No budget"},
    )
    assert r.status_code == 200, r.text
    rejected = entries(admin, category="REQUESTS")[0]
    assert rejected["action"] == "Rejected" and details(rejected)["Reason"] == "No budget"
    # Submitted, approved and rejected, plus the team leader's and director's sign-ins.
    assert total(admin) == start + 5


def test_administration_changes_show_names_and_before_and_after(login) -> None:  # type: ignore[no-untyped-def]
    admin = login(ADMIN)
    jason = next(u for u in admin.get("/admin/users").json() if u["email"] == ENGINEER)
    body = {
        "display_name": jason["display_name"],
        "job_title": "Lead Developer",
        "team_id": jason["team"]["id"],
        "skills": jason["skills"],
        "roles": [*jason["roles"], "INVENTORY_CLERK"],
        "is_active": True,
    }
    assert admin.put(f"/admin/users/{jason['id']}", json=body).status_code == 200
    edit = entries(admin, category="ACCESS", action="Edited")[0]
    assert edit["summary"] == "Edited user Jason Teo"
    assert {d["field"]: (d["before"], d["after"]) for d in edit["details"]} == {
        "Job title": (jason["job_title"], "Lead Developer"),
        "Roles": ("Engineer", "Engineer, Inventory editor"),
    }

    created = admin.post("/admin/holidays", json={"holiday_date": "2027-03-01", "name": "Audit Day"})
    assert created.status_code == 201
    assert entries(admin, category="SETTINGS")[0]["summary"] == "Added public holiday 1 Mar 2027, Audit Day"

    assert admin.put("/admin/settings/min_notice_working_days", json={"value": "7"}).status_code == 200
    setting = entries(admin, category="SETTINGS")[0]
    assert setting["details"] == [{"field": "Minimum notice (working days)", "before": "5", "after": "7"}]

    # Filters: by person and by text.
    assert all(e["actor_id"] == admin.me["id"] for e in entries(admin, actor_id=admin.me["id"]))
    assert entries(admin, q="Audit Day")


def test_sign_in_failed_sign_in_and_sign_out(login, app) -> None:  # type: ignore[no-untyped-def]
    from fastapi.testclient import TestClient

    anon = TestClient(app)
    r = anon.post("/api/v1/auth/login", json={"email": ENGINEER, "password": "wrong"})
    assert r.status_code == 401
    r = anon.post("/api/v1/auth/login", json={"email": "nobody@example.com", "password": "wrong"})
    assert r.status_code == 401
    eng = login(ENGINEER)
    assert eng.post("/auth/logout").status_code == 200
    admin = login(ADMIN)

    failed = entries(admin, action="Failed sign-in")
    assert [f["summary"] for f in failed] == [
        "Sign-in with an unknown email address",
        "Sign-in with a wrong password",
    ]
    assert failed[0]["record"] == "nobody@example.com"
    assert entries(admin, action="Signed out")[0]["actor_name"] == "Jason Teo"
    assert {e["actor_name"] for e in entries(admin, action="Signed in")} >= {"Jason Teo", "Lee Wei Jie"}
    assert not entries(admin, action="Locked")


def test_old_row_by_row_entries_are_not_shown(login, container) -> None:  # type: ignore[no-untyped-def]
    admin = login(ADMIN)
    with session_scope(container.factory) as s:
        s.execute(
            insert(AuditLog).values(
                actor_name="System", category="INVENTORY", action="CREATE", entity="Item history entry"
            )
        )
    assert not entries(admin, record_type="Item history entry")


def test_only_system_administrators_can_read_the_audit_log(login) -> None:  # type: ignore[no-untyped-def]
    admin = login(ADMIN)
    meta = admin.get("/admin/audit/meta")
    assert meta.status_code == 200
    assert {c["value"] for c in meta.json()["categories"]} >= {"ACCESS", "INVENTORY", "REQUESTS"}

    # Even a role that has been given full administration cannot see the audit log.
    roles = {r["code"]: r for r in admin.get("/admin/roles").json()["roles"]}
    director = roles["DIRECTOR"]
    body = {
        "name": director["name"],
        "description": director["description"],
        "permissions": [*director["permissions"], "core.admin"],
    }
    assert admin.put("/admin/roles/DIRECTOR", json=body).status_code == 200
    role_edit = entries(admin, category="ACCESS", record_type="Role")[0]
    assert details(role_edit) == {"Permissions added": "Administration"}
    grace = login(DIRECTOR)
    assert grace.get("/admin/users").status_code == 200
    assert grace.get("/admin/audit").status_code == 403
    assert grace.get("/admin/audit/meta").status_code == 403
    assert login(ENGINEER).get("/admin/audit").status_code == 403
