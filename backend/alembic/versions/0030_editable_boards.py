"""Add editable boards, their placed artifact items and their narrative citation pins.

Revision ID: boards_20260906_01
Revises: artifact_graph_20260906_01
Create Date: 2026-09-06

Three additive tables plus the new ``board`` audit target type. Nothing existing is
altered and no row is seeded; the only touched pre-existing object is the ``audit_logs``
target-type check, replaced exactly the way 0016/0023/0024/0029 replace it.

A board holds arrangement, not evidence. Its items name artifacts through composite
foreign keys that carry the kind and, when pinned, the artifact's own version, so an
item can never show a materialization belonging to another artifact or definition.
Every reference into the artifact graph is ``ON DELETE RESTRICT``, so removing an item
from a board cannot remove the artifact, its versions or its dependency edges. There is
no board reference column on an item, so a board cannot contain another board.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "boards_20260906_01"
down_revision = "artifact_graph_20260906_01"
branch_labels = None
depends_on = None

_UUID = UUID(as_uuid=True)
_TIME = sa.TIMESTAMP(timezone=True)

PREVIOUS_TARGET_TYPES = (
    "access_request",
    "artifact",
    "artifact_request",
    "assay_result",
    "curation_action",
    "data_source",
    "derived_metric",
    "experiment",
    "ingestion_job",
    "measurement",
    "metric",
    "metric_quality_rules",
    "metric_mapping",
    "pilot_catalogue_plan",
    "process_phase",
    "response_job",
    "retained_storage",
    "run",
    "run_event",
    "sample",
    "upload",
    "user",
)
TARGET_TYPES = tuple(sorted(PREVIOUS_TARGET_TYPES + ("board",)))

ITEM_LIMIT = 24
LAYOUT_BYTES = 4 * 1024
BINDINGS_BYTES = 16 * 1024

_AUTHORITY_CHECK = (
    "(credential_kind = 'session' AND principal_type = 'user' AND session_id IS NOT NULL "
    "AND credential_expires_at IS NOT NULL AND api_key_fingerprint IS NULL) OR "
    "(credential_kind = 'api_key' AND principal_type = 'service' AND session_id IS NULL "
    "AND credential_expires_at IS NULL AND api_key_fingerprint IS NOT NULL "
    "AND api_key_fingerprint ~ '^[0-9a-f]{64}$') OR "
    "(credential_kind = 'development' AND session_id IS NULL "
    "AND credential_expires_at IS NULL AND api_key_fingerprint IS NULL) OR "
    # An agent acting under a human's delegation attributes the board to that human
    # and carries the delegation's own expiry, with no session and no api key.
    "(credential_kind = 'delegated' AND principal_type = 'user' AND session_id IS NULL "
    "AND credential_expires_at IS NOT NULL AND api_key_fingerprint IS NULL)"
)
_TEMPLATE_PROVENANCE = (
    "num_nulls(template_key, template_version, template_hash) IN (0, 3) "
    "AND (template_hash IS NULL OR template_hash ~ '^[0-9a-f]{64}$') "
    "AND (template_version IS NULL OR template_version > 0)"
)

_BOARD_GUARD = """
CREATE FUNCTION public.fermplot_guard_board() RETURNS trigger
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
    IF OLD.state = 'archived' AND ROW(NEW.state, NEW.archived_at, NEW.title, NEW.mode,
                                      NEW.item_count)
       IS DISTINCT FROM ROW(OLD.state, OLD.archived_at, OLD.title, OLD.mode, OLD.item_count) THEN
        RAISE EXCEPTION 'board % is archived', OLD.id USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER trg_boards_guard BEFORE UPDATE OR DELETE
ON boards FOR EACH ROW EXECUTE FUNCTION fermplot_guard_board();
"""

_ITEM_GUARD = """
CREATE FUNCTION public.fermplot_guard_board_item() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF ROW(NEW.id, NEW.board_id, NEW.workspace_id, NEW.item_key, NEW.artifact_id, NEW.kind,
           NEW.template_key, NEW.template_version, NEW.template_hash, NEW.template_slot,
           NEW.created_at)
       IS DISTINCT FROM
       ROW(OLD.id, OLD.board_id, OLD.workspace_id, OLD.item_key, OLD.artifact_id, OLD.kind,
           OLD.template_key, OLD.template_version, OLD.template_hash, OLD.template_slot,
           OLD.created_at) THEN
        RAISE EXCEPTION 'board item identity, artifact and provenance are immutable'
            USING ERRCODE = '23514';
    END IF;
    IF OLD.origin <> NEW.origin AND NOT (OLD.origin = 'template' AND NEW.origin = 'detached') THEN
        RAISE EXCEPTION 'a board item is only ever detached from its template'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER trg_board_items_guard BEFORE UPDATE
ON board_items FOR EACH ROW EXECUTE FUNCTION fermplot_guard_board_item();
"""

_CITATION_PIN_GUARD = """
CREATE FUNCTION public.fermplot_guard_board_citation_pin() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE frozen character varying(64);
BEGIN
    SELECT payload_hash INTO STRICT frozen FROM public.artifact_materializations
        WHERE id = NEW.cited_materialization_id;
    IF frozen <> NEW.cited_payload_hash THEN
        RAISE EXCEPTION 'board citation % does not carry the digest of the evidence it pins',
            NEW.id USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER trg_board_citations_pin BEFORE INSERT
ON board_citations FOR EACH ROW EXECUTE FUNCTION fermplot_guard_board_citation_pin();
"""

_ITEM_COUNT_GUARD = """
CREATE FUNCTION public.fermplot_guard_board_item_count() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE board uuid; declared integer; placed integer;
BEGIN
    IF TG_TABLE_NAME = 'boards' THEN
        board := NEW.id;
    ELSIF TG_OP = 'DELETE' THEN
        board := OLD.board_id;
    ELSE
        board := NEW.board_id;
    END IF;
    SELECT item_count INTO STRICT declared FROM public.boards WHERE id = board;
    SELECT count(*) INTO placed FROM public.board_items WHERE board_id = board;
    IF placed <> declared THEN
        RAISE EXCEPTION 'board % declares % items and holds %', board, declared, placed
            USING ERRCODE = '23514';
    END IF;
    RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER trg_board_items_count AFTER INSERT OR DELETE
ON board_items DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
EXECUTE FUNCTION fermplot_guard_board_item_count();
CREATE CONSTRAINT TRIGGER trg_boards_item_count AFTER INSERT OR UPDATE OF item_count
ON boards DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
EXECUTE FUNCTION fermplot_guard_board_item_count();
"""

_CITATION_GUARD = """
CREATE FUNCTION public.fermplot_guard_board_citation() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'a citation pin is replaced by an explicit rebind, never edited'
        USING ERRCODE = '23514';
END $$;
CREATE TRIGGER trg_board_citations_guard BEFORE UPDATE
ON board_citations FOR EACH ROW EXECUTE FUNCTION fermplot_guard_board_citation();
"""


def _replace_audit_target_types(values: tuple[str, ...]) -> None:
    members = ", ".join(f"('{value}'::character varying)::text" for value in values)
    op.execute("ALTER TABLE audit_logs DROP CONSTRAINT audit_logs_target_type_check")
    op.execute(
        "ALTER TABLE audit_logs ADD CONSTRAINT audit_logs_target_type_check"
        f" CHECK ((target_type)::text = ANY (ARRAY[{members}]))"
    )


def _authority_columns() -> list[sa.Column]:
    return [
        sa.Column("principal_id", _UUID, nullable=False),
        sa.Column("principal_type", sa.String(10), nullable=False),
        sa.Column("actor_name", sa.String(255), nullable=False),
        sa.Column("credential_kind", sa.String(12), nullable=False),
        sa.Column("session_id", _UUID, nullable=True),
        sa.Column("credential_expires_at", _TIME, nullable=True),
        sa.Column("api_key_fingerprint", sa.String(64), nullable=True),
    ]


def _create_boards() -> None:
    op.create_table(
        "boards",
        sa.Column("id", _UUID, primary_key=True, server_default=sa.text("uuid_generate_v4()")),
        sa.Column(
            "workspace_id",
            _UUID,
            sa.ForeignKey("workspaces.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("mode", sa.String(10), nullable=False),
        sa.Column("state", sa.String(10), nullable=False, server_default=sa.text("'active'")),
        sa.Column("record_revision", sa.BigInteger, nullable=False, server_default=sa.text("1")),
        sa.Column("item_count", sa.Integer, nullable=False, server_default=sa.text("0")),
        sa.Column("template_key", sa.String(64), nullable=True),
        sa.Column("template_version", sa.Integer, nullable=True),
        sa.Column("template_hash", sa.String(64), nullable=True),
        sa.Column("template_bindings", JSONB, nullable=True),
        *_authority_columns(),
        sa.Column(
            "created_at", _TIME, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.Column("archived_at", _TIME, nullable=True),
        sa.UniqueConstraint("id", "workspace_id", name="uq_boards_id_workspace"),
        sa.CheckConstraint("mode IN ('grid','document')", name="chk_boards_mode"),
        sa.CheckConstraint(
            "state IN ('active','archived') AND (state = 'archived') = (archived_at IS NOT NULL)",
            name="chk_boards_state",
        ),
        sa.CheckConstraint(
            f"record_revision > 0 AND item_count BETWEEN 0 AND {ITEM_LIMIT}",
            name="chk_boards_counters",
        ),
        sa.CheckConstraint("length(title) BETWEEN 1 AND 200", name="chk_boards_title"),
        sa.CheckConstraint(
            _TEMPLATE_PROVENANCE
            + " AND (template_key IS NULL) = (template_bindings IS NULL) "
            "AND (template_bindings IS NULL OR (jsonb_typeof(template_bindings) = 'object' "
            f"AND octet_length(template_bindings::text) <= {BINDINGS_BYTES}))",
            name="chk_boards_template",
        ),
        sa.CheckConstraint("principal_type IN ('user','service')", name="chk_boards_principal"),
        sa.CheckConstraint(_AUTHORITY_CHECK, name="chk_boards_authority"),
    )
    op.create_index(
        "idx_boards_workspace_active",
        "boards",
        ["workspace_id", "created_at", "id"],
        postgresql_where=sa.text("state = 'active'"),
    )
    op.execute(_BOARD_GUARD)


def _create_items() -> None:
    op.create_table(
        "board_items",
        sa.Column("id", _UUID, primary_key=True, server_default=sa.text("uuid_generate_v4()")),
        sa.Column("board_id", _UUID, nullable=False),
        sa.Column(
            "workspace_id",
            _UUID,
            sa.ForeignKey("workspaces.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("item_key", sa.String(64), nullable=False),
        sa.Column("position", sa.Integer, nullable=False),
        sa.Column("artifact_id", _UUID, nullable=False),
        sa.Column("kind", sa.String(24), nullable=False),
        sa.Column("binding", sa.String(8), nullable=False),
        sa.Column("pinned_version_id", _UUID, nullable=True),
        sa.Column("pinned_materialization_id", _UUID, nullable=True),
        sa.Column("caption", sa.String(500), nullable=True),
        sa.Column("layout", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("origin", sa.String(10), nullable=False),
        sa.Column("template_key", sa.String(64), nullable=True),
        sa.Column("template_version", sa.Integer, nullable=True),
        sa.Column("template_hash", sa.String(64), nullable=True),
        sa.Column("template_slot", sa.String(64), nullable=True),
        *_authority_columns(),
        sa.Column(
            "created_at", _TIME, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.UniqueConstraint("board_id", "item_key", name="uq_board_items_key"),
        sa.UniqueConstraint(
            "board_id",
            "position",
            name="uq_board_items_position",
            deferrable=True,
            initially="DEFERRED",
        ),
        sa.UniqueConstraint(
            "board_id", "item_key", "artifact_id", name="uq_board_items_key_artifact"
        ),
        sa.UniqueConstraint(
            "id", "board_id", "workspace_id", "kind", name="uq_board_items_id_parent_kind"
        ),
        sa.CheckConstraint(
            "item_key ~ '^[a-z0-9][a-z0-9_-]{0,63}$' "
            f"AND position BETWEEN 1 AND {ITEM_LIMIT} "
            "AND (caption IS NULL OR length(caption) BETWEEN 1 AND 500)",
            name="chk_board_items_identity",
        ),
        sa.CheckConstraint(
            "binding IN ('current','pinned') "
            "AND (binding = 'pinned') = (pinned_materialization_id IS NOT NULL) "
            "AND (pinned_materialization_id IS NULL) = (pinned_version_id IS NULL)",
            name="chk_board_items_binding",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(layout) = 'object' "
            f"AND octet_length(layout::text) <= {LAYOUT_BYTES}",
            name="chk_board_items_layout",
        ),
        sa.CheckConstraint(
            "origin IN ('manual','template','detached') "
            "AND (origin = 'manual') = (template_key IS NULL) "
            f"AND {_TEMPLATE_PROVENANCE} "
            "AND (template_key IS NULL) = (template_slot IS NULL)",
            name="chk_board_items_origin",
        ),
        sa.CheckConstraint(
            "principal_type IN ('user','service')", name="chk_board_items_principal"
        ),
        sa.CheckConstraint(_AUTHORITY_CHECK, name="chk_board_items_authority"),
        sa.ForeignKeyConstraint(
            ["board_id", "workspace_id"],
            ["boards.id", "boards.workspace_id"],
            name="board_items_board_fkey",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["artifact_id", "workspace_id", "kind"],
            ["artifacts.id", "artifacts.workspace_id", "artifacts.kind"],
            name="board_items_artifact_fkey",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["pinned_materialization_id", "pinned_version_id", "artifact_id", "workspace_id"],
            [
                "artifact_materializations.id",
                "artifact_materializations.version_id",
                "artifact_materializations.artifact_id",
                "artifact_materializations.workspace_id",
            ],
            name="board_items_pinned_fkey",
            ondelete="RESTRICT",
        ),
    )
    op.create_index("idx_board_items_board_position", "board_items", ["board_id", "position"])
    op.execute(_ITEM_GUARD)


def _create_citations() -> None:
    op.create_table(
        "board_citations",
        sa.Column("id", _UUID, primary_key=True, server_default=sa.text("uuid_generate_v4()")),
        sa.Column("board_id", _UUID, nullable=False),
        sa.Column(
            "workspace_id",
            _UUID,
            sa.ForeignKey("workspaces.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("item_id", _UUID, nullable=False),
        sa.Column("narrative_kind", sa.String(24), nullable=False),
        sa.Column("ordinal", sa.SmallInteger, nullable=False),
        sa.Column("evidence_item_key", sa.String(64), nullable=False),
        sa.Column("cited_artifact_id", _UUID, nullable=False),
        sa.Column("cited_version_id", _UUID, nullable=False),
        sa.Column("cited_materialization_id", _UUID, nullable=False),
        sa.Column("cited_payload_hash", sa.String(64), nullable=False),
        sa.Column(
            "created_at", _TIME, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.UniqueConstraint("item_id", "ordinal", name="uq_board_citations_ordinal"),
        sa.CheckConstraint(
            "narrative_kind = 'markdown:v1' AND ordinal BETWEEN 0 AND 255 "
            "AND cited_payload_hash ~ '^[0-9a-f]{64}$'",
            name="chk_board_citations_identity",
        ),
        sa.ForeignKeyConstraint(
            ["item_id", "board_id", "workspace_id", "narrative_kind"],
            [
                "board_items.id",
                "board_items.board_id",
                "board_items.workspace_id",
                "board_items.kind",
            ],
            name="board_citations_item_fkey",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["board_id", "evidence_item_key", "cited_artifact_id"],
            ["board_items.board_id", "board_items.item_key", "board_items.artifact_id"],
            name="board_citations_evidence_fkey",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["cited_materialization_id", "cited_version_id", "cited_artifact_id", "workspace_id"],
            [
                "artifact_materializations.id",
                "artifact_materializations.version_id",
                "artifact_materializations.artifact_id",
                "artifact_materializations.workspace_id",
            ],
            name="board_citations_evidence_pin_fkey",
            ondelete="RESTRICT",
        ),
    )
    op.execute(_CITATION_GUARD)
    op.execute(_CITATION_PIN_GUARD)
    op.execute(_ITEM_COUNT_GUARD)


def upgrade() -> None:
    """Create the board graph and admit its audit target type."""
    _replace_audit_target_types(TARGET_TYPES)
    _create_boards()
    _create_items()
    _create_citations()


def downgrade() -> None:
    """Refuse upfront while board history exists, then drop the board graph.

    Dropping the tables would discard every arrangement and citation pin a review was
    written from, and the audit target types cannot be narrowed while a ``board`` audit
    row names one. Both are refused before a single object is dropped rather than
    discovered part way through.
    """
    retained = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT (SELECT count(*) FROM boards)"
                " + (SELECT count(*) FROM audit_logs WHERE target_type = 'board')"
            )
        )
        .scalar_one()
    )
    if retained:
        raise RuntimeError(
            "Boards and their audit history are retained;"
            " restore a verified backup instead of downgrading"
        )
    op.execute("DROP TRIGGER trg_board_items_count ON board_items")
    op.execute("DROP TRIGGER trg_boards_item_count ON boards")
    op.execute("DROP FUNCTION public.fermplot_guard_board_item_count()")
    for trigger, table, function in (
        ("trg_board_citations_pin", "board_citations", "fermplot_guard_board_citation_pin"),
        ("trg_board_citations_guard", "board_citations", "fermplot_guard_board_citation"),
        ("trg_board_items_guard", "board_items", "fermplot_guard_board_item"),
        ("trg_boards_guard", "boards", "fermplot_guard_board"),
    ):
        op.execute(f"DROP TRIGGER {trigger} ON {table}")
        op.execute(f"DROP FUNCTION public.{function}()")
    op.drop_table("board_citations")
    op.drop_table("board_items")
    op.drop_table("boards")
    _replace_audit_target_types(PREVIOUS_TARGET_TYPES)
