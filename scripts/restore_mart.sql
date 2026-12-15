-- Replaces the mart with the one in /tmp/rastro.sql, in one transaction (make restore).
-- The read-only role gets its grants back before the commit, so a live site goes from the
-- old data to the new without a moment in which the agent has no access.
\set ON_ERROR_STOP on
begin;
create extension if not exists unaccent;
drop schema if exists mart cascade;
\i /tmp/rastro.sql
-- No rows, and so nothing to run, on a new server: `rastro grants` creates the role later.
select format('grant usage on schema mart to %I', rolname) from pg_roles where rolname = :'readonly' \gexec
select format('grant select on all tables in schema mart to %I', rolname) from pg_roles where rolname = :'readonly' \gexec
commit;
