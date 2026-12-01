"""Keep an intake's authorized company and division from the moment of upload."""

from alembic import op
import sqlalchemy as sa

revision = "0003_rfq_intake_scope"
down_revision = "0002_rfq_intakes"
branch_labels = None
depends_on = None


def _sqlite_write_transaction() -> None:
    if op.get_context().dialect.name == "sqlite":
        # sqlite3's legacy transaction mode does not issue BEGIN for ALTER TABLE.
        # An empty write keeps both DDL statements and the revision change atomic.
        op.execute("UPDATE rfq_intakes SET status = status WHERE 1 = 0")


def upgrade() -> None:
    _sqlite_write_transaction()
    op.add_column("rfq_intakes", sa.Column("company", sa.Text(), nullable=True))
    op.add_column("rfq_intakes", sa.Column("division", sa.Text(), nullable=True))


def downgrade() -> None:
    # Removing live ownership would turn a scoped upload back into an unassigned intake.
    if op.get_context().as_sql:
        raise RuntimeError("RFQ 소속 정보 확인을 위해 온라인 DB 연결이 필요합니다.")
    _sqlite_write_transaction()
    if op.get_context().dialect.name == "postgresql":
        op.execute("LOCK TABLE rfq_intakes IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(sa.text(
        "SELECT COUNT(*) FROM rfq_intakes WHERE company IS NOT NULL OR division IS NOT NULL"
    )):
        raise RuntimeError("RFQ 소속 정보가 있어 이전 스키마로 되돌릴 수 없습니다.")
    op.drop_column("rfq_intakes", "division")
    op.drop_column("rfq_intakes", "company")
