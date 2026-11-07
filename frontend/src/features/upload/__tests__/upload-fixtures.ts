export const plainUploadAccepted = {
  file_id: 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa',
  data_source_id: 'cccccccc-cccc-cccc-cccc-cccccccccccc',
  run_id: 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb',
  filename: 'data.csv',
  status: 'pending' as const,
  job_id: 'dddddddd-dddd-dddd-dddd-dddddddddddd',
  is_duplicate: false,
  interpretation: {
    kind: 'timeseries' as const,
    timezone: 'UTC',
    timestamp_policy: 'strict_iso8601_v1',
    parser_version: 'fermplot_csv_v2',
    fingerprint: 'a'.repeat(64),
  },
};
