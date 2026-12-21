import { useQueryClient } from '@tanstack/react-query';
import { useCallback, useEffect, useRef, useState } from 'react';
import { z } from 'zod';
import { experimentDesignAPI, type VersionedDesign } from '@/lib/api/endpoints/experiment-design';
import type { ExperimentDetail } from '@/lib/api/endpoints/experiments';
import { experimentsAPI } from '@/lib/api/endpoints/experiments';
import { experimentEtag } from '@/lib/api/entity-tag';
import { isAccessRefusal, isAPIError } from '@/lib/api/errors';
import { newIdempotencyKey } from '@/lib/api/idempotency';
import { problemDetail, SHARED_REFUSALS } from '@/lib/api/problem';
import {
  balanceRoleLabel,
  closureEntryKey,
  isBalanceRole,
  solutionInputName,
} from '@/lib/balance-role-labels';
import { CountSchema } from '@/lib/validation/common.schema';
import type { DesignBatch } from '@/lib/validation/experiment-design.schema';
import { isExperimentEditable } from '@/lib/validation/experiments.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { confirmationBindingRefusals, designFieldLabels } from '../lib/design-utils';
import { DIMENSIONLESS_UNSUPPORTED } from '../lib/response-drafts';

const ErrorDetailSchema = z.object({
  code: z.string(),
  errors: z
    .array(z.object({ pointer: z.string(), code: z.string(), message: z.string().optional() }))
    .max(100)
    .optional(),
  error_total: CountSchema.optional(),
});
const diagnosticMessages: Record<string, string> = {
  ...SHARED_REFUSALS,
  confirmation_frozen: 'A saved prediction locks the planned settings and roles of this unit.',
  ...confirmationBindingRefusals,
  run_home_conflict: 'This run is already assigned to another experiment.',
  run_already_bound: 'This run is already assigned to a planned unit.',
  run_archived: 'Archived runs cannot be assigned.',
  run_not_assignable: 'Running or archived runs cannot be unassigned.',
  duplicate_run: 'Choose each run only once.',
  duplicate_unit: 'Choose each planned unit only once.',
  position_required: 'Enter an order for the new unit.',
  numeric_unit_required: 'Choose a canonical unit or explicitly choose dimensionless.',
  canonical_unit_required: 'Choose a canonical unit.',
  categorical_levels_required: 'Declare at least one categorical level.',
  duplicate_name: 'Factor names must be unique.',
  factor_kind_immutable: 'An existing factor cannot change type.',
  factor_retired: 'This factor has been retired.',
  unit_retired: 'This unit has been retired.',
  unit_bound: 'Unassign the execution before retiring this unit.',
  duplicate_placement: 'Active units must have distinct placements.',
  duplicate_id: 'An item appears more than once in this batch.',
  duplicate_cell: 'A condition appears more than once in this batch.',
  design_item_retired: 'This unit or factor has been retired.',
  numeric_value_required: 'Enter a numeric value.',
  undeclared_level: 'Choose a level from the current factor definition.',
  correction_reason_required: 'Explain this correction to the recorded value.',
  recorded_condition_requires_binding: 'Assign a run to this unit before editing recorded values.',
  response_retired: 'This response has been retired. Load the current responses.',
  duplicate_label: 'Response labels must be unique.',
  primary_response_required: 'Choose one primary response.',
  multiple_primary_responses:
    'Only one response can be primary. Edit all active responses to change it.',
  target_value_objective_mismatch: 'Use a target value only with the target objective.',
  range_required: 'Enter both bounds for the range objective.',
  range_order: 'The lower bound must not exceed the upper bound.',
  range_objective_mismatch: 'Use bounds only with the within-range objective.',
  response_scale_immutable: 'An existing response cannot change its analysis scale.',
  metric_unknown: 'Choose a metric from the current catalog.',
  metric_inactive: 'Choose an active metric.',
  unit_unknown: 'Choose a unit from the current catalog.',
  output_unit_missing: 'The catalog is missing the output unit for this calculation.',
  dimensionless_unsupported: DIMENSIONLESS_UNSUPPORTED,
};

export type RoleDiagnostic = { label: string; role: string; message: string };

export type ControlReview = {
  change: Awaited<ReturnType<typeof experimentDesignAPI.controlPreview>>;
  decide: (save: boolean) => void;
};

type PendingCommand<TBody> = {
  body: TBody;
  key: string;
  etag: string;
  labels: string[];
  committed: boolean;
};
export function useStudyCommand<T, TBody extends object = DesignBatch>({
  experimentId,
  write,
  readLatest,
  onDenied,
  subject = 'design',
}: {
  experimentId: string;
  write: (body: TBody, key: string, etag: string, signal: AbortSignal) => Promise<unknown>;
  readLatest: (signal: AbortSignal) => Promise<VersionedDesign<T>>;
  onDenied: () => void;
  subject?: 'design' | 'responses';
}) {
  const { scopeKey } = useCurrentUser();
  const client = useQueryClient();
  const [pending, setPendingState] = useState<PendingCommand<TBody> | null>(null);
  const pendingRef = useRef<PendingCommand<TBody> | null>(null);
  const setPending = useCallback((value: PendingCommand<TBody> | null) => {
    pendingRef.current = value;
    setPendingState(value);
  }, []);
  const [controlReview, setControlReview] = useState<ControlReview | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [diagnostics, setDiagnostics] = useState<string[]>([]);
  const [roleDiagnostics, setRoleDiagnostics] = useState<RoleDiagnostic[]>([]);
  const [conflict, setConflict] = useState(false);
  const [latest, setLatest] = useState<{
    page: VersionedDesign<T>;
    experiment: ExperimentDetail;
  } | null>(null);
  const canAcceptLatest = isExperimentEditable(latest?.experiment);
  const [reviewedEtag, setReviewedEtag] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const controller = useRef<AbortController | null>(null);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      controller.current?.abort();
    };
  }, []);
  const clear = useCallback(() => {
    controller.current?.abort();
    controller.current = null;
    setPending(null);
    setBusy(false);
    setError(null);
    setDiagnostics([]);
    setRoleDiagnostics([]);
    setConflict(false);
    setLatest(null);
    setReviewedEtag(null);
    setSaved(false);
  }, [setPending]);
  function deny() {
    clear();
    onDenied();
    void client.resetQueries({ queryKey: ['experiment', scopeKey, experimentId] });
    void client.resetQueries({ queryKey: ['experiments', scopeKey] });
  }
  async function submit(
    body: TBody,
    etag: string,
    labels: string[],
    designEdit?: DesignBatch
  ): Promise<VersionedDesign<T> | null> {
    if (controller.current || conflict) return null;
    if (
      !pendingRef.current &&
      new TextEncoder().encode(JSON.stringify(body)).byteLength > 4 * 1024 * 1024
    ) {
      setError('This batch exceeds 4 MiB. Submit fewer rows.');
      return null;
    }
    let command = pendingRef.current ?? {
      body,
      key: newIdempotencyKey(),
      etag: reviewedEtag ?? etag,
      labels,
      committed: false,
    };
    setBusy(true);
    setError(null);
    setDiagnostics([]);
    setRoleDiagnostics([]);
    setSaved(false);
    const request = new AbortController();
    controller.current = request;
    try {
      if (!pendingRef.current && designEdit) {
        const change = await experimentDesignAPI.controlPreview(
          experimentId,
          designEdit,
          request.signal
        );
        if (request.signal.aborted) return null;
        if (change.changed) {
          const accepted = await new Promise<boolean>((decide) => {
            setControlReview({ change, decide });
            request.signal.addEventListener('abort', () => decide(false), { once: true });
          });
          setControlReview(null);
          if (!accepted || request.signal.aborted) return null;
        }
      }
      setPending(command);
      if (!command.committed) {
        await write(command.body, command.key, command.etag, request.signal);
        if (!mounted.current || request.signal.aborted) return null;
        command = { ...command, committed: true };
        setPending(command);
      }
      const current = await experimentsAPI.get(experimentId, { signal: request.signal });
      const fresh = await readLatest(request.signal);
      if (
        fresh.etag !==
        experimentEtag({ id: experimentId, record_revision: current.record_revision })
      )
        throw new Error('Experiment changed while loading.');
      if (!mounted.current || request.signal.aborted) return null;
      client.setQueryData(['experiment', scopeKey, experimentId], current);
      await client.invalidateQueries({
        queryKey: ['experiment', scopeKey, experimentId, 'design'],
      });
      await client.invalidateQueries({
        queryKey: ['experiment', scopeKey, experimentId, 'activity'],
      });
      await client.invalidateQueries({ queryKey: ['experiments', scopeKey] });
      await client.invalidateQueries({ queryKey: ['experiment', scopeKey, experimentId, 'runs'] });
      await client.invalidateQueries({
        queryKey: ['experiment', scopeKey, experimentId, 'responses'],
      });
      await client.invalidateQueries({ queryKey: ['binding-runs', scopeKey] });
      await client.invalidateQueries({ queryKey: ['run-conditions', scopeKey] });
      await client.invalidateQueries({
        queryKey: ['experiment', scopeKey, experimentId, 'response-input-runs'],
      });
      await client.invalidateQueries({
        queryKey: ['experiment', scopeKey, experimentId, 'response-input-instances'],
      });
      if (!mounted.current || request.signal.aborted) return null;
      setPending(null);
      setReviewedEtag(null);
      setConflict(false);
      setLatest(null);
      setSaved(true);
      return fresh;
    } catch (failure) {
      if (!mounted.current || request.signal.aborted) return null;
      if (isAccessRefusal(failure)) {
        deny();
        return null;
      }
      if (!pendingRef.current) {
        setError('Could not check the control. No changes were saved. Try again.');
        return null;
      }
      if (command.committed) {
        setError(
          `The batch was saved. Retry to load the current ${subject} without submitting another change.`
        );
        return null;
      }
      const detail = isAPIError(failure) ? problemDetail(failure.body, ErrorDetailSchema) : null;
      if (isAPIError(failure) && failure.status === 412) {
        setPending(null);
        setConflict(true);
        setError(
          `This experiment changed. Your draft is preserved. Load the latest ${subject} and review it before saving.`
        );
      } else if (detail?.code === 'command_busy') {
        setError(SHARED_REFUSALS.command_busy);
      } else if (
        detail?.code === 'inputs_changed' ||
        detail?.code === 'scientific_catalogue_changed'
      ) {
        setError(SHARED_REFUSALS.inputs_changed);
      } else if (isAPIError(failure) && failure.status < 500) {
        setPending(null);
        setError(
          detail?.code === 'experiment_capacity_exceeded'
            ? 'The batch would increase the experiment beyond its active capacity. Retire items or reduce the new rows.'
            : detail?.code === 'command_body_too_large' ||
                detail?.code === 'context_snapshot_too_large'
              ? 'This batch is too large. Submit fewer rows.'
              : detail?.code && diagnosticMessages[detail.code]
                ? diagnosticMessages[detail.code]
                : 'No changes were saved. Review the batch and try again.'
        );
        const messages: string[] = [];
        const roles: RoleDiagnostic[] = [];
        const items = detail?.errors ?? [];
        for (const item of items) {
          const [, index, field] = /^\/[^/]+\/(\d+)(?:\/([^/]+))?/.exec(item.pointer) ?? [];
          const label =
            index === undefined
              ? 'Batch'
              : (command.labels[Number(index)] ?? `Row ${Number(index) + 1}`);
          const role = /^\/responses\/\d+\/spec\/(?:inputs\/)?(solutions\..+|[^/]+)$/.exec(
            item.pointer
          )?.[1];
          const massParameter =
            /^\/responses\/\d+\/spec\/calculation\/parameters\/volume_source$/.test(item.pointer);
          if (
            item.code === 'balance_role_invalid' &&
            item.message &&
            role &&
            (isBalanceRole(role) || closureEntryKey(role) || solutionInputName(role))
          ) {
            roles.push({
              label,
              role,
              message: `${label} — ${balanceRoleLabel(role)}: ${item.message}`,
            });
          } else if (massParameter) {
            roles.push({
              label,
              role: 'volume_source',
              message: `${label} — Volume source: ${item.message ?? diagnosticMessages[item.code] ?? 'Review this value.'}`,
            });
          } else {
            messages.push(
              `${label}${field && designFieldLabels[field] ? ` — ${designFieldLabels[field]}` : ''}: ${diagnosticMessages[item.code] ?? 'Review this value.'}`
            );
          }
        }
        if (detail?.error_total && detail.error_total > items.length)
          messages.push(`${detail.error_total - items.length} additional errors are not shown.`);
        setDiagnostics(messages);
        setRoleDiagnostics(roles);
      } else
        setError(
          'The result could not be confirmed. Retry the saved batch safely, or close the editor and recover it later.'
        );
      return null;
    } finally {
      if (controller.current === request) {
        controller.current = null;
        if (mounted.current) setBusy(false);
      }
    }
  }
  async function loadLatest() {
    if (controller.current) return;
    setBusy(true);
    const request = new AbortController();
    controller.current = request;
    try {
      const current = await experimentsAPI.get(experimentId, { signal: request.signal });
      const fresh = await readLatest(request.signal);
      if (
        fresh.etag !==
        experimentEtag({ id: experimentId, record_revision: current.record_revision })
      )
        throw new Error('Experiment changed while loading.');
      if (mounted.current && !request.signal.aborted) {
        client.setQueryData(['experiment', scopeKey, experimentId], current);
        setLatest({ page: fresh, experiment: current });
        void client.invalidateQueries({
          queryKey: ['experiment', scopeKey, experimentId, 'design'],
        });
      }
    } catch (failure) {
      if (!mounted.current || request.signal.aborted) return;
      if (isAccessRefusal(failure)) deny();
      // eslint-disable-next-line no-restricted-syntax -- a conflict reload inside a command; the message says the draft is kept.
      else setError(`Could not load the latest ${subject}. Your draft is preserved.`);
    } finally {
      if (controller.current === request) {
        controller.current = null;
        if (mounted.current) setBusy(false);
      }
    }
  }
  return {
    pending,
    controlReview,
    busy,
    error,
    diagnostics,
    roleDiagnostics,
    conflict,
    latest: latest?.page ?? null,
    canAcceptLatest,
    saved,
    submit,
    loadLatest,
    close: () => {
      controller.current?.abort();
      controller.current = null;
      setBusy(false);
      if (!pendingRef.current) clear();
    },
    reset: clear,
    clearRoleDiagnostics: () => setRoleDiagnostics([]),
    acceptLatest: () => {
      if (latest && canAcceptLatest) {
        setReviewedEtag(latest.page.etag);
        setConflict(false);
        setError(null);
      }
    },
    localErrors: (messages: string[]) => {
      setError('Review the highlighted batch details before saving.');
      setDiagnostics(messages);
      setRoleDiagnostics([]);
    },
  };
}
