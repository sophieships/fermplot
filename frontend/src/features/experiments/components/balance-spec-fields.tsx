import type { ReactNode } from 'react';
import { LoadError } from '@/components/load-error';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { useSelectedMetrics } from '@/hooks/use-metric-search';
import type { BalanceMethodOption } from '@/lib/api/endpoints/balance-methods';
import type { BalanceRole } from '@/lib/balance-role-labels';
import type { BalanceDraft } from '../lib/balance-drafts';
import type { ClosureCatalog } from '../lib/closure-drafts';
import { BalanceRoleField } from './balance-role-field';
import { ClosureSpecFields } from './closure-spec-fields';
import { ResponseWindowFields } from './response-window-fields';

export function BalanceSpecFields({
  experimentId,
  id,
  methodField,
  option,
  closureCatalog,
  draft,
  disabled,
  previewOutcome,
  roleErrors,
  onChange,
}: {
  experimentId: string;
  id: string;
  methodField: ReactNode;
  option: BalanceMethodOption;
  closureCatalog?: ClosureCatalog;
  draft: BalanceDraft;
  disabled: boolean;
  previewOutcome: { role: BalanceRole; text: string } | null;
  roleErrors: readonly { role: string; message: string }[];
  onChange: (draft: BalanceDraft) => void;
}) {
  const metrics = useSelectedMetrics(
    Object.values(draft.inputs).flatMap((input) => (input ? [input.metricId] : []))
  );
  const selected = (role: BalanceRole) =>
    metrics.data.find(({ id }) => id === draft.inputs[role]?.metricId);
  const roles = [...option.roles].sort((a, b) => Number(b.required) - Number(a.required));

  return (
    <div className="space-y-4">
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        {methodField}
        <div>
          <Label htmlFor={`${id}-gap`}>Maximum bracket gap (hours)</Label>
          <Input
            id={`${id}-gap`}
            inputMode="decimal"
            aria-required="true"
            value={draft.maxBracketGapHours}
            disabled={disabled}
            onChange={(event) => onChange({ ...draft, maxBracketGapHours: event.target.value })}
          />
        </div>
        <label className="flex items-center gap-2 self-end text-sm">
          <input
            type="checkbox"
            checked={draft.includeSuspect}
            disabled={disabled}
            onChange={(event) => onChange({ ...draft, includeSuspect: event.target.checked })}
          />
          Include suspect observations
        </label>
      </div>
      <ResponseWindowFields
        experimentId={experimentId}
        id={id}
        draft={draft}
        allowed={['all', 'interval', 'phase', 'event_span']}
        sourceKind="measurements"
        disabled={disabled}
        onChange={(patch) => onChange({ ...draft, ...patch })}
      />
      {metrics.error && <LoadError error={metrics.error} onRetry={() => void metrics.refetch()} />}
      {roles.map((role) => {
        const paired = role.same_species_as;
        const resolvedPair =
          paired && !draft.inputs[paired]
            ? roles.find(
                (candidate) =>
                  candidate.stands_in_for === paired &&
                  candidate.role !== role.role &&
                  draft.inputs[candidate.role]
              )?.role
            : paired;
        const pairedMetric = resolvedPair ? selected(resolvedPair) : undefined;
        return (
          <BalanceRoleField
            key={role.role}
            experimentId={experimentId}
            id={`${id}-${role.role}`}
            option={role}
            input={draft.inputs[role.role]}
            metric={selected(role.role)}
            species={role.species ?? pairedMetric?.species ?? undefined}
            disabled={disabled}
            filterPending={
              !role.species && Boolean(resolvedPair && draft.inputs[resolvedPair] && !pairedMetric)
            }
            previewOutcome={previewOutcome?.role === role.role ? previewOutcome.text : undefined}
            errors={roleErrors
              .filter((error) => error.role === role.role)
              .map((error) => error.message)}
            onChange={(input) =>
              onChange({ ...draft, inputs: { ...draft.inputs, [role.role]: input } })
            }
          />
        );
      })}
      {draft.closure && closureCatalog && (
        <ClosureSpecFields
          experimentId={experimentId}
          id={id}
          draft={draft.closure}
          catalog={closureCatalog}
          disabled={disabled}
          roleErrors={roleErrors}
          onChange={(closure) => onChange({ ...draft, closure })}
        />
      )}
    </div>
  );
}
