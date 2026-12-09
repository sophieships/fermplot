"""Store a shared item layout for boards and reports.

Alpha needs a corpus reload through the slot rebuild. Existing editions keep their
evidence and item layouts. Downgrade restores the former board layout defaults.
"""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "board_item_layout_20261208"
down_revision = "rebuild_deletions_20261208"
branch_labels = None
depends_on = None

_PUBLICATION_IDENTITY = (
    "board_revision > 0 AND edition_number > 0 "
    "AND length(title) BETWEEN 1 AND 200 AND catalogue_epoch >= 0"
)


def _replace_board_guard(*, legacy: bool) -> None:
    old_mode = ", OLD.mode" if legacy else ""
    new_mode = ", NEW.mode" if legacy else ""
    op.execute(f"""
        CREATE OR REPLACE FUNCTION public.fermplot_guard_board() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION 'board % is archived, never deleted', OLD.id USING ERRCODE = '23514';
            END IF;
            IF ROW(NEW.id, NEW.workspace_id, NEW.template_key, NEW.template_version,
                   NEW.template_hash, NEW.template_bindings, NEW.principal_id, NEW.principal_type,
                   NEW.actor_name, NEW.credential_kind, NEW.session_id, NEW.credential_expires_at,
                   NEW.api_key_fingerprint, NEW.created_at)
               IS DISTINCT FROM
               ROW(OLD.id, OLD.workspace_id, OLD.template_key, OLD.template_version,
                   OLD.template_hash, OLD.template_bindings, OLD.principal_id, OLD.principal_type,
                   OLD.actor_name, OLD.credential_kind, OLD.session_id, OLD.credential_expires_at,
                   OLD.api_key_fingerprint, OLD.created_at) THEN
                RAISE EXCEPTION 'board identity and provenance are immutable' USING ERRCODE = '23514';
            END IF;
            IF NEW.record_revision <= OLD.record_revision THEN
                RAISE EXCEPTION 'board % revision must advance', OLD.id USING ERRCODE = '23514';
            END IF;
            IF OLD.state = 'archived' AND
               ROW(NEW.state, NEW.archived_at, NEW.title, NEW.item_count{new_mode})
               IS DISTINCT FROM
               ROW(OLD.state, OLD.archived_at, OLD.title, OLD.item_count{old_mode}) THEN
                RAISE EXCEPTION 'board % is archived', OLD.id USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END $$;
    """)


def _reset_item_layouts(layout: str) -> None:
    op.execute("ALTER TABLE board_items DISABLE TRIGGER trg_board_items_archived")
    op.execute(
        sa.text("UPDATE board_items SET layout = CAST(:layout AS jsonb)").bindparams(layout=layout)
    )
    op.execute("ALTER TABLE board_items ENABLE TRIGGER trg_board_items_archived")


def _rewrite_report_manifests(*, legacy: bool) -> None:
    from app.core.digests import ARTIFACT_V1, canonical_bytes, sha256_hex

    publications = sa.table(
        "report_publications",
        sa.column("id", sa.Uuid()),
        sa.column("manifest", JSONB()),
        sa.column("manifest_bytes", sa.Integer()),
        sa.column("manifest_hash", sa.String()),
    )
    op.execute("ALTER TABLE report_publications DISABLE TRIGGER trg_report_publications_immutable")
    connection = op.get_bind()
    for publication_id, manifest in connection.execute(
        sa.select(publications.c.id, publications.c.manifest)
    ):
        if legacy:
            manifest["mode"] = "document"
        else:
            manifest.pop("mode", None)
        encoded = canonical_bytes(manifest, ARTIFACT_V1)
        connection.execute(
            publications.update()
            .where(publications.c.id == publication_id)
            .values(
                manifest=manifest, manifest_bytes=len(encoded), manifest_hash=sha256_hex(encoded)
            )
        )
    op.execute("ALTER TABLE report_publications ENABLE TRIGGER trg_report_publications_immutable")


def _restore_document_column(table: str) -> None:
    op.add_column(
        table,
        sa.Column("mode", sa.String(10), nullable=False, server_default="document"),
    )
    op.alter_column(table, "mode", server_default=None)


def upgrade() -> None:
    """Consolidate board layouts and update the frozen manifest shape."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_constraint("chk_boards_mode", "boards", type_="check")
    op.drop_column("boards", "mode")
    _replace_board_guard(legacy=False)
    _reset_item_layouts('{"width": "full", "page_break_before": false}')

    op.drop_constraint("chk_report_publications_identity", "report_publications", type_="check")
    op.drop_column("report_publications", "mode")
    op.create_check_constraint(
        "chk_report_publications_identity", "report_publications", _PUBLICATION_IDENTITY
    )
    _rewrite_report_manifests(legacy=False)


def downgrade() -> None:
    """Restore document boards and the former item layout and manifest shape."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    _restore_document_column("boards")
    op.create_check_constraint("chk_boards_mode", "boards", "mode IN ('grid', 'document')")
    _replace_board_guard(legacy=True)
    _reset_item_layouts('{"row_span": 1, "column_span": 12}')

    _restore_document_column("report_publications")
    op.drop_constraint("chk_report_publications_identity", "report_publications", type_="check")
    op.create_check_constraint(
        "chk_report_publications_identity",
        "report_publications",
        "mode = 'document' AND " + _PUBLICATION_IDENTITY,
    )
    _rewrite_report_manifests(legacy=True)
