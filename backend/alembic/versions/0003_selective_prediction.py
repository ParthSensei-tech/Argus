"""Round 3 calibrated selective prediction: evaluation examples, calibration runs, per-conclusion
automated decisions with separate human-resolution columns.

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-13

Every step is introspection-guarded: databases created through Base.metadata.create_all after
the models landed already carry these tables, so the migration applies only what is missing.
"""
import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def _columns(table):
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def _indexes(table):
    return {i["name"] for i in sa.inspect(op.get_bind()).get_indexes(table)}


def _table_exists(table):
    return sa.inspect(op.get_bind()).has_table(table)


def upgrade() -> None:
    if not _table_exists("evaluation_examples"):
        op.create_table(
            "evaluation_examples",
            sa.Column("id", sa.Uuid(), nullable=False),
            sa.Column("org_id", sa.Uuid(), nullable=False),
            sa.Column("category", sa.String(40), nullable=False),
            sa.Column("text", sa.Text(), nullable=False, server_default=""),
            sa.Column("predicted_label", sa.String(20), nullable=False, server_default="VIOLATION"),
            sa.Column("gold_label", sa.String(30), nullable=False, server_default="VIOLATION"),
            sa.Column("features", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
            sa.Column("score", sa.Float(), nullable=False, server_default="0"),
            sa.Column("score_version", sa.String(40), nullable=False, server_default="argus-nonconformity-1"),
            sa.Column("source", sa.String(30), nullable=False, server_default="DEMO"),
            sa.Column("dataset_version", sa.String(40), nullable=False, server_default="1"),
            sa.Column("finding_id", sa.Uuid(), nullable=True),
            sa.Column("review_id", sa.Uuid(), nullable=True),
            sa.Column("notes", sa.Text(), nullable=False, server_default=""),
            sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("created_by", sa.Uuid(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
            sa.ForeignKeyConstraint(
                ["org_id"], ["organisations.id"], name="fk_evaluation_examples_org_id_organisations"),
            sa.ForeignKeyConstraint(
                ["finding_id"], ["review_findings.id"],
                name="fk_evaluation_examples_finding_id_review_findings"),
            sa.ForeignKeyConstraint(
                ["review_id"], ["reviews.id"], name="fk_evaluation_examples_review_id_reviews"),
            sa.ForeignKeyConstraint(
                ["created_by"], ["users.id"], name="fk_evaluation_examples_created_by_users"),
            sa.PrimaryKeyConstraint("id", name="pk_evaluation_examples"),
        )
        for col in ("org_id", "category", "source"):
            op.create_index(f"ix_evaluation_examples_{col}", "evaluation_examples", [col])

    if not _table_exists("calibration_runs"):
        op.create_table(
            "calibration_runs",
            sa.Column("id", sa.Uuid(), nullable=False),
            sa.Column("org_id", sa.Uuid(), nullable=False),
            sa.Column("category", sa.String(40), nullable=False),
            sa.Column("version", sa.String(40), nullable=False, server_default=""),
            sa.Column("method", sa.String(40), nullable=False, server_default="split_conformal_quantile"),
            sa.Column("status", sa.String(30), nullable=False, server_default="INSUFFICIENT_DATA"),
            sa.Column("alpha", sa.Float(), nullable=False, server_default="0.1"),
            sa.Column("min_samples", sa.Integer(), nullable=False, server_default="20"),
            sa.Column("threshold_margin", sa.Float(), nullable=False, server_default="0"),
            sa.Column("threshold", sa.Float(), nullable=True),
            sa.Column("score_version", sa.String(40), nullable=False, server_default="argus-nonconformity-1"),
            sa.Column("n_examples", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("n_labelled", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("n_correct", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("n_demo", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("n_real", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("dataset_version", sa.String(40), nullable=False, server_default=""),
            sa.Column("dataset_hash", sa.String(64), nullable=False, server_default=""),
            sa.Column("coverage", sa.Float(), nullable=True),
            sa.Column("selective_risk", sa.Float(), nullable=True),
            sa.Column("curve", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
            sa.Column("weights", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
            sa.Column("config", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
            sa.Column("detail", sa.Text(), nullable=False, server_default=""),
            sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("created_by", sa.Uuid(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(
                ["org_id"], ["organisations.id"], name="fk_calibration_runs_org_id_organisations"),
            sa.ForeignKeyConstraint(
                ["created_by"], ["users.id"], name="fk_calibration_runs_created_by_users"),
            sa.PrimaryKeyConstraint("id", name="pk_calibration_runs"),
        )
        for col in ("org_id", "category", "active"):
            op.create_index(f"ix_calibration_runs_{col}", "calibration_runs", [col])

    if not _table_exists("prediction_decisions"):
        op.create_table(
            "prediction_decisions",
            sa.Column("id", sa.Uuid(), nullable=False),
            sa.Column("org_id", sa.Uuid(), nullable=False),
            sa.Column("review_id", sa.Uuid(), nullable=False),
            sa.Column("finding_id", sa.Uuid(), nullable=True),
            sa.Column("category", sa.String(40), nullable=False),
            sa.Column("predicted_label", sa.String(20), nullable=False, server_default="VIOLATION"),
            sa.Column("outcome", sa.String(20), nullable=False, server_default="ABSTAINED"),
            sa.Column("calibrated", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("score", sa.Float(), nullable=False, server_default="0"),
            sa.Column("threshold", sa.Float(), nullable=True),
            sa.Column("alpha", sa.Float(), nullable=True),
            sa.Column("score_version", sa.String(40), nullable=False, server_default="argus-nonconformity-1"),
            sa.Column("gates", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
            sa.Column("reasons", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
            sa.Column("evidence", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
            sa.Column("features", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
            sa.Column("explanation", sa.Text(), nullable=False, server_default=""),
            sa.Column("calibration_run_id", sa.Uuid(), nullable=True),
            sa.Column("calibration_version", sa.String(40), nullable=False, server_default=""),
            sa.Column("state", sa.String(20), nullable=False, server_default="ACTIVE"),
            sa.Column("human_action", sa.String(30), nullable=True),
            sa.Column("human_gold_label", sa.String(30), nullable=True),
            sa.Column("human_agreement", sa.String(20), nullable=True),
            sa.Column("human_reason", sa.Text(), nullable=False, server_default=""),
            sa.Column("labelled_example_id", sa.Uuid(), nullable=True),
            sa.Column("resolved_by", sa.Uuid(), nullable=True),
            sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(
                ["org_id"], ["organisations.id"], name="fk_prediction_decisions_org_id_organisations"),
            sa.ForeignKeyConstraint(
                ["review_id"], ["reviews.id"], name="fk_prediction_decisions_review_id_reviews"),
            sa.ForeignKeyConstraint(
                ["finding_id"], ["review_findings.id"],
                name="fk_prediction_decisions_finding_id_review_findings"),
            sa.ForeignKeyConstraint(
                ["calibration_run_id"], ["calibration_runs.id"],
                name="fk_prediction_decisions_calibration_run_id_calibration_runs"),
            sa.ForeignKeyConstraint(
                ["labelled_example_id"], ["evaluation_examples.id"],
                name="fk_prediction_decisions_labelled_example_id_evaluation_examples"),
            sa.ForeignKeyConstraint(
                ["resolved_by"], ["users.id"], name="fk_prediction_decisions_resolved_by_users"),
            sa.PrimaryKeyConstraint("id", name="pk_prediction_decisions"),
        )
        for col in ("org_id", "review_id", "finding_id", "category", "outcome", "calibration_run_id"):
            op.create_index(f"ix_prediction_decisions_{col}", "prediction_decisions", [col])

    # Review-level roll-up of the selective pass. Additive and nullable: existing reviews keep
    # their meaning and simply show up as "the decision layer had not run yet".
    cols = _columns("reviews")
    if "automated_decision" not in cols:
        op.add_column("reviews", sa.Column("automated_decision", sa.String(20), nullable=True))
    if "selective_explanation" not in cols:
        op.add_column("reviews", sa.Column("selective_explanation", sa.Text(), nullable=False,
                                           server_default=""))
    if "abstention_count" not in cols:
        op.add_column("reviews", sa.Column("abstention_count", sa.Integer(), nullable=False,
                                           server_default="0"))


def downgrade() -> None:
    cols = _columns("reviews")
    for col in ("abstention_count", "selective_explanation", "automated_decision"):
        if col in cols:
            op.drop_column("reviews", col)
    for table in ("prediction_decisions", "calibration_runs", "evaluation_examples"):
        if _table_exists(table):
            op.drop_table(table)
