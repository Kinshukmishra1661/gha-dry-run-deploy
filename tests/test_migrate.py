"""Needs a Postgres reachable via PG* environment variables (e.g. the CI service)."""
import shutil
import sys
from pathlib import Path

import psycopg
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import migrate  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DB = "migrate_test"


@pytest.fixture()
def db_url():
    try:
        admin = psycopg.connect(dbname="postgres", autocommit=True)
    except psycopg.OperationalError:
        pytest.skip("no Postgres reachable via PG* variables")
    admin.execute(f"drop database if exists {DB}")
    admin.execute(f"create database {DB}")
    conn = psycopg.connect(dbname=DB)
    url = conn.info.dsn
    conn.close()
    yield url
    admin.execute(f"drop database if exists {DB} with (force)")
    admin.close()


@pytest.fixture()
def mdir(tmp_path):
    d = tmp_path / "migrations"
    shutil.copytree(ROOT / "migrations", d)
    return d


def tables(url):
    with psycopg.connect(url) as c:
        return {r[0] for r in c.execute("select tablename from pg_tables where schemaname = 'public'")}


def test_dry_run_changes_nothing(db_url, mdir):
    assert migrate.run(db_url, mdir, dry_run=True) == ["0001_customers.sql", "0002_orders.sql", "0003_order_status.sql"]
    assert tables(db_url) == set()


def test_apply_then_nothing_pending(db_url, mdir):
    migrate.run(db_url, mdir, dry_run=False)
    assert {"customers", "orders", "schema_migrations"} <= tables(db_url)
    assert migrate.run(db_url, mdir, dry_run=False) == []


def test_edited_migration_is_refused(db_url, mdir):
    migrate.run(db_url, mdir, dry_run=False)
    p = mdir / "0002_orders.sql"
    p.write_text(p.read_text() + "\n-- sneaky edit\n")
    with pytest.raises(migrate.MigrationError, match="changed after it was applied"):
        migrate.run(db_url, mdir, dry_run=True)


def test_failure_applies_nothing(db_url, mdir):
    (mdir / "0004_bad.sql").write_text("alter table orders add column note text;\nselect * from no_such_table;")
    with pytest.raises(migrate.MigrationError, match="0004_bad.sql failed, nothing was applied"):
        migrate.run(db_url, mdir, dry_run=False)
    assert tables(db_url) == set()          # 0001-0003 rolled back too: all or nothing


def test_concurrent_deploy_is_refused(db_url, mdir):
    with psycopg.connect(db_url) as other:
        other.execute("select pg_advisory_lock(%s)", (migrate.LOCK_ID,))
        with pytest.raises(migrate.MigrationError, match="Another deploy is running"):
            migrate.run(db_url, mdir, dry_run=False)


def test_lock_timeout_stops_blocking(db_url, mdir):
    migrate.run(db_url, mdir, dry_run=False)
    (mdir / "0004_add_note.sql").write_text("alter table orders add column note text;")
    with psycopg.connect(db_url) as app:
        app.execute("begin")
        app.execute("select * from orders")      # a long read holding a lock on orders
        with pytest.raises(migrate.MigrationError, match="lock timeout"):
            migrate.run(db_url, mdir, dry_run=False, lock_timeout="200ms")


def test_bad_file_name(tmp_path):
    (tmp_path / "add_stuff.sql").write_text("select 1")
    with pytest.raises(migrate.MigrationError, match="Bad file name"):
        migrate.load(tmp_path)
