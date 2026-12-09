"""Credential hashes keep the bytes stored credential rows and issued links are bound to."""

from types import SimpleNamespace

import pytest

from app.core.delegated_credentials import InvalidDelegatedCredential, load_live_credential
from app.core.tokens import TokenType, decode_token
from app.services import delegated_credentials as credential_service
from app.services.access_requests import InvalidInviteError, _validate_invite, issue_invite
from app.services.password_reset import (
    InvalidPasswordResetError,
    _validate_password_reset,
    issue_password_reset,
)
from tests.identity_doubles import make_user
from tests.test_stored_digests import IDENTITY, WHEN

pytestmark = pytest.mark.core


DELEGATED_SECRET = "fp_0123456789abcdefghijklmnopqrstuvwxyzABCDEFG"
DELEGATED_SECRET_HASH = "0e3928493b06d7f281a0cc924d5df105e917c048cffaf15c15303f98b09025a8"


class _CredentialLookup:
    """Records the stored hash a delegated secret is looked up by; finds no row."""

    def query(self, *entities):
        return self

    def filter(self, condition):
        self.secret_hash = condition.right.value
        return self

    def populate_existing(self):
        return self

    def with_for_update(self, read, of):
        return self

    def first(self):
        return None


def test_a_delegated_secret_is_looked_up_by_its_stored_hash():
    lookup = _CredentialLookup()
    with pytest.raises(InvalidDelegatedCredential):
        load_live_credential(lookup, DELEGATED_SECRET)
    assert lookup.secret_hash == DELEGATED_SECRET_HASH


class _CredentialIssuance:
    """Accepts one credential insert under an empty active count."""

    def execute(self, statement, params):
        pass

    def query(self, model):
        return self

    def filter(self, *conditions):
        return self

    def count(self):
        return 0

    def add(self, row):
        self.credential = row

    def add_all(self, rows):
        list(rows)

    def flush(self):
        pass


def test_an_issued_delegated_credential_stores_its_hash_and_fingerprint(monkeypatch):
    monkeypatch.setattr(credential_service, "_lock_issuing_authority", lambda *args: None)
    monkeypatch.setattr(credential_service, "issue_secret", lambda: DELEGATED_SECRET)
    monkeypatch.setattr(credential_service, "transaction_now", lambda db: WHEN)
    monkeypatch.setattr(credential_service, "summarize", lambda db, credential: None)
    monkeypatch.setattr(credential_service, "audit_snapshot", lambda summary: {})
    monkeypatch.setattr(credential_service, "log_event", lambda db, **event: None)
    db = _CredentialIssuance()
    request = SimpleNamespace(
        name="agent",
        scopes=["runs.read"],
        role_ceiling="viewer",
        resource_mode="workspace",
        run_ids=[],
        expires_in_days=30,
    )
    credential, secret = credential_service.create_credential(
        db,
        actor=SimpleNamespace(id=IDENTITY),
        audit=None,
        workspace_id=IDENTITY,
        request=request,
    )
    assert secret == DELEGATED_SECRET
    assert (credential.secret_hash, credential.fingerprint) == (
        DELEGATED_SECRET_HASH,
        "68c5dc22f0e87c1d",
    )


STORED_PASSWORD_HASH = "$argon2id$v=19$m=65536,t=3,p=4$µ"


@pytest.mark.usefixtures("jwt_session_mode")
@pytest.mark.parametrize(
    ("password_hash", "fingerprint"),
    [(STORED_PASSWORD_HASH, "d3bcb5ca9a1f368d"), (None, "e3b0c44298fc1c14")],
)
def test_a_password_reset_link_binds_the_credential_fingerprint(password_hash, fingerprint):
    user = make_user(password_hash=password_hash)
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
    user = make_user(password_hash=password_hash)
    claims = decode_token(issue_invite(user).token, TokenType.INVITE)
    assert claims.password_fingerprint == fingerprint
    assert _validate_invite(user, claims) is user
    user.password_hash = (password_hash or "") + "x"
    with pytest.raises(InvalidInviteError):
        _validate_invite(user, claims)
