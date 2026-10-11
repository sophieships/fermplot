import type { CompletionAcknowledgmentReason } from '@/lib/validation/experiment-actions.schema';

export const INCOMPLETE_REASON_LABELS: Record<CompletionAcknowledgmentReason, string> = {
  no_response_definitions: 'this experiment has no response definitions',
  unexecuted_units: 'planned units were never executed',
  uncomputed_response: 'a response has not been computed',
  unavailable_response: 'a response’s stored result can no longer be read',
  stale_response: 'a response is out of date',
  non_value_response: 'a response produced no numeric value',
  responses_unavailable: 'response results are unavailable in this deployment',
};
