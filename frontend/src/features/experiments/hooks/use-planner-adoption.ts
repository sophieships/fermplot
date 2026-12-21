import { useCallback, useRef, useState } from 'react';
import { commandSignature } from '@/hooks/use-command-replay';
import { type CommandRefusal, useReceiptCommand } from '@/hooks/use-receipt-command';
import {
  type AdoptedDesign,
  adoptDesign,
  type DesignAdoption,
  type SizingRecord,
} from '@/lib/api/endpoints/design-planner';
import type { ExperimentReceipt } from '@/lib/api/endpoints/experiments';
import { isAccessRefusal, isAPIError, isUnsentRequest } from '@/lib/api/errors';
import { problemCode, SHARED_REFUSALS } from '@/lib/api/problem';
import { getApiErrorMessage } from '@/lib/error-utils';
import { experimentKeys } from '@/lib/experiment-query-keys';
import { useCurrentUser } from '@/providers/auth-provider';
import type { PlannerColumn } from '../components/design-planner-table';

type FixedEvidence = Pick<
  Exclude<AdoptedDesign, SizingRecord>,
  'request' | 'proposal' | 'warnings'
>;
export type SizedEvidence = Pick<
  SizingRecord,
  | 'request'
  | 'proposal'
  | 'policy'
  | 'warnings'
  | 'algorithm_version'
  | 'scenarios'
  | 'ranges'
  | 'layouts'
  | 'count_limit'
>;

export type ReviewEvidence = (FixedEvidence | SizedEvidence) & {
  columns: PlannerColumn[];
  responseLabel: string;
};

export type DesignReview = ReviewEvidence & { digest: string; etag: string };

function adoptionBody(target: DesignReview, reason: string): DesignAdoption {
  const { digest } = target;
  return 'policy' in target
    ? { digest, reason, request: target.request, policy: target.policy }
    : { digest, reason, request: target.request, key: target.proposal.key };
}

type Attempt = { review: DesignReview; body: DesignAdoption };

function refusal(failure: unknown, target: DesignReview | null): CommandRefusal | null {
  if (isUnsentRequest(failure)) return { error: getApiErrorMessage(failure) };
  if (!isAPIError(failure) || failure.status >= 500) return null;
  const code = problemCode(failure.body);
  if (failure.status === 412 || code === 'inputs_changed' || code === 'experiment_not_editable') {
    return {
      conflict: true,
      error:
        target && 'policy' in target
          ? 'The experiment or its inputs changed. Find run counts again before adopting a sheet.'
          : 'The experiment or its inputs changed. Compare designs again before adopting a sheet.',
    };
  }
  if (code === 'command_busy') return { retain: true, error: SHARED_REFUSALS.command_busy };
  if (failure.status === 413)
    return { error: 'The design or its supporting data exceeds the size limit.' };
  if (code === 'experiment_capacity_exceeded')
    return { error: 'The additions exceed the available capacity.' };
  return {
    error:
      code && Object.hasOwn(SHARED_REFUSALS, code)
        ? SHARED_REFUSALS[code]
        : getApiErrorMessage(failure),
  };
}

export function usePlannerAdoption(experimentId: string, onDenied: () => void) {
  const { scopeKey } = useCurrentUser();
  const trigger = useRef<HTMLButtonElement>(null);
  const outcome = useRef<HTMLDivElement>(null);
  const [review, setReview] = useState<DesignReview | null>(null);
  const [pending, setPending] = useState<Attempt | null>(null);
  const [open, setOpen] = useState(false);
  const [generation, setGeneration] = useState(0);
  const dismiss = useCallback(() => setReview(null), []);
  function discardComparison() {
    dismiss();
    setGeneration((n) => n + 1);
  }
  const { run, ...command } = useReceiptCommand<ExperimentReceipt>({
    invalidate: [experimentKeys.detail(scopeKey, experimentId), ['experiments', scopeKey]],
    refusal: (error) => {
      if (isAccessRefusal(error)) onDenied();
      const result = refusal(error, pending?.review ?? review);
      if (result?.conflict) discardComparison();
      return result;
    },
    onSettled: () => setPending(null),
    onReceipt: discardComparison,
  });

  function submit(reason: string) {
    const target = pending?.review ?? review;
    if (!target || command.busy || command.conflict || command.receipt) return;
    const { etag } = target;
    const body = pending?.body ?? adoptionBody(target, reason.trim());
    if (!body.reason || Array.from(body.reason).length > 1000) return;
    setPending({ review: target, body });
    void run(commandSignature('experiment.design.apply', { body, etag }), (key) =>
      adoptDesign(experimentId, body, key, etag)
    );
  }

  return {
    ...command,
    trigger,
    outcome,
    generation,
    dismiss,
    begin: (target: DesignReview, button: HTMLButtonElement) => {
      if (pending || command.busy) return;
      trigger.current = button;
      command.reset();
      setReview(target);
      setOpen(true);
    },
    submit,
    target: pending?.review ?? review,
    pending,
    open,
    changeOpen: (next: boolean) => {
      if (command.busy) return;
      if (!next && !pending) {
        command.reset();
        dismiss();
      }
      setOpen(next);
    },
  };
}

export type PlannerAdoption = ReturnType<typeof usePlannerAdoption>;
