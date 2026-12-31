import { z } from 'zod';
import { isAPIError } from '@/lib/api/errors';
import { problemDetail, SHARED_REFUSALS } from '@/lib/api/problem';
import { distinctFileSizes } from '@/lib/format-number';
import { humanizeCode } from '@/lib/status';

/**
 * Every artifact route renders its refusals as a typed problem response, including the
 * ones preparation inherits from the bounded scientific reads, so a refused command or
 * preview says which rule refused it instead of showing a generic failure.
 */
const REFUSAL_MESSAGES: Record<string, string> = {
  ...SHARED_REFUSALS,
  inputs_changed:
    'The inputs changed while this command was being prepared. Nothing was saved. Read the current state and run it again.',
  compare_capture_inputs_changed:
    'The comparison inputs changed. Open the current comparison to save its evidence.',
  artifact_archived: 'This artifact is archived. It stays readable, but it cannot be changed.',
  artifact_already_archived: 'This artifact is already archived.',
  artifact_has_no_definition: 'This artifact has no definition to refresh yet.',
  artifact_kind_mismatch:
    'A new definition must keep the kind the artifact was created with. Create a new artifact for a different kind.',
  artifact_materialization_in_flight:
    'A background preparation for this artifact is still running. Wait for it to finish or cancel it first.',
  artifact_source_unverified:
    'A source this selection reads has no retained checksum, so the evidence could not be pinned to a verifiable file.',
  artifact_effects_results_not_current:
    'The response’s results must be current before saving Effects.',
  artifact_response_not_selected:
    'The response this KPI names is not one the selected experiment page reports.',
  artifact_kpi_block_not_present: 'The block this KPI names is not one this experiment reports.',
  artifact_kpi_range_unavailable:
    'This response declares no acceptable range, so it reports no range counts.',
  artifact_narrative_too_large: 'This narrative is larger than a saved definition may be.',
  artifact_payload_too_large:
    'The prepared evidence is larger than one artifact may hold. Narrow the selection.',
  prepared_cohort_incomplete:
    'The selected experiment cohort is incomplete, so no matrix page could be prepared from it.',
  invalid_artifact_request: 'This definition is not one the server accepts.',
  invalid_cursor: 'This page cursor belongs to a different search. Start the listing again.',
  scientific_read_unavailable:
    'The scientific read service is busy and answered nothing. Nothing was saved; try again.',
  metric_not_found: 'A metric this selection names is not in the current catalog.',
};

const REFUSAL_LIMITS: Record<string, string> = {
  request_bytes: 'request size',
  payload_bytes: 'payload size',
  series_runs: 'runs in a series selection',
  series_metrics: 'metrics in a series selection',
  series_acquisitions: 'acquisitions in a series selection',
  series_point_budget: 'points per series',
  series_discovered: 'discovered series',
  series_retained_points: 'retained points',
  eligible_observations: 'eligible observations',
  prepared_home_runs: 'runs in an experiment page',
  prepared_reference_runs: 'reference runs',
  prepared_responses: 'responses in an experiment page',
  prepared_page: 'rows per experiment page',
};

const RefusalDetailSchema = z.object({
  code: z.string(),
  refusals: z
    .array(z.object({ limit: z.string(), requested: z.number(), allowed: z.number() }))
    .optional(),
  payload_bytes: z.number().optional(),
  max_payload_bytes: z.number().optional(),
});

function ceilings(refusals: { limit: string; requested: number; allowed: number }[]): string {
  const named = refusals.map(
    (refusal) =>
      `${REFUSAL_LIMITS[refusal.limit] ?? humanizeCode(refusal.limit)}: ${refusal.requested} requested, ${refusal.allowed} allowed`
  );
  return `This selection exceeds what one read may cover (${named.join('; ')}). Narrow it and try again.`;
}

/**
 * The message for one refused artifact request. A refusal the server named is reported by
 * name; anything else is reported as unconfirmed, because a 5xx may have committed.
 */
export function refusalMessage(failure: unknown, fallback: string): string | null {
  if (!isAPIError(failure)) return null;
  const detail = problemDetail(failure.body, RefusalDetailSchema);
  if (detail === null) return failure.status < 500 ? fallback : null;
  const { code, refusals, payload_bytes, max_payload_bytes } = detail;
  if (code === 'scientific_query_refused' && refusals && refusals.length > 0) {
    return ceilings(refusals);
  }
  if (code === 'artifact_payload_too_large' && payload_bytes && max_payload_bytes) {
    const [size, allowed] = distinctFileSizes(payload_bytes, max_payload_bytes);
    return `The prepared evidence is ${size}; one artifact holds ${allowed}. Narrow the selection and try again.`;
  }
  const named = REFUSAL_MESSAGES[code];
  if (named) return named;
  return failure.status < 500 ? fallback : null;
}
