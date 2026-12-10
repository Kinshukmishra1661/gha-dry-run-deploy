#!/usr/bin/env bash
# Post-deploy smoke test: the app's critical queries still work. Extend for your app.
set -euo pipefail
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -qAt <<'SQL'
select 'migrations: ' || count(*) from schema_migrations;
select 'orders status column: ' || count(*) from information_schema.columns
  where table_name = 'orders' and column_name = 'status';
select 1 from orders limit 1;
SQL
echo "Smoke test passed."
