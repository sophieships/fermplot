import { matchesScaleSnapshot, type RunScale } from '@/lib/api/endpoints/run-scale';
import { type QuantityRead, type RunSummary, runsAPI } from '@/lib/api/endpoints/runs';
import { type PreparedStudy, studyResultsAPI } from '@/lib/api/endpoints/study-results';
import { jobFailureText, reasonLabel } from '@/lib/results-display';
import { sortedJson } from '@/lib/sorted-json';
import { humanizeCode } from '@/lib/status';
import type { SummaryCell } from './compare-summary';

export type MeetingColumn = {
  key: string;
  name: string;
  cells: Map<string, SummaryCell>;
};

function definition(spec: unknown) {
  const sources = new Set<string>();
  let operation: string | undefined;
  function identity(item: unknown): unknown {
    if (Array.isArray(item)) return item.map(identity);
    if (!item || typeof item !== 'object') return item;
    const kept: Record<string, unknown> = {};
    for (const [key, value] of Object.entries(item)) {
      if (key === 'acquisition_selection') continue;
      if (key === 'operation' && typeof value === 'string') operation = value;
      if (key === 'source_kind') sources.add(value === 'assay_results' ? 'Assay' : 'Probe');
      kept[key] = identity(value);
    }
    return kept;
  }
  const key = identity(spec);
  return { key, operation, source: 'Calculated · ' + [...sources].sort().join(' + ') };
}

function span(start?: number | null, end?: number | null) {
  return start == null || end == null ? 'All readings' : `${start}–${end} h`;
}

function runColumn(columns: Map<string, MeetingColumn>, id: string, q: QuantityRead) {
  const { spec, published } = q;
  const value = published?.value;
  const result = value?.result;
  const input = definition(spec);
  const key = sortedJson([q.name, input.key]);
  const method = input.operation ?? spec.calculation.method;
  const name = `${q.name} · ${humanizeCode(method.split(':')[0])}`;
  const column = columns.get(key) ?? { key, name, cells: new Map() };
  const note =
    q.state !== 'succeeded'
      ? q.failure
        ? jobFailureText(q.failure)
        : reasonLabel(q.state)
      : !published
        ? 'Not computed'
        : published.stale_reasons.length
          ? 'Stale'
          : result?.reason
            ? reasonLabel(result.reason)
            : null;
  const window = value && 'window' in value ? value.window : null;
  const time = result?.time_hours ?? window?.event_hours;
  const balance = value && 'inputs' in value ? value.result : null;
  column.cells.set(id, {
    value: note || result?.outcome !== 'value' ? null : (result.value ?? null),
    unit: balance?.basis ?? balance?.unit ?? (value && 'unit' in value ? value.unit : null),
    source: input.source,
    time:
      time != null
        ? `${time} h`
        : span(
            balance?.actual_start_hours ?? window?.start_hours,
            balance?.actual_end_hours ?? window?.end_hours
          ),
    note: note ?? (result?.outcome === 'bounded' ? 'Bounded result' : null),
  });
  columns.set(key, column);
}

function studyColumns(
  columns: Map<string, MeetingColumn>,
  study: PreparedStudy,
  runs: RunSummary[]
) {
  for (const response of study.responses) {
    const spec = study.specs.find((s) => s.id === response.spec_version_id)?.spec;
    if (!spec) continue;
    const key = response.spec_version_id;
    const cells = new Map<string, SummaryCell>();
    const { source } = definition(spec);
    for (const row of study.rows) {
      const cell = row.cells.find((c) => c.response_id === response.id);
      if (!cell) continue;
      const scalar = cell.scalar;
      const balance = scalar && 'schema_version' in scalar ? scalar : null;
      const window = cell.evidence?.window;
      const note =
        row.data_revision !== runs.find((r) => r.id === row.id)?.data_revision
          ? 'Run changed'
          : cell.freshness !== 'current'
            ? reasonLabel(cell.unavailable_reason ?? cell.freshness)
            : scalar?.reason
              ? reasonLabel(scalar.reason)
              : scalar?.outcome !== 'value'
                ? 'No point value'
                : null;
      cells.set(row.id, {
        value: note ? null : (scalar?.value ?? null),
        unit: balance?.basis ?? balance?.unit ?? cell.evidence?.output_unit?.symbol,
        source,
        time:
          scalar?.time_hours != null
            ? `${scalar.time_hours} h`
            : span(
                balance?.actual_start_hours ?? window?.start_hours,
                balance?.actual_end_hours ?? window?.end_hours
              ),
        note,
      });
    }
    columns.set(key, { key, name: `${response.label} · ${study.experiment_name}`, cells });
  }
}

function equipmentColumns(columns: Map<string, MeetingColumn>, scales: Map<string, RunScale>) {
  for (const [id, scale] of scales)
    for (const mean of scale.means) {
      const key = 'scale:' + mean.metric;
      const col = columns.get(key) ?? {
        key,
        name: mean.label + ' · Window mean',
        cells: new Map(),
      };
      col.cells.set(id, {
        value: mean.reason ? null : mean.value,
        unit: mean.unit,
        source: 'Calculated · Probe',
        time: span(scale.window?.start_hours, scale.window?.end_hours),
        note: mean.reason,
        detail: [
          `${mean.readings} readings · ${mean.skipped} skipped`,
          ...scale.assumptions,
          scale.warning,
        ]
          .filter(Boolean)
          .join(' · '),
      });
      columns.set(key, col);
    }
  for (const [id, scale] of scales)
    for (const col of columns.values()) {
      if (col.key.startsWith('scale:') && !col.cells.has(id))
        col.cells.set(id, {
          value: null,
          note: !scale.vessel_id
            ? 'No vessel'
            : !scale.window
              ? 'No saved window'
              : 'No suitable channel',
        });
    }
}

export async function meetingColumns(
  runs: RunSummary[],
  catalog: string,
  signal: AbortSignal,
  readScale: (run: RunSummary) => Promise<RunScale>
) {
  const columns = new Map<string, MeetingColumn>();
  const experiments = new Map<string, string[]>();
  for (const run of runs) {
    if (run.experiment_id)
      experiments.set(run.experiment_id, [...(experiments.get(run.experiment_id) ?? []), run.id]);
  }
  const [quantities, scales, studies] = await Promise.all([
    Promise.allSettled(runs.map((run) => runsAPI.quantities(run.id, { signal }))),
    Promise.allSettled(runs.map(readScale)),
    Promise.allSettled(
      [...experiments].map(([id, ids]) =>
        studyResultsAPI.matrix(id, { run_ids: ids, limit: ids.length, offset: 0 }, { signal })
      )
    ),
  ]);
  const failures = new Set<string>();
  for (const [i, list] of quantities.entries()) {
    if (list.status === 'rejected') failures.add(runs[i].id);
    else for (const q of list.value) runColumn(columns, runs[i].id, q);
  }
  for (const id of failures)
    for (const col of columns.values())
      col.cells.set(id, { value: null, note: 'Quantities unavailable' });
  for (const study of studies)
    if (study.status === 'fulfilled') studyColumns(columns, study.value, runs);
  const available = new Map<string, RunScale>();
  scales.forEach((s, i) => {
    if (s.status === 'fulfilled' && matchesScaleSnapshot(s.value, runs[i].data_revision, catalog))
      available.set(runs[i].id, s.value);
  });
  equipmentColumns(columns, available);
  for (const run of runs)
    if (!available.has(run.id))
      for (const col of columns.values()) {
        if (col.key.startsWith('scale:'))
          col.cells.set(run.id, { value: null, note: 'Scale unavailable' });
      }
  const incomplete =
    failures.size > 0 ||
    available.size < runs.length ||
    studies.some((s) => s.status === 'rejected');
  return { columns: [...columns.values()], incomplete };
}
