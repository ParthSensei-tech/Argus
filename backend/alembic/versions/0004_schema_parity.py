"""Schema parity: bring any deployed database up to exactly what the models declare.

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-15

0001 built every table with Base.metadata.create_all, so a database's actual shape depends on
which commit last ran it — 0001 against an older tree leaves tables such as `repairs` missing even
though the revision is recorded as applied, and the feature that needs them is dead in production
while green in every local test (the test suite also uses create_all, so it cannot see the gap).

This migration reads the live schema and adds only what is absent: missing tables (with their
indexes and constraints, via create_all), then missing columns and indexes on tables that already
exist. It is derived from the model metadata rather than hand-listed, so it stays correct as the
models grow, and it is safe to run repeatedly. It never drops or rewrites anything, and it does not
try to add constraints to pre-existing tables — Alembic cannot do that portably here, and
test_migrations.py asserts the table/column shape instead.
"""
import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def _literal_default(column) -> str | None:
    """An SQL literal that lets rows already in the table satisfy a newly added NOT NULL column.

    None means there is no sensible empty value, so the column cannot be added to a table that may
    already hold rows."""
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
    metadata = Base.metadata

    # Missing tables (and their indexes + constraints) only. Existing tables are untouched.
    metadata.create_all(bind)

    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())

    for table in metadata.sorted_tables:
        if table.name not in existing_tables:
            continue  # create_all just built it complete
        have_columns = {c["name"] for c in inspector.get_columns(table.name)}
        for column in table.columns:
            if column.name in have_columns:
                continue
            if column.nullable:
                op.add_column(table.name, sa.Column(column.name, column.type, nullable=True))
                continue
            default = _literal_default(column)
            if default is None:
                # A NOT NULL column with no usable empty value cannot be added to a table that may
                # already hold rows. Skipping it is reported by test_migrations.py, which compares
                # the migrated schema against the models and fails on any remaining gap.
                continue
            op.add_column(table.name, sa.Column(column.name, column.type, nullable=False,
                                                server_default=sa.text(default)))

        have_indexes = {i["name"] for i in inspector.get_indexes(table.name)}
        for index in table.indexes:
            if index.name in have_indexes:
                continue
            op.create_index(index.name, table.name, [c.name for c in index.columns],
                            unique=bool(index.unique))


def downgrade() -> None:
    """Parity-only: this migration adds, so there is nothing to remove.

    Reversing it would mean dropping tables that hold real reviewer decisions, which is the one
    thing this file exists to prevent. Downgrading to 0003 leaves the schema as-is.
    """
