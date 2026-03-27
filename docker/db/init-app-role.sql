-- Create the least-privilege application role used by the backend at runtime.
-- Migrations run as the owner role (fermplot) and grant per-table permissions.
DO $$
BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'fermplot_app') THEN
    CREATE ROLE fermplot_app WITH LOGIN PASSWORD 'fermplot_app';
  END IF;
END
$$;
