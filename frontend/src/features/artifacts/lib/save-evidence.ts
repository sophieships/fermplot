import { MatrixControlsSchema } from '@/lib/validation/prepared-study.schema';
import type { MetricPanelEventBand } from '@/components/charts/metric-panel-option';
import { DEFAULT_QUALITY_FILTER, DIAGNOSTIC_QUALITY_FILTER } from '@/lib/quality';
import type { PreparedStudy } from '@/lib/validation/prepared-study.schema';
import type { RunComparisonResponse } from '@/lib/validation/runs.schema';
import {
  SERIES_MAX_POINT_BUDGET,
  SERIES_MIN_POINT_BUDGET,
} from '@/lib/validation/scientific-queries.schema';
import type { ArtifactDraft, ResponseTableDraft, TimeseriesDraft } from './artifact-drafts';
import { emptyDraft } from './artifact-drafts';

export interface EvidenceHandoff {
  draft: ArtifactDraft;
  /** Policies the source view is using that a saved definition cannot express. */
  refusals: string[];
}

export interface CompareSelection {
  runIds: readonly string[];
  comparison: RunComparisonResponse;
  /** The `alignment`/`event_anchor` pair the comparison was actually requested with. */
  request: { alignment: 'relative' | 'absolute'; event_anchor?: string | null };
  showInvalidated: boolean;
  units: 'strict' | 'warn';
  /** The event spans Compare is drawing; an empty list means no overlay is on screen. */
  eventBands: readonly MetricPanelEventBand[];
  title: string;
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
  const resolved = [
    ...comparison.series.map((series) => series.descriptor),
    ...comparison.missing_series
      .map((missing) => missing.descriptor)
      .filter((descriptor) => descriptor !== null),
  ];
  const metricIds = [...new Set(resolved.map((descriptor) => descriptor.metric_id))];
  const acquisitionIds = [...new Set(resolved.map((descriptor) => descriptor.acquisition.id))];
  const quality = selection.showInvalidated ? DIAGNOSTIC_QUALITY_FILTER : DEFAULT_QUALITY_FILTER;

  const refusals: string[] = [];
  if (selection.units === 'warn') {
    refusals.push(
      'Compare is reconciling units in warn mode. A saved selection has no unit-reconciliation setting: the artifact records each series in the unit its acquisition reports.'
    );
  }
  for (const missing of comparison.missing_series) {
    if (missing.descriptor === null) {
      refusals.push(
        `${missing.variable_name} on run ${missing.run_id} has no resolved metric identity in this comparison, so it cannot be named in a saved selection.`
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

  const draft: TimeseriesDraft = {
    ...empty,
    title: selection.title,
    runIds: [...selection.runIds].join('\n'),
    metricIds: metricIds.join('\n'),
    acquisitionIds: acquisitionIds.join('\n'),
    alignment: selection.request.alignment,
    eventAnchor: selection.request.event_anchor ?? '',
    quality: [...quality],
    pointBudget: expressible ? String(budget) : empty.pointBudget,
    includeEvents: selection.eventBands.length > 0,
  };
  return { draft, refusals };
}

export interface ResultsSelection {
  experimentId: string;
  matrix: PreparedStudy;
  title: string;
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
      `This view is showing the study's own cohort, not a chosen run list, so the artifact follows that cohort and moves as runs join or leave it. Enter the ${matrix.resolved_run_ids.length} run IDs on screen under Run IDs to pin the cohort you are looking at.`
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
  return { draft, refusals };
}
