"""Add remap_metric curation action support.

Revision ID: b7c2d1e9a4f6
Revises: e2b7c9a1d4f0
Create Date: 2026-05-10 00:00:00.000000
"""

from alembic import op


revision = "b7c2d1e9a4f6"
down_revision = "e2b7c9a1d4f0"
branch_labels = None
depends_on = None


OLD_ACTION_TYPE_CHECK = (
    "action_type IN ("
    "'mark_invalid',"
    "'mark_suspect',"
    "'restore_quality',"
    "'add_deviation_note',"
    "'edit_value',"
    "'reverse_action'"
    ")"
)
NEW_ACTION_TYPE_CHECK = (
    "action_type IN ("
    "'mark_invalid',"
    "'mark_suspect',"
    "'restore_quality',"
    "'add_deviation_note',"
    "'edit_value',"
    "'remap_metric',"
    "'reverse_action'"
    ")"
)
OLD_STATUS_CHECK = "status IN ('applied','reversed')"
NEW_STATUS_CHECK = "status IN ('applied','reversed','failed')"


def upgrade() -> None:
    """Allow remap_metric actions and failed curation action records."""
    op.drop_constraint(
        "chk_curation_actions_action_type",
        "curation_actions",
        type_="check",
    )
    op.create_check_constraint(
        "chk_curation_actions_action_type",
        "curation_actions",
        NEW_ACTION_TYPE_CHECK,
    )
    op.drop_constraint(
        "chk_curation_actions_status",
        "curation_actions",
        type_="check",
    )
    op.create_check_constraint(
        "chk_curation_actions_status",
        "curation_actions",
        NEW_STATUS_CHECK,
    )


def downgrade() -> None:
    """Restore the prior curation action check constraints."""
    op.drop_constraint(
        "chk_curation_actions_status",
        "curation_actions",
        type_="check",
    )
    op.create_check_constraint(
        "chk_curation_actions_status",
        "curation_actions",
        OLD_STATUS_CHECK,
    )
    op.drop_constraint(
        "chk_curation_actions_action_type",
        "curation_actions",
        type_="check",
    )
    op.create_check_constraint(
        "chk_curation_actions_action_type",
        "curation_actions",
        OLD_ACTION_TYPE_CHECK,
    )
