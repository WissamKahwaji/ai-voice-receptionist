-- Explicit Data API (PostgREST) permissions.
--
-- Why: some Supabase projects do not expose new tables to the API roles
-- automatically. Relying on that dashboard default means the same migration
-- behaves differently per project. Grants written here are reviewed in git and
-- identical everywhere.
--
-- Least privilege: only service_role (the server-side secret key, used by the
-- agent) gets table access. anon and authenticated (browser keys) get nothing,
-- and Row Level Security on every table still denies them by default.

grant usage on schema public to service_role;

grant select, insert, update, delete on all tables in schema public to service_role;
grant usage, select on all sequences in schema public to service_role;

-- Tables and sequences created by later migrations get the same access.
alter default privileges in schema public
  grant select, insert, update, delete on tables to service_role;
alter default privileges in schema public
  grant usage, select on sequences to service_role;
