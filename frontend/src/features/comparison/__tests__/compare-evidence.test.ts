import { describe, expect, it } from 'vitest';
import { artifactFixture, comparisonFromSeriesFixture } from '@/__tests__/artifact-fixtures';
import { buildArtifactSpec } from '@/features/artifacts/lib/artifact-drafts';
import type { RunComparisonResponse } from '@/lib/api/endpoints/runs';
import { type SeriesPayload, SeriesPayloadSchema } from '@/lib/validation/artifacts.schema';
import {
  type CompareSelection,
  compareEvidenceDraft,
  compareEvidenceTitle,
} from '../lib/compare-evidence';

const payload: SeriesPayload = SeriesPayloadSchema.parse(artifactFixture('timeseries-v1'));

function comparison(overrides: Partial<RunComparisonResponse> = {}): RunComparisonResponse {
  return { ...comparisonFromSeriesFixture(payload), ...overrides };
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

function requireDraft(selection: CompareSelection) {
  const handoff = compareEvidenceDraft(selection);
  if (!handoff) throw new Error('Expected a saveable comparison');
  return handoff;
}

describe('save evidence from Compare', () => {
  it.each([
    { pointCount: 600, downsampled: false },
    { pointCount: 1000, downsampled: false },
    { pointCount: 1500, downsampled: true },
  ])('matches per-run evidence with $pointCount original points', ({ pointCount, downsampled }) => {
    const base = comparison();
    const [first, ...rest] = base.series;
    const series = [{ ...first, original_point_count: pointCount, downsampled }, ...rest];
    const perRun = comparison({
      request: { ...base.request, group_by: 'run', max_points_per_series: 1000 },
      series,
    });
    const grouped = comparison({
      request: { ...base.request, group_by: 'treatment', max_points_per_series: 300 },
      series: [{ ...series[0], downsampled: true }, ...rest],
    });

    const savedPerRun = requireDraft(selection({ comparison: perRun }));
    const saved = requireDraft(selection({ comparison: grouped }));
    expect(savedPerRun.refusals).toEqual(
      downsampled ? [expect.stringContaining('downsampled for display')] : []
    );
    expect(saved.draft).toEqual(savedPerRun.draft);
    expect(saved.refusals).toEqual([
      'The saved selection contains individual runs. Treatment grouping is not saved.',
      ...savedPerRun.refusals,
    ]);
  });

  it('refuses a treatment selection with more than twelve runs', () => {
    const base = comparison();
    const runIds = Array.from({ length: 13 }, (_, index) => `run-${index + 1}`);
    const grouped = comparison({
      request: { ...base.request, group_by: 'treatment', run_ids: runIds },
    });
    expect(compareEvidenceDraft(selection({ comparison: grouped, runIds }))).toBeNull();
  });

  it('carries the exact runs, metric identities, acquisitions, frame and quality', () => {
    const { draft, refusals } = requireDraft(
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
    expect(built.spec.query.event_anchor_kind).toBe('induction');
    expect(built.spec.query.quality).toEqual(['good', 'suspect']);
  });

  it('hands off the second temperature shift and the run that had no anchor', () => {
    const [anchored, missing] = payload.series.map((series) => series.run_id);
    const { draft } = requireDraft(
      selection({
        alignment: 'event:temperature_shift',
        comparison: comparison({
          input_revisions: [
            { run_id: anchored, data_revision: '5' },
            { run_id: missing, data_revision: '9' },
          ],
          event_alignment: {
            rule: 'event_kind_occurrence',
            event_kind: 'temperature_shift',
            occurrence: 'second',
            label: 'Second temperature shift',
            anchors: [
              {
                run_id: anchored,
                event_type: 'temperature_shift',
                status: 'found',
                event_id: '11111111-1111-4111-8111-111111111111',
                event_ts_utc: '2026-08-25T00:00:00Z',
              },
              {
                run_id: missing,
                event_type: 'temperature_shift',
                status: 'missing',
                event_id: null,
                event_ts_utc: null,
              },
            ],
          },
        }),
      })
    );

    const built = buildArtifactSpec(draft);
    if (!built.valid || built.spec.kind !== 'timeseries:v1') throw new Error('unreachable');
    expect(built.spec.query.event_anchor_kind).toBe('temperature_shift');
    expect(built.spec.query.occurrence).toBe('second');
    expect(built.spec.compare_capture?.event_alignment.anchors).toEqual([
      {
        run_id: '64810e7e-e135-4bac-88bb-76d9e68a1663',
        event_type: 'temperature_shift',
        status: 'found',
        event_id: '11111111-1111-4111-8111-111111111111',
        event_ts_utc: '2026-08-25T00:00:00Z',
      },
      {
        run_id: '3f54e5fe-b557-4c42-8ee3-fd0e52d5ba77',
        event_type: 'temperature_shift',
        status: 'missing',
        event_id: null,
        event_ts_utc: null,
      },
    ]);
    expect(built.spec.compare_capture?.input_revisions.map((entry) => entry.data_revision)).toEqual(
      ['5', '9']
    );
  });

  it.each([
    { id: 'inoculation', label: 'Align to inoculation', mode: 'relative', anchor: 'inoculation' },
    { id: 'induction', label: 'Align to induction', mode: 'relative', anchor: 'induction' },
    { id: 'clock', label: 'Clock time', mode: 'absolute', anchor: null },
  ] as const)('saves and shows the page alignment "$label"', ({ id, label, mode, anchor }) => {
    const { draft, summary } = requireDraft(selection({ alignment: id }));
    expect(summary?.alignment).toBe(label);
    const built = buildArtifactSpec(draft);
    if (!built.valid || built.spec.kind !== 'timeseries:v1') throw new Error('unreachable');
    expect(built.spec.query.alignment).toBe(mode);
    expect(built.spec.query.event_anchor_kind ?? null).toBe(anchor);
  });

  it('summarises the selection by name and never by id', () => {
    const { summary } = requireDraft(selection());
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

    const { draft } = requireDraft(selection({ comparison: plotted }));
    const built = buildArtifactSpec(draft);
    if (!built.valid || built.spec.kind !== 'timeseries:v1') throw new Error('unreachable');
    expect(built.spec.query.metric_ids).toEqual([
      '22222222-2222-4222-8222-222222222222',
      '11111111-1111-4111-8111-111111111111',
    ]);
  });

  it('lists a run the library has not named by its place in the cohort', () => {
    const runIds = payload.series.map((series) => series.run_id);
    const { draft, summary } = requireDraft(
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
    const { draft } = requireDraft(
      selection({
        showInvalidated: true,
      })
    );
    const built = buildArtifactSpec(draft);
    if (!built.valid || built.spec.kind !== 'timeseries:v1') throw new Error('unreachable');
    expect(built.spec.query.quality).toEqual(['good', 'suspect', 'bad']);
  });

  it('refuses a mixed-units policy instead of dropping it', () => {
    const { refusals } = requireDraft(
      selection({
        units: 'warn',
      })
    );
    expect(refusals).toHaveLength(1);
    expect(refusals[0]).toContain('mixed-units setting');
  });

  it('names a series whose metric identity could not be resolved', () => {
    const { refusals } = requireDraft(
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
    const { draft, refusals } = requireDraft(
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
    const { draft, refusals } = requireDraft(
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
    const { draft, refusals } = requireDraft(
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
