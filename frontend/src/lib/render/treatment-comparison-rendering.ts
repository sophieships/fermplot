import { countLabel } from '@/lib/count-label';
import { formatMeasurementValue, NO_VALUE } from '@/lib/format-measurement';
import { formatTimestampIn } from '@/lib/format-timestamp';
import { comparisonRunNames, exclusionReasonLabels } from '@/lib/treatment-exclusions';
import { formatMetricLabel, formatUnitSymbol, metricNameWithoutUnit } from '@/lib/units';
import type { TreatmentComparisonPayload } from '@/lib/validation/treatment-comparison.schema';
import type {
  RenderCell,
  RenderFact,
  RenderNotice,
  RenderOptions,
  RenderTable,
} from './artifact-rendering';
import { cautionStatus } from './render-status';

function textCell(text: string, extra: Partial<RenderCell> = {}): RenderCell {
  return { text, value: null, detail: null, status: null, ...extra };
}

function numberCell(value: number | null, detail: string | null = null): RenderCell {
  return textCell(value === null ? NO_VALUE : formatMeasurementValue(value), { value, detail });
}

function reasonStatus(reason: keyof typeof exclusionReasonLabels) {
  return cautionStatus(exclusionReasonLabels[reason]);
}

function displayName(payload: TreatmentComparisonPayload, code: string): string {
  return (
    payload.metrics.find(({ variable_name }) => variable_name === code)?.variable_display_name ??
    code
  );
}

/** Each chart's metric and unit, with what tells it apart when a metric has more than one. */
function panelLabels(payload: TreatmentComparisonPayload): Map<string, string> {
  return new Map(
    payload.treatment_grids.map(({ panel_id, panel }) => {
      const label = formatMetricLabel(
        metricNameWithoutUnit(displayName(payload, panel.metric_code), panel.unit_symbol),
        formatUnitSymbol(panel.unit_symbol)
      );
      const shared = payload.treatment_grids.some(
        (other) => other.panel_id !== panel_id && other.panel.metric_code === panel.metric_code
      );
      const detail = shared
        ? [panel.source_kind === 'assay' ? 'assay' : 'sensor', panel.method, panel.basis]
        : [];
      return [panel_id, [label, ...detail].filter(Boolean).join(' · ')];
    })
  );
}

function memberCells(payload: TreatmentComparisonPayload) {
  const runNames = comparisonRunNames(payload);
  const treatmentOf = new Map(
    payload.treatments.flatMap(({ label, run_ids }) => run_ids.map((id) => [id, label] as const))
  );
  const acquisitions = new Map(payload.acquisitions.map((entry) => [entry.id, entry]));
  const checksums = new Map(
    payload.sources.map(({ data_source_id, sha256 }) => [data_source_id, sha256])
  );
  const provenance = (acquisitionId: string | null): RenderFact[] | undefined => {
    if (acquisitionId === null) return undefined;
    const acquisition = acquisitions.get(acquisitionId);
    const files = acquisition?.data_source_ids ?? [];
    const entries = acquisition?.manual_entry_ids ?? [];
    const numbered = (ids: readonly string[], index: number) =>
      ids.length > 1 ? ` ${index + 1}` : '';
    return [
      { label: 'Acquisition', value: acquisitionId },
      ...entries.map((id, index) => ({
        label: `Manual entry${numbered(entries, index)}`,
        value: id,
      })),
      ...files.flatMap((id, index) => {
        const which = numbered(files, index);
        const sha256 = checksums.get(id);
        return [
          { label: `Source file${which}`, value: id },
          ...(sha256 ? [{ label: `Source checksum${which}`, value: sha256 }] : []),
        ];
      }),
    ];
  };
  return (runId: string, acquisitionId: string | null) => [
    textCell(treatmentOf.get(runId) ?? NO_VALUE),
    textCell(runNames.get(runId) ?? runId, { provenance: provenance(acquisitionId) }),
  ];
}

function membershipTable(
  payload: TreatmentComparisonPayload,
  { timeZone }: RenderOptions
): RenderTable {
  const runs = new Map(payload.runs.map((run) => [run.id, run]));
  return {
    caption: 'Runs in each treatment',
    columns: [
      { key: 'treatment', label: 'Treatment', unit: null, numeric: false },
      { key: 'run', label: 'Run', unit: null, numeric: false },
      { key: 'revision', label: 'Data revision', unit: null, numeric: true },
      { key: 'zero', label: 'Hour zero', unit: null, numeric: false },
    ],
    rows: payload.treatments.flatMap(({ id, label, run_ids }) =>
      run_ids.map((runId) => {
        const run = runs.get(runId);
        const zero = payload.event_alignment
          ? run?.view.anchor_ts_utc
          : run?.view.run_origin_ts_utc;
        return {
          key: `${id}:${runId}`,
          cells: [
            textCell(label),
            textCell(run?.name ?? runId, { provenance: [{ label: 'Run', value: runId }] }),
            textCell(run?.data_revision ?? NO_VALUE),
            textCell(zero ? formatTimestampIn(zero, timeZone, { seconds: true }) : NO_VALUE),
          ],
        };
      })
    ),
  };
}

function summaryInputTable(
  payload: TreatmentComparisonPayload,
  members: ReturnType<typeof memberCells>
): RenderTable {
  const labels = panelLabels(payload);
  const drawn = payload.display.panel_ids;
  const undrawn = payload.treatment_grids
    .map(({ panel_id }) => panel_id)
    .filter((id) => !drawn.includes(id));
  return {
    caption: 'Run values behind the summary',
    columns: [
      { key: 'metric', label: 'Metric', unit: null, numeric: false },
      { key: 'treatment', label: 'Treatment', unit: null, numeric: false },
      { key: 'run', label: 'Run', unit: null, numeric: false },
      { key: 'last', label: 'Final', unit: null, numeric: true },
      { key: 'min', label: 'Min', unit: null, numeric: true },
      { key: 'max', label: 'Max', unit: null, numeric: true },
      { key: 'mean', label: 'Mean', unit: null, numeric: true },
      { key: 'excluded', label: 'Excluded', unit: null, numeric: false },
    ],
    rows: [...drawn, ...undrawn].flatMap((panelId) => {
      const metric = textCell(labels.get(panelId) ?? panelId, {
        detail: drawn.includes(panelId) ? null : 'Not drawn',
      });
      const inputs =
        payload.summary_inputs.find(({ panel_id }) => panel_id === panelId)?.members ?? [];
      const excluded = payload.treatment_series
        .filter(({ panel_id }) => panel_id === panelId)
        .flatMap(({ excluded_runs }) => excluded_runs);
      return [
        ...inputs.map(({ run_id, acquisition_id, summary }) => ({
          key: `${panelId}:${run_id}`,
          cells: [
            metric,
            ...members(run_id, acquisition_id),
            numberCell(
              summary?.last ?? null,
              summary && summary.last_tie_count > 1
                ? `${summary.last_tie_count} readings at the final time`
                : null
            ),
            numberCell(summary?.min ?? null),
            numberCell(summary?.max ?? null),
            numberCell(summary?.mean ?? null),
            textCell(''),
          ],
        })),
        ...excluded.map(({ run_id, reason }) => ({
          key: `${panelId}:${run_id}:excluded`,
          cells: [
            metric,
            ...members(run_id, null),
            ...[0, 1, 2, 3].map(() => textCell(NO_VALUE)),
            textCell('', { status: reasonStatus(reason) }),
          ],
        })),
      ];
    }),
  };
}

function requestedTimeTable(
  payload: TreatmentComparisonPayload,
  members: ReturnType<typeof memberCells>
): RenderTable {
  return {
    caption: 'Readings at requested times',
    columns: [
      { key: 'metric', label: 'Metric', unit: null, numeric: false },
      { key: 'requested', label: 'Requested', unit: 'h', numeric: true },
      { key: 'treatment', label: 'Treatment', unit: null, numeric: false },
      { key: 'run', label: 'Run', unit: null, numeric: false },
      { key: 'value', label: 'Reading', unit: null, numeric: true },
      { key: 'observed', label: 'Read at', unit: 'h', numeric: true },
      { key: 'excluded', label: 'Excluded', unit: null, numeric: false },
    ],
    rows: payload.time_inputs.flatMap(({ metric_code, requested_hours, cells }) => {
      // A reading can be usable alone and still be left out of its treatment.
      const excluded = new Map(
        payload.at_time_results
          .filter(
            (result) =>
              result.metric_code === metric_code && result.requested_hours === requested_hours
          )
          .flatMap((result) => result.excluded_runs.map(({ run_id, reason }) => [run_id, reason]))
      );
      return cells.map((cell) => {
        const reason = excluded.get(cell.run_id) ?? cell.reason;
        const unit = formatUnitSymbol(cell.unit);
        const reading = numberCell(cell.value);
        return {
          key: `${metric_code}:${requested_hours}:${cell.run_id}`,
          cells: [
            textCell(displayName(payload, metric_code)),
            numberCell(requested_hours),
            ...members(cell.run_id, cell.acquisition_id),
            cell.value !== null && unit ? { ...reading, text: `${reading.text} ${unit}` } : reading,
            numberCell(cell.observation_hours),
            textCell('', { status: reason ? reasonStatus(reason) : null }),
          ],
        };
      });
    }),
  };
}

/** The stored inputs behind the lines and the table, for checking them without the live data. */
export function treatmentComparisonTables(
  payload: TreatmentComparisonPayload,
  options: RenderOptions
): RenderTable[] {
  const members = memberCells(payload);
  return [
    membershipTable(payload, options),
    summaryInputTable(payload, members),
    ...(payload.time_inputs.length > 0 ? [requestedTimeTable(payload, members)] : []),
  ];
}

export function treatmentComparisonFacts(payload: TreatmentComparisonPayload): RenderFact[] {
  const anchor = payload.event_alignment?.label ?? payload.event_alignment?.event_kind;
  const aligned = payload.treatment_grids.some(({ panel }) => panel.frame === 'anchor_relative');
  return [
    { label: 'Experiment', value: payload.experiment.name },
    {
      label: 'Runs',
      value: `${countLabel(payload.runs.length, 'run')} in ${countLabel(payload.treatments.length, 'treatment')}`,
    },
    {
      label: 'Frame',
      value: aligned
        ? `Hours from ${anchor ?? 'the anchor event'}`
        : 'Elapsed hours from each run’s own start',
    },
    { label: 'Quality filter', value: payload.quality_filter.join(', ') },
    {
      label: 'Mixed units',
      value: payload.display.units === 'warn' ? 'Split panels' : 'Excluded',
    },
    {
      label: 'Stored evidence',
      value:
        'Treatment lines as drawn, and the run values behind each table cell. Individual run lines are not stored.',
    },
    { label: 'Source files', value: `${payload.sources.length} with checksums` },
    { label: 'Calculation version', value: String(payload.calculation_version) },
    { label: 'Comparison fingerprint', value: payload.fingerprint },
    { label: 'Catalog fingerprint', value: payload.catalog_fingerprint },
  ];
}

export function treatmentComparisonNotices(payload: TreatmentComparisonPayload): RenderNotice[] {
  if (!payload.quality_filter.includes('bad')) return [];
  return [
    {
      code: 'invalidated_included',
      status: cautionStatus('Diagnostic'),
      message: 'Invalidated data is included in these results.',
    },
  ];
}
