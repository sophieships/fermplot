import { describe, expect, it } from 'vitest';
import { artifactFixture } from '@/__tests__/artifact-fixtures';
import { buildArtifactSpec } from '@/features/artifacts/lib/artifact-drafts';
import type { RunComparisonResponse } from '@/lib/api/endpoints/runs';
import { SeriesPayloadSchema, type SeriesPayload } from '@/lib/validation/artifacts.schema';
import {
  type CompareSelection,
  compareEvidenceDraft,
  compareEvidenceTitle,
} from '../lib/compare-evidence';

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
    expect(built.spec.query.run_ids).toEqual([
      '64810e7e-e135-4bac-88bb-76d9e68a1663',
      '3f54e5fe-b557-4c42-8ee3-fd0e52d5ba77',
    ]);
    expect(built.spec.query.metric_ids).toEqual(['ceb01767-16e4-4cfe-a0b7-fa1baad2b4a3']);
    expect(built.spec.query.acquisition_ids).toEqual([
      '2063e62a-a9f3-4afd-a7ac-568b4ec09b9c',
      '878dd345-bf4d-4101-9801-f32991b8334b',
    ]);
    expect(built.spec.query.event_anchor).toBe('induction');
    expect(built.spec.query.quality).toEqual(['good', 'suspect']);
  });

  it.each([
    { id: 'inoculation', label: 'Align to inoculation', mode: 'relative', anchor: 'inoculation' },
    { id: 'induction', label: 'Align to induction', mode: 'relative', anchor: 'induction' },
    { id: 'clock', label: 'Clock time', mode: 'absolute', anchor: null },
  ] as const)('saves and shows the page alignment "$label"', ({ id, label, mode, anchor }) => {
    const { draft, summary } = compareEvidenceDraft(selection({ alignment: id }));
    expect(summary?.alignment).toBe(label);
    const built = buildArtifactSpec(draft);
    if (!built.valid || built.spec.kind !== 'timeseries:v1') throw new Error('unreachable');
    expect(built.spec.query.alignment).toBe(mode);
    expect(built.spec.query.event_anchor ?? null).toBe(anchor);
  });

  it('summarises the selection by name and never by id', () => {
    const { summary } = compareEvidenceDraft(selection());
    expect(summary).toEqual({
      runs: ['Run 1', 'Run 2'],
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
    expect(built.spec.query.metric_ids).toEqual([
      '22222222-2222-4222-8222-222222222222',
      '11111111-1111-4111-8111-111111111111',
    ]);
  });

  it('lists a run the library has not named by its place in the cohort', () => {
    const runIds = payload.series.map((series) => series.run_id);
    const { draft, summary } = compareEvidenceDraft(
      selection({ runNames: new Map([[runIds[0], 'ECP101-U01']]) })
    );
    expect(summary?.runs).toEqual(['ECP101-U01', 'Run 2']);
    const built = buildArtifactSpec(draft);
    if (!built.valid || built.spec.kind !== 'timeseries:v1') throw new Error('unreachable');
    expect(built.spec.query.run_ids).toHaveLength(2);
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
    expect(refusals[0]).not.toContain('64810e7e-e135-4bac-88bb-76d9e68a1663');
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
      'ceb01767-16e4-4cfe-a0b7-fa1baad2b4a3',
      'd0a6a4d1-5f4d-4a0e-9b62-1f5b02e02f21',
    ]);
    expect(built.spec.query.acquisition_ids).toContain('e2c9f0b6-2f2a-4c31-9a44-8f2b9a1c77d3');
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
