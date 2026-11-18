"""Record new RFQ intakes and the files uploaded with them.

Revision ID: 0002_rfq_intakes
Revises: 0001_backend
"""

from alembic import op
import sqlalchemy as sa

revision = "0002_rfq_intakes"
down_revision = "0001_backend"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "rfq_intakes",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("customer", sa.String(128), nullable=True),
        sa.Column("customer_request_id", sa.String(128), nullable=True),
        sa.Column("customer_request_rev", sa.String(32), nullable=True),
        sa.Column("note", sa.Text(), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("status IN ('received')", name="ck_rfq_intakes_status"),
    )
    op.create_index("ix_rfq_intakes_created_at", "rfq_intakes", ["created_at"])
    op.create_table(
        "rfq_intake_documents",
        sa.Column("intake_id", sa.String(36), sa.ForeignKey("rfq_intakes.id"), primary_key=True),
        sa.Column("document_id", sa.String(36), sa.ForeignKey("documents.id"), primary_key=True),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("file_format", sa.String(16), nullable=False),
        sa.UniqueConstraint("intake_id", "ordinal", name="uq_rfq_intake_documents_ordinal"),
        sa.CheckConstraint("(role = 'rfq' AND ordinal = 1) OR (role = 'attachment' AND ordinal > 1)",
                           name="ck_rfq_intake_documents_role"),
    )


def downgrade() -> None:
    op.drop_table("rfq_intake_documents")
    op.drop_index("ix_rfq_intakes_created_at", table_name="rfq_intakes")
    op.drop_table("rfq_intakes")
