This folder will contain timestamped variants of the CSVs in `backend/sample-data/`.

Generate them via:

```
python backend/scripts/convert_sample_time_to_datetime.py \
  --input-dir backend/sample-data \
  --output-dir backend/sample-data-datetime \
  --start 2025-01-01T08:00:00Z
```

Each `Time (h)` column is replaced by a `Timestamp` column with ISO 8601 values
computed as `start + hours`.

