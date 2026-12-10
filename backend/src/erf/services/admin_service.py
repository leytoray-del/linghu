"""Administration of users, teams, support types, holidays, workflow settings and the email queue."""

from __future__ import annotations

import html
import json
import secrets
import string

from sqlalchemy.exc import IntegrityError

from erf.core.errors import Conflict, Forbidden, NotFound, ValidationFailed
from erf.core.security import hash_password
from erf.db.models import Holiday, NotificationOutbox, SupportType, TeamApprover, User
from erf.domain.enums import OutboxStatus, Role
from erf.domain.permissions import BASE_ROLE, Permission
from erf.infrastructure.mail.senders import OutgoingMail, build_sender, redirect
from erf.repositories.requests import OutboxRepository
from erf.repositories.settings import SETTING_DEFAULTS, HolidayRepository, SupportTypeRepository
from erf.repositories.users import SessionRepository, TeamRepository, UserRepository
from erf.schemas.admin import (
    EmailTestOut,
    HolidayIn,
    OutboxOut,
    OutboxSummary,
    SettingOut,
    SupportTypeIn,
    TeamOut,
    UserCreateIn,
    UserUpdateIn,
)
from erf.services import audit
from erf.services import audit_records as rec
from erf.services.context import ServiceContext
from erf.services.permission_service import can
from erf.services.presenters import user_ref
from erf.services.role_service import RoleService
from erf.services.workflow_service import WorkflowService

INT_SETTINGS = {k for k in SETTING_DEFAULTS if k != "request_no_prefix"}


def temporary_password() -> str:
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(12)) + "!7"


class AdminService:
    def __init__(self, ctx: ServiceContext, actor: User):
        if not can(ctx.session, actor, Permission.CORE_ADMIN):
            raise Forbidden("Only administrators can change system settings.")
        self.ctx = ctx
        self.s = ctx.session
        self.actor = actor
        self.users = UserRepository(ctx.session)
        self.teams = TeamRepository(ctx.session)

    # ---------------------------------------------------------------- users

    def _user(self, user_id: int) -> User:
        user = self.users.get(user_id)
        if user is None:
            raise NotFound("This user does not exist.")
        return user

    def _check_team(self, team_id: int | None) -> None:
        if team_id is not None and self.teams.get(team_id) is None:
            raise ValidationFailed(
                "Choose a valid team.", details={"fields": {"team_id": "Choose a team from the list."}}
            )

    def create_user(self, data: UserCreateIn) -> tuple[User, str]:
        if self.users.get_by_email(data.email):
            raise Conflict(
                "A user with this email already exists.", details={"fields": {"email": "Already used."}}
            )
        self._check_team(data.team_id)
        password = temporary_password()
        user = User(
            email=str(data.email).lower(),
            display_name=data.display_name.strip(),
            job_title=data.job_title,
            team_id=data.team_id,
            skills=data.skills,
            password_hash=hash_password(password),
            must_change_password=True,
            is_active=True,
        )
        user.set_roles(self._roles(data.roles))
        self.users.add(user)
        self.s.flush()
        audit.log(
            self.s,
            category=audit.Category.ACCESS,
            action="Added",
            record_type="User",
            record=user.display_name,
            record_id=user.id,
            summary=f"Added user {user.display_name} ({user.email})",
            details=audit.facts(rec.describe_user(self.s, user)),
            link="/admin?section=users",
        )
        return user, password

    def _roles(self, codes: list[str]) -> set[str]:
        """Check the role codes exist; every user also holds the base role."""
        wanted = {c.strip().upper() for c in codes if c.strip()}
        unknown = wanted - RoleService(self.s).codes()
        if unknown:
            raise ValidationFailed(
                "Some roles do not exist: " + ", ".join(sorted(unknown)) + ".",
                details={"fields": {"roles": "Choose roles from the list."}},
            )
        return wanted | {BASE_ROLE.value}

    def update_user(self, user_id: int, data: UserUpdateIn) -> User:
        user = self._user(user_id)
        self._check_team(data.team_id)
        roles = self._roles(data.roles)
        if user.id == self.actor.id and (Role.ADMIN.value not in roles or not data.is_active):
            raise ValidationFailed("You cannot remove your own administrator access or deactivate yourself.")
        if user.has_role(Role.ADMIN) and (Role.ADMIN.value not in roles or not data.is_active):
            others = [u for u in self.users.with_role(Role.ADMIN) if u.id != user.id and u.is_active]
            if not others:
                raise ValidationFailed("At least one active administrator must remain.")
        before = rec.describe_user(self.s, user)
        was_active = user.is_active
        user.display_name = data.display_name.strip()
        user.job_title = data.job_title
        user.team_id = data.team_id
        user.skills = data.skills
        user.set_roles(roles)
        if user.is_active and not data.is_active:
            SessionRepository(self.s).delete_for_user(user.id)
        user.is_active = data.is_active
        self.s.flush()
        after = rec.describe_user(self.s, user, roles)
        if was_active != user.is_active:
            action = "Activated" if user.is_active else "Deactivated"
            summary = f"{action} the account of {user.display_name}"
        else:
            action, summary = "Edited", f"Edited user {user.display_name}"
        audit.log_edit(
            self.s,
            category=audit.Category.ACCESS,
            action=action,
            record_type="User",
            record=user.display_name,
            record_id=user.id,
            before=before,
            after=after,
            summary=summary,
            link="/admin?section=users",
        )
        return user

    def reset_password(self, user_id: int) -> tuple[User, str]:
        user = self._user(user_id)
        password = temporary_password()
        user.password_hash = hash_password(password)
        user.must_change_password = True
        user.failed_login_count = 0
        user.locked_until = None
        SessionRepository(self.s).delete_for_user(user.id)
        audit.log(
            self.s,
            category=audit.Category.ACCESS,
            action="Reset password",
            record_type="User",
            record=user.display_name,
            record_id=user.id,
            summary=f"Issued a temporary password to {user.display_name}",
            link="/admin?section=users",
        )
        return user, password

    # ---------------------------------------------------------------- teams

    def team_out(self, team_id: int) -> TeamOut:
        team = self.teams.get(team_id)
        if team is None:
            raise NotFound("This team does not exist.")
        approvers = self.users.get_many(team.approver_ids)
        return TeamOut(
            id=team.id,
            code=team.code,
            name=team.name,
            is_active=team.is_active,
            approvers=[user_ref(u) for u in approvers],
        )

    def set_team_approvers(self, team_id: int, approver_ids: list[int]) -> TeamOut:
        team = self.teams.get(team_id)
        if team is None:
            raise NotFound("This team does not exist.")
        ids = list(dict.fromkeys(approver_ids))
        if not ids:
            raise ValidationFailed("A team needs at least one approver.")
        users = self.users.get_many(ids)
        if len(users) != len(ids) or any(
            not u.is_active or not can(self.s, u, Permission.RESOURCES_REVIEW) for u in users
        ):
            raise ValidationFailed(
                "Approvers must be active users whose roles include “Review a team's requests”."
            )
        before = rec.user_names(self.s, team.approver_ids)
        team.approver_rows = [TeamApprover(user_id=i) for i in ids]
        self.s.flush()
        audit.log_edit(
            self.s,
            category=audit.Category.ORGANISATION,
            record_type="Team",
            record=team.name,
            record_id=team.id,
            before={"Approvers": before},
            after={"Approvers": rec.user_names(self.s, ids)},
            summary=f"Changed the approvers of team {team.name}",
            link="/admin?section=teams",
        )
        moved = WorkflowService(self.ctx).reassign_team_reviews(self.actor, team_id, list(users))
        out = self.team_out(team_id)
        out.reassigned_requests = moved
        return out

    # ---------------------------------------------------------------- support types

    def save_support_type(self, data: SupportTypeIn, type_id: int | None = None) -> SupportType:
        self._check_team(data.team_id)
        repo = SupportTypeRepository(self.s)
        row = repo.get(type_id) if type_id else SupportType()
        if row is None:
            raise NotFound("This type of support does not exist.")
        before = rec.describe_support_type(self.s, row) if type_id else {}
        row.code = data.code
        row.name = data.name.strip()
        row.team_id = data.team_id
        row.sort_order = data.sort_order
        row.is_active = data.is_active
        if type_id is None:
            self.s.add(row)
        try:
            self.s.flush()
        except IntegrityError as exc:
            raise Conflict("Another type of support already uses this code.") from exc
        after = rec.describe_support_type(self.s, row)
        if type_id is None:
            audit.log(
                self.s,
                category=audit.Category.ORGANISATION,
                action="Added",
                record_type="Support type",
                record=row.name,
                record_id=row.id,
                summary=f"Added type of support {row.name}",
                details=audit.facts(after),
                link="/admin?section=types",
            )
        else:
            audit.log_edit(
                self.s,
                category=audit.Category.ORGANISATION,
                record_type="Support type",
                record=row.name,
                record_id=row.id,
                before=before,
                after=after,
                summary=f"Edited type of support {row.name}",
                link="/admin?section=types",
            )
        return row

    # ---------------------------------------------------------------- holidays

    def add_holiday(self, data: HolidayIn) -> Holiday:
        row = Holiday(holiday_date=data.holiday_date, name=data.name.strip())
        self.s.add(row)
        try:
            self.s.flush()
        except IntegrityError as exc:
            raise Conflict("A holiday already exists on this date.") from exc
        audit.log(
            self.s,
            category=audit.Category.SETTINGS,
            action="Added",
            record_type="Public holiday",
            record=f"{audit.text(row.holiday_date)}, {row.name}",
            record_id=row.id,
            summary=f"Added public holiday {audit.text(row.holiday_date)}, {row.name}",
            link="/admin?section=holidays",
        )
        return row

    def delete_holiday(self, holiday_id: int) -> None:
        row = self.s.get(Holiday, holiday_id)
        if row is None:
            raise NotFound("This holiday does not exist.")
        audit.log(
            self.s,
            category=audit.Category.SETTINGS,
            action="Deleted",
            record_type="Public holiday",
            record=f"{audit.text(row.holiday_date)}, {row.name}",
            record_id=row.id,
            summary=f"Deleted public holiday {audit.text(row.holiday_date)}, {row.name}",
            link="/admin?section=holidays",
        )
        self.s.delete(row)

    def holidays(self, year: int | None) -> list[Holiday]:
        return list(HolidayRepository(self.s).list_year(year))

    # ---------------------------------------------------------------- settings

    def settings(self) -> list[SettingOut]:
        return [SettingOut(key=k, value=v, description=d) for k, (v, d) in self.ctx.config.all().items()]

    def set_setting(self, key: str, value: str) -> list[SettingOut]:
        if key not in SETTING_DEFAULTS:
            raise NotFound("This setting does not exist.")
        value = value.strip()
        if key in INT_SETTINGS:
            if not value.isdigit() or not 0 < int(value) <= 1000:
                raise ValidationFailed("Enter a whole number between 1 and 1000.")
        elif not value.replace("-", "").isalnum():
            raise ValidationFailed("Use letters, digits and hyphens only.")
        label = rec.SETTING_LABELS.get(key, key)
        audit.log_edit(
            self.s,
            category=audit.Category.SETTINGS,
            record_type="Setting",
            record=label,
            record_id=key,
            before={label: self.ctx.config.get(key)},
            after={label: value},
            summary=f"Changed the workflow rule “{label}”",
            link="/admin?section=settings",
        )
        self.ctx.config.set(key, value)
        return self.settings()

    # ---------------------------------------------------------------- email queue

    def outbox(self, status: OutboxStatus | None) -> OutboxSummary:
        repo = OutboxRepository(self.s)
        return OutboxSummary(
            counts=repo.counts(),
            backend=self.ctx.settings.mail_backend,
            items=[
                OutboxOut(
                    id=o.id,
                    event_type=o.event_type,
                    request_id=o.request_id,
                    to_addresses=json.loads(o.to_addresses),
                    cc_addresses=json.loads(o.cc_addresses),
                    subject=o.subject,
                    status=o.status,
                    attempts=o.attempts,
                    last_error=o.last_error,
                    created_at=o.created_at,
                    sent_at=o.sent_at,
                )
                for o in repo.recent(200, status)
            ],
        )

    def retry_email(self, row_id: int) -> None:
        row = OutboxRepository(self.s).get(row_id)
        if row is None:
            raise NotFound("This email does not exist.")
        if row.status != OutboxStatus.FAILED.value:
            raise ValidationFailed("Only failed emails can be retried.")
        row.status = OutboxStatus.PENDING.value
        row.attempts = 0
        row.next_attempt_at = self.ctx.clock.now()
        audit.log(
            self.s,
            category=audit.Category.SETTINGS,
            action="Edited",
            record_type="Email",
            record=row.subject,
            record_id=row.id,
            summary=f"Queued a failed email to be sent again: {row.subject}",
            link="/admin?section=email",
        )

    def send_test_email(self, address: str) -> EmailTestOut:
        """Send one message to one address right away and report the outcome. The attempt is kept in
        the email log so it can be checked later."""
        settings = self.ctx.settings
        now = self.ctx.clock.now()
        local = self.ctx.clock.to_local(now).strftime("%d %b %Y %H:%M")
        subject = f"Test email from {settings.app_name}"
        text = (
            f"This test message was sent by {self.actor.display_name} on {local}.\n\n"
            "If you can read it, the system can deliver email to this address. No action is needed."
        )
        body = (
            '<html><body style="font-family:Segoe UI,Arial,sans-serif;color:#17202c;">'
            f"<p>This test message was sent by {html.escape(self.actor.display_name)} on {local}.</p>"
            "<p>If you can read it, the system can deliver email to this address. No action is needed.</p>"
            "</body></html>"
        )
        mail = OutgoingMail(to=[address], cc=[], subject=subject, html=body, text=text)
        delivered = redirect(mail, settings.mail_redirect_to).to if settings.mail_redirect_to else [address]
        row = NotificationOutbox(
            event_type="TEST_EMAIL",
            request_id=None,
            to_addresses=json.dumps([address]),
            cc_addresses="[]",
            subject=subject,
            body_html=body,
            body_text=text,
            status=OutboxStatus.PENDING.value,
            attempts=1,
            next_attempt_at=now,
        )
        self.s.add(row)
        try:
            build_sender(settings).send(mail)
        except Exception as exc:
            row.status = OutboxStatus.FAILED.value
            row.last_error = f"{type(exc).__name__}: {exc}"[:2000]
            return EmailTestOut(
                status="FAILED", backend=settings.mail_backend, delivered_to=[], error=row.last_error
            )
        row.status = OutboxStatus.SENT.value
        row.sent_at = now
        return EmailTestOut(
            status="SENT" if settings.mail_backend == "smtp" else "LOGGED",
            backend=settings.mail_backend,
            delivered_to=delivered,
            error=None,
        )
