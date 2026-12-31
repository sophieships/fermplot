import type { RunComparisonResponse } from '@/lib/api/endpoints/runs';
import { fixtureDescriptor } from '@/lib/validation/__tests__/series-fixtures';
import type { TreatmentComparisonPayload } from '@/lib/validation/treatment-comparison.schema';
import { comparisonRequestFixture, runListItemFixture } from './run';

const id = (group: number, index: number) =>
  `${String(group).padStart(8, '0')}-0000-4000-8000-${String(index).padStart(12, '0')}`;

export const TITER_PANEL = '1'.repeat(64);
export const GLUCOSE_PANEL = '2'.repeat(64);
const TITER = 'product_concentration';
const GLUCOSE = 'glucose';
const RUNS = [1, 2, 3, 4, 5].map((index) => ({
  id: id(1, index),
  name: `FP-510-R0${index}`,
  acquisition: id(2, index),
  source: id(3, index),
}));
const [control, high] = [RUNS.slice(0, 3), RUNS.slice(3)];
const ids = (runs: typeof RUNS) => runs.map((run) => run.id);

const statistics = (n: number, mean: number, sd: number | null) => ({
  n,
  mean,
  sd,
  min: n < 2 ? null : mean - 1,
  max: n < 2 ? null : mean + 1,
});

const PANELS = [
  { panel_id: TITER_PANEL, metric_code: TITER, metric_id: id(4, 1), source_kind: 'timeseries' },
  { panel_id: GLUCOSE_PANEL, metric_code: GLUCOSE, metric_id: id(4, 2), source_kind: 'assay' },
] as const;

function line(panel_id: string, treatment_id: string, run_ids: string[], mean: number[]) {
  return {
    panel_id,
    treatment_id,
    run_ids,
    excluded_runs: [] as { run_id: string; reason: 'no_readings' }[],
    n: mean.map(() => run_ids.length),
    mean,
    sd: mean.map(() => (run_ids.length > 1 ? 0.4 : null)),
    min: mean.map((value) => (run_ids.length > 1 ? value - 0.5 : null)),
    max: mean.map((value) => (run_ids.length > 1 ? value + 0.5 : null)),
  };
}

/**
 * A grouped answer with a sensor chart, an assay chart that leaves one run out, and a titer
 * read at 10 h that one run has no value near.
 */
export function reviewedTreatments(): RunComparisonResponse {
  return {
    series_representation: 'acquisition-v2',
    input_revisions: RUNS.map((run) => ({ run_id: run.id, data_revision: '7' })),
    calculation_version: 3,
    catalog_fingerprint: 'a'.repeat(64),
    fingerprint: 'b'.repeat(64),
    request: comparisonRequestFixture({
      run_ids: ids(RUNS),
      metrics: [TITER, GLUCOSE],
      alignment: 'relative',
      event_anchor_kind: null,
      quality: ['good', 'suspect'],
      max_points_per_series: 300,
      group_by: 'treatment',
      at_times: [{ metric_code: TITER, requested_hours: 10 }],
    }),
    events: {},
    event_alignment: null,
    quality_filter: ['good', 'suspect'],
    alignment: {
      mode: 'relative',
      x_field: 'times',
      sparse: true,
      interpolation: 'linear_bracketed',
    },
    runs: RUNS.map((run) => runListItemFixture({ id: run.id, name: run.name })),
    metrics: [
      {
        variable_name: TITER,
        variable_display_name: 'Product Concentration (g/L)',
        units: ['g/L'],
        measurement_category: 'process_variable',
        run_ids: ids(RUNS),
      },
      {
        variable_name: GLUCOSE,
        variable_display_name: 'Glucose (g/L)',
        units: ['g/L'],
        measurement_category: 'offline_assay',
        run_ids: ids(RUNS.slice(0, 4)),
      },
    ],
    series: [],
    assay_series: [],
    missing_series: [],
    quality_exclusions: [],
    eligibility_exclusions: [],
    warnings: [],
    treatments: [
      {
        id: 'control',
        label: 'Control',
        kind: 'planned',
        factor_values: [],
        run_ids: ids(control),
      },
      { id: 'high', label: 'High feed', kind: 'planned', factor_values: [], run_ids: ids(high) },
    ],
    t_quantiles: { 2: 12.7062, 3: 4.30265 },
    treatment_grids: PANELS.map(({ panel_id, ...panel }) => ({
      panel_id,
      panel: {
        ...panel,
        metric_version: 1,
        unit_id: null,
        unit_symbol: 'g/L',
        method: null,
        basis: null,
        frame: 'run_relative',
      },
      times: [0, 12],
    })),
    treatment_series: [
      line(TITER_PANEL, 'control', ids(control), [1.25, 4.5]),
      line(TITER_PANEL, 'high', ids(high), [1.75, 6.5]),
      line(GLUCOSE_PANEL, 'control', ids(control), [20, 11]),
      {
        ...line(GLUCOSE_PANEL, 'high', ids(high.slice(0, 1)), [21, 8]),
        excluded_runs: [{ run_id: high[1].id, reason: 'no_readings' }],
      },
    ],
    treatment_summaries: [
      [TITER_PANEL, 'control', 3, 4.5],
      [TITER_PANEL, 'high', 2, 6.5],
      [GLUCOSE_PANEL, 'control', 3, 11],
      [GLUCOSE_PANEL, 'high', 1, 8],
    ].map(([panel_id, treatment_id, n, mean]) => {
      const cell = statistics(Number(n), Number(mean), Number(n) > 1 ? 0.25 : null);
      return {
        panel_id: String(panel_id),
        treatment_id: String(treatment_id),
        last: cell,
        min: cell,
        max: cell,
        mean: cell,
      };
    }),
    at_time_results: [
      {
        treatment_id: 'control',
        metric_code: TITER,
        requested_hours: 10,
        unit: 'g/L',
        excluded_runs: [],
        ...statistics(3, 3.75, 0.5),
      },
      {
        treatment_id: 'high',
        metric_code: TITER,
        requested_hours: 10,
        unit: 'g/L',
        excluded_runs: [{ run_id: high[1].id, reason: 'out_of_tolerance' }],
        ...statistics(1, 5.25, null),
      },
    ],
  };
}

/** The reviewed titer chart repeated under `count` methods, as Split panels draws them. */
export function titerByMethod(count: number): RunComparisonResponse {
  const live = reviewedTreatments();
  const panels = Array.from({ length: count }, (_, index) => String(index).padStart(64, '0'));
  const [grid] = live.treatment_grids!;
  const repeated = <T extends { panel_id: string }>(entries: readonly T[]) =>
    panels.flatMap((panel_id) =>
      entries
        .filter((entry) => entry.panel_id === TITER_PANEL)
        .map((entry) => ({ ...entry, panel_id }))
    );
  return {
    ...live,
    treatment_grids: panels.map((panel_id, index) => ({
      ...grid,
      panel_id,
      panel: { ...grid.panel, method: `probe ${index + 1}` },
    })),
    treatment_series: repeated(live.treatment_series!),
    treatment_summaries: repeated(live.treatment_summaries!),
  };
}

type Display = TreatmentComparisonPayload['display'];

/** What the server stores for `live`: its own numbers, and the run values behind the table. */
export function frozenTreatments(
  live = reviewedTreatments(),
  display: Partial<Display> = {}
): Record<string, unknown> {
  const { request } = live;
  const kept: Partial<typeof live> = { ...live };
  delete kept.series;
  delete kept.assay_series;
  delete kept.series_representation;
  delete kept.events;
  return {
    ...kept,
    kind: 'treatment_comparison:v1',
    schema_version: 1,
    request: {
      run_ids: request.run_ids,
      metrics: request.metrics,
      alignment: 'relative',
      event_anchor_kind: request.event_anchor_kind,
      quality: request.quality,
      max_points_per_series: request.max_points_per_series,
      compatibility_mode: request.compatibility_mode,
      at_times: request.at_times,
    },
    display: {
      spread: 'sd',
      units: 'strict',
      view: 'grid',
      panel_ids: [TITER_PANEL, GLUCOSE_PANEL],
      summary_columns: [
        { metric_code: TITER, aggregation: 'last' },
        { metric_code: TITER, aggregation: 'at_t', requested_hours: 10 },
      ],
      ...display,
    },
    catalog_rows_fingerprint: 'c'.repeat(64),
    catalogue_epoch: '45',
    experiment: { id: id(5, 1), name: 'FP-510', context_revision: '4' },
    anchor_origin: null,
    occurrence_origin: null,
    runs: RUNS.map((run) => ({
      id: run.id,
      name: run.name,
      data_revision: '7',
      origin_ts_utc: '2026-08-18T06:30:00Z',
      origin_kind: 'recorded',
      view: { ...fixtureDescriptor(run.id).view, run_origin_ts_utc: '2026-08-18T06:30:00Z' },
    })),
    retained_point_count: (live.treatment_series ?? []).reduce(
      (total, { mean }) => total + mean.length,
      0
    ),
    summary_inputs: PANELS.map(({ panel_id }) => ({
      panel_id,
      members: (live.treatment_series ?? [])
        .filter((entry) => entry.panel_id === panel_id)
        .flatMap(({ run_ids }) => run_ids)
        .map((run_id, index) => ({
          run_id,
          acquisition_id: RUNS.find((run) => run.id === run_id)!.acquisition,
          summary: { last: 4.25 + index, min: 1, max: 9.5, mean: 5, last_tie_count: 1 },
        })),
    })),
    time_inputs: [
      {
        metric_code: TITER,
        requested_hours: 10,
        identities: [
          {
            source_kind: 'timeseries',
            metric_version: 1,
            unit_id: null,
            method: null,
            basis: null,
          },
        ],
        cells: RUNS.map((run, index) => {
          const far = run === high[1];
          return {
            run_id: run.id,
            series_count: 1,
            acquisition_id: run.acquisition,
            unit: 'g/L',
            value: far ? null : 3.25 + index / 2,
            observation_hours: far ? 16.5 : 9.75,
            distance_hours: far ? 6.5 : 0.25,
            tie_count: 1,
            reason: far ? 'out_of_tolerance' : null,
            identity: far ? null : 0,
          };
        }),
      },
    ],
    acquisitions: RUNS.map((run) => ({
      ...fixtureDescriptor(run.id).acquisition,
      id: run.acquisition,
      data_source_ids: [run.source],
      manual_entry_ids: [],
    })),
    sources: RUNS.map((run) => ({ data_source_id: run.source, sha256: 'd'.repeat(64) })),
  };
}
