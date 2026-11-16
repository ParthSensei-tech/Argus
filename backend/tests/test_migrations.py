"""Migrations, tested as the thing production actually runs.

Every other test in this suite builds its schema with Base.metadata.create_all, which is how a
local database gets its tables — and exactly why a migration bug is invisible here. 0001 also
uses create_all, so a deployed database's shape depends on which commit last ran it: `repairs` can
be missing in production while every local test passes and the repair feature 500s on
UndefinedTable. These tests apply the migration chain to a throwaway file and compare the result
against the models, so the two can no longer disagree silently.
"""
import os
import subprocess
import sys
from pathlib import Path

import pytest
import sqlalchemy as sa

import app.models  # noqa: F401  (registers every table on Base.metadata)
from app.db.base import Base

BACKEND_DIR = Path(__file__).resolve().parents[1]


def _run_alembic(db_path, *arguments: str) -> None:
    """Apply alembic in a subprocess against one throwaway SQLite file.

    A subprocess is the only honest way: app.db.session builds its engine from settings at import
    time, so an in-process upgrade would run against the suite's own database instead.
    """
    url = f"sqlite:///{Path(db_path).as_posix()}"
    assert url.startswith("sqlite:///"), "migration tests must never point at a server database"
    result = subprocess.run(
        [sys.executable, "-m", "alembic", *arguments],
        cwd=str(BACKEND_DIR),
        env={**os.environ, "DATABASE_URL": url, "AI_DEV_MODE": "1"},
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert result.returncode == 0, f"alembic {' '.join(arguments)} failed:\n{result.stderr[-3000:]}"


def _engine(db_path):
    return sa.create_engine(f"sqlite:///{Path(db_path).as_posix()}")


def _assert_parity(engine) -> None:
    """The migrated schema and the declared models describe the same tables, columns and indexes."""
    inspector = sa.inspect(engine)
    live_tables = set(inspector.get_table_names()) - {"alembic_version"}
    assert live_tables == set(Base.metadata.tables), (
        f"tables only in the models: {sorted(set(Base.metadata.tables) - live_tables)}; "
        f"tables only in the database: {sorted(live_tables - set(Base.metadata.tables))}")
    for name, table in Base.metadata.tables.items():
        have = {c["name"] for c in inspector.get_columns(name)}
        want = {c.name for c in table.columns}
        assert have == want, f"{name}: missing {sorted(want - have)}, unexpected {sorted(have - want)}"
        # Indexes are part of the schema production runs on: the audit chain finds its tip with an
        # anti-join on prev_hash, and without that index the append is a table scan per event.
        wanted_indexes = {i.name for i in table.indexes}
        have_indexes = {i["name"] for i in inspector.get_indexes(name)}
        assert wanted_indexes <= have_indexes, f"{name}: missing {sorted(wanted_indexes - have_indexes)}"


@pytest.fixture
def fresh_db(tmp_path):
    return tmp_path / "migrated.db"


def test_upgrade_head_builds_the_whole_model_schema(fresh_db):
    _run_alembic(fresh_db, "upgrade", "head")
    engine = _engine(fresh_db)
    _assert_parity(engine)
    assert {"repairs", "prediction_decisions", "calibration_runs", "evaluation_examples",
            "assumptions", "finding_justifications"} <= set(sa.inspect(engine).get_table_names())


def test_upgrade_head_is_repeatable(fresh_db):
    """A parity migration that only works once is a migration that breaks the next deploy."""
    _run_alembic(fresh_db, "upgrade", "head")
    _run_alembic(fresh_db, "upgrade", "head")
    _assert_parity(_engine(fresh_db))
    _run_alembic(fresh_db, "current")


def test_0004_repairs_a_database_that_is_behind_its_recorded_revision(fresh_db):
    """The production case: alembic_version says 0003, but the table set came from an older 0001.

    Built deliberately incomplete — no `repairs` table and one column removed from a table that
    does exist — then stamped at 0003 so only 0004 can run.
    """
    engine = _engine(fresh_db)
    legacy_tables = [t for t in Base.metadata.sorted_tables if t.name != "repairs"]
    Base.metadata.create_all(engine, tables=legacy_tables)
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL, "
                             "CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num))")
        conn.exec_driver_sql("INSERT INTO alembic_version VALUES ('0003')")
        conn.exec_driver_sql("ALTER TABLE reviews DROP COLUMN abstention_count")

    with pytest.raises(sa.exc.OperationalError):
        with engine.connect() as conn:
            conn.exec_driver_sql("SELECT id FROM repairs")

    _run_alembic(fresh_db, "upgrade", "head")

    repaired = _engine(fresh_db)
    _assert_parity(repaired)
    assert "abstention_count" in {c["name"] for c in sa.inspect(repaired).get_columns("reviews")}


def test_0004_is_a_no_op_on_an_already_current_database(fresh_db):
    """Stamping 0003 over a complete schema must not re-add or duplicate anything."""
    engine = _engine(fresh_db)
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL, "
                             "CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num))")
        conn.exec_driver_sql("INSERT INTO alembic_version VALUES ('0003')")
    before = {c["name"] for c in sa.inspect(engine).get_columns("prediction_decisions")}

    _run_alembic(fresh_db, "upgrade", "head")

    after = {c["name"] for c in sa.inspect(_engine(fresh_db))
             .get_columns("prediction_decisions")}
    assert after == before


def test_0005_adds_provider_outcome_to_a_database_current_at_0004(fresh_db):
    """The column that landed after 0004 was already recorded as applied.

    A parity migration only runs once, so this is the shape of a real deploy: Supabase at head,
    then a model change. `agent_runs` exists and holds rows, which is why the column needs a
    server default rather than a bare add.
    """
    engine = _engine(fresh_db)
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL, "
                             "CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num))")
        conn.exec_driver_sql("INSERT INTO alembic_version VALUES ('0004')")
        conn.exec_driver_sql("INSERT INTO organisations (id, name, slug, created_at) "
                             "VALUES ('00000000000000000000000000000001', 'X', 'x', '2026-11-15')")
        conn.exec_driver_sql("ALTER TABLE agent_runs DROP COLUMN provider_outcome")

    _run_alembic(fresh_db, "upgrade", "head")

    migrated = _engine(fresh_db)
    columns = {c["name"]: c for c in sa.inspect(migrated).get_columns("agent_runs")}
    assert "provider_outcome" in columns
    _assert_parity(migrated)
    with migrated.connect() as conn:
        # Queryable by name — the shape a running review writes into.
        assert conn.exec_driver_sql("SELECT provider_outcome FROM agent_runs").fetchall() == []


def test_0006_adds_an_index_the_models_declare_after_0005(fresh_db):
    """The audit chain's tip lookup, in schema form.

    `audit_events` already exists and holds rows, and 0004 will not run again, so the index the
    model gained needs its own revision — and a database that already has it must be left alone."""
    engine = _engine(fresh_db)
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL, "
                             "CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num))")
        conn.exec_driver_sql("INSERT INTO alembic_version VALUES ('0005')")
        conn.exec_driver_sql("DROP INDEX ix_audit_events_prev_hash")

    _run_alembic(fresh_db, "upgrade", "head")

    migrated = _engine(fresh_db)
    assert "ix_audit_events_prev_hash" in {i["name"] for i in sa.inspect(migrated)
                                           .get_indexes("audit_events")}
    _assert_parity(migrated)
    _run_alembic(fresh_db, "upgrade", "head")
    _assert_parity(_engine(fresh_db))


def test_0007_adds_columns_the_models_declared_after_parity_ran(fresh_db):
    """The real Supabase shape: 0004 is recorded, then a model gains two columns.

    `knowledge_sources` exists and holds a source the reviewer already uploaded, so both columns
    have to arrive with an empty value rather than a NOT NULL add that Postgres refuses — and a
    database that already has them must be left untouched.
    """
    engine = _engine(fresh_db)
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL, "
                             "CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num))")
        conn.exec_driver_sql("INSERT INTO alembic_version VALUES ('0006')")
        conn.exec_driver_sql("INSERT INTO organisations (id, name, slug, created_at) "
                             "VALUES ('00000000000000000000000000000001', 'X', 'x', '2026-11-15')")
        conn.exec_driver_sql("ALTER TABLE knowledge_sources DROP COLUMN url")
        conn.exec_driver_sql("ALTER TABLE knowledge_sources DROP COLUMN error")
        # The row goes in after the columns are gone: the legacy shape is one the model could have
        # written before either column existed, which is the database this step has to survive.
        conn.exec_driver_sql("INSERT INTO knowledge_sources (id, org_id, title, kind, status, "
                             "submitted_by, created_at) VALUES "
                             "('00000000000000000000000000000002', "
                             "'00000000000000000000000000000001', 'Deck', 'FILE', 'PENDING', "
                             "'00000000000000000000000000000003', '2026-11-15')")

    _run_alembic(fresh_db, "upgrade", "head")

    migrated = _engine(fresh_db)
    columns = {c["name"]: c for c in sa.inspect(migrated).get_columns("knowledge_sources")}
    assert {"url", "error"} <= set(columns)
    assert columns["url"]["type"].length == 1000
    _assert_parity(migrated)
    with migrated.connect() as conn:
        # The source that was already there reads as a file with no address and no failure.
        assert conn.exec_driver_sql("SELECT url, error FROM knowledge_sources").fetchall() == [("", "")]
    _run_alembic(fresh_db, "upgrade", "head")
    _assert_parity(_engine(fresh_db))
