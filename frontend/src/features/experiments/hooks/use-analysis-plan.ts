import { keepPreviousData, useQuery } from '@tanstack/react-query';
import { commandSignature } from '@/hooks/use-command-replay';
import { type CommandRefusal, useReceiptCommand } from '@/hooks/use-receipt-command';
import {
  type AnalysisPlanRevise,
  experimentAnalysisPlanAPI,
} from '@/lib/api/endpoints/experiment-analysis-plan';
import { isAPIError, isUnsentRequest } from '@/lib/api/errors';
import type { components } from '@/lib/api/generated/openapi';
import { problemCode, SHARED_REFUSALS } from '@/lib/api/problem';
import { getApiErrorMessage } from '@/lib/error-utils';
import { retryUnlessRefused } from '@/lib/query-client';
import { useCurrentUser } from '@/providers/auth-provider';
import { DESIGN_PAGE_SIZE } from '../lib/design-utils';

const planRefusals: Readonly<Record<string, string>> = {
  ...SHARED_REFUSALS,
  experiment_not_editable: 'This experiment is not editable.',
  workspace_permission_denied: 'You do not have permission to revise this analysis plan.',
  analysis_plan_correction_evidence_required: 'Enter evidence for the correction.',
  analysis_plan_model_reason_required: 'Enter a reason for changing the model.',
  analysis_plan_model_factors_invalid: 'Choose two distinct model factors for the interaction.',
  analysis_convention_version_not_current:
    'The available convention version changed. Close this dialog and review the current version.',
  command_body_too_large: 'The revision is too large. Shorten the reason or evidence.',
};
const statusRefusals: Partial<Record<number, string>> = {
  403: 'workspace_permission_denied',
  409: 'experiment_not_editable',
};

function refusal(failure: unknown): CommandRefusal | null {
  if (isUnsentRequest(failure)) return { error: getApiErrorMessage(failure) };
  if (!isAPIError(failure) || failure.status >= 500) return null;
  if (failure.status === 412) {
    return {
      error: 'This experiment changed. Review the analysis plan and try again.',
      conflict: true,
    };
  }
  const code = problemCode(failure.body) ?? statusRefusals[failure.status];
  return {
    error:
      code && Object.hasOwn(planRefusals, code) ? planRefusals[code] : getApiErrorMessage(failure),
    conflict:
      code === 'experiment_not_editable' || code === 'analysis_convention_version_not_current',
    retain: code === 'command_busy' || code === 'inputs_changed',
  };
}

export function useAnalysisPlan(experimentId: string, offset: number, enabled: boolean) {
  const { scopeKey } = useCurrentUser();
  const params = { offset, limit: DESIGN_PAGE_SIZE };
  return useQuery({
    queryKey: ['experiment', scopeKey, experimentId, 'design', 'analysis-plan', params],
    queryFn: ({ signal }) => experimentAnalysisPlanAPI.get(experimentId, params, { signal }),
    enabled,
    staleTime: 0,
    retry: retryUnlessRefused,
    placeholderData: keepPreviousData,
  });
}

export function useReviseAnalysisPlan(experimentId: string) {
  const { scopeKey } = useCurrentUser();
  const { run, ...state } = useReceiptCommand<components['schemas']['CommandReceiptRead']>({
    invalidate: [
      ['experiment', scopeKey, experimentId],
      ['experiments', scopeKey],
    ],
    refusal,
  });
  return {
    ...state,
    revise: (body: AnalysisPlanRevise, etag: string) =>
      run(commandSignature('experiment.analysis_plan.revise', { body, etag }), (key) =>
        experimentAnalysisPlanAPI.revise(experimentId, body, key, etag)
      ),
  };
}
