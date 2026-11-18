"""Create backend records and immutable-run references.

Revision ID: 0001_backend
Revises: None
"""

from alembic import op
import sqlalchemy as sa

revision = "0001_backend"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "documents",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("filename", sa.String(255), nullable=False),
        sa.Column("media_type", sa.String(255), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("storage_path", sa.Text(), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("size >= 0", name="ck_documents_size"),
        sa.CheckConstraint("length(sha256) = 64", name="ck_documents_sha256"),
    )
    op.create_index("ix_documents_sha256", "documents", ["sha256"])
    op.create_table(
        "runs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("case_key", sa.String(16), nullable=False),
        sa.Column("stage", sa.String(32), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("mode", sa.String(16), nullable=False),
        sa.Column("dataset_version", sa.String(128), nullable=False),
        sa.Column("packet_sha256", sa.String(64), nullable=False),
        sa.Column("input_sha256", sa.String(64), nullable=False),
        sa.Column("config_sha256", sa.String(64), nullable=False),
        sa.Column("input_snapshot", sa.JSON(), nullable=False),
        sa.Column("config", sa.JSON(), nullable=False),
        sa.Column("previous_run_id", sa.String(36), sa.ForeignKey("runs.id"), nullable=True),
        sa.Column("result_path", sa.Text(), nullable=True),
        sa.Column("result_sha256", sa.String(64), nullable=True),
        sa.Column("error", sa.JSON(none_as_null=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("status IN ('queued', 'running', 'succeeded', 'failed')", name="ck_runs_status"),
        sa.CheckConstraint("stage IN ('intake', 'collection', 'pre_submission')", name="ck_runs_stage"),
        sa.CheckConstraint("mode = 'stub'", name="ck_runs_mode"),
        sa.CheckConstraint("previous_run_id IS NULL OR previous_run_id != id", name="ck_runs_previous"),
        sa.CheckConstraint("length(packet_sha256) = 64", name="ck_runs_packet_sha256"),
        sa.CheckConstraint("length(input_sha256) = 64", name="ck_runs_input_sha256"),
        sa.CheckConstraint("length(config_sha256) = 64", name="ck_runs_config_sha256"),
    )
    op.create_index("ix_runs_status_created_at", "runs", ["status", "created_at"])
    op.create_index("ix_runs_case_stage", "runs", ["case_key", "stage"])
    op.create_table(
        "run_documents",
        sa.Column("run_id", sa.String(36), sa.ForeignKey("runs.id"), primary_key=True),
        sa.Column("document_id", sa.String(36), sa.ForeignKey("documents.id"), primary_key=True),
        sa.Column("source_key", sa.String(512), nullable=False),
        sa.Column("source_path", sa.Text(), nullable=False),
        sa.UniqueConstraint("run_id", "source_key", name="uq_run_documents_source"),
    )
    op.create_table(
        "stage_executions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("run_id", sa.String(36), sa.ForeignKey("runs.id"), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(64), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("input_sha256", sa.String(64), nullable=True),
        sa.Column("output_path", sa.Text(), nullable=True),
        sa.Column("output_sha256", sa.String(64), nullable=True),
        sa.Column("error", sa.JSON(none_as_null=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("run_id", "ordinal", name="uq_stage_executions_ordinal"),
        sa.CheckConstraint("ordinal >= 1", name="ck_stage_executions_ordinal"),
        sa.CheckConstraint("status IN ('queued', 'running', 'succeeded', 'failed', 'skipped')", name="ck_stage_executions_status"),
    )
    op.create_index("ix_stage_executions_run_id", "stage_executions", ["run_id"])
    op.create_table(
        "review_revisions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("run_id", sa.String(36), sa.ForeignKey("runs.id"), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("content", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("run_id", "revision", name="uq_review_revisions_revision"),
        sa.CheckConstraint("revision >= 1", name="ck_review_revisions_revision"),
    )


def downgrade() -> None:
    op.drop_table("review_revisions")
    op.drop_index("ix_stage_executions_run_id", table_name="stage_executions")
    op.drop_table("stage_executions")
    op.drop_table("run_documents")
    op.drop_index("ix_runs_case_stage", table_name="runs")
    op.drop_index("ix_runs_status_created_at", table_name="runs")
    op.drop_table("runs")
    op.drop_index("ix_documents_sha256", table_name="documents")
    op.drop_table("documents")
