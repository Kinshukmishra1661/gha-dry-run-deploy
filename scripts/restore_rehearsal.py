"""Prove a backup can be restored, not just that it exists.

Restores the dump into a fresh scratch database, then checks:
  * the file's SHA-256 matches what backup.sh recorded
  * every table in the source exists in the restore
  * row counts match the source (with a tolerance for a live database that kept
    taking writes after the dump; 0 for an idle one)
  * schema_migrations came back
The scratch database is dropped afterwards.

  DATABASE_URL=<source> ADMIN_URL=<server for the scratch db> \
    python scripts/restore_rehearsal.py backups/backup-....dump [--tolerance 0.02]
"""
import argparse
import hashlib
import os
import subprocess
import sys
import time
from pathlib import Path

import psycopg


def counts(url: str) -> dict[str, int]:
    with psycopg.connect(url) as c:
        names = [r[0] for r in c.execute(
            "select table_name from information_schema.tables "
            "where table_schema = 'public' and table_type = 'BASE TABLE' order by 1")]
        return {n: c.execute(psycopg.sql.SQL("select count(*) from {}").format(psycopg.sql.Identifier(n))).fetchone()[0]
                for n in names}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("dump")
    ap.add_argument("--tolerance", type=float, default=0.0,
                    help="allowed shortfall per table, e.g. 0.02 = 2%% (live source)")
    a = ap.parse_args(argv)
    source, admin = os.environ["DATABASE_URL"], os.environ["ADMIN_URL"]
    dump = Path(a.dump)

    expected = Path(str(dump) + ".sha256").read_text().split()[0]
    if hashlib.sha256(dump.read_bytes()).hexdigest() != expected:
        print("FAILED: checksum mismatch, the backup file is damaged")
        return 1

    scratch = f"restore_check_{int(time.time())}"
    with psycopg.connect(admin, autocommit=True) as c:
        c.execute(f"create database {scratch}")
    scratch_url = psycopg.conninfo.make_conninfo(admin, dbname=scratch)
    try:
        subprocess.run(["pg_restore", "--no-owner", "--no-privileges", "--exit-on-error",
                        f"--dbname={scratch_url}", str(dump)], check=True)
        src, dst = counts(source), counts(scratch_url)
        problems = [f"missing table {t}" for t in src if t not in dst]
        for t, n in src.items():
            if t in dst and not (n * (1 - a.tolerance) <= dst[t] <= n):
                problems.append(f"{t}: source {n}, restored {dst[t]}")
        for t in sorted(src):
            print(f"  {t:<24} source {src[t]:>10}  restored {dst.get(t, '-'):>10}")
        if "schema_migrations" not in dst:
            problems.append("schema_migrations missing")
        if problems:
            print("RESTORE CHECK FAILED:\n  " + "\n  ".join(problems))
            return 1
        print(f"Restore check passed: {len(dst)} tables restored and verified.")
        return 0
    finally:
        with psycopg.connect(admin, autocommit=True) as c:
            c.execute(f"drop database if exists {scratch} with (force)")


if __name__ == "__main__":
    sys.exit(main())
