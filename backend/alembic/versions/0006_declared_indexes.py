"""Indexes the models declare but a deployed database never received.

Revision ID: 0006
Revises: 0005
Create Date: 2026-11-15

The audit chain now finds its tip with an anti-join on `audit_events.prev_hash` — the row no other
row chains onto — which is only cheap with an index on that column. 0004 creates indexes for tables
it has to build, but a database already stamped at 0004 or 0005 has `audit_events` and never sees
that step again, so index parity gets its own re-runnable revision. Derived from the model
metadata, so it covers any index added later too, and it adds nothing that already exists.
"""
import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    from app.db.base import Base
    import app.models  # noqa: F401

    bind = op.get_bind()
    inspector = sa.inspect(bind)
    for table in Base.metadata.sorted_tables:
        if not inspector.has_table(table.name):
            continue  # a table that does not exist yet arrives with its indexes
        have = {i["name"] for i in inspector.get_indexes(table.name)}
        for index in table.indexes:
            if index.name in have:
                continue
            op.create_index(index.name, table.name, [c.name for c in index.columns],
                            unique=bool(index.unique))


def downgrade() -> None:
    """Nothing to remove: an index is a lookup path, not data, and dropping one only makes the
    chain append slow again."""
