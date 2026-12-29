"""Credential hashes keep the bytes stored credential rows and issued links are bound to."""

from uuid import UUID, uuid4

import pytest

from app.auth import InvalidDelegatedCredential, load_live_credential
from app.core.tokens import TokenType, decode_token
from app.db.database import SessionLocal
from app.models.domain import DelegatedCredential, User
from app.services import delegated_credentials as credential_service
from app.services.access_requests import InvalidInviteError, _validate_invite, issue_invite
from app.services.password_reset import (
    InvalidPasswordResetError,
    _validate_password_reset,
    issue_password_reset,
)
from tests.delegated_fixtures import _mint
from tests.delegated_fixtures import delegated as delegated

pytestmark = pytest.mark.core


DELEGATED_SECRET = "fp_0123456789abcdefghijklmnopqrstuvwxyzABCDEFG"
DELEGATED_SECRET_HASH = "0e3928493b06d7f281a0cc924d5df105e917c048cffaf15c15303f98b09025a8"


@pytest.mark.integration
def test_a_delegated_credential_is_stored_and_looked_up_by_its_hash(delegated, monkeypatch):
    client, _ = delegated
    monkeypatch.setattr(credential_service, "issue_secret", lambda: DELEGATED_SECRET)

    secret, issued = _mint(client)

    assert secret == DELEGATED_SECRET
    with SessionLocal() as db:
        stored = db.get_one(DelegatedCredential, UUID(issued["credential"]["id"]))
        assert (stored.secret_hash, stored.fingerprint) == (
            DELEGATED_SECRET_HASH,
            "68c5dc22f0e87c1d",
        )
        assert load_live_credential(db, DELEGATED_SECRET).id == stored.id
        with pytest.raises(InvalidDelegatedCredential):
            load_live_credential(db, DELEGATED_SECRET[:-1] + "H")


def _account(password_hash: str | None) -> User:
    return User(
        id=uuid4(),
        email="ada@example.com",
        display_name="Ada Lovelace",
        password_hash=password_hash,
        is_active=True,
        link_generation=0,
        reset_generation=0,
    )


STORED_PASSWORD_HASH = "$argon2id$v=19$m=65536,t=3,p=4$µ"


@pytest.mark.usefixtures("jwt_session_mode")
@pytest.mark.parametrize(
    ("password_hash", "fingerprint"),
    [(STORED_PASSWORD_HASH, "d3bcb5ca9a1f368d"), (None, "e3b0c44298fc1c14")],
)
def test_a_password_reset_link_binds_the_credential_fingerprint(password_hash, fingerprint):
    user = _account(password_hash)
    claims = decode_token(issue_password_reset(user).token, TokenType.PASSWORD_RESET)
    assert claims.password_fingerprint == fingerprint
    assert _validate_password_reset(user, claims) is user
    user.password_hash = (password_hash or "") + "x"
    with pytest.raises(InvalidPasswordResetError):
        _validate_password_reset(user, claims)


@pytest.mark.usefixtures("jwt_session_mode")
@pytest.mark.parametrize(
    ("password_hash", "fingerprint"),
    [(STORED_PASSWORD_HASH, "d3bcb5ca9a1f368d"), (None, "e3b0c44298fc1c14")],
)
def test_an_invite_binds_the_credential_fingerprint(password_hash, fingerprint):
    user = _account(password_hash)
    claims = decode_token(issue_invite(user).token, TokenType.INVITE)
    assert claims.password_fingerprint == fingerprint
    assert _validate_invite(user, claims) is user
    user.password_hash = (password_hash or "") + "x"
    with pytest.raises(InvalidInviteError):
        _validate_invite(user, claims)
