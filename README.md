# gha-dry-run-deploy

A GitHub Actions setup for deploying Postgres schema changes without surprises:

**dry run → approval → backup → apply → smoke test**, plus a **weekly restore rehearsal** that proves the backups actually work.

It's written for plain Postgres (RDS, Cloud SQL, Supabase, self-hosted). The same pattern works for any deploy that can be rehearsed.

## The flow

```
Actions → deploy → Run workflow (environment: production, dry_run_only: false)

plan    ── migrate.py --dry-run ──▶ "would apply 0004_add_index.sql (12 ms)" ──▶ shown in the run summary
  │
deploy  ── waits for a required reviewer (GitHub Environment protection)
  │       ── backup.sh  (pg_dump, checksum, verified readable, kept as a run artifact)
  │       ── migrate.py (all pending migrations in ONE transaction)
  └──────  smoke.sh   (the app's critical queries still work)
```

## What `scripts/migrate.py` guarantees

| Guarantee | How |
|---|---|
| A dry run really changes nothing | Runs every pending migration inside a transaction, then rolls back |
| All or nothing | Pending migrations run in one transaction. If the 3rd fails, the 1st and 2nd are undone too |
| No edited history | Each applied file's SHA-256 is stored. Editing an applied migration stops the deploy ("add a new migration instead") |
| No two deploys at once | Postgres advisory lock, plus a GitHub `concurrency` group per environment |
| Doesn't freeze production | `lock_timeout` (5s) and `statement_timeout` (5 min). A migration stuck behind a long query gives up instead of queueing every app request behind it |

## Backups you can trust

- `backup.sh`: `pg_dump` in custom format, writes a `.sha256` next to it, and checks the dump can be listed.
- `restore_rehearsal.py`: restores the dump into a scratch database, checks the checksum, that every table exists, row counts (with a tolerance for a live source) and `schema_migrations`, then drops the scratch database.
- `restore-rehearsal.yml`: runs that every Monday against staging, restoring into a throwaway Postgres on the runner, so it never touches your servers beyond the read-only dump.

## Tested

| Check | Result |
|---|---|
| `tests/test_migrate.py` | 7 / 7 pass. Covers: dry run leaves no tables; apply then nothing pending; edited migration refused; a failing 4th migration rolls back 1–3; concurrent deploy refused; lock timeout gives up instead of blocking; bad file names refused |
| Full path on a local Postgres 16 | dry run → apply → backup → restore rehearsal (50 + 500 rows matched) → smoke test, all passed |
| Restore check negative cases | a row added after the backup fails the check at 0% tolerance and passes at 5%; a damaged file fails the checksum |

`ci.yml` runs the tests and the full path on every push, against a Postgres service container.

`deploy.yml` and `restore-rehearsal.yml` need your environments and secrets, so they only run once you set them up (below).

## Set up

1. Put your migrations in `migrations/` as `NNNN_lowercase_name.sql`. The three included ones are an example.
2. In GitHub, go to **Settings → Environments** and create:
   - `staging-plan` and `production-plan`: a `DATABASE_URL` secret, no reviewers (used for dry runs).
   - `staging` and `production`: the same secret. Add **required reviewers** to `production`.
3. Run **Actions → deploy** with `dry_run_only: true` first and read the plan in the run summary.
4. Edit `scripts/smoke.sh` to run your app's most important queries.

Notes:
- `pg_dump` must be the same major version as your server, or newer. Adjust the client install step if you're on Postgres 15 or 17.
- Run artifacts expire (7 days here). For real retention, copy backups to object storage (S3, GCS) with a lifecycle policy.
- Some statements can't run inside a transaction (`create index concurrently`, some `alter type`). Put those in their own migration and run them by hand, or extend `migrate.py` with a no-transaction marker.

## License

MIT
