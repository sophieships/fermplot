# Audit Partitioning

PostgreSQL partitions `public.audit_logs` by `event_time`. The frozen baseline
(`backend/alembic/baseline/schema.sql`) attaches monthly partitions for 2026-05 through
2026-08 and a DEFAULT partition, `public.audit_logs_default`. Nothing adds later months:
no migration creates a partition, and no scheduled task does either. PostgreSQL stores
every row from 2026-09 onward in `audit_logs_default`.

This is normal operation. The default partition accepts any `event_time`. Queries
against the parent table read it like any other partition, so verification and export
see every row. The default partition grows as one relation and has no scan bounds
by month.

Resuming monthly partitions requires a new Alembic revision. The revision creates
each monthly partition and moves the matching rows out of the default partition.
This requires a lock on the default partition. Until such a revision
exists, treat rows in `audit_logs_default` as correctly stored.

## Inspect the current shape

```sql
SELECT
    child.relname AS partition_name,
    pg_get_expr(child.relpartbound, child.oid) AS bounds
FROM pg_inherits
JOIN pg_class parent ON pg_inherits.inhparent = parent.oid
JOIN pg_class child ON pg_inherits.inhrelid = child.oid
WHERE parent.relname = 'audit_logs'
ORDER BY child.relname;
```
