-- Provision Herdly's four database logins and its database (ops-01).
--
-- Production runs separate logins (docs/deployment.md, "Database roles and
-- privileges"):
--   goatfarm_migrate  owns the database, its public schema and every object
--                     Alembic creates; only the one-shot migration job and the
--                     operator scripts run as it. NOSUPERUSER.
--   goatfarm_api      the API: reads and writes rows, never changes the schema.
--   goatfarm_worker   the screening worker: a short allowlist of tables.
--   goatfarm_backup   backup.sh's pg_dump: reads every table and sequence.
-- This script creates the logins and the database and locks the schema down.
-- It grants no table privileges: every `alembic upgrade head` run with
-- GOATFARM_DB_API_ROLE, GOATFARM_DB_WORKER_ROLE and GOATFARM_DB_BACKUP_ROLE set
-- grants exactly what each login needs, including on the tables a later
-- release adds.
--
-- Run it once per new PostgreSQL server (first install, or before restoring
-- onto a new server), as a superuser or, on a managed service, its admin role,
-- connected to the maintenance database:
--
--   psql "postgresql://admin@db.example.com:5432/postgres?sslmode=verify-full" \
--     -v ON_ERROR_STOP=1 -f ops/db/provision_roles.sql
--
-- Optional psql variables (-v name=value), with their defaults:
--   database=goatfarm                migrate_role=goatfarm_migrate
--   api_role=goatfarm_api            worker_role=goatfarm_worker
--   backup_role=goatfarm_backup      backup_default_privileges=on
-- With backup_default_privileges on, tables and sequences the migration login
-- creates by hand outside Alembic are readable by the backup login too, so a
-- manual change can never silently drop out of the nightly dump.
--
-- On a managed service whose admin role is not a superuser, give it membership
-- of the migration login first (GRANT goatfarm_migrate TO <admin>): PostgreSQL
-- requires it to create a database owned by that login.
--
-- Then set each login's password interactively; psql hashes it on the client,
-- so it never reaches a log or the shell history:
--   \password goatfarm_migrate
--   \password goatfarm_api
--   \password goatfarm_worker
--   \password goatfarm_backup
--
-- Re-running is safe: logins and a database that already exist are kept as they
-- are. The script refuses a runtime login with superuser, CREATEROLE,
-- CREATEDB or BYPASSRLS rights, and a database owned by another role (after a
-- restore made by another login: REASSIGN OWNED, see docs/migrations.md).
--
-- Only these four logins (and members of them) may connect to the database
-- afterwards: grant CONNECT explicitly to any other login that needs it, such
-- as a database monitoring agent. A separate restore login should be a member
-- of the migration login (CREATE ROLE ... IN ROLE goatfarm_migrate), which
-- also gives it CONNECT.

\set ON_ERROR_STOP on

\if :{?database}
\else
  \set database goatfarm
\endif
\if :{?migrate_role}
\else
  \set migrate_role goatfarm_migrate
\endif
\if :{?api_role}
\else
  \set api_role goatfarm_api
\endif
\if :{?worker_role}
\else
  \set worker_role goatfarm_worker
\endif
\if :{?backup_role}
\else
  \set backup_role goatfarm_backup
\endif
\if :{?backup_default_privileges}
\else
  \set backup_default_privileges on
\endif

-- psql does not interpolate inside DO bodies; carry the names in session settings.
SELECT
    set_config('goatfarm_provision.database', :'database', false),
    set_config('goatfarm_provision.migrate_role', :'migrate_role', false),
    set_config('goatfarm_provision.api_role', :'api_role', false),
    set_config('goatfarm_provision.worker_role', :'worker_role', false),
    set_config('goatfarm_provision.backup_role', :'backup_role', false)
\gset ignored_

DO $provision_names$
DECLARE
    names text[] := ARRAY[
        current_setting('goatfarm_provision.database'),
        current_setting('goatfarm_provision.migrate_role'),
        current_setting('goatfarm_provision.api_role'),
        current_setting('goatfarm_provision.worker_role'),
        current_setting('goatfarm_provision.backup_role')
    ];
    name text;
BEGIN
    FOREACH name IN ARRAY names LOOP
        IF name !~ '^[a-z_][a-z0-9_]{0,62}$' THEN
            RAISE EXCEPTION 'provision_roles: % is not a plain lower-case name', quote_literal(name);
        END IF;
    END LOOP;
    IF (SELECT count(DISTINCT n) FROM unnest(names[2:5]) AS n) <> 4 THEN
        RAISE EXCEPTION 'provision_roles: the four logins need four different names';
    END IF;
END
$provision_names$;

-- The four logins, created only where missing.
SELECT format(
    'CREATE ROLE %I LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS',
    login
)
FROM unnest(ARRAY[:'migrate_role', :'api_role', :'worker_role', :'backup_role']) AS login
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = login)
\gexec

DO $provision_runtime_logins$
DECLARE
    login record;
BEGIN
    FOR login IN
        SELECT rolname, rolsuper, rolcreaterole, rolcreatedb, rolbypassrls
        FROM pg_roles
        WHERE rolname IN (
            current_setting('goatfarm_provision.api_role'),
            current_setting('goatfarm_provision.worker_role'),
            current_setting('goatfarm_provision.backup_role')
        )
    LOOP
        IF login.rolsuper OR login.rolcreaterole OR login.rolcreatedb OR login.rolbypassrls THEN
            RAISE EXCEPTION
                'provision_roles: runtime login % has superuser, CREATEROLE, CREATEDB or BYPASSRLS rights; a runtime login must only read and write rows (ALTER ROLE % NOSUPERUSER NOCREATEROLE NOCREATEDB NOBYPASSRLS)',
                login.rolname, quote_ident(login.rolname);
        END IF;
    END LOOP;
END
$provision_runtime_logins$;

-- The database, owned by the migration login.
SELECT format('CREATE DATABASE %I OWNER %I', :'database', :'migrate_role')
WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = :'database')
\gexec

SELECT set_config(
    'goatfarm_provision.database_owner',
    (SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname = :'database'),
    false
)
\gset ignored_

DO $provision_owner$
BEGIN
    IF current_setting('goatfarm_provision.database_owner')
        <> current_setting('goatfarm_provision.migrate_role') THEN
        RAISE EXCEPTION
            'provision_roles: database % is owned by %, not by the migration login %; the migration login must own the database and every object in it (REASSIGN OWNED BY % TO % in that database, as a superuser; see docs/migrations.md)',
            current_setting('goatfarm_provision.database'),
            current_setting('goatfarm_provision.database_owner'),
            current_setting('goatfarm_provision.migrate_role'),
            current_setting('goatfarm_provision.database_owner'),
            current_setting('goatfarm_provision.migrate_role');
    END IF;
END
$provision_owner$;

-- Only the four logins may connect.
SELECT format('REVOKE CONNECT ON DATABASE %I FROM PUBLIC', :'database')
\gexec
SELECT format(
    'GRANT CONNECT ON DATABASE %I TO %I, %I, %I, %I',
    :'database', :'migrate_role', :'api_role', :'worker_role', :'backup_role'
)
\gexec

\connect :"database"

-- The migration login owns the public schema; nobody else may create objects
-- in it (PostgreSQL 14 and older let PUBLIC create tables there by default).
SELECT format('ALTER SCHEMA public OWNER TO %I', :'migrate_role')
\gexec
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
SELECT format(
    'GRANT USAGE ON SCHEMA public TO %I, %I, %I', :'api_role', :'worker_role', :'backup_role'
)
\gexec

\if :backup_default_privileges
SELECT format(
    'ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA public GRANT SELECT ON TABLES TO %I',
    :'migrate_role', :'backup_role'
)
\gexec
SELECT format(
    'ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA public GRANT SELECT ON SEQUENCES TO %I',
    :'migrate_role', :'backup_role'
)
\gexec
\endif

\echo
\echo 'Provisioned. Set each login''s password with \\password <login>, then put the'
\echo 'logins'' URLs and GOATFARM_DB_API_ROLE, GOATFARM_DB_WORKER_ROLE and'
\echo 'GOATFARM_DB_BACKUP_ROLE in the production env file (docs/deployment.md).'
SELECT rolname AS login, rolcanlogin AS can_login, rolsuper AS superuser
FROM pg_roles
WHERE rolname IN (:'migrate_role', :'api_role', :'worker_role', :'backup_role')
ORDER BY rolname;
