import type { ReactNode } from 'react';
import { LoadError } from '@/components/load-error';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { useSelectedMetrics } from '@/hooks/use-metric-search';
import type { BalanceMethodOption, BalanceRoleOption } from '@/lib/api/endpoints/balance-methods';
import type { BalanceRole } from '@/lib/balance-role-labels';
import {
  type BalanceDraft,
  changeProductivityVariant,
  PRODUCTIVITY_VARIANTS,
} from '../lib/balance-drafts';
import type { ClosureCatalog } from '../lib/closure-drafts';
import { designSelectClass } from '../lib/design-utils';
import { BalanceRoleField } from './balance-role-field';
import { ClosureGasFields } from './closure-gas-fields';
import { ClosureSpecFields } from './closure-spec-fields';
import { ResponseEventSelectorFields } from './response-event-selector-fields';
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
  const mass = draft.massClosure;
  const productivity = option.family === 'productivity';
  const metrics = useSelectedMetrics(
    Object.values(draft.inputs).flatMap((input) => (input ? [input.metricId] : []))
  );
  const selected = (role: BalanceRole) =>
    metrics.data.find(({ id }) => id === draft.inputs[role]?.metricId);
  const roles = [...option.roles].sort((a, b) => Number(b.required) - Number(a.required));
  const errorsFor = (role: string) =>
    roleErrors.filter((error) => error.role === role).map((error) => error.message);
  const renderRole = (role: BalanceRoleOption) => {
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
        errors={errorsFor(role.role)}
        onChange={(input) =>
          onChange({ ...draft, inputs: { ...draft.inputs, [role.role]: input } })
        }
      />
    );
  };

  return (
    <div className="space-y-4">
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        {methodField}
        {option.family === 'specific_rate' && (
          <div>
            <Label htmlFor={`${id}-direction`}>Direction</Label>
            <select
              id={`${id}-direction`}
              className={designSelectClass}
              value={draft.direction ?? ''}
              disabled={disabled}
              required
              onChange={(event) => {
                const direction = event.currentTarget.value;
                onChange({
                  ...draft,
                  direction:
                    direction === 'formation' || direction === 'consumption' ? direction : null,
                });
              }}
            >
              <option value="">Choose direction</option>
              <option value="formation">Formation</option>
              <option value="consumption">Consumption</option>
            </select>
          </div>
        )}
        {productivity && (
          <>
            <div>
              <Label htmlFor={`${id}-variant`}>Productivity variant</Label>
              <select
                id={`${id}-variant`}
                className={designSelectClass}
                value={draft.productivityVariant}
                disabled={disabled}
                onChange={(event) =>
                  onChange({
                    ...draft,
                    ...changeProductivityVariant(
                      draft,
                      event.currentTarget.value as BalanceDraft['productivityVariant']
                    ),
                  })
                }
              >
                {Object.entries(PRODUCTIVITY_VARIANTS).map(([variant, label]) => (
                  <option key={variant} value={variant}>
                    {label}
                  </option>
                ))}
              </select>
            </div>
            {draft.productivityVariant === 'whole_cycle' && (
              <div>
                <Label htmlFor={`${id}-turnaround`}>Turnaround (hours)</Label>
                <Input
                  id={`${id}-turnaround`}
                  inputMode="decimal"
                  aria-required="true"
                  value={draft.turnaroundHours}
                  disabled={disabled}
                  onChange={(event) =>
                    onChange({ ...draft, turnaroundHours: event.currentTarget.value })
                  }
                />
              </div>
            )}
            <div>
              <Label htmlFor={`${id}-matrix`}>Product sample matrix</Label>
              <select
                id={`${id}-matrix`}
                className={designSelectClass}
                value={draft.productMatrix}
                disabled={disabled}
                onChange={(event) =>
                  onChange({
                    ...draft,
                    productMatrix:
                      event.currentTarget.value === 'supernatant' ? 'supernatant' : 'broth',
                  })
                }
              >
                <option value="broth">Broth</option>
                <option value="supernatant">Supernatant</option>
              </select>
            </div>
          </>
        )}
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
      {productivity ? (
        draft.productivityVariant === 'production_phase' && (
          <ResponseEventSelectorFields
            experimentId={experimentId}
            id={`${id}-startEvent`}
            label="Production start event"
            sourceKind={draft.inputs.concentration?.sourceKind ?? 'assay_results'}
            draft={draft.startEvent}
            disabled={disabled}
            onChange={(startEvent) => onChange({ ...draft, startEvent })}
          />
        )
      ) : (
        <ResponseWindowFields
          experimentId={experimentId}
          id={id}
          draft={draft}
          allowed={['all', 'interval', 'phase', 'event_span']}
          sourceKind="measurements"
          disabled={disabled}
          onChange={(patch) => onChange({ ...draft, ...patch })}
        />
      )}
      {metrics.error && <LoadError error={metrics.error} onRetry={() => void metrics.refetch()} />}
      {mass && (
        <ClosureGasFields
          id={`${id}-gas-form`}
          draft={mass}
          disabled={disabled}
          onChange={(fields) =>
            onChange({
              ...draft,
              massClosure: fields,
              inputs: fields.gas
                ? { ...draft.inputs, oxygen_uptake: undefined, carbon_dioxide_release: undefined }
                : draft.inputs,
            })
          }
        />
      )}
      {roles
        .filter(
          ({ role }) =>
            !draft.massClosure?.gas ||
            (role !== 'oxygen_uptake' && role !== 'carbon_dioxide_release')
        )
        .map(renderRole)}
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
