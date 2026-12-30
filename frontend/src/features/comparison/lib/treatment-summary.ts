import type { RunComparisonResponse } from '@/lib/api/endpoints/runs';
import type { PlottableMetric } from '@/lib/plottable-metrics';
import { frameAxisName } from '@/lib/series-identity';
import { anchorEventName } from './compare-alignment';
import type { CohortPanel } from './compare-cohort';
import { type CompareColumn, columnHeaderText, columnKey } from './compare-summary';
import type { TreatmentStatistics } from './treatment-statistics';

export type TreatmentSummaryMetric = Pick<PlottableMetric, 'code' | 'name' | 'unit'>;

export interface TreatmentSummaryColumn {
  column: CompareColumn;
  id: string;
  heading: string;
  panelId?: string;
  cells: ReadonlyMap<string, { statistics: TreatmentStatistics; unit: string | null }>;
}

export function treatmentSummaryColumns(
  comparison: RunComparisonResponse,
  panels: readonly CohortPanel[],
  columns: readonly CompareColumn[],
  metrics: readonly TreatmentSummaryMetric[]
): TreatmentSummaryColumn[] {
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
            results.map((entry) => [entry.treatment_id, { statistics: entry, unit: entry.unit }])
          ),
        },
      ];
    }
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
    if (grids.length === 0) {
      return [
        {
          column,
          id: key,
          heading: columnHeaderText(label, metric?.unit ?? null, column),
          cells: new Map(),
        },
      ];
    }
    return grids.map(({ panel_id: panelId, panel: identity }) => {
      const panel = visible.get(panelId);
      const unit = identity.unit_symbol;
      const detail =
        grids.length > 1
          ? [identity.method, identity.basis, panel?.anchorLabel ?? frameAxisName(identity.frame)]
              .filter(Boolean)
              .join(' · ')
          : '';
      const name = panel?.name ?? label;
      return {
        column,
        id: JSON.stringify([key, panelId]),
        panelId,
        heading: columnHeaderText(detail ? `${name} · ${detail}` : name, unit, column),
        cells: new Map(
          (comparison.treatment_summaries ?? [])
            .filter((entry) => entry.panel_id === panelId)
            .map((entry) => [entry.treatment_id, { statistics: entry[aggregation], unit }])
        ),
      };
    });
  });
}
