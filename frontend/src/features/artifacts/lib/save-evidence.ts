import type { PreparedStudy } from '@/lib/api/endpoints/study-results';
import { MatrixControlsSchema } from '@/lib/validation/prepared-study.schema';
import {
  type ArtifactDraft,
  type AuthoredDraft,
  emptyDraft,
  type ResponseTableDraft,
} from './artifact-drafts';

/** What a view is about to save, in the words the view itself uses. */
export interface EvidenceSummary {
  runs: string[];
  metrics: string[];
  alignment: string;
  window: string | null;
  /** Each treatment with its run count, when treatments are what is saved. */
  treatments?: string[];
  settings?: { label: string; value: string }[];
}

export type EvidenceHandoff = {
  /** Policies the source view is using that a saved definition cannot express. */
  refusals: string[];
} & (
  | { draft: ArtifactDraft; summary: EvidenceSummary }
  /** The source view has no summary, so the definition is edited as fields. */
  | { draft: AuthoredDraft; summary: null }
);

/** One of several ways to save the same view, or why this view cannot be saved that way. */
export type EvidenceOption = { label: string } & (
  | { handoff: EvidenceHandoff; unavailable?: undefined }
  | { handoff?: undefined; unavailable: string }
);

export interface ResultsSelection {
  experimentId: string;
  matrix: Pick<
    PreparedStudy,
    'selection' | 'cohort_complete' | 'over_capacity' | 'resolved_run_ids' | 'responses'
  >;
  title: string;
}

/** False when the page's controls hold a value that a saved definition cannot express. */
export function canSaveResultsSelection(matrix: Pick<PreparedStudy, 'selection'>): boolean {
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
