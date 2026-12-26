"""Messages that the hub sends, and what answers what"""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

BEFORE = "'RECEIVED', 'DUPLICATE', 'REJECTED', 'VALIDATED', 'FAILED', 'MAPPED', 'DELIVERED', 'DEAD'"
NEW = "'MATCHED', 'CREATED', 'SENT', 'ACKNOWLEDGED'"
CHECK = op.f("ck_messages_status")


def upgrade() -> None:
    op.drop_constraint(CHECK, "messages")
    op.create_check_constraint(CHECK, "messages", f"status IN ({BEFORE}, {NEW})")
    op.add_column("messages", sa.Column("answers", sa.Uuid(), nullable=True))
    op.create_foreign_key(op.f("fk_messages_answers"), "messages", "messages", ["answers"], ["id"])
    op.create_index(op.f("ix_messages_answers"), "messages", ["answers"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_messages_answers"), table_name="messages")
    op.drop_constraint(op.f("fk_messages_answers"), "messages")
    op.drop_column("messages", "answers")
    op.drop_constraint(CHECK, "messages")
    # Fails if there are outbound messages. They have no place in the older version.
    op.create_check_constraint(CHECK, "messages", f"status IN ({BEFORE})")
