from __future__ import annotations

import base64
import io
from datetime import date, datetime
from typing import Any

from openpyxl import Workbook
from sqlalchemy import func, select

from erf.db.models import NotificationOutbox, RequestEvent, ResourceRequest
from erf.db.session import session_scope

ADMIN = "admin@example.com"
HEADERS = [
    "ID", "Start time", "Completion time", "Email", "Name", "Last modified time", "Request Type:", "Priority:",
    "Project / Opportunity name:", "Project / WBS Code:", "Client Name:", "Type of support:",
    "Number of engineers/developers required:", "Preferred engineers/developers:",
    "Man-days awarded / Approved allocation", "From:", "To:", "Scope Description:",
    "Detailed task schedule with timing:", "Justification. Required for URGENT request only",
]  # fmt: skip


def row(form_id: int, **over: Any) -> list[Any]:
    values: dict[str, Any] = {
        "email": "priya.nair@example.com",
        "type": "Project",
        "priority": "Normal",
        "project": f"Project {form_id}",
        "wbs": "1HQGS-000148.122",
        "client": "NLB",
        "support": "Developer",
        "count": "1",
        "man_days": "2",
        "start": datetime(2026, 6, 1),
        "end": datetime(2026, 6, 2),
        "justification": "NA",
    } | over
    return [
        form_id, datetime(2026, 5, 20, 15, 7, 41), datetime(2026, 5, 20, 15, 14), values["email"], "Someone",
        None, values["type"], values["priority"], values["project"], values["wbs"], values["client"],
        values["support"], values["count"], "Available resource", values["man_days"], values["start"],
        values["end"], "Scope", "Schedule", values["justification"],
    ]  # fmt: skip


def workbook(*rows: list[Any]) -> str:
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.append(HEADERS)
    for r in rows:
        ws.append(r)
    out = io.BytesIO()
    wb.save(out)
    return base64.b64encode(out.getvalue()).decode()


def test_history_import_checks_then_imports_without_emails(login, container) -> None:  # type: ignore[no-untyped-def]
    admin = login(ADMIN)
    file = workbook(
        row(45, priority="Urgent", justification="Customer deadline"),
        row(56, start=datetime(2026, 7, 1), end=datetime(2026, 6, 5)),
        row(58, type="Bug fix"),
        row(64, project="Testing", man_days="0"),
        row(67, man_days="0"),
        row(72, count="0.5"),
        row(80, email="nobody@example.com"),
        row(81, support="Astronaut"),
        row(129, start=datetime(2026, 12, 1), end=datetime(2026, 12, 31)),
    )
    with session_scope(container.factory) as s:
        emails_before = s.scalar(select(func.count()).select_from(NotificationOutbox))
        requests_before = s.scalar(select(func.count()).select_from(ResourceRequest))

    assert (
        login("priya.nair@example.com")
        .post("/admin/requests/import-history", json={"file_base64": file})
        .status_code
        == 403
    )
    preview = admin.post("/admin/requests/import-history", json={"file_base64": file}).json()
    assert preview["applied"] is False
    assert (preview["total"], preview["importable"], preview["skipped"]) == (9, 6, 3)
    problems = {r["form_id"]: r["problem"] for r in preview["rows"] if r["problem"]}
    assert set(problems) == {"64", "80", "81"}
    assert "test entry" in problems["64"] and "Import the user first" in problems["80"]
    notes = {r["form_id"]: " ".join(r["notes"]) for r in preview["rows"] if r["notes"]}
    assert "swapped" in notes["56"] and "Other" in notes["58"] and "left empty" in notes["67"]
    assert "recorded as 1" in notes["72"]
    with session_scope(container.factory) as s:
        assert s.scalar(select(func.count()).select_from(ResourceRequest)) == requests_before, (
            "a check saves nothing"
        )

    done = admin.post("/admin/requests/import-history", json={"file_base64": file, "apply": True}).json()
    assert done["applied"] is True and done["importable"] == 6
    with session_scope(container.factory) as s:
        rows = {
            r.request_no: r
            for r in s.scalars(select(ResourceRequest).where(ResourceRequest.request_no.like("HIST-%")))
        }
        assert set(rows) == {f"HIST-2026-{n:03d}" for n in (45, 56, 58, 67, 72, 129)}
        urgent = rows["HIST-2026-045"]
        assert urgent.is_urgent and urgent.priority_declared == "URGENT" and urgent.status == "CLOSED"
        assert urgent.urgent_justification == "Customer deadline" and urgent.man_days == 2
        assert urgent.first_submitted_at == datetime(2026, 5, 20, 7, 7, 41), "Singapore time is stored as UTC"
        assert rows["HIST-2026-056"].planned_start == date(2026, 6, 5)
        assert rows["HIST-2026-058"].request_type == "OTHER"
        assert rows["HIST-2026-067"].man_days is None and rows["HIST-2026-072"].headcount == 1
        assert rows["HIST-2026-129"].status == "APPROVED", "a request still running stays approved"
        assert rows["HIST-2026-067"].urgent_justification is None
        event = s.scalar(select(RequestEvent).where(RequestEvent.request_id == rows["HIST-2026-056"].id))
        assert event is not None and event.action == "IMPORT" and "swapped" in (event.comment or "")
        assert s.scalar(select(func.count()).select_from(NotificationOutbox)) == emails_before, (
            "nobody is emailed"
        )

    again = admin.post("/admin/requests/import-history", json={"file_base64": file, "apply": True}).json()
    assert again["importable"] == 0 and again["already_imported"] == 6, "importing twice adds nothing"
    detail = admin.get(f"/requests/{rows['HIST-2026-045'].id}")
    assert detail.status_code == 200 and detail.json()["request_no"] == "HIST-2026-045"


def test_history_import_rejects_other_files(login) -> None:  # type: ignore[no-untyped-def]
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.append(["Email", "Name"])
    out = io.BytesIO()
    wb.save(out)
    r = login(ADMIN).post(
        "/admin/requests/import-history", json={"file_base64": base64.b64encode(out.getvalue()).decode()}
    )
    assert r.status_code == 422 and "columns are missing" in r.text
