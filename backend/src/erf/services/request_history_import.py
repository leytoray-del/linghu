"""Importing historical resource requests from the Microsoft Forms export used before this system.

Each form response becomes a request that is already decided: Closed when its planned end date has
passed, otherwise Approved. The import writes the records directly and does not run the approval workflow,
so nobody is emailed. Each request gets the number ``HIST-<year>-<form ID>``, which keeps it traceable to
the form and leaves the live numbering untouched; running the same file again skips requests already there.

Corrections made on the way, each recorded in the request's history:

* a row that is clearly a test entry (project, client or WBS code is "test" or "testing") is skipped;
* zero or missing man-days are left empty;
* a headcount that is not a whole number of at least one is rounded up to a whole number of at least one;
* an end date before the start date is swapped with it;
* a request type other than Project or Presales is recorded as Other, with the original wording kept;
* a justification of "NA", "N/A" and the like is left empty.

Rows whose requester has no account, or whose type of support is unknown, are reported and skipped.
Nothing is saved unless ``apply`` is true.
"""

from __future__ import annotations

import io
import math
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from openpyxl import load_workbook
from sqlalchemy import func, select

from erf.core.errors import ValidationFailed
from erf.db.models import RequestEvent, ResourceRequest, SupportType, User
from erf.domain.enums import Priority, RequestStatus, RequestType, UrgencyReason
from erf.schemas.admin import HistoryImportOut, HistoryImportRow
from erf.services import audit
from erf.services.context import ServiceContext

MAX_ROWS = 5000
PREFIX = "HIST"
IMPORT_ACTION = "IMPORT"

# Normalised form headings and the field each one fills.
_HEADERS = {
    "id": "form_id",
    "start time": "submitted",
    "email": "email",
    "name": "name",
    "request type": "request_type",
    "priority": "priority",
    "project / opportunity name": "project_name",
    "project / wbs code": "wbs_code",
    "client name": "client_name",
    "type of support": "support_type",
    "number of engineers/developers required": "headcount",
    "preferred engineers/developers": "preferred",
    "man-days awarded / approved allocation": "man_days",
    "from": "start",
    "to": "end",
    "scope description": "scope",
    "detailed task schedule with timing": "schedule",
    "justification. required for urgent request only": "justification",
}
_REQUIRED = ["form_id", "submitted", "email", "project_name", "support_type", "start", "end"]
_EMPTY = {"", "na", "n/a", "n.a", "n.a.", "nil", "none", "-"}
_TEST = {"test", "testing"}


def _key(header: object) -> str:
    return re.sub(r"\s+", " ", str(header or "")).strip().rstrip(":").strip().lower()


def _text(value: object) -> str:
    return "" if value is None else str(value).strip()


def _cut(value: str, limit: int) -> str:
    return value if len(value) <= limit else value[: limit - 1] + "…"


def _number(value: object) -> float | None:
    if value is None or _text(value) == "":
        return None
    try:
        return float(_text(value))
    except ValueError:
        return None


def _date(value: object) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = _text(value)
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d %b %Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


@dataclass
class _Row:
    line: int
    values: dict[str, Any]
    notes: list[str] = field(default_factory=list)
    problem: str | None = None
    request_no: str = ""


class RequestHistoryImport:
    def __init__(self, ctx: ServiceContext):
        self.ctx = ctx
        self.s = ctx.session

    def _read(self, content: bytes) -> list[_Row]:
        try:
            wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        except Exception as e:  # openpyxl raises many kinds of errors for files that are not Excel
            raise ValidationFailed(
                "The file could not be read. Upload the Excel file exported from Forms."
            ) from e
        ws = wb.worksheets[0]
        rows = ws.iter_rows(values_only=True)
        header = next(rows, None) or ()
        columns = {i: _HEADERS[_key(h)] for i, h in enumerate(header) if _key(h) in _HEADERS}
        missing = [f for f in _REQUIRED if f not in columns.values()]
        if missing:
            raise ValidationFailed(
                "This does not look like the resource request form export: some columns are missing ("
                + ", ".join(missing)
                + ")."
            )
        out: list[_Row] = []
        for n, raw in enumerate(rows, start=2):
            if not any(_text(v) for v in raw):
                continue
            if len(out) >= MAX_ROWS:
                raise ValidationFailed(
                    f"The file has more than {MAX_ROWS} rows. Split it into smaller files."
                )
            out.append(_Row(line=n, values={f: raw[i] for i, f in columns.items() if i < len(raw)}))
        wb.close()
        return out

    def run(self, content: bytes, *, apply: bool) -> HistoryImportOut:
        rows = self._read(content)
        users = {u.email.lower(): u for u in self.s.scalars(select(User))}
        types: dict[str, SupportType] = {}
        for t in self.s.scalars(select(SupportType)):
            types[t.name.strip().lower()] = t
            types[t.code.strip().lower()] = t
        existing = set(
            self.s.scalars(
                select(ResourceRequest.request_no).where(ResourceRequest.request_no.like(f"{PREFIX}-%"))
            )
        )
        today = self.ctx.clock.today()
        seen: set[str] = set()
        prepared: list[tuple[_Row, ResourceRequest]] = []
        for row in rows:
            request = self._prepare(row, users, types, today)
            if request is None:
                continue
            if row.request_no in existing:
                row.problem = "Already imported."
            elif row.request_no in seen:
                row.problem = "The same form ID appears twice in the file."
            else:
                seen.add(row.request_no)
                prepared.append((row, request))

        if apply:
            for row, request in prepared:
                self.s.add(request)
                self.s.flush()
                note = (
                    "Imported from the Microsoft Forms record, form ID "
                    + str(row.values.get("form_id"))
                    + "."
                )
                if row.notes:
                    note += " Corrections: " + " ".join(row.notes)
                self.s.add(
                    RequestEvent(
                        request_id=request.id,
                        actor_id=None,
                        action=IMPORT_ACTION,
                        from_status=None,
                        to_status=request.status,
                        comment=note,
                        created_at=request.first_submitted_at,
                    )
                )
            self.s.flush()
            if prepared:
                audit.log(
                    self.s,
                    category=audit.Category.REQUESTS,
                    action="Imported",
                    record_type="Requests",
                    record="Old form export",
                    summary=f"Imported {len(prepared)} requests from the old form's Excel export",
                    details=audit.facts(
                        {
                            "Requests": [req.request_no for _, req in prepared],
                            "Corrected while importing": sum(1 for r, _ in prepared if r.notes),
                        }
                    ),
                    link="/requests",
                )

        to_import = [r for r, _ in prepared]
        return HistoryImportOut(
            applied=apply,
            total=len(rows),
            importable=len(to_import),
            already_imported=sum(1 for r in rows if r.problem == "Already imported."),
            skipped=sum(1 for r in rows if r.problem and r.problem != "Already imported."),
            corrected=sum(1 for r in to_import if r.notes),
            man_days=round(sum(req.man_days or 0 for _, req in prepared), 2),
            rows=[
                HistoryImportRow(
                    line=r.line,
                    form_id=_text(r.values.get("form_id")),
                    request_no=r.request_no or None,
                    requester=_text(r.values.get("email")),
                    project_name=_text(r.values.get("project_name")),
                    problem=r.problem,
                    notes=r.notes,
                )
                for r in rows
                if r.problem or r.notes
            ],
        )

    def _prepare(
        self, row: _Row, users: dict[str, User], types: dict[str, SupportType], today: date
    ) -> ResourceRequest | None:
        v = row.values
        form_id = _number(v.get("form_id"))
        submitted = v.get("submitted")
        if form_id is None or form_id != int(form_id) or form_id < 1:
            row.problem = "The form ID is missing or not a whole number."
            return None
        if not isinstance(submitted, datetime):
            row.problem = "The start time is missing or not a date and time."
            return None
        row.request_no = f"{PREFIX}-{submitted.year}-{int(form_id):03d}"

        project = _text(v.get("project_name"))
        if {project.lower(), _text(v.get("client_name")).lower(), _text(v.get("wbs_code")).lower()} & _TEST:
            row.problem = "This looks like a test entry, so it is not imported."
            return None
        requester = users.get(_text(v.get("email")).lower())
        if requester is None:
            row.problem = "No user account has this email address. Import the user first."
            return None
        support_type = types.get(_text(v.get("support_type")).lower())
        if support_type is None:
            row.problem = (
                f'The type of support "{_text(v.get("support_type"))}" does not exist in the system.'
            )
            return None
        start, end = _date(v.get("start")), _date(v.get("end"))
        if start is None or end is None:
            row.problem = "The From or To date is missing or not a date."
            return None
        if end < start:
            start, end = end, start
            row.notes.append("The From and To dates were the wrong way round and were swapped.")

        kind = _text(v.get("request_type"))
        if kind.lower() == "project":
            request_type = RequestType.PROJECT
        elif kind.lower() in ("presales", "pre-sales", "opportunity"):
            request_type = RequestType.PRESALES
        else:
            request_type = RequestType.OTHER
            row.notes.append(f'The request type "{kind}" was recorded as Other.')

        urgent = _text(v.get("priority")).lower() == "urgent"
        raw_headcount = _number(v.get("headcount"))
        headcount = max(1, math.ceil(raw_headcount)) if raw_headcount and raw_headcount > 0 else 1
        if raw_headcount != headcount:
            row.notes.append(
                f'The number of engineers "{_text(v.get("headcount"))}" was recorded as {headcount}.'
            )
        man_days = _number(v.get("man_days"))
        if man_days is not None and man_days <= 0:
            row.notes.append("The man-days were zero, so they were left empty.")
            man_days = None
        elif man_days is None and _text(v.get("man_days")):
            row.notes.append(
                f'The man-days "{_text(v.get("man_days"))}" are not a number, so they were left empty.'
            )
        justification = _text(v.get("justification"))
        if justification.lower() in _EMPTY:
            justification = ""
        preferred = _text(v.get("preferred"))

        # The form records Singapore time; the database stores UTC.
        submitted_utc = submitted - timedelta(seconds=self._offset(submitted))
        status = RequestStatus.CLOSED if end < today else RequestStatus.APPROVED
        return ResourceRequest(
            request_no=row.request_no,
            requester_id=requester.id,
            status=status.value,
            round=1,
            request_type=request_type.value,
            priority_declared=(Priority.URGENT if urgent else Priority.NORMAL).value,
            is_urgent=urgent,
            urgency_reason=UrgencyReason.DECLARED.value if urgent else None,
            project_name=_cut(project, 200),
            wbs_code=_cut(_text(v.get("wbs_code")), 64) or None,
            client_name=_cut(_text(v.get("client_name")), 200) or None,
            support_type_id=support_type.id,
            team_id=support_type.team_id,
            headcount=headcount,
            preferred_engineers_note=_cut(preferred, 500) or None,
            man_days=man_days,
            planned_start=start,
            planned_end=end,
            scope_description=_text(v.get("scope")) or None,
            task_schedule=_text(v.get("schedule")) or None,
            urgent_justification=justification or None,
            submitted_at=submitted_utc,
            first_submitted_at=submitted_utc,
            decided_at=None,  # The form does not record when a request was decided.
            created_at=submitted_utc,
            updated_at=submitted_utc,
        )

    def _offset(self, local: datetime) -> float:
        offset = local.replace(tzinfo=self.ctx.clock.tz).utcoffset()
        return offset.total_seconds() if offset else 0.0

    def count_imported(self) -> int:
        return int(
            self.s.scalar(
                select(func.count())
                .select_from(ResourceRequest)
                .where(ResourceRequest.request_no.like(f"{PREFIX}-%"))
            )
            or 0
        )
