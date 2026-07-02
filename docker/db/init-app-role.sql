-- Bootstraps the least-privilege fermplot_app role on first DB init.
-- Postgres runs scripts under /docker-entrypoint-initdb.d/ only once per
-- fresh pgdata volume; migrations still execute as the owner role
-- (fermplot). The backend entrypoint repairs password/grant drift on reused
-- local volumes because this script is not rerun after first initialization.
DO $$
BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'fermplot_app') THEN
    CREATE ROLE fermplot_app WITH LOGIN PASSWORD 'fermplot_app';
  ELSE
    ALTER ROLE fermplot_app WITH LOGIN PASSWORD 'fermplot_app';
  END IF;
END
$$;
