import type {
  ScreeningBatch,
  ScreeningPreview,
  ScreeningResult,
} from '@/lib/validation/screening.schema';

export const ids = {
  experiment: '11111111-1111-4111-8111-111111111111',
  batch: '22222222-2222-4222-8222-222222222222',
  unit: '33333333-3333-4333-8333-333333333333',
  run: '44444444-4444-4444-8444-444444444444',
  sample: '55555555-5555-4555-8555-555555555555',
  acquisition: '66666666-6666-4666-8666-666666666666',
  dataSource: '77777777-7777-4777-8777-777777777777',
  metric: '88888888-8888-4888-8888-888888888888',
  unitOfMeasure: '99999999-9999-4999-8999-999999999999',
};

const digest = (fill: string) => fill.repeat(64).slice(0, 64);

export function preview(overrides: Partial<ScreeningPreview> = {}): ScreeningPreview {
  return {
    batch_id: ids.batch,
    experiment_id: ids.experiment,
    mode: 'culture_endpoint:v1',
    plate_format: '96',
    parser_version: 'fermplot_screening_csv_v1',
    state: 'previewed',
    file_sha256: digest('a'),
    byte_length: 2048,
    mapping_digest: digest('b'),
    manifest_digest: digest('c'),
    row_count: 2,
    mapped_metric_count: 1,
    problem_total: 0,
    problems: [],
    plate: [
      { plate_key: 'P1', well: 'A01', state: 'planned_unexecuted', unit_id: ids.unit, run_id: null },
      { plate_key: 'P1', well: 'A02', state: 'unoccupied', unit_id: null, run_id: null },
    ],
    expected_record_revision: '7',
    expected_context_revision: '3',
    expires_at: '2026-09-07T10:00:00Z',
    etag: `"screening_import:${ids.batch}:0"`,
    ...overrides,
  };
}

export function batch(overrides: Partial<ScreeningBatch> = {}): ScreeningBatch {
  return {
    id: ids.batch,
    experiment_id: ids.experiment,
    mode: 'culture_endpoint:v1',
    plate_format: '96',
    parser_version: 'fermplot_screening_csv_v1',
    state: 'queued',
    file_sha256: digest('a'),
    byte_length: 2048,
    mapping_digest: digest('b'),
    manifest_digest: digest('c'),
    result_digest: null,
    row_count: 2,
    mapped_metric_count: 1,
    problem_count: 0,
    failure_code: null,
    failure_detail: null,
    control_revision: '1',
    etag: `"screening_import:${ids.batch}:1"`,
    expires_at: '2026-09-07T10:00:00Z',
    created_at: '2026-09-06T10:00:00Z',
    committed_at: '2026-09-06T10:01:00Z',
    published_at: null,
    ...overrides,
  };
}

export function result(overrides: Partial<ScreeningResult['manifest']> = {}): ScreeningResult {
  return {
    batch_id: ids.batch,
    result_digest: digest('d'),
    published_at: '2026-09-06T10:02:00Z',
    manifest: {
      schema_version: 1,
      batch_id: ids.batch,
      experiment_id: ids.experiment,
      mode: 'culture_endpoint:v1',
      file_sha256: digest('a'),
      mapping_digest: digest('b'),
      manifest_digest: digest('c'),
      parser_version: 'fermplot_screening_csv_v1',
      counts: {
        rows: 2,
        runs_created: 2,
        runs_affected: 2,
        samples: 2,
        acquisitions: 2,
        assay_results: 2,
      },
      run_revisions: [{ run_id: ids.run, data_revision: '1' }],
      study: { record_revision: '8', context_revision: '4' },
      items: [
        {
          source_row_number: 2,
          plate_key: 'P1',
          well: 'A01',
          run_id: ids.run,
          sample_id: ids.sample,
          acquisition_id: ids.acquisition,
          data_source_id: ids.dataSource,
        },
      ],
      ...overrides,
    },
  };
}
