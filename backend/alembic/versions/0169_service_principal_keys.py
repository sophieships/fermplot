"""Remove shared-key verifiers and stored authority shapes.

Upgrade refuses while any authority row has credential_kind = 'api_key'. Otherwise it
discards the hashes and fingerprint columns and retains the identities, roles, memberships
and supported authority records. Alpha needs no corpus reload.

Downgrade restores the authority checks, nullable fingerprints and identity constraints.
It requires a database with no integration principals because their hashes are gone.
"""

import sqlalchemy as sa
from alembic import op

revision = "service_principal_keys_20261208"
down_revision = "response_quantity_20261207"
branch_labels = None
depends_on = None

_TABLE = "service_principals"
_COLUMN = "api_key_hash"
_UNIQUE = "service_principals_api_key_hash_key"
_OLD_CHECK = "chk_service_principals_kind_key"
_CHECK = "chk_service_principals_kind"
_SYSTEM_ID = "30ab43e6-84bc-4da0-bab7-6747892b83bb"
_FINGERPRINT = "api_key_fingerprint"
_ARTIFACT_TABLES = ("artifacts", "artifact_versions", "boards", "board_items")
_AUTHORITY_TABLES = (
    *_ARTIFACT_TABLES,
    "ingestion_upload_destinations",
    "jobs",
    "report_publications",
)
_SESSION = (
    "credential_kind = 'session' AND session_id IS NOT NULL AND credential_expires_at IS NOT NULL"
)
_DEVELOPMENT = (
    "credential_kind = 'development' AND session_id IS NULL AND credential_expires_at IS NULL"
)
_DELEGATED = (
    "credential_kind = 'delegated' AND principal_type = 'user' AND session_id IS NULL "
    "AND credential_expires_at IS NOT NULL"
)
_API_KEY = (
    "credential_kind = 'api_key' AND principal_type = 'service' AND session_id IS NULL "
    "AND credential_expires_at IS NULL AND api_key_fingerprint IS NOT NULL "
    "AND api_key_fingerprint ~ '^[0-9a-f]{64}$'"
)
_SYSTEM = (
    f"principal_id = '{_SYSTEM_ID}' AND credential_kind = 'system' AND principal_type = 'service' "
    "AND kind = 'response' AND receipt_id IS NOT NULL "
    "AND session_id IS NULL AND credential_expires_at IS NULL"
)


def _lock_authority_tables() -> None:
    # Freeze authority until the preflight and constraint changes commit together.
    tables = ", ".join(sorted((*_AUTHORITY_TABLES, _TABLE)))
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(f"LOCK TABLE {tables} IN ACCESS EXCLUSIVE MODE")


def _replace_authority_checks(*, restore: bool) -> None:
    fingerprint = f" AND {_FINGERPRINT} IS NULL" if restore else ""
    session = f"({_SESSION} AND principal_type = 'user'{fingerprint})"
    development = f"({_DEVELOPMENT}{fingerprint})"
    shared_key = f" OR ({_API_KEY})" if restore else ""
    standard = f"{session}{shared_key} OR {development}"
    artifact = f"{standard} OR ({_DELEGATED}{fingerprint})"
    checks = [
        *((table, f"chk_{table}_authority", artifact) for table in _ARTIFACT_TABLES),
        ("ingestion_upload_destinations", "chk_ingestion_upload_destinations_authority", standard),
        (
            "jobs",
            "chk_jobs_authority",
            f"(principal_id <> '{_SYSTEM_ID}' AND ({standard})) OR ({_SYSTEM}{fingerprint})",
        ),
        (
            "report_publications",
            "chk_report_publications_publisher",
            f"principal_type = 'user' AND (({_SESSION}{fingerprint}) OR {development})",
        ),
    ]
    for table, name, condition in checks:
        op.drop_constraint(name, table, type_="check")
        if restore:
            op.add_column(table, sa.Column(_FINGERPRINT, sa.String(64), nullable=True))
        else:
            op.drop_column(table, _FINGERPRINT)
        op.create_check_constraint(name, table, condition)


def _replace_authority_guards(*, restore: bool) -> None:
    guards = (
        ("fermplot_guard_artifact", "\n           "),
        ("fermplot_guard_board", "\n                   "),
        ("fermplot_guard_job", " "),
    )
    for name, separator in guards:
        definition = op.get_bind().scalar(
            sa.text(f"SELECT pg_get_functiondef('public.{name}()'::regprocedure)")
        )
        for row in ("NEW", "OLD"):
            without = f"{row}.credential_expires_at,{separator}{row}.created_at"
            with_fingerprint = (
                f"{row}.credential_expires_at,{separator}{row}.{_FINGERPRINT}, {row}.created_at"
            )
            before, after = (without, with_fingerprint) if restore else (with_fingerprint, without)
            assert definition.count(before) == 1, f"Unexpected authority tuple in {name}"
            definition = definition.replace(before, after)
        op.execute(definition)


def upgrade() -> None:
    """Require supported stored authority before removing the verifiers."""
    _lock_authority_tables()
    for table in _AUTHORITY_TABLES:
        if op.get_bind().scalar(
            sa.text(f"SELECT EXISTS (SELECT FROM {table} WHERE credential_kind = 'api_key')")
        ):
            raise RuntimeError(f"Cannot upgrade 0169 while {table} contains api_key authority")
    _replace_authority_guards(restore=False)
    _replace_authority_checks(restore=False)
    op.drop_constraint(_OLD_CHECK, _TABLE, type_="check")
    op.drop_constraint(_UNIQUE, _TABLE, type_="unique")
    op.drop_column(_TABLE, _COLUMN)
    op.create_check_constraint(
        _CHECK,
        _TABLE,
        f"(id = '{_SYSTEM_ID}' AND kind = 'system') OR "
        f"(id <> '{_SYSTEM_ID}' AND kind = 'integration')",
    )


def downgrade() -> None:
    """Restore the old schema when no integration identity needs a missing hash."""
    _lock_authority_tables()
    if op.get_bind().scalar(
        sa.text("SELECT EXISTS (SELECT FROM service_principals WHERE kind = 'integration')")
    ):
        raise RuntimeError("Cannot downgrade with integration principals whose hashes are gone")
    op.drop_constraint(_CHECK, _TABLE, type_="check")
    op.add_column(_TABLE, sa.Column(_COLUMN, sa.String(64), nullable=True))
    op.create_unique_constraint(_UNIQUE, _TABLE, [_COLUMN])
    op.create_check_constraint(
        _OLD_CHECK,
        _TABLE,
        f"(id = '{_SYSTEM_ID}' AND kind = 'system' AND {_COLUMN} IS NULL) OR "
        f"(id <> '{_SYSTEM_ID}' AND kind = 'integration' AND {_COLUMN} IS NOT NULL)",
    )
    _replace_authority_checks(restore=True)
    _replace_authority_guards(restore=True)
