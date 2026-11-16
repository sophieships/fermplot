"""Pin the channel rules a source is normalised under, and record a channel ignored by rule.

``data_sources`` gains a nullable ``channel_rules_revision_id``: the approved source
profile revision whose channel rules normalisation applies. It is a same-workspace
composite foreign key, set exactly when ``source_profile_revision_id`` is, and a trigger
admits only that revision or an approved revision of the same profile whose layout part
is identical, so the interpretation never changes with the rules; a changed pin never
names a retired profile's revision. Existing profiled
sources are pinned to the revision they were read under.

``metric_mappings`` gains a nullable ``ignore_reason``, one of ``setpoint``,
``controller_output`` or ``not_wanted``, carried only by a ``profile`` mapping that names
no metric and no unit.

Only sources read under a source profile are rewritten, each to the revision it already
names, so alpha needs no corpus reload. Downgrade drops the trigger, both columns and
their checks.

Revision ID: channel_rules_20261115_01
Revises: source_file_splits_20261115_01
Create Date: 2026-11-15
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "channel_rules_20261115_01"
down_revision = "source_file_splits_20261115_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add the rules pin with its guard, and the ignore reason with its check."""
    op.add_column(
        "data_sources",
        sa.Column("channel_rules_revision_id", UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_data_sources_channel_rules_revision",
        "data_sources",
        "source_profile_revisions",
        ["channel_rules_revision_id", "workspace_id"],
        ["id", "workspace_id"],
        ondelete="RESTRICT",
    )
    op.execute(
        "UPDATE data_sources SET channel_rules_revision_id = source_profile_revision_id "
        "WHERE source_profile_revision_id IS NOT NULL"
    )
    op.create_check_constraint(
        "chk_data_sources_channel_rules_profiled",
        "data_sources",
        "(channel_rules_revision_id IS NULL) = (source_profile_revision_id IS NULL)",
    )
    op.execute(
        """
        CREATE FUNCTION public.fermplot_data_source_channel_rules_guard()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $function$
        BEGIN
            IF TG_OP = 'UPDATE'
               AND NEW.channel_rules_revision_id IS DISTINCT FROM OLD.channel_rules_revision_id
               AND EXISTS (
                   SELECT 1
                   FROM public.source_profile_revisions AS rules
                   JOIN public.source_profiles AS profile ON profile.id = rules.profile_id
                   WHERE rules.id = NEW.channel_rules_revision_id
                     AND profile.retired_at IS NOT NULL
               ) THEN
                RAISE EXCEPTION USING
                    ERRCODE = '23514',
                    CONSTRAINT = 'data_source_channel_rules_revision',
                    MESSAGE = 'a rules pin never moves to a retired profile''s revision';
            END IF;
            IF NEW.channel_rules_revision_id IS NULL
               OR NEW.channel_rules_revision_id = NEW.source_profile_revision_id
               OR EXISTS (
                   SELECT 1
                   FROM public.source_profile_revisions AS rules
                   JOIN public.source_profile_revisions AS read
                     ON read.id = NEW.source_profile_revision_id
                   WHERE rules.id = NEW.channel_rules_revision_id
                     AND rules.profile_id = read.profile_id
                     AND rules.state = 'approved'
                     AND rules.body::jsonb -> 'layout' = read.body::jsonb -> 'layout'
               ) THEN
                RETURN NEW;
            END IF;
            RAISE EXCEPTION USING
                ERRCODE = '23514',
                CONSTRAINT = 'data_source_channel_rules_revision',
                MESSAGE = 'channel rules come from an approved revision of the source''s '
                          'profile with the layout it was read under';
        END;
        $function$;

        CREATE TRIGGER trg_data_sources_channel_rules
        BEFORE INSERT OR UPDATE OF channel_rules_revision_id, source_profile_revision_id
        ON public.data_sources
        FOR EACH ROW
        EXECUTE FUNCTION public.fermplot_data_source_channel_rules_guard();
        """
    )
    op.add_column("metric_mappings", sa.Column("ignore_reason", sa.String(20), nullable=True))
    op.create_check_constraint(
        "chk_metric_mappings_ignore_reason",
        "metric_mappings",
        "ignore_reason IS NULL OR (ignore_reason IN ('setpoint', 'controller_output', "
        "'not_wanted') AND resolution_method = 'profile' AND measurement_type_id IS NULL "
        "AND unit_id IS NULL)",
    )


def downgrade() -> None:
    """Drop the ignore reason, the rules pin and its guard."""
    op.drop_constraint("chk_metric_mappings_ignore_reason", "metric_mappings", type_="check")
    op.drop_column("metric_mappings", "ignore_reason")
    op.execute("DROP TRIGGER trg_data_sources_channel_rules ON public.data_sources")
    op.execute("DROP FUNCTION public.fermplot_data_source_channel_rules_guard()")
    op.drop_constraint("chk_data_sources_channel_rules_profiled", "data_sources", type_="check")
    op.drop_constraint(
        "fk_data_sources_channel_rules_revision", "data_sources", type_="foreignkey"
    )
    op.drop_column("data_sources", "channel_rules_revision_id")
