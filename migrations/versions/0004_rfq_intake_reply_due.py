"""Keep the customer's reply deadline with a received RFQ.

Revision ID: 0004_rfq_intake_reply_due
Revises: 0003_rfq_intake_scope
"""

from alembic import op
import sqlalchemy as sa

revision = "0004_rfq_intake_reply_due"
down_revision = "0003_rfq_intake_scope"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if op.get_context().dialect.name == "sqlite":
        # sqlite3's legacy transaction mode does not issue BEGIN for ALTER TABLE (see 0003).
        op.execute("UPDATE rfq_intakes SET status = status WHERE 1 = 0")
    op.add_column("rfq_intakes", sa.Column("reply_due_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    # The deadline is an owner's note; dropping it loses no source file or workflow state.
    if op.get_context().dialect.name == "sqlite":
        op.execute("UPDATE rfq_intakes SET status = status WHERE 1 = 0")
    op.drop_column("rfq_intakes", "reply_due_at")
