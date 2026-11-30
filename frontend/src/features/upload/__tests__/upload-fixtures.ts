import type { components } from '@/lib/api/generated/openapi';

export const plainUploadAccepted: components['schemas']['FileUploadAcceptedResponse'] = {
  file_id: 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa',
  data_source_id: 'cccccccc-cccc-cccc-cccc-cccccccccccc',
  run_id: 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb',
  filename: 'data.csv',
  status: 'pending',
  job_id: 'dddddddd-dddd-dddd-dddd-dddddddddddd',
  is_duplicate: false,
  source_profile: null,
  interpretation: {
    kind: 'timeseries',
    timezone: 'UTC',
    timestamp_policy: 'strict_iso8601_v1',
    parser_version: 'fermplot_csv_v3',
    options: null,
    fingerprint: 'a'.repeat(64),
  },
};
