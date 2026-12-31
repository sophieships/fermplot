import type { RunComparisonResponse } from '@/lib/api/endpoints/runs';
import type { PlottableMetric } from '@/lib/plottable-metrics';
import { frameAxisName, withSuffix } from '@/lib/series-identity';
import {
  comparisonRunNames,
  type TreatmentExclusion,
  treatmentExclusions,
} from '@/lib/treatment-exclusions';
import { formatUnitSymbol } from '@/lib/units';
import { anchorEventName } from './compare-alignment';
import type { CohortPanel } from './compare-cohort';
import { type CompareColumn, columnHeaderText, columnKey } from './compare-summary';
import type { TreatmentStatistics } from './treatment-statistics';

export type TreatmentSummaryMetric = Pick<PlottableMetric, 'code' | 'name' | 'unit'>;

interface TreatmentSummaryCell {
  statistics: TreatmentStatistics;
  unit: string | null;
  exclusions: readonly TreatmentExclusion[];
}

export interface TreatmentSummaryColumn {
  column: CompareColumn;
  id: string;
  heading: string;
  panelId?: string;
  cells: ReadonlyMap<string, TreatmentSummaryCell>;
}

/** The plotted panels of a metric, or every panel the server returned when none is plotted. */
function metricPanels(
  comparison: RunComparisonResponse,
  panels: readonly CohortPanel[],
  metricCode: string,
  label: string
) {
  const visible = new Map(
    panels.flatMap((panel) =>
      panel.metricCode === metricCode && panel.treatment
        ? [[panel.treatment.grid.panel_id, panel] as const]
        : []
    )
  );
  const grids = (comparison.treatment_grids ?? []).filter(
    ({ panel, panel_id }) =>
      panel.metric_code === metricCode && (!visible.size || visible.has(panel_id))
  );
  const runNames = comparisonRunNames(comparison);
  return grids.map(({ panel_id: panelId, panel: identity }) => {
    const panel = visible.get(panelId);
    const detail =
      grids.length > 1
        ? [identity.method, identity.basis, panel?.anchorLabel ?? frameAxisName(identity.frame)]
            .filter(Boolean)
            .join(' · ')
        : '';
    return {
      panelId,
      unit: identity.unit_symbol,
      name: detail
        ? withSuffix(panel?.metricName ?? panel?.name ?? label, detail)
        : (panel?.name ?? label),
      exclusions: new Map(
        (comparison.treatment_series ?? [])
          .filter((line) => line.panel_id === panelId)
          .map((line) => [line.treatment_id, treatmentExclusions(line.excluded_runs, runNames)])
      ),
    };
  });
}

export function treatmentSummaryColumns(
  comparison: RunComparisonResponse,
  panels: readonly CohortPanel[],
  columns: readonly CompareColumn[],
  metrics: readonly TreatmentSummaryMetric[]
): TreatmentSummaryColumn[] {
  const runNames = comparisonRunNames(comparison);
  return columns.flatMap((column) => {
    const { metricCode, aggregation, atHours = 0 } = column;
    const key = columnKey(column);
    const metric = metrics.find(({ code }) => code === metricCode);
    const label = metric?.name ?? metricCode;
    if (aggregation === 'at_t') {
      const results = (comparison.at_time_results ?? [])
        .filter((entry) => 'treatment_id' in entry)
        .filter((entry) => entry.metric_code === metricCode && entry.requested_hours === atHours);
      return [
        {
          column,
          id: key,
          heading: columnHeaderText(label, null, column, anchorEventName(comparison)),
          cells: new Map(
            results.map((entry) => [
              entry.treatment_id,
              {
                statistics: entry,
                unit: entry.unit,
                exclusions: treatmentExclusions(entry.excluded_runs, runNames),
              },
            ])
          ),
        },
      ];
    }
    const matching = metricPanels(comparison, panels, metricCode, label);
    if (matching.length === 0) {
      return [
        {
          column,
          id: key,
          heading: columnHeaderText(label, metric?.unit ?? null, column),
          cells: new Map(),
        },
      ];
    }
    return matching.map(({ panelId, unit, name, exclusions }) => ({
      column,
      id: JSON.stringify([key, panelId]),
      panelId,
      heading: columnHeaderText(name, unit, column),
      cells: new Map(
        (comparison.treatment_summaries ?? [])
          .filter((entry) => entry.panel_id === panelId)
          .map((entry) => [
            entry.treatment_id,
            {
              statistics: entry[aggregation],
              unit,
              exclusions: exclusions.get(entry.treatment_id) ?? [],
            },
          ])
      ),
    }));
  });
}

export interface TreatmentExclusionGroup {
  id: string;
  result: string;
  scope: 'whole series' | 'requested time';
  treatment: string;
  runs: readonly TreatmentExclusion[];
}

/** Exclusions behind the plotted panels and the at-time columns, each under its own result. */
export function treatmentExclusionGroups(
  comparison: RunComparisonResponse,
  panels: readonly CohortPanel[],
  columns: readonly TreatmentSummaryColumn[],
  metrics: readonly TreatmentSummaryMetric[]
): TreatmentExclusionGroup[] {
  const results = [
    ...metrics.flatMap(({ code, name: label }) =>
      metricPanels(comparison, panels, code, label).map(({ panelId, unit, name, exclusions }) => {
        const symbol = formatUnitSymbol(unit);
        return {
          id: panelId,
          result: symbol ? `${name} (${symbol})` : name,
          scope: 'whole series' as const,
          runsOf: (treatment: string) => exclusions.get(treatment),
        };
      })
    ),
    ...columns
      .filter(({ column }) => column.aggregation === 'at_t')
      .map(({ id, heading, cells }) => ({
        id,
        result: heading,
        scope: 'requested time' as const,
        runsOf: (treatment: string) => cells.get(treatment)?.exclusions,
      })),
  ];
  return results.flatMap(({ id, result, scope, runsOf }) =>
    (comparison.treatments ?? []).flatMap((treatment) => {
      const runs = runsOf(treatment.id) ?? [];
      return runs.length
        ? [
            {
              id: JSON.stringify([id, treatment.id]),
              result,
              scope,
              treatment: treatment.label,
              runs,
            },
          ]
        : [];
    })
  );
}
