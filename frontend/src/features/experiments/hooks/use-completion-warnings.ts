import { useQuery } from '@tanstack/react-query';
import { experimentActionsAPI } from '@/lib/api/endpoints/experiment-actions';
import { experimentResponsesAPI } from '@/lib/api/endpoints/experiment-responses';
import type { ExperimentDetail } from '@/lib/api/endpoints/experiments';
import {
  type PreparedCell,
  type PreparedStudy,
  studyResultsAPI,
} from '@/lib/api/endpoints/study-results';
import { experimentEtag } from '@/lib/api/entity-tag';
import { ValidationError } from '@/lib/api/errors';
import { retryUnlessRefused } from '@/lib/query-client';
import type { CompletionAcknowledgmentReason } from '@/lib/validation/experiment-actions.schema';
import { useCurrentUser } from '@/providers/auth-provider';

const MATRIX_PAGE = 200;

function cellWarning(cell: PreparedCell): CompletionAcknowledgmentReason | null {
  if (cell.freshness !== 'current') return `${cell.freshness}_response`;
  return cell.scalar?.outcome === 'value' ? null : 'non_value_response';
}

// Keep in step with `completion_incomplete_reasons` in the backend: a warning missing here lets a
// conflict retry reuse an acknowledgment that never covered it (#1170).
function matrixWarnings(matrix: PreparedStudy): CompletionAcknowledgmentReason[] {
  const warnings = matrix.rows.flatMap((run) => run.cells.map(cellWarning));
  if (!matrix.responses.length) warnings.push('no_response_definitions');
  if (matrix.totals.unexecuted_units) warnings.push('unexecuted_units');
  return warnings.filter((warning) => warning !== null);
}

async function readCompletionWarnings(experiment: ExperimentDetail, signal: AbortSignal) {
  const changed = () =>
    new ValidationError(
      'The experiment changed while its completion warnings were loading. Load the latest experiments again.',
      null
    );
  const [references, responses] = await Promise.all([
    experimentActionsAPI.references(experiment.id, 0, false, { signal }),
    experimentResponsesAPI.list(experiment.id, {}, { signal }),
  ]);
  const etag = experimentEtag(experiment);
  if (references.etag !== etag || responses.etag !== etag) throw changed();
  const reference_run_ids = references.data.references.map((reference) => reference.run_id);
  // Without `response_ids` the matrix covers only the first four responses.
  const response_ids = responses.data.responses.map((response) => response.id);
  const selection = { reference_run_ids, ...(response_ids.length ? { response_ids } : {}) };
  const warnings = new Set<CompletionAcknowledgmentReason>();
  let runs = 0;
  for (let offset = 0; offset === 0 || offset < runs; offset += MATRIX_PAGE) {
    const matrix = await studyResultsAPI.matrix(
      experiment.id,
      { ...selection, limit: MATRIX_PAGE, offset },
      { signal }
    );
    if (matrix.record_revision !== experiment.record_revision) throw changed();
    for (const warning of matrixWarnings(matrix)) warnings.add(warning);
    runs = matrix.totals.runs;
  }
  return [...warnings].sort();
}

/** The warnings the server would raise on completing `experiment` at its loaded revision. */
export function useCompletionWarnings(experiment: ExperimentDetail | undefined, enabled: boolean) {
  const { scopeKey } = useCurrentUser();
  return useQuery({
    queryKey: [
      'experiment',
      scopeKey,
      experiment?.id,
      'completion-warnings',
      experiment?.record_revision,
    ],
    queryFn: ({ signal }) => readCompletionWarnings(experiment!, signal),
    enabled: enabled && experiment !== undefined,
    retry: retryUnlessRefused,
    staleTime: 0,
    gcTime: 0,
  });
}
