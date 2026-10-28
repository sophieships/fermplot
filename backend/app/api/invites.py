"""Invite delivery shared by every route that issues one."""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import BackgroundTasks

from app.core import mail
from app.models.domain import TargetType, User
from app.schemas.access_requests import InviteIssued
from app.services.access_requests import IssuedInvite


@dataclass(frozen=True)
class InviteEmail:
    """An invite email built from plain values, so queueing it reads no database row."""

    to: str
    subject: str
    text: str
    target_id: str

    def queue(self, background_tasks: BackgroundTasks) -> None:
        """Send the email after the response, so a slow mail hop never holds it."""
        background_tasks.add_task(
            mail.send_email,
            to=self.to,
            subject=self.subject,
            text=self.text,
            target_type=TargetType.USER,
            target_id=self.target_id,
        )


def invite_email(user: User, invite: IssuedInvite) -> InviteEmail:
    """Build the invite email for ``user`` while its row is still loaded."""
    subject, text = mail.invite_message(
        display_name=user.display_name,
        invite_url=mail.invite_url_for(invite.token),
        expires_at=invite.expires_at,
    )
    return InviteEmail(to=user.email, subject=subject, text=text, target_id=str(user.id))


def queue_invite_email(background_tasks: BackgroundTasks, user: User, invite: IssuedInvite) -> None:
    """Send the invite after the response; the task runs after the session is closed."""
    invite_email(user, invite).queue(background_tasks)


def invite_response(invite: IssuedInvite) -> InviteIssued:
    """Render an issued invite as the link an admin can forward by hand."""
    return InviteIssued(
        invite_url=mail.invite_url_for(invite.token),
        invite_expires_at=invite.expires_at,
    )
