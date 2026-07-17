# Run Discovery Query Plans

Last reviewed: 2026-07-17.

These plans use PostgreSQL with exactly 1,000 lightweight runs in the Fictional
Company History workspace. The rows use the reusable discovery fixture, the
database was analyzed before each comparison, and each measured query was
warmed once. Times are local observations, not release budgets.

## Fixed workspace/date ordering

The prior `(workspace_id, created_at)` index required an incremental sort for
the locked `(created_at DESC, id DESC)` order:

```text
Limit (actual time=0.054..0.069 rows=50)
  -> Incremental Sort (actual time=0.053..0.064 rows=50)
       Sort Key: created_at DESC, id DESC
       Presorted Key: created_at
       -> Index Scan Backward using idx_runs_workspace_created
            Index Cond: workspace_id = <company>
Execution Time: 0.097 ms
```

Adding the deterministic ID tie-breaker to the index removed the sort:

```text
Limit (actual time=0.011..0.020 rows=50)
  -> Index Only Scan using idx_runs_workspace_created_id
       Index Cond: workspace_id = <company>
       Heap Fetches: 50
Execution Time: 0.040 ms
```

## Status filtering

The global status index read 62 heap blocks and then filtered workspace:

```text
Bitmap Heap Scan on runs (actual time=0.034..0.133 rows=90)
  Recheck Cond: status = 'running'
  Filter: workspace_id = <company>
  Buffers: shared hit=63
Execution Time: 0.208 ms
```

The workspace/status/order index applies both predicates in index order:

```text
Index Only Scan using idx_runs_workspace_status_created
  Index Cond: workspace_id = <company> AND status = 'running'
Execution Time: 0.038 ms
```

## Exact seed filtering

The unindexed expression scanned all 1,000 rows:

```text
Seq Scan on runs (actual time=0.335..0.478 rows=1)
  Filter: workspace_id = <company>
          AND ((metadata ->> 'seed')::bigint) = 900501
  Rows Removed by Filter: 999
Execution Time: 0.506 ms
```

The hardened workspace/seed expression index returns the unique row directly
while treating decimal, out-of-range, and non-numeric legacy metadata as missing:

```text
Index Scan using idx_runs_workspace_seed (actual time=0.027..0.028 rows=1)
  Index Cond: workspace_id = <company>
              AND CASE
                    WHEN jsonb_typeof(metadata -> 'seed') = 'number'
                         AND (metadata ->> 'seed') ~ '^-?[0-9]+$'
                         AND (metadata ->> 'seed')::numeric
                               BETWEEN -9223372036854775808
                                   AND 9223372036854775807
                    THEN (metadata ->> 'seed')::bigint
                    ELSE NULL
                  END = 900501
Execution Time: 0.047 ms
```

## Repeated tag filtering

A selective two-tag query scanned all rows without a JSON index:

```text
Seq Scan on runs (actual time=0.019..0.558 rows=50)
  Filter: workspace_id = <company>
          AND (metadata -> 'tags') @> '["golden_batch_candidate"]'
          AND (metadata -> 'tags') @> '["cohort_2"]'
  Rows Removed by Filter: 950
Execution Time: 0.642 ms
```

The tags `jsonb_path_ops` GIN index supplies the matching run set:

```text
Bitmap Heap Scan on runs (actual time=0.066..0.198 rows=50)
  Recheck Cond: both tag containment predicates
  Filter: workspace and valid string-array guard
  -> Bitmap Index Scan using idx_runs_metadata_tags_gin
       Index Cond: both tag containment predicates
Execution Time: 0.227 ms
```

The implementation keeps those raw containment predicates intact so PostgreSQL
can use the GIN index, then applies a separate JSON-array/string-element guard
that treats malformed legacy tag arrays as missing.

No expression indexes were added for program, site, scale, organism, product,
model, operation mode, anomaly profile, or campaign. At the 1,000-run target,
their low-cardinality representative filters did not justify their write and
storage cost.
