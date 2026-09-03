-- Runs once per fresh pgdata volume (initdb hook); the backend entrypoint repairs
-- password/grant drift on reused volumes. Migrations still run as the owner role.
DO $$
BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'fermplot_app') THEN
    CREATE ROLE fermplot_app WITH LOGIN PASSWORD 'fermplot_app';
  ELSE
    ALTER ROLE fermplot_app WITH LOGIN PASSWORD 'fermplot_app';
  END IF;
END
$$;
