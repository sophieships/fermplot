import {
  fixtureRunReadFields,
  fixtureDescriptor,
  FIXTURE_ACQUISITION_ID,
  FIXTURE_SOURCE_ID,
  FIXTURE_SERIES_ID,
  fixtureOrigin,
} from '@/lib/validation/__tests__/series-fixtures';
import { describe, expect, it } from 'vitest';
import { comparisonWarningLabel } from '@/features/comparison/lib/comparison-empty-state';
import {
  ProcessPhaseSchema,
  RunComparisonRequestSchema,
  RunComparisonResponseSchema,
  RunDataResponseSchema,
  RunDetailSchema,
  RunFacetsResponseSchema,
} from '../runs.schema';

const runAId = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';
const runBId = 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb';
const runBAcquisitionId = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbc';
const runBSourceId = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbd';

const baseRunData = {
  ...fixtureRunReadFields,
  quality_exclusions: [],
  run_id: runAId,
  run_name: 'Run 1',
  catalog_fingerprint: 'a'.repeat(64),
  data_revision: '4',
  origin_ts_utc: null,
  origin_kind: null,
  samples: [],
  assay_results: [],
  sample_total: 0,
  assay_result_total: 0,
  assay_censored_results: [],
  assay_censored_total: 0,
  events: [],
  phases: [],
  metric_definitions: [],
  unified_time: [0, 1, 2],
  variables: [
    {
      acquisition_id: FIXTURE_ACQUISITION_ID,
      descriptor: fixtureDescriptor(runAId, { unit_symbol: 'AU' }),
      observation_origins: [0, 1, 2].map((_, index) => fixtureOrigin(index)),
      series_id: FIXTURE_SERIES_ID,
      variable_name: 'OD600',
      variable_display_name: 'OD600',
      unit: 'AU',
      times: [0, 1, 2],
      values: [0.1, 0.4, 0.8],
      qualities: ['good', 'good', 'good'],
      median_interval_hours: 1,
      gap_after: [false, false, false],
    },
  ],
  quality_filter: ['good', 'suspect'],
  metadata: {},
  warnings: [],
};

const baseComparisonResponse = {
  quality_exclusions: [],
  eligibility_exclusions: [],
  series_representation: 'acquisition-v1' as const,
  request: {
    series_representation: 'acquisition-v1' as const,
    run_ids: [runAId, runBId],
    metrics: ['OD600', 'pH'],
    alignment: 'relative',
    max_points_per_series: 1000,
    quality: ['good', 'suspect'],
  },
  alignment: {
    mode: 'relative',
    x_field: 'times',
    sparse: true,
    interpolation: 'none',
  },
  quality_filter: ['good', 'suspect'],
  events: {},
  fingerprint: 'b'.repeat(64),
  catalog_fingerprint: 'a'.repeat(64),
  input_revisions: [
    { run_id: runAId, data_revision: '7' },
    { run_id: runBId, data_revision: '11' },
  ],
  runs: [
    {
      id: runAId,
      name: 'Run A',
      status: 'completed',
      catalog_fingerprint: 'a'.repeat(64),
      data_revision: '7',
      timezone: 'UTC',
      run_start_ts_utc: '2026-05-01T00:00:00Z',
      run_end_ts_utc: '2026-05-03T00:00:00Z',
      created_at: '2026-05-01T00:00:00Z',
      experiment_id: null,
    },
    {
      id: runBId,
      name: 'Run B',
      status: 'completed',
      catalog_fingerprint: 'a'.repeat(64),
      data_revision: '11',
      timezone: 'UTC',
      run_start_ts_utc: '2026-05-02T00:00:00Z',
      run_end_ts_utc: '2026-05-04T00:00:00Z',
      created_at: '2026-05-02T00:00:00Z',
      experiment_id: null,
    },
  ],
  metrics: [
    {
      variable_name: 'OD600',
      variable_display_name: 'OD600',
      units: ['AU'],
      run_ids: [runAId, runBId],
    },
    {
      variable_name: 'pH',
      variable_display_name: 'pH',
      units: ['pH'],
      run_ids: [runAId],
    },
  ],
  series: [
    {
      acquisition_id: FIXTURE_ACQUISITION_ID,
      descriptor: fixtureDescriptor(runAId, { unit_symbol: 'AU' }),
      series_id: FIXTURE_SERIES_ID,
      run_id: runAId,
      variable_name: 'OD600',
      variable_display_name: 'OD600',
      unit: 'AU',
      observation_origins: [fixtureOrigin(), fixtureOrigin(1)],
      times: [0, 2],
      timestamps: ['2026-05-01T00:00:00Z', '2026-05-01T02:00:00Z'],
      values: [0.5, 1.1],
      qualities: ['good', 'good'],
      original_point_count: 2,
      downsampled: false,
      median_interval_hours: 2,
      gap_after: [false, false],
      frame: 'run_relative',
    },
    {
      acquisition_id: runBAcquisitionId,
      descriptor: fixtureDescriptor(runBId, {
        unit_symbol: 'AU',
        acquisition: { ...fixtureDescriptor(runBId).acquisition, id: runBAcquisitionId },
      }),
      series_id: `acquisition-v1:${'3'.repeat(64)}`,
      run_id: runBId,
      variable_name: 'OD600',
      variable_display_name: 'OD600',
      unit: 'AU',
      observation_origins: [{ ...fixtureOrigin(), data_source_id: runBSourceId }],
      times: [1],
      timestamps: ['2026-05-02T01:00:00Z'],
      values: [0.8],
      qualities: ['suspect'],
      original_point_count: 1,
      downsampled: false,
      median_interval_hours: null,
      gap_after: [false],
      frame: 'run_relative',
    },
  ],
  missing_series: [
    {
      descriptor: null,
      run_id: runBId,
      variable_name: 'pH',
      reason: 'no_numeric_measurements',
    },
  ],
  warnings: [
    {
      code: 'missing_absolute_timestamps',
      message: 'Some returned points only have relative time_hours.',
      detail: {
        run_id: runBId,
        variable_name: 'OD600',
      },
    },
  ],
};

describe('RunDataResponseSchema', () => {
  it('requires run-relative assay snapshots before converting sample coordinates', () => {
    const descriptor = fixtureDescriptor(runAId, { unit_symbol: 'g/L' });
    descriptor.acquisition.source_kind = 'assay';
    descriptor.acquisition.native_origin = { schema_version: 1, kind: 'sample_collection' };
    const sampleId = 'dddddddd-dddd-4ddd-8ddd-dddddddddddd';
    const assay = {
      id: 'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee',
      sample_id: sampleId,
      run_id: runAId,
      measurement_type_id: descriptor.metric_id,
      metric_code: 'glucose',
      metric_display_name: 'Glucose',
      measurement_type_version: 1,
      unit_id: descriptor.unit_id,
      unit_symbol: 'g/L',
      canonical_unit_id: descriptor.unit_id,
      canonical_unit_symbol: 'g/L',
      canonical_status: 'converted',
      value_numeric: 2.5,
      canonical_value_numeric: 2.5,
      quality: 'good',
      acquisition_id: descriptor.acquisition.id,
      acquisition_source_segment_id: null,
      observation_origin: {
        kind: 'assay_result',
        data_source_id: FIXTURE_SOURCE_ID,
        sample_id: sampleId,
        measurement_type_id: descriptor.metric_id,
      },
      descriptor,
      created_at: '2026-05-01T00:00:00Z',
      updated_at: '2026-05-01T00:00:00Z',
    };
    const response = {
      ...baseRunData,
      sample_total: 1,
      samples: [
        {
          id: sampleId,
          run_id: runAId,
          data_source_id: FIXTURE_SOURCE_ID,
          sample_code: 'S-1',
          sample_time_hours: 1,
          time_source: 'recorded',
          created_at: '2026-05-01T00:00:00Z',
          updated_at: '2026-05-01T00:00:00Z',
        },
      ],
      assay_result_total: 1,
      assay_results: [assay],
    };
    expect(() => RunDataResponseSchema.parse(response)).not.toThrow();
    expect(() =>
      RunDataResponseSchema.parse({
        ...response,
        assay_results: [
          {
            ...assay,
            descriptor: {
              ...descriptor,
              view: { ...descriptor.view, frame: 'absolute' },
            },
          },
        ],
      })
    ).toThrow(/Run assay snapshots require a run-relative view/);
    const censored = { ...assay, censoring: 'left' };
    expect(
      RunDataResponseSchema.parse({
        ...response,
        assay_censored_results: [censored],
        assay_censored_total: 1,
      }).assay_censored_results[0].censoring
    ).toBe('left');
    expect(() => RunDataResponseSchema.parse({ ...response, assay_results: [censored] })).toThrow();
    for (const malformed of [
      { ...censored, value_numeric: null },
      { ...censored, measurement_id: '00000000-0000-4000-8000-000000000001' },
    ]) {
      expect(() =>
        RunDataResponseSchema.parse({
          ...response,
          assay_censored_results: [malformed],
          assay_censored_total: 1,
        })
      ).toThrow();
    }
    expect(() =>
      RunDataResponseSchema.parse({
        ...response,
        assay_censored_results: [
          { ...censored, descriptor: { ...descriptor, catalog_fingerprint: 'b'.repeat(64) } },
        ],
      })
    ).toThrow(/An assay descriptor must belong/);
  });

  it('accepts sparse variable series on the unified run timeline', () => {
    expect(() =>
      RunDataResponseSchema.parse({
        ...baseRunData,
        variables: [
          baseRunData.variables[0],
          {
            acquisition_id: FIXTURE_ACQUISITION_ID,
            descriptor: fixtureDescriptor(runAId, {
              unit_symbol: 'C',
              metric_id: 'cccccccc-cccc-4ccc-8ccc-cccccccccccd',
            }),
            observation_origins: [0, 2].map((_, index) => fixtureOrigin(index)),
            series_id: `acquisition-v1:${'2'.repeat(64)}`,
            variable_name: 'temperature',
            variable_display_name: 'Temperature',
            unit: 'C',
            times: [0, 2],
            values: [37, 36.8],
            qualities: ['good', 'good'],
            median_interval_hours: 2,
            gap_after: [false, false],
          },
        ],
      })
    ).not.toThrow();
  });

  it('rejects variables whose times and values are not paired', () => {
    expect(() =>
      RunDataResponseSchema.parse({
        ...baseRunData,
        variables: [
          {
            ...baseRunData.variables[0],
            observation_origins: [0, 1].map((_, index) => fixtureOrigin(index)),
            times: [0, 1],
            values: [0.1],
            qualities: ['good', 'good'],
            median_interval_hours: 1,
            gap_after: [false, false],
          },
        ],
      })
    ).toThrow(/must match times length/);
  });

  it.each(['median_interval_hours', 'gap_after'])('requires variable %s', (field) => {
    const variable: Record<string, unknown> = { ...baseRunData.variables[0] };
    delete variable[field];

    const result = RunDataResponseSchema.safeParse({ ...baseRunData, variables: [variable] });

    expect(result.success).toBe(false);
    if (!result.success) {
      expect(result.error.issues.map((issue) => issue.path)).toContainEqual([
        'variables',
        0,
        field,
      ]);
    }
  });

  it('rejects variable timestamps outside the unified run timeline', () => {
    expect(() =>
      RunDataResponseSchema.parse({
        ...baseRunData,
        variables: [
          {
            ...baseRunData.variables[0],
            observation_origins: [0, 3].map((_, index) => fixtureOrigin(index)),
            times: [0, 3],
            values: [0.1, 1.1],
            qualities: ['good', 'good'],
            median_interval_hours: 3,
            gap_after: [false, false],
          },
        ],
      })
    ).toThrow(/must be present in unified_time/);
  });

  it('rejects variable timestamps that are not sorted', () => {
    expect(() =>
      RunDataResponseSchema.parse({
        ...baseRunData,
        variables: [
          {
            ...baseRunData.variables[0],
            observation_origins: [1, 0].map((_, index) => fixtureOrigin(index)),
            times: [1, 0],
            values: [0.4, 0.1],
            qualities: ['good', 'good'],
            median_interval_hours: 1,
            gap_after: [false, false],
          },
        ],
      })
    ).toThrow(/sorted in ascending order/);
  });

  it('rejects a variable whose qualities do not pair with its times', () => {
    expect(() =>
      RunDataResponseSchema.parse({
        ...baseRunData,
        variables: [{ ...baseRunData.variables[0], qualities: ['good', 'good'] }],
      })
    ).toThrow(/must match times length/);
  });

  it('rejects a response that does not name the quality set it applied', () => {
    const withoutFilter: Record<string, unknown> = { ...baseRunData };
    delete withoutFilter.quality_filter;

    expect(() => RunDataResponseSchema.parse(withoutFilter)).toThrow(/quality_filter/);
  });

  it('requires server gap flags to align with the variable timestamps', () => {
    const parsed = RunDataResponseSchema.parse({
      ...baseRunData,
      variables: [
        {
          ...baseRunData.variables[0],
          median_interval_hours: 1 / 60,
          gap_after: [false, true, false],
        },
      ],
    });

    expect(parsed.variables[0].median_interval_hours).toBe(1 / 60);
    expect(parsed.variables[0].gap_after).toEqual([false, true, false]);
    expect(() =>
      RunDataResponseSchema.parse({
        ...baseRunData,
        variables: [
          {
            ...baseRunData.variables[0],
            median_interval_hours: 1 / 60,
            gap_after: [false],
          },
        ],
      })
    ).toThrow(/must match times length/);
  });

  it('accepts an unavailable-source break and a terminal marker', () => {
    const variable = {
      ...baseRunData.variables[0],
      median_interval_hours: 1,
      gap_after: [false, true, false],
      gap_reasons: [null, 'source_unavailable', null],
      terminal_gap_reason: 'source_unavailable',
    };

    const parsed = RunDataResponseSchema.parse({ ...baseRunData, variables: [variable] });

    expect(parsed.variables[0].gap_reasons).toEqual([null, 'source_unavailable', null]);
    expect(parsed.variables[0].terminal_gap_reason).toBe('source_unavailable');
    expect(() =>
      RunDataResponseSchema.parse({
        ...baseRunData,
        variables: [{ ...variable, gap_reasons: [null, null, 'cadence'] }],
      })
    ).toThrow(/exactly where gap_after is true/);
  });

  it('rejects a downsample_method the client cannot render', () => {
    expect(() =>
      RunDataResponseSchema.parse({
        ...baseRunData,
        downsampled: true,
        downsample_method: 'lttb',
      })
    ).toThrow();
  });

  it('rejects unified_time when it is not a sorted union', () => {
    expect(() =>
      RunDataResponseSchema.parse({
        ...baseRunData,
        unified_time: [1, 0],
        variables: [],
      })
    ).toThrow(/sorted and unique/);

    expect(() =>
      RunDataResponseSchema.parse({
        ...baseRunData,
        unified_time: [0, 0],
        variables: [],
      })
    ).toThrow(/sorted and unique/);
  });
});

describe('ProcessPhaseSchema', () => {
  it('rejects a phase that starts without an offset', () => {
    const phase = { id: 'phase-1', run_id: runAId, phase_type: 'batch' };
    expect(
      ProcessPhaseSchema.safeParse({ ...phase, start_ts_utc: '2025-02-19T20:00:00Z' }).success
    ).toBe(true);
    expect(
      ProcessPhaseSchema.safeParse({ ...phase, start_ts_utc: '2025-02-19T20:00:00' }).success
    ).toBe(false);
  });
});

describe('RunComparisonRequestSchema', () => {
  it('defaults compatibility mode to warn', () => {
    expect(
      RunComparisonRequestSchema.parse({
        series_representation: 'acquisition-v1',
        run_ids: [runAId],
      }).compatibility_mode
    ).toBe('warn');
  });

  it('rejects invalid run ids and unsupported quality values', () => {
    expect(() =>
      RunComparisonRequestSchema.parse({
        series_representation: 'acquisition-v1',
        run_ids: ['run-a'],
      })
    ).toThrow(/Invalid GUID/);

    expect(() =>
      RunComparisonRequestSchema.parse({
        series_representation: 'acquisition-v1',
        run_ids: [runAId],
        quality: ['questionable'],
      })
    ).toThrow(/Invalid option: expected one of/);
  });

  it('rejects a thirteenth comparison run', () => {
    const runIds = Array.from(
      { length: 13 },
      (_, index) => `00000000-0000-4000-8000-${String(index).padStart(12, '0')}`
    );

    expect(() =>
      RunComparisonRequestSchema.parse({ series_representation: 'acquisition-v1', run_ids: runIds })
    ).toThrow(/Too big: expected array to have <=12 items/);
  });
});

describe('RunFacetsResponseSchema', () => {
  it('preserves string and numeric facet values', () => {
    const empty = { buckets: [], missing_count: 0 };
    const response = RunFacetsResponseSchema.parse({
      facets: {
        program: { buckets: [{ value: 'mAb', count: 4 }], missing_count: 1 },
        site: empty,
        scale_l: { buckets: [{ value: 2000, count: 3 }], missing_count: 2 },
        organism: empty,
        product: empty,
        model_key: empty,
        operation_mode: empty,
        anomaly_profile: empty,
        campaign: empty,
        seed: empty,
        tags: empty,
      },
      total: 5,
    });

    expect(response.facets.program.buckets[0].value).toBe('mAb');
    expect(response.facets.scale_l.buckets[0].value).toBe(2000);
  });
});

describe('RunComparisonResponseSchema', () => {
  it('accepts sparse comparison payloads from the backend contract', () => {
    expect(() => RunComparisonResponseSchema.parse(baseComparisonResponse)).not.toThrow();
  });

  it('accepts null expected identities on an unpinned comparison', () => {
    expect(() =>
      RunComparisonResponseSchema.parse({
        ...baseComparisonResponse,
        request: {
          ...baseComparisonResponse.request,
          expected_revisions: null,
          expected_catalog_fingerprint: null,
        },
      })
    ).not.toThrow();
  });

  it('requires input revisions to match request order and each run summary', () => {
    expect(() =>
      RunComparisonResponseSchema.parse({
        ...baseComparisonResponse,
        input_revisions: [...baseComparisonResponse.input_revisions].reverse(),
      })
    ).toThrow(/input_revisions must match request order and run revisions/);

    expect(() =>
      RunComparisonResponseSchema.parse({
        ...baseComparisonResponse,
        input_revisions: [
          { ...baseComparisonResponse.input_revisions[0], data_revision: '8' },
          baseComparisonResponse.input_revisions[1],
        ],
      })
    ).toThrow(/input_revisions must match request order and run revisions/);
  });

  // The echoed `request.quality` is null on a default read, so the applied set has to
  // ride on its own field or a client cannot tell a default read from a diagnostic one.
  it('requires the applied quality set beside the echoed request', () => {
    const withoutFilter = { ...baseComparisonResponse };
    delete (withoutFilter as { quality_filter?: unknown }).quality_filter;
    expect(() => RunComparisonResponseSchema.parse(withoutFilter)).toThrow();
    expect(() =>
      RunComparisonResponseSchema.parse({ ...baseComparisonResponse, quality_filter: [] })
    ).toThrow();
    expect(
      RunComparisonResponseSchema.parse({
        ...baseComparisonResponse,
        request: { ...baseComparisonResponse.request, quality: null },
        quality_filter: ['good', 'suspect', 'bad'],
      }).quality_filter
    ).toEqual(['good', 'suspect', 'bad']);
  });

  it('accepts null optional request filters echoed by the backend', () => {
    expect(() =>
      RunComparisonResponseSchema.parse({
        ...baseComparisonResponse,
        request: {
          ...baseComparisonResponse.request,
          metrics: null,
          quality: null,
        },
      })
    ).not.toThrow();
  });

  it('rejects alignment mode and x-field drift', () => {
    expect(() =>
      RunComparisonResponseSchema.parse({
        ...baseComparisonResponse,
        alignment: {
          ...baseComparisonResponse.alignment,
          x_field: 'timestamps',
        },
      })
    ).toThrow(/x_field must be times when/);

    expect(() =>
      RunComparisonResponseSchema.parse({
        ...baseComparisonResponse,
        request: {
          ...baseComparisonResponse.request,
          alignment: 'relative',
        },
        alignment: {
          mode: 'absolute',
          x_field: 'timestamps',
          sparse: true,
          interpolation: 'none',
        },
      })
    ).toThrow(/must match request.alignment/);
  });

  it('rejects unpaired or unsorted series columns', () => {
    for (const column of ['values', 'qualities', 'timestamps', 'gap_after'] as const) {
      expect(() =>
        RunComparisonResponseSchema.parse({
          ...baseComparisonResponse,
          series: [
            {
              ...baseComparisonResponse.series[0],
              [column]: baseComparisonResponse.series[0][column].slice(1),
            },
          ],
        })
      ).toThrow(/must match times length/);
    }

    expect(() =>
      RunComparisonResponseSchema.parse({
        ...baseComparisonResponse,
        series: [
          {
            ...baseComparisonResponse.series[0],
            times: [...baseComparisonResponse.series[0].times].reverse(),
          },
        ],
      })
    ).toThrow(/sorted in ascending order/);
  });

  it('rejects a series whose frame and anchor event disagree', () => {
    expect(() =>
      RunComparisonResponseSchema.parse({
        ...baseComparisonResponse,
        series: [
          {
            ...baseComparisonResponse.series[0],
            frame: 'anchor_relative',
          },
        ],
      })
    ).toThrow(/anchor_event_type/);

    expect(() =>
      RunComparisonResponseSchema.parse({
        ...baseComparisonResponse,
        series: [
          {
            ...baseComparisonResponse.series[0],
            frame: 'absolute',
            anchor_event_type: 'inoculation',
          },
        ],
      })
    ).toThrow(/anchor_event_type/);
  });

  it('requires the frame every series is expressed in', () => {
    const withoutFrame = { ...baseComparisonResponse.series[0] };
    delete (withoutFrame as { frame?: string }).frame;

    expect(() =>
      RunComparisonResponseSchema.parse({ ...baseComparisonResponse, series: [withoutFrame] })
    ).toThrow(/frame/);
  });

  it('keeps an unknown warning code rather than failing the response', () => {
    const parsed = RunComparisonResponseSchema.parse({
      ...baseComparisonResponse,
      warnings: [{ code: 'anchor_drifted', message: 'A code this build predates.', detail: {} }],
    });

    expect(parsed.warnings[0].code).toBe('anchor_drifted');
    expect(comparisonWarningLabel(parsed.warnings[0].code)).toBe('anchor_drifted');
  });

  it('parses the exclusion reasons of a series dropped from the aligned result', () => {
    const parsed = RunComparisonResponseSchema.parse({
      ...baseComparisonResponse,
      series: [
        {
          ...baseComparisonResponse.series[0],
          frame: 'anchor_relative',
          anchor_event_type: 'inoculation',
          descriptor: fixtureDescriptor(runAId, {
            unit_symbol: 'AU',
            view: {
              ...baseComparisonResponse.series[0].descriptor.view,
              frame: 'anchor_relative',
              anchor_event_id: 'cccccccc-cccc-4ccc-8ccc-cccccccccccc',
              anchor_event_type: 'inoculation',
              anchor_ts_utc: '2026-05-01T00:00:00Z',
            },
          }),
        },
      ],
      missing_series: [
        {
          descriptor: null,
          run_id: runBId,
          variable_name: 'OD600',
          reason: 'missing_anchor',
        },
        {
          descriptor: null,
          run_id: runBId,
          variable_name: 'pH',
          reason: 'missing_absolute_timestamps',
        },
      ],
    });

    expect(parsed.series[0].anchor_event_type).toBe('inoculation');
    expect(parsed.missing_series.map((entry) => entry.reason)).toEqual([
      'missing_anchor',
      'missing_absolute_timestamps',
    ]);
  });

  it('rejects series that reference absent runs or metrics', () => {
    expect(() =>
      RunComparisonResponseSchema.parse({
        ...baseComparisonResponse,
        series: [
          {
            ...baseComparisonResponse.series[0],
            run_id: 'cccccccc-cccc-cccc-cccc-cccccccccccc',
          },
        ],
      })
    ).toThrow(/present in runs/);

    expect(() =>
      RunComparisonResponseSchema.parse({
        ...baseComparisonResponse,
        series: [
          {
            ...baseComparisonResponse.series[0],
            variable_name: 'temperature',
          },
        ],
      })
    ).toThrow(/present in metrics/);
  });

  it('rejects missing-series and warning references to absent runs or metrics', () => {
    expect(() =>
      RunComparisonResponseSchema.parse({
        ...baseComparisonResponse,
        missing_series: [
          {
            ...baseComparisonResponse.missing_series[0],
            run_id: 'cccccccc-cccc-cccc-cccc-cccccccccccc',
          },
        ],
      })
    ).toThrow(/Missing-series run_id/);

    expect(() =>
      RunComparisonResponseSchema.parse({
        ...baseComparisonResponse,
        warnings: [
          {
            ...baseComparisonResponse.warnings[0],
            detail: {
              run_id: 'cccccccc-cccc-cccc-cccc-cccccccccccc',
              variable_name: 'OD600',
            },
          },
        ],
      })
    ).toThrow(/Warning run_id/);

    expect(() =>
      RunComparisonResponseSchema.parse({
        ...baseComparisonResponse,
        warnings: [
          {
            ...baseComparisonResponse.warnings[0],
            detail: {
              run_id: runBId,
              variable_name: 'temperature',
            },
          },
        ],
      })
    ).toThrow(/Warning variable_name/);
  });
});

describe('RunDetailSchema', () => {
  const wireRunWithoutMetadata = {
    id: 'run-a',
    name: 'Run A',
    status: 'completed',
    has_curated_generation: true,
    catalog_fingerprint: 'a'.repeat(64),
    data_revision: '9',
    timezone: 'UTC',
    origin_ts_utc: '2026-05-01T00:00:00Z',
    origin_kind: 'derived',
    run_start_ts_utc: '2026-05-01T00:00:00Z',
    run_end_ts_utc: '2026-05-03T00:00:00Z',
    experiment_id: null,
    created_at: '2026-05-01T00:00:00Z',
    updated_at: '2026-05-01T00:00:00Z',
  };

  it('reads the wire key `metadata` into run_metadata', () => {
    const parsed = RunDetailSchema.parse({
      ...wireRunWithoutMetadata,
      metadata: { site: 'Singapore MSAT', program: 'FP-MAB-310', scale_l: 2.0 },
    });

    expect(parsed.run_metadata).toEqual({
      site: 'Singapore MSAT',
      program: 'FP-MAB-310',
      scale_l: 2.0,
    });
  });

  it.each([
    ['omitted', {}],
    ['null', { metadata: null }],
  ])('normalises %s metadata to null', (_label, override) => {
    expect(
      RunDetailSchema.parse({ ...wireRunWithoutMetadata, ...override }).run_metadata
    ).toBeNull();
  });

  it('ignores a server-side `run_metadata` key that never reaches the wire', () => {
    expect(
      RunDetailSchema.parse({ ...wireRunWithoutMetadata, run_metadata: { site: 'nope' } })
        .run_metadata
    ).toBeNull();
  });
});
