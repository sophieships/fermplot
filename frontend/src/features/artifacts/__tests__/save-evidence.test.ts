import { describe, expect, it } from 'vitest';
import { artifactFixture } from '@/__tests__/artifact-fixtures';
import {
  alignmentRequestFields,
  COMPARE_ALIGNMENTS,
} from '@/features/comparison/lib/compare-alignment';
import type { RunComparisonResponse } from '@/lib/api/endpoints/runs';
import {
  ResponseTablePayloadSchema,
  type SeriesPayload,
  SeriesPayloadSchema,
} from '@/lib/validation/artifacts.schema';
import { buildArtifactSpec, specToDraft } from '../lib/artifact-drafts';
import {
  type CompareSelection,
  compareEvidenceDraft,
  compareEvidenceTitle,
  resultsEvidenceDraft,
} from '../lib/save-evidence';

const payload: SeriesPayload = SeriesPayloadSchema.parse(artifactFixture('timeseries-v1'));

function comparison(overrides: Partial<RunComparisonResponse> = {}): RunComparisonResponse {
  return {
    request: {
      run_ids: payload.series.map((series) => series.run_id),
      alignment: 'relative',
      max_points_per_series: 250,
      series_representation: 'acquisition-v1',
      compatibility_mode: 'warn',
      expected_revisions: null,
      expected_catalog_fingerprint: null,
      event_anchor: null,
      metrics: null,
      phase_filter: null,
      quality: null,
      requested_unit: null,
    },
    runs: payload.series.map((series) => ({ id: series.run_id, name: series.run_id })),
    metrics: [],
    series: payload.series.map((series) => ({
      run_id: series.run_id,
      series_id: series.series_id,
      acquisition_id: series.descriptor.acquisition.id,
      descriptor: series.descriptor,
      variable_name: series.variable_name,
      variable_display_name: series.variable_display_name,
      unit: series.unit,
      observation_origins: [],
      times: [],
      timestamps: [],
      values: [],
      qualities: [],
      median_interval_hours: series.median_interval_hours,
      gap_after: [],
      original_point_count: 0,
      downsampled: false,
      frame: series.frame,
      anchor_event_type: series.anchor_event_type,
    })),
    alignment: { mode: 'relative', x_field: 'times', sparse: true, interpolation: 'none' },
    missing_series: [],
    warnings: [],
    eligibility_exclusions: [],
    ...overrides,
  } as unknown as RunComparisonResponse;
}

function selection(overrides: Partial<CompareSelection> = {}): CompareSelection {
  const runIds = payload.series.map((series) => series.run_id);
  return {
    runIds,
    comparison: comparison(),
    alignment: 'inoculation',
    runNames: new Map(runIds.map((runId, index) => [runId, `Run ${index + 1}`])),
    metricNames: ['Synthetic artifact titer'],
    xDomain: [0, 48],
    showInvalidated: false,
    units: 'strict',
    eventBands: [],
    ...overrides,
  };
}

describe('save evidence from Compare', () => {
  it('carries the exact runs, metric identities, acquisitions, frame and quality', () => {
    const { draft, refusals } = compareEvidenceDraft(
      selection({
        alignment: 'induction',
      })
    );
    expect(refusals).toEqual([]);

    const built = buildArtifactSpec(draft);
    expect(built.valid).toBe(true);
    if (!built.valid) throw new Error('unreachable');
    if (built.spec.kind !== 'timeseries:v1') throw new Error('unreachable');
    expect(built.spec.query.run_ids).toEqual(payload.series.map((series) => series.run_id));
    expect(built.spec.query.metric_ids).toEqual([payload.series[0].descriptor.metric_id]);
    expect(built.spec.query.acquisition_ids).toEqual(
      payload.series.map((series) => series.descriptor.acquisition.id)
    );
    expect(built.spec.query.event_anchor).toBe('induction');
    expect(built.spec.query.quality).toEqual(['good', 'suspect']);
  });

  it.each(COMPARE_ALIGNMENTS)('saves and shows the page alignment "$label"', ({ id, label }) => {
    const { draft, summary } = compareEvidenceDraft(selection({ alignment: id }));
    expect(summary?.alignment).toBe(label);
    const built = buildArtifactSpec(draft);
    if (!built.valid || built.spec.kind !== 'timeseries:v1') throw new Error('unreachable');
    const request = alignmentRequestFields(id);
    expect(built.spec.query.alignment).toBe(request.alignment);
    expect(built.spec.query.event_anchor ?? null).toBe(request.event_anchor ?? null);
  });

  it('summarises the selection by name and never by id', () => {
    const { summary } = compareEvidenceDraft(selection());
    expect(summary).toEqual({
      runs: payload.series.map((_, index) => `Run ${index + 1}`),
      metrics: ['Synthetic artifact titer'],
      alignment: 'Align to inoculation',
      window: '0–48 h',
    });
  });

  it('saves the metric identities in the order Compare plotted them', () => {
    const base = comparison();
    const metricIds = [
      '11111111-1111-4111-8111-111111111111',
      '22222222-2222-4222-8222-222222222222',
    ];
    const plotted = comparison({
      request: { ...base.request, metrics: ['product_concentration', 'agitation'] },
      series: base.series.map((series, index) => ({
        ...series,
        variable_name: index === 0 ? 'agitation' : 'product_concentration',
        descriptor: { ...series.descriptor, metric_id: metricIds[index] },
      })),
    } as unknown as Partial<RunComparisonResponse>);

    const { draft } = compareEvidenceDraft(selection({ comparison: plotted }));
    const built = buildArtifactSpec(draft);
    if (!built.valid || built.spec.kind !== 'timeseries:v1') throw new Error('unreachable');
    expect(built.spec.query.metric_ids).toEqual([metricIds[1], metricIds[0]]);
  });

  it('lists a run the library has not named by its place in the cohort', () => {
    const runIds = payload.series.map((series) => series.run_id);
    const { draft, summary } = compareEvidenceDraft(
      selection({ runNames: new Map([[runIds[0], 'ECP101-U01']]) })
    );
    expect(summary?.runs).toHaveLength(runIds.length);
    expect(summary?.runs).toEqual(['ECP101-U01', ...runIds.slice(1).map((_, i) => `Run ${i + 2}`)]);
    const built = buildArtifactSpec(draft);
    if (!built.valid || built.spec.kind !== 'timeseries:v1') throw new Error('unreachable');
    expect(built.spec.query.run_ids).toHaveLength(summary?.runs.length ?? 0);
  });

  it('titles the artifact by its first metric and run count', () => {
    expect(compareEvidenceTitle(['Titer', 'pH', 'DO'], 12)).toBe('Titer +2 · 12 runs');
    expect(compareEvidenceTitle(['Titer'], 1)).toBe('Titer · 1 run');
  });

  it('carries the diagnostic quality set when invalidated readings are shown', () => {
    const { draft } = compareEvidenceDraft(
      selection({
        showInvalidated: true,
      })
    );
    const built = buildArtifactSpec(draft);
    if (!built.valid || built.spec.kind !== 'timeseries:v1') throw new Error('unreachable');
    expect(built.spec.query.quality).toEqual(['good', 'suspect', 'bad']);
  });

  it('refuses a mixed-units policy instead of dropping it', () => {
    const { refusals } = compareEvidenceDraft(
      selection({
        units: 'warn',
      })
    );
    expect(refusals).toHaveLength(1);
    expect(refusals[0]).toContain('mixed-units setting');
  });

  it('names a series whose metric identity could not be resolved', () => {
    const { refusals } = compareEvidenceDraft(
      selection({
        runNames: new Map([[payload.series[0].run_id, 'ECP101-U01']]),
        comparison: comparison({
          metrics: [
            {
              variable_name: 'ph',
              variable_display_name: 'pH',
              units: ['pH'],
              run_ids: [],
              measurement_category: null,
            },
          ],
          missing_series: [
            {
              run_id: payload.series[0].run_id,
              variable_name: 'ph',
              descriptor: null,
              reason: 'no_numeric_measurements',
            },
          ],
        }),
      })
    );
    expect(refusals[0]).toContain('pH on ECP101-U01');
    expect(refusals[0]).toContain('no resolved metric identity');
    expect(refusals[0]).not.toContain(payload.series[0].run_id);
  });

  it('keeps a resolved metric that returned no series in this comparison', () => {
    const source = payload.series[0].descriptor;
    const descriptor = {
      ...source,
      metric_id: 'd0a6a4d1-5f4d-4a0e-9b62-1f5b02e02f21',
      acquisition: { ...source.acquisition, id: 'e2c9f0b6-2f2a-4c31-9a44-8f2b9a1c77d3' },
    };
    const { draft, refusals } = compareEvidenceDraft(
      selection({
        comparison: comparison({
          missing_series: [
            {
              run_id: payload.series[0].run_id,
              variable_name: 'ph',
              descriptor,
              reason: 'no_numeric_measurements',
            },
          ],
        }),
      })
    );
    expect(refusals).toEqual([]);
    const built = buildArtifactSpec(draft);
    if (!built.valid || built.spec.kind !== 'timeseries:v1') throw new Error('unreachable');
    expect(built.spec.query.metric_ids).toEqual([
      payload.series[0].descriptor.metric_id,
      descriptor.metric_id,
    ]);
    expect(built.spec.query.acquisition_ids).toContain(descriptor.acquisition.id);
  });

  it('carries the point budget and the event overlay the chart is drawn with', () => {
    const { draft, refusals } = compareEvidenceDraft(
      selection({
        eventBands: [{ label: 'Induction', from: 2, to: 4 }],
      })
    );
    expect(refusals).toEqual([]);
    const built = buildArtifactSpec(draft);
    if (!built.valid || built.spec.kind !== 'timeseries:v1') throw new Error('unreachable');
    expect(built.spec.query.point_budget).toBe(250);
    expect(built.spec.query.include_events).toBe(true);
  });

  it('refuses a display budget a saved selection cannot express', () => {
    const { draft, refusals } = compareEvidenceDraft(
      selection({
        comparison: comparison({
          request: {
            ...comparison().request,
            run_ids: payload.series.map((series) => series.run_id),
            alignment: 'relative',
            max_points_per_series: 8000,
          },
        }),
      })
    );
    expect(refusals).toHaveLength(1);
    expect(refusals[0]).toContain('at most 8000 points per series');
    const built = buildArtifactSpec(draft);
    if (!built.valid || built.spec.kind !== 'timeseries:v1') throw new Error('unreachable');
    expect(built.spec.query.point_budget).toBe(1000);
  });
});

describe('save evidence from the study results matrix', () => {
  const matrix = ResponseTablePayloadSchema.parse(artifactFixture('response-table-v1')).matrix;

  it('retains typed controls through saving and reopening a table definition', () => {
    const controls = {
      condition_kind: 'planned' as const,
      factor_version_ids: [],
      sort: {
        kind: 'response' as const,
        response_id: matrix.responses[0].id,
        direction: 'desc' as const,
      },
      value_filter: {
        kind: 'response' as const,
        response_id: matrix.responses[0].id,
        operator: 'gte' as const,
        value: '2.5',
      },
      group_by: 'treatment' as const,
    };
    const selected = {
      ...matrix,
      selection: {
        ...matrix.selection,
        sort_response_id: null,
        direction: 'asc' as const,
        ...controls,
      },
    };
    const { draft } = resultsEvidenceDraft({
      experimentId: matrix.experiment_id,
      matrix: selected,
      title: 'Filtered table',
    });
    const built = buildArtifactSpec(draft);
    if (!built.valid || built.spec.kind !== 'response_table:v1') throw new Error('Expected table');
    expect(built.spec.query).toMatchObject(controls);
    expect(buildArtifactSpec(specToDraft(built.spec))).toEqual(built);
  });

  it('carries the page the reader is looking at', () => {
    const { draft, refusals } = resultsEvidenceDraft({
      experimentId: matrix.experiment_id,
      matrix,
      title: 'Artifact study responses',
    });
    expect(refusals).toEqual([]);
    const built = buildArtifactSpec(draft);
    if (!built.valid || built.spec.kind !== 'response_table:v1') throw new Error('unreachable');
    expect(built.spec.query.experiment_id).toBe(matrix.experiment_id);
    expect(built.spec.query.run_ids).toEqual(matrix.selection.run_ids);
    expect(built.spec.query.response_ids).toEqual([matrix.responses[0].id]);
    expect(built.spec.query.limit).toBe(50);
    expect(built.spec.query.offset).toBe(0);
    expect(built.spec.query.direction).toBe('asc');
  });

  it('refuses to pin a cohort the view did not choose', () => {
    const { draft, refusals } = resultsEvidenceDraft({
      experimentId: matrix.experiment_id,
      matrix: { ...matrix, selection: { ...matrix.selection, run_ids: null } },
      title: 'Artifact study responses',
    });
    expect(refusals).toHaveLength(1);
    expect(refusals[0]).toContain("experiment's own cohort");
    expect(refusals[0]).toContain('2 run IDs on screen');
    const built = buildArtifactSpec(draft);
    if (!built.valid || built.spec.kind !== 'response_table:v1') throw new Error('unreachable');
    expect(built.spec.query.run_ids).toBeNull();
  });

  it('refuses a truncated or partial cohort by name', () => {
    const { refusals } = resultsEvidenceDraft({
      experimentId: matrix.experiment_id,
      matrix: { ...matrix, cohort_complete: false, over_capacity: true },
      title: 'Artifact study responses',
    });
    expect(refusals).toHaveLength(2);
    expect(refusals[0]).toContain('does not carry the whole resolved cohort');
    expect(refusals[1]).toContain('exceeded the prepared-matrix capacity');
  });
});
