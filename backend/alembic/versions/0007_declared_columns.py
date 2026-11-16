"""Columns the models declare but a deployed database never received.

Revision ID: 0007
Revises: 0006
Create Date: 2026-11-15

0004 brought a database up to the models once, and Alembic never re-runs a recorded revision, so
the two columns `knowledge_sources` gained afterwards — the URL a queued web ingest still has to
fetch, and the reason a source stopped — need their own step. Introspection-guarded and derived
from the model metadata, so a database that built these tables with `create_all` is left exactly as
it is and the step can be replayed as often as it is reached.
"""
import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def _literal_default(column) -> str | None:
    """An SQL literal that lets rows already in the table satisfy a newly added NOT NULL column."""
    if column.server_default is not None:
        return str(column.server_default.arg)
    if isinstance(column.type, sa.JSON):
        return "'{}'"
    if isinstance(column.type, sa.Boolean):
        return "false"
    if isinstance(column.type, (sa.Integer, sa.Float, sa.Numeric)):
        return "0"
    if isinstance(column.type, (sa.String, sa.Text)):
        return "''"
    return None


def upgrade() -> None:
    from app.db.base import Base
    import app.models  # noqa: F401

    bind = op.get_bind()
    inspector = sa.inspect(bind)
    for table in Base.metadata.sorted_tables:
        if not inspector.has_table(table.name):
            continue  # a table built from here on arrives complete
        have = {c["name"] for c in inspector.get_columns(table.name)}
        for column in table.columns:
            if column.name in have:
                continue
            if column.nullable:
                op.add_column(table.name, sa.Column(column.name, column.type, nullable=True))
                continue
            default = _literal_default(column)
            if default is None:
                continue  # no usable empty value; test_migrations.py reports the remaining gap
            op.add_column(table.name, sa.Column(column.name, column.type, nullable=False,
                                                server_default=sa.text(default)))


def downgrade() -> None:
    """Adding only. Reversing it would delete the recorded reason a source failed to ingest."""
