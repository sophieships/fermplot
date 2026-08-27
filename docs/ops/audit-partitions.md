# Audit Partition Maintenance

Audit rows are partitioned by `event_time` so verification and export queries can
scan bounded ranges without letting the table grow without structure. The
partition DDL is part of the frozen baseline (`backend/alembic/baseline/schema.sql`,
partitions through 2026-08 plus the default). Partitions for later months are added
by an appended Alembic revision running the SQL below, so a fresh database gets them
too; on a live box the same statement can run ahead of the deploy.

## Current Shape

- Parent table: `public.audit_logs`
- Default partition: `public.audit_logs_default`
- Monthly partitions use names like `public.audit_logs_2026_05`
- New partitions must preserve the parent indexes and trigger behavior

## Add Future Monthly Partitions

Create partitions before the first day of the month they cover:

```sql
CREATE TABLE IF NOT EXISTS public.audit_logs_2026_09
    PARTITION OF public.audit_logs
    FOR VALUES FROM ('2026-09-01 00:00:00+00')
    TO ('2026-10-01 00:00:00+00');
```

When adding several months, create one partition per month. PostgreSQL attaches
partitioned indexes from the parent when the child table is created through
`PARTITION OF`.

## Verify Coverage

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

If rows land in `audit_logs_default`, create the missing monthly partition and
move the rows during a maintenance window.
