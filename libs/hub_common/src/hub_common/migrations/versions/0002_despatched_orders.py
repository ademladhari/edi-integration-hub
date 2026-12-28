"""Every order that a despatch advice belongs to, not only the first"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "messages",
        sa.Column(
            "despatched_orders",
            postgresql.ARRAY(sa.Text()),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
    )
    # Of older messages, only the order in the header is known here.
    op.execute(
        "UPDATE messages SET despatched_orders = ARRAY[order_number]"
        " WHERE message_type = 'DESADV' AND order_number <> ''"
    )
    op.create_index(
        op.f("ix_messages_despatched_orders"),
        "messages",
        ["despatched_orders"],
        unique=False,
        postgresql_using="gin",
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_messages_despatched_orders"), table_name="messages")
    op.drop_column("messages", "despatched_orders")
