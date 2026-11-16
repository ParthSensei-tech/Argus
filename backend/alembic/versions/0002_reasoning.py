"""Round 3 reasoning engine: assumptions, finding justifications, finding state, rule priority/scope/exceptions.

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-12

0001 builds tables via create_all of live models, so databases created after the
reasoning models landed already contain these columns/tables; every step here is
guarded to apply only what is missing.
"""
import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def _columns(table):
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def _indexes(table):
    return {i["name"] for i in sa.inspect(op.get_bind()).get_indexes(table)}


def _table_exists(table):
    return sa.inspect(op.get_bind()).has_table(table)


def upgrade() -> None:
    cols = _columns("review_findings")
    if "state" not in cols:
        op.add_column("review_findings", sa.Column("state", sa.String(20), nullable=False, server_default="ACTIVE"))
    if "superseded_by" not in cols:
        op.add_column("review_findings", sa.Column("superseded_by", sa.Uuid(), nullable=True))
    if "retraction_reason" not in cols:
        op.add_column("review_findings", sa.Column("retraction_reason", sa.Text(), nullable=True))
    if "ix_review_findings_state" not in _indexes("review_findings"):
        op.create_index("ix_review_findings_state", "review_findings", ["state"])

    for table in ("knowledge_items", "knowledge_versions"):
        cols = _columns(table)
        if "priority" not in cols:
            op.add_column(table, sa.Column("priority", sa.Integer(), nullable=False, server_default="0"))
        if "scope" not in cols:
            op.add_column(table, sa.Column("scope", sa.JSON(), nullable=False, server_default=sa.text("'{}'")))
        if "exceptions" not in cols:
            op.add_column(table, sa.Column("exceptions", sa.JSON(), nullable=False, server_default=sa.text("'[]'")))

    if not _table_exists("assumptions"):
        op.create_table(
            "assumptions",
            sa.Column("id", sa.Uuid(), nullable=False),
            sa.Column("org_id", sa.Uuid(), nullable=False),
            sa.Column("review_id", sa.Uuid(), nullable=True),
            sa.Column("kind", sa.String(40), nullable=False),
            sa.Column("statement", sa.Text(), nullable=False),
            sa.Column("status", sa.String(20), nullable=False, server_default="ACTIVE"),
            sa.Column("basis", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("withdrawn_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("withdrawn_by", sa.Uuid(), nullable=True),
            sa.Column("withdrawal_reason", sa.Text(), nullable=True),
            sa.ForeignKeyConstraint(["org_id"], ["organisations.id"], name="fk_assumptions_org_id_organisations"),
            sa.ForeignKeyConstraint(["review_id"], ["reviews.id"], name="fk_assumptions_review_id_reviews"),
            sa.ForeignKeyConstraint(["withdrawn_by"], ["users.id"], name="fk_assumptions_withdrawn_by_users"),
            sa.PrimaryKeyConstraint("id", name="pk_assumptions"),
        )
        op.create_index("ix_assumptions_org_id", "assumptions", ["org_id"])
        op.create_index("ix_assumptions_review_id", "assumptions", ["review_id"])
        op.create_index("ix_assumptions_status", "assumptions", ["status"])

    if not _table_exists("finding_justifications"):
        op.create_table(
            "finding_justifications",
            sa.Column("id", sa.Uuid(), nullable=False),
            sa.Column("org_id", sa.Uuid(), nullable=False),
            sa.Column("finding_id", sa.Uuid(), nullable=False),
            sa.Column("review_id", sa.Uuid(), nullable=False),
            sa.Column("justification", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
            sa.Column("defeated_by", sa.JSON(), nullable=True),
            sa.Column("override_note", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(
                ["org_id"], ["organisations.id"], name="fk_finding_justifications_org_id_organisations"
            ),
            sa.ForeignKeyConstraint(
                ["finding_id"], ["review_findings.id"],
                name="fk_finding_justifications_finding_id_review_findings",
            ),
            sa.ForeignKeyConstraint(
                ["review_id"], ["reviews.id"], name="fk_finding_justifications_review_id_reviews"
            ),
            sa.PrimaryKeyConstraint("id", name="pk_finding_justifications"),
        )
        op.create_index("ix_finding_justifications_org_id", "finding_justifications", ["org_id"])
        op.create_index("ix_finding_justifications_finding_id", "finding_justifications", ["finding_id"])
        op.create_index("ix_finding_justifications_review_id", "finding_justifications", ["review_id"])


def downgrade() -> None:
    if _table_exists("finding_justifications"):
        op.drop_table("finding_justifications")
    if _table_exists("assumptions"):
        op.drop_table("assumptions")
    for table in ("knowledge_items", "knowledge_versions"):
        cols = _columns(table)
        for col in ("exceptions", "scope", "priority"):
            if col in cols:
                op.drop_column(table, col)
    cols = _columns("review_findings")
    if "ix_review_findings_state" in _indexes("review_findings"):
        op.drop_index("ix_review_findings_state", table_name="review_findings")
    for col in ("retraction_reason", "superseded_by", "state"):
        if col in cols:
            op.drop_column("review_findings", col)
