import type { MetricPanelEventBand } from '@/components/charts/metric-panel-option';
import { emptyDraft, type TimeseriesDraft } from '@/features/artifacts/lib/artifact-drafts';
import type { EvidenceHandoff, EvidenceSummary } from '@/features/artifacts/lib/save-evidence';
import type { RunComparisonResponse } from '@/lib/api/endpoints/runs';
import { countLabel } from '@/lib/count-label';
import { DEFAULT_QUALITY_FILTER, DIAGNOSTIC_QUALITY_FILTER } from '@/lib/quality';
import { humanizeCode } from '@/lib/status';
import { MAX_COMPARISON_RUNS } from '@/lib/validation/runs.schema';
import {
  SERIES_DEFAULT_POINT_BUDGET,
  SERIES_MAX_POINT_BUDGET,
  SERIES_MIN_POINT_BUDGET,
} from '@/lib/validation/scientific-queries.schema';
import {
  alignmentRequestFields,
  alignmentWindowLabel,
  type CompareAlignment,
  compareAlignmentOption,
} from './compare-alignment';
import { comparisonPlotSeries } from './compare-assay-series';
import { panelSeriesNames } from './compare-cohort';

export interface CompareSelection {
  runIds: readonly string[];
  comparison: RunComparisonResponse;
  /** Compare's own alignment control; the saved frame and the summary both derive from it. */
  alignment: CompareAlignment;
  runNames: ReadonlyMap<string, string>;
  metricNames: readonly string[];
  xDomain: readonly [number, number] | null;
  showInvalidated: boolean;
  units: 'strict' | 'warn';
  /** The event spans Compare is drawing; an empty list means no overlay is on screen. */
  eventBands: readonly MetricPanelEventBand[];
}

/**
 * What the dialog calls a run. A run the run library has not named yet is still being saved,
 * so it takes its place in the cohort: the summary lists every run in the selection, and an
 * id is never shown.
 */
function compareRunLabel(selection: CompareSelection, runId: string): string {
  return selection.runNames.get(runId) ?? `Run ${selection.runIds.indexOf(runId) + 1}`;
}

export function compareEvidenceTitle(
  metricNames: readonly string[],
  count: number,
  member: 'run' | 'treatment' = 'run'
): string {
  const cohort = countLabel(count, member);
  const [first, ...rest] = metricNames;
  if (first === undefined) return cohort;
  return `${rest.length > 0 ? `${first} +${rest.length}` : first} · ${cohort}`;
}

export function compareEvidenceLimitReason(runCount: number): string | undefined {
  return runCount > MAX_COMPARISON_RUNS
    ? `Saved selections accept up to ${MAX_COMPARISON_RUNS} runs.`
    : undefined;
}

export function compareEvidenceSummary(selection: CompareSelection): EvidenceSummary {
  const label = selection.comparison.event_alignment?.label;
  return {
    runs: selection.runIds.map((runId) => compareRunLabel(selection, runId)),
    metrics: [...selection.metricNames],
    alignment: label ? `Align to ${label}` : compareAlignmentOption(selection.alignment).label,
    window: selection.xDomain ? alignmentWindowLabel(selection.alignment, selection.xDomain) : null,
  };
}

/**
 * A Compare cohort as a saved timeseries definition, carrying the acquisitions, metric
 * identities, frame and quality the chart on screen was drawn from. Anything Compare is
 * doing that a definition cannot record is refused by name, never dropped.
 */
export function compareEvidenceDraft(
  selection: CompareSelection
): (EvidenceHandoff & { draft: TimeseriesDraft; summary: EvidenceSummary }) | null {
  const { comparison } = selection;
  if (
    compareEvidenceLimitReason(selection.runIds.length) ||
    !comparison.series.some(({ descriptor }) => descriptor.acquisition.source_kind === 'timeseries')
  )
    return null;

  // A metric Compare resolved but got no points for is still part of the selection; taking
  // identities from `series` alone would drop it from the saved definition without a word.
  const named = [
    ...comparisonPlotSeries(comparison).map((series) => ({
      run_id: series.run_id,
      variableName: series.variable_name,
      descriptor: series.descriptor,
    })),
    ...comparison.missing_series.flatMap((missing) =>
      missing.descriptor == null
        ? []
        : [
            {
              run_id: missing.run_id,
              variableName: missing.variable_name,
              descriptor: missing.descriptor,
            },
          ]
    ),
  ];
  // The order Compare plotted the metrics in, which is the order its title names them in and
  // the order the saved charts are drawn in.
  const requested = comparison.request.metrics ?? [];
  const plotted = new Map(requested.map((name, index) => [name, index]));
  const resolved = named
    .filter(({ descriptor }) => descriptor.acquisition.source_kind === 'timeseries')
    .map((entry, index) => ({ ...entry, index }))
    .sort(
      (left, right) =>
        (plotted.get(left.variableName) ?? requested.length) -
          (plotted.get(right.variableName) ?? requested.length) || left.index - right.index
    )
    .map((entry) => entry.descriptor);
  const metricIds = [...new Set(resolved.map((descriptor) => descriptor.metric_id))];
  const acquisitionIds = [...new Set(resolved.map((descriptor) => descriptor.acquisition.id))];
  const quality = selection.showInvalidated ? DIAGNOSTIC_QUALITY_FILTER : DEFAULT_QUALITY_FILTER;

  const byTreatment = comparison.request.group_by === 'treatment';
  const refusals: string[] = [];
  if (byTreatment) {
    refusals.push('The saved selection contains individual runs. Treatment grouping is not saved.');
  }
  const assays = named.filter(({ descriptor }) => descriptor.acquisition.source_kind === 'assay');
  const omitted = new Map<string, typeof assays>();
  for (const assay of assays) {
    omitted.set(assay.variableName, [...(omitted.get(assay.variableName) ?? []), assay]);
  }
  const runLabels = new Map(selection.runIds.map((id) => [id, compareRunLabel(selection, id)]));
  for (const [code, series] of omitted) {
    const metric = comparison.metrics.find((entry) => entry.variable_name === code);
    const assay = comparison.assay_series?.find((entry) => entry.variable_name === code);
    const label =
      assay?.variable_display_name ?? metric?.variable_display_name ?? humanizeCode(code);
    const names = panelSeriesNames(series, runLabels);
    for (const name of names) {
      refusals.push(`The saved selection leaves out the ${label} assay series on ${name}.`);
    }
  }
  if (selection.units === 'warn') {
    refusals.push(
      'Compare is splitting mixed units into separate panels. A saved selection has no mixed-units setting: the artifact records each series in the unit its acquisition reports.'
    );
  }
  for (const missing of comparison.missing_series) {
    if (missing.descriptor == null) {
      const metric = comparison.metrics.find(
        (entry) => entry.variable_name === missing.variable_name
      );
      refusals.push(
        `${metric?.variable_display_name ?? humanizeCode(missing.variable_name)} on ${compareRunLabel(selection, missing.run_id)} has no resolved metric identity in this comparison, so it cannot be named in a saved selection.`
      );
    }
  }
  const hasDownsampledSeries = comparison.series.some((series) =>
    byTreatment ? series.original_point_count > SERIES_DEFAULT_POINT_BUDGET : series.downsampled
  );
  if (hasDownsampledSeries) {
    refusals.push(
      'Some series on screen are downsampled for display. The artifact records the point budget it is saved with, and the scientific values are computed before any reduction.'
    );
  }

  const empty = emptyDraft('timeseries:v1') as TimeseriesDraft;
  const budget = byTreatment
    ? SERIES_DEFAULT_POINT_BUDGET
    : comparison.request.max_points_per_series;
  const expressible = budget >= SERIES_MIN_POINT_BUDGET && budget <= SERIES_MAX_POINT_BUDGET;
  if (!expressible) {
    refusals.push(
      `Compare is drawing at most ${budget} points per series. A saved selection accepts ${SERIES_MIN_POINT_BUDGET} to ${SERIES_MAX_POINT_BUDGET}, so the artifact is saved with ${empty.pointBudget}.`
    );
  }

  const request = alignmentRequestFields(selection.alignment);
  const anchor = comparison.event_alignment;
  const draft: TimeseriesDraft = {
    ...empty,
    title: compareEvidenceTitle(selection.metricNames, selection.runIds.length),
    runIds: [...selection.runIds].join('\n'),
    metricIds: metricIds.join('\n'),
    acquisitionIds: acquisitionIds.join('\n'),
    alignment: request.alignment ?? 'relative',
    eventAnchorKind: anchor?.event_kind ?? request.event_anchor_kind ?? undefined,
    eventOccurrence: anchor?.occurrence ?? undefined,
    quality: [...quality],
    pointBudget: expressible ? String(budget) : empty.pointBudget,
    includeEvents: selection.eventBands.length > 0,
    ...(comparison.event_alignment && {
      compareCapture: {
        input_revisions: comparison.input_revisions,
        catalog_fingerprint: comparison.catalog_fingerprint,
        event_alignment: comparison.event_alignment,
      },
    }),
  };
  return { draft, summary: compareEvidenceSummary(selection), refusals };
}
