from __future__ import annotations

from typing import Any

ADMIN = "admin@example.com"
DIRECTOR = "grace.wong@example.com"
ENGINEER = "jason.teo@example.com"


def entries(session: Any, **params: Any) -> list[dict[str, Any]]:
    r = session.get("/admin/audit", params={"page_size": 200, **params})
    assert r.status_code == 200, r.text
    items: list[dict[str, Any]] = r.json()["items"]
    return items


def test_creates_changes_and_deletes_are_recorded(login) -> None:  # type: ignore[no-untyped-def]
    admin = login(ADMIN)
    me = admin.me

    created = admin.post("/admin/holidays", json={"holiday_date": "2027-03-01", "name": "Audit Day"})
    assert created.status_code == 201, created.text
    hid = created.json()["id"]
    assert admin.delete(f"/admin/holidays/{hid}").status_code == 204

    rows = entries(admin, category="SETTINGS", entity="Public holiday", entity_id=str(hid))
    assert [r["action"] for r in rows] == ["DELETE", "CREATE"]
    create = rows[1]
    assert create["actor_id"] == me["id"]
    assert create["actor_name"] == me["display_name"]
    assert create["label"] == "Audit Day"
    assert create["changes"]["holiday_date"] == "2027-03-01"

    # A change lists each field with its old and new value.
    jason = next(u for u in admin.get("/admin/users").json() if u["email"] == ENGINEER)
    body = {
        "display_name": jason["display_name"],
        "job_title": "Lead Developer",
        "team_id": jason["team"]["id"],
        "skills": jason["skills"],
        "roles": jason["roles"],
        "is_active": True,
    }
    assert admin.put(f"/admin/users/{jason['id']}", json=body).status_code == 200
    update = entries(admin, category="ACCESS", action="UPDATE", entity_id=str(jason["id"]), entity="User")[0]
    assert update["changes"] == {"job_title": [jason["job_title"], "Lead Developer"]}

    # Searching by text and by person.
    assert entries(admin, q="Audit Day")
    assert all(r["actor_id"] == me["id"] for r in entries(admin, actor_id=me["id"]))


def test_sign_in_and_out_are_recorded_and_secrets_are_hidden(login) -> None:  # type: ignore[no-untyped-def]
    eng = login(ENGINEER)
    admin = login(ADMIN)
    sign_ins = entries(admin, action="SIGN_IN")
    assert {r["actor_id"] for r in sign_ins} >= {eng.me["id"], admin.me["id"]}
    assert eng.post("/auth/logout").status_code in (200, 204)
    sign_outs = entries(admin, action="SIGN_OUT")
    assert sign_outs[0]["actor_id"] == eng.me["id"]

    users = entries(admin, entity="User", action="CREATE")
    assert users
    for row in users:
        if "password_hash" in (row["changes"] or {}):
            assert row["changes"]["password_hash"] == "(hidden)"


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
    grace = login(DIRECTOR)
    assert grace.get("/admin/users").status_code == 200
    assert grace.get("/admin/audit").status_code == 403
    assert grace.get("/admin/audit/meta").status_code == 403
    assert login(ENGINEER).get("/admin/audit").status_code == 403
