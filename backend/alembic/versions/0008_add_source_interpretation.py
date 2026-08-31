"""Make content plus source interpretation the duplicate-upload identity.

Revision ID: source_interp_20260830_01
Revises: source_kind_20260830_01
Create Date: 2026-08-30

The former unique index treated every copy of the same bytes in one run as the
same source, even when the caller selected a different parser, file kind, or
timezone. The new generated fingerprint makes those scientific choices part of
identity and prevents an application writer from storing a hash that disagrees
with its declared profile.

Existing rows are marked with the legacy pandas inference policy and parser. The
old parser treated naive timestamps as UTC, so those rows must not impersonate a
new strict interpretation even when their upload metadata recorded an IANA zone.
The recorded zone is retained as declaration provenance; the legacy policy names
the behavior that was actually applied.
"""

import sqlalchemy as sa
from alembic import op

revision = "source_interp_20260830_01"
down_revision = "source_kind_20260830_01"
branch_labels = None
depends_on = None

_OLD_INDEX = "ix_data_sources_run_id_checksum"
_NEW_INDEX = "ix_data_sources_run_checksum_interpretation"
_IMMUTABLE_TRIGGER = "trg_data_source_interpretation_immutable"
_IMMUTABLE_FUNCTION = "fermplot_data_source_interpretation_immutable"
_FINGERPRINT_SQL = (
    "encode(digest("
    "source_kind || chr(31) || "
    "COALESCE(interpretation_timezone, '') || chr(31) || "
    "timestamp_policy || chr(31) || parser_version, "
    "'sha256'), 'hex')"
)


def upgrade() -> None:
    """Backfill legacy profiles, generate their hashes, and replace identity."""
    op.add_column(
        "data_sources",
        sa.Column("interpretation_timezone", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "data_sources",
        sa.Column(
            "timestamp_policy",
            sa.String(length=64),
            nullable=False,
            server_default="legacy_pandas_infer_utc_v1",
        ),
    )
    op.add_column(
        "data_sources",
        sa.Column(
            "parser_version",
            sa.String(length=64),
            nullable=False,
            server_default="fermplot_csv_legacy_v1",
        ),
    )
    op.execute(
        """
        UPDATE data_sources AS source
        SET interpretation_timezone = upload.upload_metadata->>'timezone'
        FROM uploaded_files AS upload
        WHERE source.uploaded_file_id = upload.id
          AND jsonb_typeof(upload.upload_metadata->'timezone') = 'string'
        """
    )
    op.alter_column(
        "data_sources",
        "timestamp_policy",
        server_default="strict_iso8601_v1",
    )
    op.alter_column(
        "data_sources",
        "parser_version",
        server_default="fermplot_csv_v2",
    )
    op.add_column(
        "data_sources",
        sa.Column(
            "interpretation_fingerprint",
            sa.String(length=64),
            sa.Computed(_FINGERPRINT_SQL, persisted=True),
            nullable=False,
        ),
    )
    op.drop_index(_OLD_INDEX, table_name="data_sources")
    op.create_index(
        _NEW_INDEX,
        "data_sources",
        ["run_id", "checksum", "interpretation_fingerprint"],
        unique=True,
        postgresql_where=sa.text("checksum IS NOT NULL"),
    )
    op.execute(
        f"""
        CREATE FUNCTION public.{_IMMUTABLE_FUNCTION}()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $function$
        BEGIN
            -- Let the existing kind CHECK/NOT NULL constraints own malformed
            -- values; this trigger owns changes between valid interpretations.
            IF NEW.source_kind IS NULL
               OR NEW.source_kind NOT IN ('timeseries', 'assay') THEN
                RETURN NEW;
            END IF;
            IF (NEW.source_kind,
                NEW.interpretation_timezone,
                NEW.timestamp_policy,
                NEW.parser_version)
               IS DISTINCT FROM
               (OLD.source_kind,
                OLD.interpretation_timezone,
                OLD.timestamp_policy,
                OLD.parser_version) THEN
                RAISE EXCEPTION USING
                    ERRCODE = '23514',
                    CONSTRAINT = 'data_source_interpretation_immutable',
                    MESSAGE = 'data source interpretation is immutable';
            END IF;
            RETURN NEW;
        END;
        $function$;

        CREATE TRIGGER {_IMMUTABLE_TRIGGER}
        BEFORE UPDATE ON public.data_sources
        FOR EACH ROW
        EXECUTE FUNCTION public.{_IMMUTABLE_FUNCTION}();
        """
    )


def downgrade() -> None:
    """Restore checksum-only identity for disposable migration tests."""
    op.execute(
        f"""
        DROP TRIGGER {_IMMUTABLE_TRIGGER} ON public.data_sources;
        DROP FUNCTION public.{_IMMUTABLE_FUNCTION}();
        """
    )
    op.drop_index(_NEW_INDEX, table_name="data_sources")
    op.drop_column("data_sources", "interpretation_fingerprint")
    op.drop_column("data_sources", "parser_version")
    op.drop_column("data_sources", "timestamp_policy")
    op.drop_column("data_sources", "interpretation_timezone")
    op.create_index(
        _OLD_INDEX,
        "data_sources",
        ["run_id", "checksum"],
        unique=True,
        postgresql_where=sa.text("checksum IS NOT NULL"),
    )
