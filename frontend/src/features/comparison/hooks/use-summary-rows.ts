import { type RefObject, useMemo } from 'react';
import type { RunComparisonResponse, RunSummary } from '@/lib/api/endpoints/runs';
import { humanizeCode } from '@/lib/status';
import { exclusionReasonLabels } from '@/lib/treatment-exclusions';
import { formatUnitSymbol } from '@/lib/units';
import type { CohortRun } from '../components/cohort-strip';
import type { CohortPanel, CohortRunSeries } from '../lib/compare-cohort';
import {
  type AtTimeResult,
  type CompareAggregation,
  type CompareColumn,
  type ComparisonTimeResult,
  columnKey,
  type MeetingSheet,
  plottedUnits,
  type SummaryCell,
} from '../lib/compare-summary';
import type { MeetingColumn } from '../lib/meeting-columns';

function emptyCellNote({ reason, series_count, tie_count }: AtTimeResult): string | null {
  if (reason === null) return null;
  if (reason === 'multiple_series') return `${series_count} series · withheld`;
  if (reason === 'tie') return `${tie_count} tied`;
  return exclusionReasonLabels[reason];
}

export interface SummaryRow {
  run: CohortRun;
  summary: RunSummary | undefined;
  durationHours: number | null;
  rawPoints: number;
  cells: Record<string, SummaryCell>;
}

export interface CohortSummaryTableProps {
  meetingRef?: RefObject<(() => MeetingSheet) | null>;
  comparisonRuns?: RunSummary[];
  missing?: RunComparisonResponse['missing_series'];
  catalog?: string;
  cohort: readonly CohortRun[];
  runsById: ReadonlyMap<string, RunSummary>;
  panels: readonly CohortPanel[];
  metricOptions: readonly { code: string; name: string; unit: string | null }[];
  plottedMetrics: CohortSummaryTableProps['metricOptions'];
  atTimeResults?: readonly ComparisonTimeResult[];
  anchorEvent?: string | null;
  loading?: boolean;
  columns: readonly CompareColumn[];
  onColumnsChange: (columns: readonly CompareColumn[]) => void;
  slotColor: (slot: number) => string;
  failedRunIds: ReadonlySet<string>;
  seriesCounts: ReadonlyMap<string, number>;
}

function readingSource(series?: CohortRunSeries) {
  if (!series?.descriptor) return undefined;
  const { acquisition, method, basis } = series.descriptor;
  const kind = acquisition.source_kind === 'assay' ? 'Assay' : 'Probe';
  return [kind, method, basis].filter(Boolean).join(' · ');
}

function fileClockLabel(series?: CohortRunSeries) {
  const descriptor = series?.descriptor;
  return descriptor?.acquisition.native_origin.kind === 'source_relative' &&
    descriptor.view.run_origin_kind !== 'declared'
    ? ' on file clock'
    : '';
}

function readingTime(series: CohortRunSeries, method: Exclude<CompareAggregation, 'at_t'>) {
  const s = series.summary;
  if (!s || s.last_hours == null) return undefined;
  const frame =
    s.hours_basis === 'first_sample'
      ? ' from first sample'
      : s.hours_basis === 'anchor'
        ? ' from anchor'
        : fileClockLabel(series);
  const hours =
    method === 'mean' ? `${s.first_hours}–${s.last_hours}` : s[`${method}_hours` as const];
  return `${hours} h${frame}`;
}

export function useSummaryRows(
  {
    cohort,
    runsById,
    columns,
    plottedMetrics,
    atTimeResults,
    anchorEvent,
    loading,
    panels,
    failedRunIds,
    missing,
    seriesCounts,
  }: CohortSummaryTableProps,
  calculations: MeetingColumn[]
) {
  const panelByCode = useMemo(() => new Map(panels.map((panel) => [panel.code, panel])), [panels]);
  const unitsByMetric = useMemo(() => plottedUnits(panels), [panels]);
  const atTimeByCell = useMemo(
    () =>
      new Map(
        atTimeResults
          ?.filter((result) => 'run_id' in result)
          .map((result) => [
            JSON.stringify([result.run_id, result.metric_code, result.requested_hours]),
            result,
          ])
      ),
    [atTimeResults]
  );

  const data: SummaryRow[] = useMemo(
    () =>
      cohort.map((run) => {
        const cells: Record<string, SummaryCell> = {};
        for (const column of columns) {
          if (column.aggregation === 'at_t') {
            const canRead = plottedMetrics.some((metric) => metric.code === column.metricCode);
            const cellKey = JSON.stringify([run.id, column.metricCode, column.atHours ?? 0]);
            const atTime = canRead ? atTimeByCell.get(cellKey) : undefined;
            const value = atTime?.value ?? null;
            const symbol = formatUnitSymbol(atTime?.unit);
            // Strict units leave a run off every panel, and its value out of the table.
            if (value !== null && unitsByMetric.get(column.metricCode)?.has(symbol) === false) {
              cells[columnKey(column)] = { value: null, note: symbol ?? 'no unit' };
              continue;
            }
            let note: string | null = 'not plotted';
            if (atTime) note = emptyCellNote(atTime);
            else if (canRead) note = loading ? 'Loading…' : 'Unavailable';
            const partner = panels
              .filter((p) => p.metricCode === column.metricCode)
              .flatMap((p) => p.series)
              .find((s) => s.runId === run.id && s.acquisitionId === atTime?.acquisition_id);
            cells[columnKey(column)] = {
              value,
              unit: atTime?.unit,
              note,
              atTime,
              source: readingSource(partner),
              time:
                atTime?.observation_hours != null
                  ? `${atTime.observation_hours} h${anchorEvent ? ' from ' + anchorEvent : fileClockLabel(partner)}`
                  : 'Time unavailable',
            };
            continue;
          }
          if (!plottedMetrics.some((metric) => metric.code === column.metricCode)) {
            cells[columnKey(column)] = { value: null, note: 'not plotted' };
            continue;
          }
          const panel = panelByCode.get(column.metricCode);
          const matches = panels
            .filter((entry) => entry.metricCode === column.metricCode)
            .flatMap((entry) => entry.series.filter((series) => series.runId === run.id));
          const count = seriesCounts.get(JSON.stringify([run.id, column.metricCode])) ?? 0;
          const series = matches.length === 1 ? matches[0] : undefined;
          const reason = missing?.find(
            (m) => m.run_id === run.id && m.variable_name === column.metricCode
          )?.reason;
          if (!series && count <= 1 && reason) {
            cells[columnKey(column)] = { value: null, note: humanizeCode(reason) };
          } else if (failedRunIds.has(run.id)) {
            cells[columnKey(column)] = { value: null, note: 'not loaded' };
          } else if (count > 1) {
            cells[columnKey(column)] = { value: null, note: `${count} series · withheld` };
          } else if (!series || count !== 1) {
            const excluded = panel?.excluded.find((entry) => entry.runId === run.id);
            cells[columnKey(column)] = {
              value: null,
              note: excluded ? (formatUnitSymbol(excluded.unit) ?? 'no unit') : 'no series',
            };
          } else {
            const ties = series.summary?.last_tie_count ?? 0;
            cells[columnKey(column)] = {
              value: series.summary?.[column.aggregation] ?? null,
              unit: series.unit,
              source: readingSource(series),
              time: readingTime(series, column.aggregation),
              note:
                column.aggregation === 'last' && ties > 1
                  ? `${ties} tied`
                  : !series.summary
                    ? 'No eligible readings'
                    : null,
            };
          }
        }
        for (const column of calculations) {
          cells[column.key] = column.cells.get(run.id) ?? { value: null, note: 'Not declared' };
        }
        const summary = runsById.get(run.id);
        return {
          run,
          summary,
          durationHours: summary?.duration_hours ?? null,
          rawPoints: panels.reduce((total, panel) => {
            return (
              total +
              panel.series
                .filter((entry) => entry.runId === run.id)
                .reduce((sum, entry) => sum + entry.originalPointCount, 0)
            );
          }, 0),
          cells,
        };
      }),
    [
      calculations,
      anchorEvent,
      cohort,
      runsById,
      columns,
      plottedMetrics,
      atTimeByCell,
      unitsByMetric,
      loading,
      panelByCode,
      panels,
      failedRunIds,
      missing,
      seriesCounts,
    ]
  );

  const rows = useMemo(() => {
    const sources = new Map<string, Set<string>>();
    for (const row of data)
      for (const [key, c] of Object.entries(row.cells)) {
        if (c.value !== null && c.source)
          sources.set(key, (sources.get(key) ?? new Set()).add(c.source));
      }
    return data.map((row) => ({
      ...row,
      cells: Object.fromEntries(
        Object.entries(row.cells).map(([key, cell]) => [
          key,
          { ...cell, mixedSource: (sources.get(key)?.size ?? 0) > 1 },
        ])
      ),
    }));
  }, [data]);
  return { data: rows, unitsByMetric };
}
