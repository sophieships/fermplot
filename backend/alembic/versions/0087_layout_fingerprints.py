"""Store the layout signature and fingerprint of a profiled source and of a profile revision.

``data_sources`` and ``source_profile_revisions`` each gain a nullable ``layout_signature``
(JSONB: the decode facts, header cells and units row a layout read) and
``layout_fingerprint`` (``layout-v<version>:`` and the SHA-256 of the signature's
canonical JSON), set together. Ingestion sets a source's pair when it reads the source
under a layout profile; a revision's is the one its example file previews to, frozen with
the revision's other columns.

Existing rows keep both NULL: a revision from before this migration is never matched to a
file, and a source's pair is set by its next ingestion. No row is rewritten, so alpha needs
no corpus reload. Downgrade restores the revision guard and drops the columns and checks.

Revision ID: layout_fingerprints_20261115_01
Revises: channel_rules_20261115_01
Create Date: 2026-11-15
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "layout_fingerprints_20261115_01"
down_revision = "channel_rules_20261115_01"
branch_labels = None
depends_on = None

_TABLES = ("data_sources", "source_profile_revisions")
_FROZEN = (
    "id", "workspace_id", "profile_id", "revision_number", "body", "proposed_by",
    "proposed_at", "example_sha256", "example_timezone", "preview_digest",
)
_FINGERPRINTED = (*_FROZEN, "layout_signature", "layout_fingerprint")


def _row(prefix: str, columns: tuple[str, ...]) -> str:
    return ", ".join(f"{prefix}.{column}" for column in columns)


def _revision_guard(columns: tuple[str, ...]) -> str:
    return f"""
        CREATE OR REPLACE FUNCTION public.fermplot_source_profile_revision_guard()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $function$
        BEGIN
            IF TG_OP <> 'DELETE' AND EXISTS (
                SELECT 1 FROM public.source_profiles
                WHERE id = NEW.profile_id AND retired_at IS NULL
            ) THEN
                IF TG_OP = 'INSERT' AND NEW.state = 'proposed' THEN
                    RETURN NEW;
                END IF;
                IF TG_OP = 'UPDATE'
                   AND OLD.state = 'proposed'
                   AND NEW.state IN ('approved', 'rejected')
                   AND ({_row("NEW", columns)})
                       IS NOT DISTINCT FROM ({_row("OLD", columns)}) THEN
                    RETURN NEW;
                END IF;
            END IF;
            RAISE EXCEPTION USING
                ERRCODE = '23514',
                CONSTRAINT = 'source_profile_revision_immutable',
                MESSAGE = 'a source profile revision changes only by its one decision';
        END;
        $function$;
        """


def upgrade() -> None:
    """Add both columns and their check to each table, and freeze a revision's pair."""
    for table in _TABLES:
        op.add_column(table, sa.Column("layout_signature", JSONB, nullable=True))
        op.add_column(table, sa.Column("layout_fingerprint", sa.Text, nullable=True))
        op.create_check_constraint(
            f"chk_{table}_layout_fingerprint",
            table,
            "(layout_signature IS NULL) = (layout_fingerprint IS NULL) "
            "AND (layout_signature IS NULL OR jsonb_typeof(layout_signature) = 'object') "
            "AND (layout_fingerprint IS NULL "
            "OR layout_fingerprint ~ '^layout-v[0-9]+:[0-9a-f]{64}$')",
        )
    op.execute(_revision_guard(_FINGERPRINTED))


def downgrade() -> None:
    """Restore the revision guard, and drop both columns and their check from each table."""
    op.execute(_revision_guard(_FROZEN))
    for table in _TABLES:
        op.drop_constraint(f"chk_{table}_layout_fingerprint", table, type_="check")
        op.drop_column(table, "layout_fingerprint")
        op.drop_column(table, "layout_signature")
