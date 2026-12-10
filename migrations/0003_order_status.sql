-- Add a column with a default: fast on Postgres 11+ (no table rewrite).
alter table orders add column status text not null default 'paid'
  check (status in ('paid', 'refunded', 'cancelled'));
