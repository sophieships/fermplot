import type { EvidenceHandoff, TreatmentComparisonDraft } from '@/features/artifacts/index';
import type { RunComparisonResponse } from '@/lib/api/endpoints/runs';
import { formatMetricLabel, formatUnitSymbol } from '@/lib/units';
import {
  TREATMENT_COMPARISON_KIND,
  TREATMENT_COMPARISON_PANEL_MAX,
} from '@/lib/validation/treatment-comparison.schema';
import type { CohortPanel } from './compare-cohort';
import {
  type CompareSelection,
  compareEvidenceSummary,
  compareEvidenceTitle,
} from './compare-evidence';
import type { CompareColumn } from './compare-summary';
import { type TreatmentSpread, treatmentBandLabels } from './treatment-statistics';
import { type TreatmentSummaryMetric, treatmentSummaryColumns } from './treatment-summary';

export interface TreatmentSelection extends CompareSelection {
  /** The charts on screen, in the order they are drawn. Overlay draws fewer than Grid. */
  drawn: readonly CohortPanel[];
  panels: readonly CohortPanel[];
  metrics: readonly TreatmentSummaryMetric[];
  columns: readonly CompareColumn[];
  spread: TreatmentSpread;
  viewMode: 'grid' | 'overlay';
  /** Individual run lines are on screen. */
  showMembers: boolean;
}

export function treatmentEvidenceLimitReason(chartCount: number): string | undefined {
  return chartCount > TREATMENT_COMPARISON_PANEL_MAX
    ? `A saved treatment comparison holds up to ${TREATMENT_COMPARISON_PANEL_MAX} charts; this one draws ${chartCount}. Choose fewer metrics.`
    : undefined;
}

/** False while the table asks for a time that the comparison on screen did not read. */
export function requestedTimesLoaded(
  comparison: RunComparisonResponse,
  metrics: readonly TreatmentSummaryMetric[],
  columns: readonly CompareColumn[]
): boolean {
  return columns.every(
    ({ metricCode, aggregation, atHours = 0 }) =>
      aggregation !== 'at_t' ||
      !metrics.some(({ code }) => code === metricCode) ||
      comparison.request.at_times?.some(
        (time) => time.metric_code === metricCode && time.requested_hours === atHours
      )
  );
}

/** The grouped comparison on screen as a definition the server recomputes and freezes. */
export function treatmentEvidenceDraft(selection: TreatmentSelection): EvidenceHandoff {
  const { comparison, drawn, panels, metrics, columns, spread, units, viewMode } = selection;
  const { request } = comparison;
  const plotted = new Set(metrics.map(({ code }) => code));
  const kept = columns.filter(({ metricCode }) => plotted.has(metricCode));
  const treatments = comparison.treatments ?? [];

  const refusals: string[] = [];
  if (selection.showMembers) {
    refusals.push(
      'The individual run lines on screen are not saved. The saved charts show each treatment’s mean and spread.'
    );
  }
  const uncharted = metrics.flatMap(({ code, name }) => {
    const charts = panels.filter(({ metricCode }) => metricCode === code);
    const left = charts.filter((panel) => !drawn.includes(panel));
    if (left.length === 0 && charts.length > 0) return [];
    return [
      left.length < charts.length ? `${left.length} of ${charts.length} ${name} charts` : name,
    ];
  });
  if (uncharted.length > 0) refusals.push(`Saved without a chart: ${uncharted.join(', ')}.`);
  const dropped = columns.filter(({ metricCode }) => !plotted.has(metricCode));
  if (dropped.length > 0) {
    const names = new Set(dropped.map(({ metricCode }) => metricCode));
    refusals.push(
      `Summary columns for metrics that are not selected are not saved: ${[...names].join(', ')}.`
    );
  }

  const draft: TreatmentComparisonDraft = {
    kind: TREATMENT_COMPARISON_KIND,
    title: compareEvidenceTitle(selection.metricNames, treatments.length, 'treatment'),
    definition: {
      request: {
        run_ids: request.run_ids,
        metrics: request.metrics,
        alignment: 'relative',
        event_anchor_kind: request.event_anchor_kind,
        occurrence: request.occurrence,
        phase_filter: request.phase_filter,
        requested_unit: request.requested_unit,
        quality: request.quality,
        max_points_per_series: request.max_points_per_series,
        compatibility_mode: request.compatibility_mode,
        at_times: request.at_times,
      },
      display: {
        spread,
        units,
        view: viewMode,
        panel_ids: drawn.flatMap(({ treatment }) => (treatment ? [treatment.grid.panel_id] : [])),
        summary_columns: kept.map(({ metricCode, aggregation, atHours = 0 }) => ({
          metric_code: metricCode,
          aggregation,
          ...(aggregation === 'at_t' && { requested_hours: atHours }),
        })),
      },
      capture: {
        fingerprint: comparison.fingerprint,
        catalog_fingerprint: comparison.catalog_fingerprint,
        input_revisions: comparison.input_revisions,
        at_times: request.at_times ?? [],
      },
    },
  };
  return {
    draft,
    summary: {
      ...compareEvidenceSummary(selection),
      metrics: drawn.map(({ name, unit }) => formatMetricLabel(name, formatUnitSymbol(unit))),
      treatments: treatments.map(({ label, run_ids }) => `${label} · n = ${run_ids.length}`),
      settings: [
        { label: 'Spread', value: treatmentBandLabels[spread] },
        {
          label: 'Summary columns',
          value: treatmentSummaryColumns(comparison, panels, kept, metrics)
            .map(({ heading }) => heading)
            .join(', '),
        },
        { label: 'Layout', value: viewMode === 'overlay' ? 'Overlay' : 'Grid' },
        { label: 'Axes', value: 'Linear, full range' },
        { label: 'Mixed units', value: units === 'warn' ? 'Split panels' : 'Exclude' },
        { label: 'Quality', value: comparison.quality_filter.join(', ') },
      ],
    },
    refusals,
  };
}
