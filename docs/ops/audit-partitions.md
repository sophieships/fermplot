# Audit Partitioning

`public.audit_logs` is partitioned by `event_time`. The frozen baseline
(`backend/alembic/baseline/schema.sql`) attaches monthly partitions for 2026-05 through
2026-08 and a DEFAULT partition, `public.audit_logs_default`. Nothing adds later months:
no migration creates a partition, and no scheduled task does either. Every row from
2026-09 onwards lands in `audit_logs_default`.

That is the working arrangement, not a fault. The default partition accepts any
`event_time`, and queries against the parent table read it like any other partition, so
verification and export see every row. What the default partition does not give is
bounded per-month scans; the table grows as one relation.

Resuming monthly partitions would mean a new Alembic revision that creates each month
and moves the matching rows out of the default partition, which requires a lock on the
default partition. Until such a revision exists, treat rows in `audit_logs_default` as
correctly stored.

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
