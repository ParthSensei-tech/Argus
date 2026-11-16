"""Per-stage record of whether a model answered at all.

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-15

`AgentRun.provider_outcome` separates "the rule engine found nothing" from "the engine could not
look", which a review reader — and the review's own coverage note — has to be able to tell apart.
0004 sweeps whatever the models declare into a database that predates them, but Alembic never
re-runs a recorded revision, so a database already stamped at 0004 when this column landed needs
its own step. Introspection-guarded, so a database that got it from 0004 or from `create_all`
is left exactly as it is.
"""
import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = sa.inspect(op.get_bind())
    if not bind.has_table("agent_runs"):
        return  # 0004 creates the table complete, including this column
    have = {c["name"] for c in bind.get_columns("agent_runs")}
    if "provider_outcome" not in have:
        op.add_column("agent_runs", sa.Column("provider_outcome", sa.String(20), nullable=False,
                                              server_default="not_asked"))


def downgrade() -> None:
    """The column carries the only record of which stages lost their model answer; dropping it
    would delete that history from reviews already adjudicated."""
