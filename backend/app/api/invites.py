"""Invite delivery shared by every route that issues one."""

from __future__ import annotations

from fastapi import BackgroundTasks

from app.core import mail
from app.models.core import TargetType
from app.models.domain import User
from app.schemas.access_requests import InviteIssued
from app.services.access_requests import IssuedInvite


def queue_invite_email(background_tasks: BackgroundTasks, user: User, invite: IssuedInvite) -> None:
    """Send the invite after the response, so a slow mail hop never holds it.

    Only plain values are captured: the task runs after the session is closed.
    """
    subject, text = mail.invite_message(
        display_name=user.display_name,
        invite_url=mail.invite_url_for(invite.token),
        expires_at=invite.expires_at,
    )
    background_tasks.add_task(
        mail.send_email,
        to=user.email,
        subject=subject,
        text=text,
        target_type=TargetType.USER,
        target_id=str(user.id),
    )


def invite_response(invite: IssuedInvite) -> InviteIssued:
    """Render an issued invite as the link an admin can forward by hand."""
    return InviteIssued(
        invite_url=mail.invite_url_for(invite.token),
        invite_expires_at=invite.expires_at,
    )
