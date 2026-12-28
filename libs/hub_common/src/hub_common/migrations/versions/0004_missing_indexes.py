"""Indexes for lookups that read whole tables, found by the load test"""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "ix_interchanges_uncollected",
        "interchanges",
        ["partner_id", "sha256"],
        postgresql_where=sa.text("collected_at IS NULL"),
    )
    op.create_index(
        op.f("ix_interchanges_duplicate_of"),
        "interchanges",
        ["duplicate_of"],
        postgresql_where=sa.text("duplicate_of IS NOT NULL"),
    )
    op.create_index(
        op.f("ix_messages_partner_id_direction_created_at"),
        "messages",
        ["partner_id", "direction", "created_at"],
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_messages_partner_id_direction_created_at"), table_name="messages")
    op.drop_index(op.f("ix_interchanges_duplicate_of"), table_name="interchanges")
    op.drop_index("ix_interchanges_uncollected", table_name="interchanges")
