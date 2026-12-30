import { useQueryClient } from '@tanstack/react-query';
import { useEffect, useRef, useState } from 'react';
import { z } from 'zod';
import type { ExperimentActionReceipt } from '@/lib/api/endpoints/experiment-actions';
import type { ExperimentDetail } from '@/lib/api/endpoints/experiments';
import { experimentsAPI } from '@/lib/api/endpoints/experiments';
import { isAccessRefusal, isAPIError } from '@/lib/api/errors';
import { newIdempotencyKey } from '@/lib/api/idempotency';
import { problemDetail, SHARED_REFUSALS } from '@/lib/api/problem';
import { isKnownExperimentStatus } from '@/lib/validation/experiments.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { confirmationBindingRefusals } from '../lib/design-utils';

function committedStudyIds(result: ExperimentActionReceipt['result']): string[] | null {
  switch (result.kind) {
    case 'experiment':
      return [result.id];
    case 'experiment_move':
      return 'experiments' in result ? result.experiments.map((item) => item.id) : null;
    default:
      return null;
  }
}

const FailureDetailSchema = z.object({ code: z.string(), reasons: z.array(z.string()).optional() });
const messages: Record<string, string> = {
  ...SHARED_REFUSALS,
  ...confirmationBindingRefusals,
  experiment_transition_conflict: 'This action is not available in the experiment’s current state.',
  completion_requires_home_execution:
    'An experiment needs at least one run that is not archived before it can be completed.',
  completion_acknowledgment_required:
    'This experiment has incomplete response evidence. Acknowledge it and explain why you are completing the experiment.',
  reference_home_overlap: 'A run in this experiment cannot also be one of its references.',
  experiment_reference_capacity_exceeded:
    'An experiment can have at most 12 active references. Remove a reference before adding another.',
  reference_already_exists:
    'This run is already a reference. Remove it before changing its label or order.',
  run_home_changed:
    'A selected run’s home changed. Reload and review every source and destination.',
  reference_removal_acknowledgment_required:
    'Explicitly acknowledge removal of the destination’s reference before moving this run.',
  sample_role_required: 'Explicitly classify each selected unclassified source unit.',
  experiment_capacity_exceeded:
    'The selection exceeds this experiment’s active capacity. Reduce the selection or retire unused units.',
  context_snapshot_too_large: 'The retained experiment context is too large for this action.',
  experiment_type_required: 'Choose an experiment type for this follow-up.',
  run_not_assignable: 'Only stopped, non-archived runs can move.',
};
type Pending<TBody> = {
  body: TBody;
  key: string;
  revisions: Record<string, string>;
  receipt: ExperimentActionReceipt | null;
};
export function useExperimentAction<TBody extends object>({
  allowed,
  resultKind = 'experiment',
  reviewsCompletion = false,
  write,
  onDenied,
  onRefused,
}: {
  allowed: boolean;
  resultKind?: 'experiment' | 'experiment_move';
  reviewsCompletion?: boolean;
  write: (
    body: TBody,
    key: string,
    revisions: Record<string, string>,
    signal: AbortSignal
  ) => Promise<ExperimentActionReceipt>;
  onDenied: () => void;
  onRefused?: (detail: { code: string; reasons: string[] }) => void;
}) {
  const { scopeKey } = useCurrentUser();
  const client = useQueryClient();
  const [pending, setPending] = useState<Pending<TBody> | null>(null);
  const [busy, setBusyState] = useState(false);
  const [terminal, setTerminal] = useState(false);
  const running = useRef(false);
  function setBusy(value: boolean) {
    running.current = value;
    setBusyState(value);
  }
  const [error, setError] = useState<string | null>(null);
  const [conflict, setConflict] = useState(false);
  const [latest, setLatest] = useState<ExperimentDetail[] | null>(null);
  const canAcceptLatest = latest?.every((row) => isKnownExperimentStatus(row.status)) ?? false;
  const [reviewed, setReviewed] = useState<Record<string, string> | null>(null);
  const request = useRef<AbortController | null>(null);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      request.current?.abort();
    };
  }, []);
  const active = (controller: AbortController) => mounted.current && !controller.signal.aborted;
  function denied(ids: string[]) {
    setPending(null);
    setLatest(null);
    setReviewed(null);
    setError(null);
    setConflict(false);
    for (const id of ids) void client.resetQueries({ queryKey: ['experiment', scopeKey, id] });
    void client.resetQueries({ queryKey: ['experiments', scopeKey] });
    onDenied();
  }
  async function loadLatest(ids: string[]) {
    setBusy(true);
    setError(null);
    const controller = new AbortController();
    request.current = controller;
    try {
      const rows = await Promise.all(
        [...new Set(ids)]
          .sort()
          .map((id) =>
            experimentsAPI.get(
              id,
              { signal: controller.signal },
              { include_completion_warnings: reviewsCompletion || undefined }
            )
          )
      );
      if (active(controller)) setLatest(rows);
    } catch (failure) {
      if (!active(controller)) return;
      if (reviewsCompletion) setLatest(null);
      if (isAccessRefusal(failure)) denied(ids);
      // eslint-disable-next-line no-restricted-syntax -- a conflict reload inside a command; the message says the draft is kept.
      else setError('Could not load the latest experiments. Your draft is preserved.');
    } finally {
      if (active(controller)) setBusy(false);
    }
  }
  async function submit(body: TBody, revisions: Record<string, string>) {
    if (!allowed || running.current || conflict || terminal) return null;
    let command = pending ?? {
      body,
      revisions: reviewed ?? revisions,
      key: newIdempotencyKey(),
      receipt: null,
    };
    if (new TextEncoder().encode(JSON.stringify(command.body)).byteLength > 4 * 1024 * 1024) {
      setError('This selection exceeds 4 MiB. Submit fewer rows.');
      return null;
    }
    setPending(command);
    setBusy(true);
    setError(null);
    const controller = new AbortController();
    request.current = controller;
    try {
      if (!command.receipt) {
        const receipt = await write(
          command.body,
          command.key,
          command.revisions,
          controller.signal
        );
        command = { ...command, receipt };
        if (!active(controller)) return null;
        setPending(command);
      }
      const receipt = command.receipt!;
      const resultIds =
        receipt.result.kind === resultKind ? committedStudyIds(receipt.result) : null;
      const ids = [...new Set([...Object.keys(command.revisions), ...(resultIds ?? [])])];
      if (resultIds === null) {
        setTerminal(true);
        setError('The action was saved. Open the experiment list to see the result.');
      }
      const rows = resultIds
        ? await Promise.all(ids.map((id) => experimentsAPI.get(id, { signal: controller.signal })))
        : [];
      if (!active(controller)) return null;
      rows.forEach((row) => client.setQueryData(['experiment', scopeKey, row.id], row));
      await Promise.all([
        ...ids.map((id) => client.invalidateQueries({ queryKey: ['experiment', scopeKey, id] })),
        client.invalidateQueries({ queryKey: ['experiments', scopeKey] }),
        client.invalidateQueries({ queryKey: ['binding-runs', scopeKey] }),
        client.invalidateQueries({ queryKey: ['run-conditions', scopeKey] }),
        client.invalidateQueries({ queryKey: ['study-run-choices', scopeKey] }),
      ]);
      if (!active(controller)) return null;
      setPending(null);
      setLatest(null);
      setReviewed(null);
      setConflict(false);
      return resultIds === null ? null : receipt;
    } catch (failure) {
      if (!active(controller)) return null;
      if (isAccessRefusal(failure)) {
        denied(Object.keys(command.revisions));
        return null;
      }
      if (command.receipt) {
        setError(
          'The action was saved. Retry to load the current experiments without submitting another change.'
        );
        return null;
      }
      const refusal = isAPIError(failure) ? problemDetail(failure.body, FailureDetailSchema) : null;
      const code = refusal?.code ?? null;
      if (isAPIError(failure) && failure.status === 412) {
        setPending(null);
        setConflict(true);
        setReviewed(null);
        setLatest(null);
        setError(
          'The experiment changed. Your draft is preserved. Load the latest experiments and review their state before saving.'
        );
      } else if (
        isAPIError(failure) &&
        failure.status < 500 &&
        code !== 'command_busy' &&
        code !== 'inputs_changed' &&
        code !== 'scientific_catalogue_changed'
      ) {
        setPending(null);
        setError(
          (code && messages[code]) || 'No changes were saved. Review your selection and try again.'
        );
        if (refusal) onRefused?.({ code: refusal.code, reasons: refusal.reasons ?? [] });
      } else
        setError(
          code === 'command_busy' || code === 'inputs_changed'
            ? SHARED_REFUSALS[code]
            : 'The result could not be confirmed. Retry the saved request safely.'
        );
      return null;
    } finally {
      if (active(controller)) setBusy(false);
    }
  }
  return {
    busy,
    terminal,
    pending,
    error,
    conflict,
    latest,
    canAcceptLatest,
    submit,
    loadLatest,
    localError: setError,
    invalidateReview: () => {
      setReviewed(null);
      setLatest(null);
    },
    acceptLatest: () => {
      if (!allowed || !latest || !canAcceptLatest) return;
      setReviewed(Object.fromEntries(latest.map((row) => [row.id, row.record_revision])));
      setConflict(false);
      setError(null);
    },
    reset: () => {
      request.current?.abort();
      setPending(null);
      setBusy(false);
      setTerminal(false);
      setError(null);
      setLatest(null);
      setReviewed(null);
      setConflict(false);
    },
  };
}
