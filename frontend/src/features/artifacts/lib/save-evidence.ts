import type { MetricPanelEventBand } from '@/components/charts/metric-panel-option';
import {
  alignmentRequestFields,
  alignmentWindowLabel,
  type CompareAlignment,
  compareAlignmentOption,
} from '@/features/comparison/lib/compare-alignment';
import type { RunComparisonResponse } from '@/lib/api/endpoints/runs';
import type { PreparedStudy } from '@/lib/api/endpoints/study-results';
import { countLabel } from '@/lib/count-label';
import { DEFAULT_QUALITY_FILTER, DIAGNOSTIC_QUALITY_FILTER } from '@/lib/quality';
import { humanizeCode } from '@/lib/status';
import { MatrixControlsSchema } from '@/lib/validation/prepared-study.schema';
import {
  SERIES_MAX_POINT_BUDGET,
  SERIES_MIN_POINT_BUDGET,
} from '@/lib/validation/scientific-queries.schema';
import type { ArtifactDraft, ResponseTableDraft, TimeseriesDraft } from './artifact-drafts';
import { emptyDraft } from './artifact-drafts';

/** What a view is about to save, in the words the view itself uses. */
export interface EvidenceSummary {
  runs: string[];
  metrics: string[];
  alignment: string;
  window: string | null;
}

export interface EvidenceHandoff {
  draft: ArtifactDraft;
  /** Null when the source view has no summary and the definition is edited as fields. */
  summary: EvidenceSummary | null;
  /** Policies the source view is using that a saved definition cannot express. */
  refusals: string[];
}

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

export function compareEvidenceTitle(metricNames: readonly string[], runCount: number): string {
  const runs = countLabel(runCount, 'run');
  const [first, ...rest] = metricNames;
  if (first === undefined) return runs;
  return `${rest.length > 0 ? `${first} +${rest.length}` : first} · ${runs}`;
}

/**
 * A Compare cohort as a saved timeseries definition, carrying the acquisitions, metric
 * identities, frame and quality the chart on screen was drawn from. Anything Compare is
 * doing that a definition cannot record is refused by name, never dropped.
 */
export function compareEvidenceDraft(selection: CompareSelection): EvidenceHandoff {
  const { comparison } = selection;
  // A metric Compare resolved but got no points for is still part of the selection; taking
  // identities from `series` alone would drop it from the saved definition without a word.
  const named = [
    ...comparison.series.map((series) => ({
      variableName: series.variable_name,
      descriptor: series.descriptor,
    })),
    ...comparison.missing_series.flatMap((missing) =>
      missing.descriptor == null
        ? []
        : [{ variableName: missing.variable_name, descriptor: missing.descriptor }]
    ),
  ];
  // The order Compare plotted the metrics in, which is the order its title names them in and
  // the order the saved charts are drawn in.
  const requested = comparison.request.metrics ?? [];
  const plotted = new Map(requested.map((name, index) => [name, index]));
  const resolved = named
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

  const refusals: string[] = [];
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
  if (comparison.series.some((series) => series.downsampled)) {
    refusals.push(
      'Some series on screen are downsampled for display. The artifact records the point budget it is saved with, and the scientific values are computed before any reduction.'
    );
  }

  const empty = emptyDraft('timeseries:v1') as TimeseriesDraft;
  const budget = comparison.request.max_points_per_series;
  const expressible = budget >= SERIES_MIN_POINT_BUDGET && budget <= SERIES_MAX_POINT_BUDGET;
  if (!expressible) {
    refusals.push(
      `Compare is drawing at most ${budget} points per series. A saved selection accepts ${SERIES_MIN_POINT_BUDGET} to ${SERIES_MAX_POINT_BUDGET}, so the artifact is saved with ${empty.pointBudget}.`
    );
  }

  const request = alignmentRequestFields(selection.alignment);
  const draft: TimeseriesDraft = {
    ...empty,
    title: compareEvidenceTitle(selection.metricNames, selection.runIds.length),
    runIds: [...selection.runIds].join('\n'),
    metricIds: metricIds.join('\n'),
    acquisitionIds: acquisitionIds.join('\n'),
    alignment: request.alignment ?? 'relative',
    eventAnchor: request.event_anchor ?? '',
    quality: [...quality],
    pointBudget: expressible ? String(budget) : empty.pointBudget,
    includeEvents: selection.eventBands.length > 0,
  };
  const summary: EvidenceSummary = {
    runs: selection.runIds.map((runId) => compareRunLabel(selection, runId)),
    metrics: [...selection.metricNames],
    alignment: compareAlignmentOption(selection.alignment).label,
    window: selection.xDomain ? alignmentWindowLabel(selection.alignment, selection.xDomain) : null,
  };
  return { draft, summary, refusals };
}

export interface ResultsSelection {
  experimentId: string;
  matrix: PreparedStudy;
  title: string;
}

/** False when the page's controls hold a value that a saved definition cannot express. */
export function canSaveResultsSelection(matrix: PreparedStudy): boolean {
  return MatrixControlsSchema.safeParse(matrix.selection).success;
}

/** The exact prepared page on screen as a saved response-table definition. */
export function resultsEvidenceDraft(selection: ResultsSelection): EvidenceHandoff {
  const { matrix } = selection;
  const refusals: string[] = [];
  if (!matrix.cohort_complete) {
    refusals.push(
      'This page does not carry the whole resolved cohort. The artifact saves the page it is defined by, not the runs outside it.'
    );
  }
  if (matrix.over_capacity) {
    refusals.push(
      'The current selection exceeded the prepared-matrix capacity and was truncated on screen. Narrow the selection before saving it as evidence.'
    );
  }
  // The chosen list, never the resolved one: pinning what the study happens to hold today
  // would freeze a cohort the reader never chose and call it their selection.
  const chosen = matrix.selection.run_ids;
  if (chosen === null) {
    refusals.push(
      `This view is showing the experiment's own cohort, not a chosen run list, so the artifact follows that cohort and moves as runs join or leave it. Enter the ${matrix.resolved_run_ids.length} run IDs on screen under Run IDs to pin the cohort you are looking at.`
    );
  }
  const draft: ResponseTableDraft = {
    ...(emptyDraft('response_table:v1') as ResponseTableDraft),
    title: selection.title,
    experimentId: selection.experimentId,
    responseIds: matrix.responses.map((response) => response.id).join('\n'),
    runIds: (chosen ?? []).join('\n'),
    referenceRunIds: matrix.selection.reference_run_ids.join('\n'),
    limit: String(matrix.selection.limit),
    offset: String(matrix.selection.offset),
    sortResponseId: matrix.selection.sort_response_id ?? '',
    direction: matrix.selection.direction,
    matrixControls: MatrixControlsSchema.parse(matrix.selection),
  };
  return { draft, summary: null, refusals };
}
