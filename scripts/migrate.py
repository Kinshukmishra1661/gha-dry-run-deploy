"""Apply SQL migrations to Postgres, safely.

  python scripts/migrate.py --dry-run      # show what would run, then roll everything back
  python scripts/migrate.py                # apply pending migrations

Rules it enforces:
  * migrations/NNNN_name.sql run in order, each recorded with a SHA-256 checksum
  * an already-applied file that was edited afterwards stops the run (fix forward instead)
  * all pending migrations run in ONE transaction: either all apply or none do
  * a Postgres advisory lock stops two deploys running at once
  * lock_timeout / statement_timeout stop a migration from blocking production for long
DATABASE_URL comes from the environment.
"""
import argparse
import hashlib
import os
import re
import sys
import time
from pathlib import Path

import psycopg

LOCK_ID = 7_412_001          # any constant; shared by everyone deploying this database
NAME = re.compile(r"^(\d{4})_[a-z0-9_]+\.sql$")


class MigrationError(Exception):
    pass


def load(directory: Path) -> list[tuple[str, str, str]]:
    files = sorted(p for p in directory.iterdir() if p.suffix == ".sql")
    out, seen = [], set()
    for p in files:
        m = NAME.match(p.name)
        if not m:
            raise MigrationError(f"Bad file name {p.name}: use NNNN_lowercase_name.sql")
        if m.group(1) in seen:
            raise MigrationError(f"Two migrations share number {m.group(1)}")
        seen.add(m.group(1))
        sql = p.read_text()
        out.append((p.name, sql, hashlib.sha256(sql.encode()).hexdigest()))
    return out


def plan(conn, migrations) -> list[tuple[str, str, str]]:
    conn.execute("""create table if not exists schema_migrations (
                      name text primary key, checksum text not null,
                      applied_at timestamptz not null default now())""")
    applied = dict(conn.execute("select name, checksum from schema_migrations").fetchall())
    for name, _, checksum in migrations:
        if name in applied and applied[name] != checksum:
            raise MigrationError(f"{name} was changed after it was applied. Add a new migration instead.")
    unknown = set(applied) - {m[0] for m in migrations}
    if unknown:
        raise MigrationError(f"Database has migrations this repo doesn't: {sorted(unknown)}")
    return [m for m in migrations if m[0] not in applied]


def run(db_url: str, directory: Path, dry_run: bool, lock_timeout: str = "5s",
        statement_timeout: str = "5min") -> list[str]:
    migrations = load(directory)
    with psycopg.connect(db_url, autocommit=False) as conn:
        if not conn.execute("select pg_try_advisory_xact_lock(%s)", (LOCK_ID,)).fetchone()[0]:
            raise MigrationError("Another deploy is running (advisory lock held). Try again later.")
        conn.execute(f"set local lock_timeout = '{lock_timeout}'")
        conn.execute(f"set local statement_timeout = '{statement_timeout}'")
        pending = plan(conn, migrations)
        if not pending:
            print("Nothing to apply. Database is up to date.")
            conn.rollback()
            return []
        for name, sql, checksum in pending:
            t = time.perf_counter()
            try:
                conn.execute(sql)
            except psycopg.Error as e:
                conn.rollback()
                raise MigrationError(f"{name} failed, nothing was applied: {str(e).splitlines()[0]}") from None
            conn.execute("insert into schema_migrations (name, checksum) values (%s, %s)", (name, checksum))
            print(f"{'[dry run] ' if dry_run else ''}applied {name} ({(time.perf_counter() - t) * 1000:.0f} ms)")
        if dry_run:
            conn.rollback()
            print(f"Dry run OK: {len(pending)} migration(s) would apply. Rolled back, nothing changed.")
        else:
            conn.commit()
            print(f"Applied {len(pending)} migration(s).")
        return [p[0] for p in pending]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--dir", default=str(Path(__file__).resolve().parents[1] / "migrations"))
    a = ap.parse_args(argv)
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL is not set", file=sys.stderr)
        return 2
    try:
        run(url, Path(a.dir), a.dry_run)
    except MigrationError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
